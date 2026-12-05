"""LadybugDB access for the knowledge graph (spec §7, §8.6; spike S0-C).

One ``ladybug.Database`` per process (the engine refuses a second open on the
same path, matching ADR-0001's single-writer process). Writes go through a
single dedicated connection serialized by a ``threading.Lock``; reads use
thread-local connections. Only code under ``knowledge/`` composes Cypher.

Ladybug caveats handled here: the database path is a *file* path (parent dir
created by us), node CREATEs must supply the primary key, and ``EXPORT
DATABASE`` requires a destination directory that does not exist yet.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import ladybug

from health_research import ids
from health_research.knowledge import schema


class IncompatibleGraphError(RuntimeError):
    """The on-disk graph database is newer than this code knows, or cannot be opened.

    The database is never deleted, recreated, or downgraded (spec §18.2: "Never
    silently discard an incompatible graph database"). The operator must run a
    code version that supports the stored schema, or restore a compatible backup.
    """

    def __init__(
        self, message: str, path: Path, stored_versions: tuple[int, ...] | None, max_supported_version: int
    ) -> None:
        super().__init__(message)
        self.path = path
        self.stored_versions = stored_versions
        self.max_supported_version = max_supported_version


MAX_SUPPORTED_VERSION = max(version for version, _, _ in schema.MIGRATIONS)


def _rows(result: ladybug.QueryResult) -> list[dict]:
    result.rows_as_dict(True)
    return [dict(row) for row in result.get_all()]


def _quote(path: Path) -> str:
    return str(path).replace("'", "''")


def _rollback_best_effort(conn: ladybug.Connection) -> None:
    """A failed statement already aborts the engine transaction (spike S0-C check 4)."""
    try:
        conn.execute("ROLLBACK")
    except Exception:  # noqa: BLE001
        return


class GraphTx:
    """One graph write transaction: BEGIN ... COMMIT, ROLLBACK on exception."""

    def __init__(self, connection: ladybug.Connection) -> None:
        self._conn = connection

    def run(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Execute Cypher inside the open transaction; rows as dict(column -> value)."""
        return _rows(self._conn.execute(cypher, params))


class GraphDB:
    def __init__(
        self,
        path: Path,
        *,
        buffer_pool_mb: int = 256,
        max_db_size_gb: int = 32,
        max_num_threads: int = 4,
    ) -> None:
        # Explicit sizes: ladybug defaults to an 8 TiB virtual mmap and ~80% of RAM for the buffer pool, which
        # fails under address-space limits and is hostile on a shared, memory-constrained machine.
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._db = ladybug.Database(
                str(self._path),
                buffer_pool_size=buffer_pool_mb * 1024 * 1024,
                max_db_size=max_db_size_gb * 1024**3,
                max_num_threads=max_num_threads,
            )
        except Exception as exc:
            raise IncompatibleGraphError(
                f"cannot open graph database at {self._path}: {exc}",
                self._path,
                None,
                MAX_SUPPORTED_VERSION,
            ) from exc
        try:
            self._write_conn = ladybug.Connection(self._db)
        except Exception as exc:
            self._db.close()
            raise IncompatibleGraphError(
                f"cannot open connection to graph database at {self._path}: {exc}",
                self._path,
                None,
                MAX_SUPPORTED_VERSION,
            ) from exc
        self._write_lock = threading.Lock()
        self._local = threading.local()
        self._read_conns: set[ladybug.Connection] = set()
        self._read_lock = threading.Lock()
        self._closed = False

    # -- reads ---------------------------------------------------------

    def _read_conn(self) -> ladybug.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = ladybug.Connection(self._db)
            with self._read_lock:
                self._read_conns.add(conn)
            self._local.conn = conn
        return conn

    def read(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Run a read query on this thread's connection; rows as dict(column -> value)."""
        return _rows(self._read_conn().execute(cypher, params))

    # -- writes --------------------------------------------------------

    @contextmanager
    def write(self) -> Iterator[GraphTx]:
        """Serialized write transaction: BEGIN / COMMIT, ROLLBACK on exception.

        A statement that fails mid-transaction aborts the engine transaction itself
        (spike S0-C check 4), so the compensating ROLLBACK is best-effort.
        """
        with self._write_lock:
            self._write_conn.execute("BEGIN TRANSACTION")
            try:
                yield GraphTx(self._write_conn)
            except BaseException:
                _rollback_best_effort(self._write_conn)
                raise
            self._write_conn.execute("COMMIT")

    # -- migrations ----------------------------------------------------

    def check_compatible(self) -> None:
        """Raise ``IncompatibleGraphError`` if the stored schema is newer than this code supports.

        A fresh database without a SchemaVersion table is compatible (``migrate``
        creates it). The stored data is never modified here.
        """
        try:
            rows = self.read("MATCH (s:SchemaVersion) RETURN s.version AS version")
        except Exception:  # noqa: BLE001 - fresh DB: the table does not exist yet; migrate() creates it
            return
        stored = tuple(sorted(int(row["version"]) for row in rows))
        if stored and max(stored) > MAX_SUPPORTED_VERSION:
            raise IncompatibleGraphError(
                f"graph database at {self._path} has schema version(s) {stored}, newer than this code "
                f"supports (max {MAX_SUPPORTED_VERSION}); refusing to modify it — run a newer code "
                "version or restore a compatible backup",
                self._path,
                stored,
                MAX_SUPPORTED_VERSION,
            )

    def migrate(self) -> list[str]:
        """Apply schema.MIGRATIONS not yet applied; returns applied migration names.

        Refuses (``IncompatibleGraphError``) when the stored schema is newer than
        this code knows; never deletes or recreates the database.
        """
        self.check_compatible()
        applied: list[str] = []
        with self.write() as tx:
            tx.run(
                "CREATE NODE TABLE IF NOT EXISTS SchemaVersion"
                "(version INT64 PRIMARY KEY, name STRING, applied_at STRING)"
            )
            have = {row["version"] for row in tx.run("MATCH (s:SchemaVersion) RETURN s.version AS version")}
            for version, name, statements in schema.MIGRATIONS:
                if version in have:
                    continue
                for statement in statements:
                    tx.run(statement)
                tx.run(
                    "CREATE (s:SchemaVersion {version: $version, name: $name, applied_at: $applied_at})",
                    {"version": version, "name": name, "applied_at": ids.utcnow_iso()},
                )
                applied.append(name)
        return applied

    # -- backup / restore ----------------------------------------------

    def export_to(self, directory: Path) -> None:
        """Consistent backup (spike S0-C check 7): EXPORT DATABASE under the write lock.

        Ladybug creates the destination directory, so it must not exist yet.
        """
        directory = Path(directory).resolve()
        if directory.exists():
            raise FileExistsError(f"export destination already exists: {directory}")
        with self._write_lock:
            self._write_conn.execute(f"EXPORT DATABASE '{_quote(directory)}'")

    @classmethod
    def import_from(cls, directory: Path, path: Path) -> GraphDB:
        """Restore an export directory into a fresh database at ``path``."""
        db = cls(path)
        conn = ladybug.Connection(db._db)
        try:
            conn.execute(f"IMPORT DATABASE '{_quote(Path(directory))}'")
        finally:
            conn.close()
        return db

    def close(self) -> None:
        """Close all connections and the database. Call after in-flight work has drained."""
        if self._closed:
            return
        self._closed = True
        with self._read_lock:
            for conn in self._read_conns:
                conn.close()
            self._read_conns.clear()
        with self._write_lock:
            self._write_conn.close()
        self._db.close()
