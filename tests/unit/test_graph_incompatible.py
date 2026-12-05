"""Graph incompatibility guard: never silently discard an incompatible graph database (spec §18.2)."""

from __future__ import annotations

from pathlib import Path

import ladybug
import pytest

from health_research.knowledge.graph_db import (
    MAX_SUPPORTED_VERSION,
    GraphDB,
    IncompatibleGraphError,
)


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    """(relative path, mtime_ns, size) for every file under root, in stable order."""
    return [
        (str(path.relative_to(root)), path.stat().st_mtime_ns, path.stat().st_size)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    ]


def test_future_schema_version_raises_and_files_untouched(tmp_path: Path) -> None:
    path = tmp_path / "graph.lbug"
    db = GraphDB(path)
    assert db.migrate()  # applies the initial migration, stores SchemaVersion
    db.close()

    # Simulate a database written by a newer code version: stored version beyond this code's support.
    raw = ladybug.Database(str(path))
    conn = ladybug.Connection(raw)
    future = MAX_SUPPORTED_VERSION + 1
    conn.execute(
        "CREATE (s:SchemaVersion {version: $version, name: 'future', applied_at: '2026-01-01T00:00:00Z'})",
        {"version": future},
    )
    conn.close()
    raw.close()

    before = _snapshot(tmp_path)
    db2 = GraphDB(path)
    with pytest.raises(IncompatibleGraphError) as excinfo:
        db2.migrate()
    exc = excinfo.value
    assert str(path) in str(exc)
    assert future in exc.stored_versions
    assert exc.max_supported_version == MAX_SUPPORTED_VERSION
    assert exc.path == path
    # nothing was deleted, recreated, or rewritten
    assert _snapshot(tmp_path) == before
    db2.close()


def test_unopenable_graph_raises_typed_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("cannot allocate buffer pool")

    monkeypatch.setattr("ladybug.Database", boom)
    with pytest.raises(IncompatibleGraphError) as excinfo:
        GraphDB(tmp_path / "graph.lbug")
    assert "cannot allocate buffer pool" in str(excinfo.value)
    assert excinfo.value.stored_versions is None
    assert excinfo.value.path == tmp_path / "graph.lbug"
