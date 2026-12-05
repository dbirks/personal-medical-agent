"""Persistent SQLite job queue with leases, heartbeats, dependencies, and generation guards (§10.1)."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from health_research.domain.research import Job, JobDependency, JobStatus, PriorityClass
from health_research.ids import new_id
from health_research.operational.db import Database


def _ts_to_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).isoformat(timespec="milliseconds")


def _iso_to_ts(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()


def _to_iso(value: str | float | datetime | None, default_ts: float) -> str:
    if value is None:
        return _ts_to_iso(default_ts)
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return _ts_to_iso(dt.timestamp())
    if isinstance(value, (int, float)):
        return _ts_to_iso(float(value))
    return _ts_to_iso(_iso_to_ts(value))


def _serialize_json(value: Any) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _row_to_job(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        workspace_id=row["workspace_id"],
        investigation_id=row["investigation_id"],
        kind=row["kind"],
        status=JobStatus(row["status"]),
        priority=row["priority"],
        available_at=row["available_at"],
        attempt=row["attempt"],
        max_attempts=row["max_attempts"],
        lease_owner=row["lease_owner"],
        lease_token=row["lease_token"],
        lease_until=row["lease_until"],
        heartbeat_at=row["heartbeat_at"],
        cancel_requested=bool(row["cancel_requested"]),
        generation=row["generation"],
        dedupe_key=row["dedupe_key"],
        payload=json.loads(row["payload_json"]) if row["payload_json"] else {},
        result=json.loads(row["result_json"]) if row["result_json"] is not None else None,
        error=row["error"],
        wait_reason=row["wait_reason"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def wake_ready_waiters_tx(conn: sqlite3.Connection, now_iso: str) -> int:
    """Sync dependency result statuses and move unblocked waiting jobs back to queued."""
    conn.execute(
        """
        UPDATE job_dependencies
        SET result_status = (
          SELECT j.status FROM jobs j WHERE j.id = job_dependencies.dependency_id
        )
        WHERE EXISTS (
          SELECT 1 FROM jobs j
          WHERE j.id = job_dependencies.dependency_id
            AND j.status IN ('succeeded', 'failed', 'cancelled')
        )
        """
    )
    cur = conn.execute(
        """
        UPDATE jobs
        SET status = 'queued',
            available_at = CASE WHEN available_at > ? THEN available_at ELSE ? END,
            wait_reason = NULL,
            updated_at = ?
        WHERE status = 'waiting'
          AND NOT EXISTS (
            SELECT 1
            FROM job_dependencies d
            JOIN jobs dep ON dep.id = d.dependency_id
            WHERE d.waiter_id = jobs.id
              AND d.required = 1
              AND dep.status NOT IN ('succeeded', 'failed', 'cancelled')
          )
          AND NOT EXISTS (
            SELECT 1
            FROM information_request_waiters w
            JOIN information_requests r ON r.id = w.request_id
            WHERE w.job_id = jobs.id
              AND r.status = 'open'
          )
        """,
        (now_iso, now_iso, now_iso),
    )
    return cur.rowcount


class JobQueue:
    """Durable SQLite job scheduler with leases, dependencies, aging, and generation guards."""

    def __init__(
        self,
        db: Database,
        clock: Callable[[], float | datetime] | None = None,
        *,
        aging_s: float = 120.0,
    ) -> None:
        self._db = db
        self._clock = clock or time.time
        self.aging_s = aging_s

    def _now_ts(self) -> float:
        val = self._clock()
        if isinstance(val, datetime):
            dt = val if val.tzinfo is not None else val.replace(tzinfo=UTC)
            return dt.timestamp()
        return float(val)

    def _now_iso(self) -> str:
        return _ts_to_iso(self._now_ts())

    def enqueue(
        self,
        kind: str,
        workspace_id: str,
        payload: dict[str, Any] | None = None,
        priority: int = PriorityClass.NORMAL,
        generation: int = 0,
        investigation_id: str | None = None,
        dedupe_key: str | None = None,
        available_at: str | float | datetime | None = None,
        *,
        max_attempts: int = 5,
    ) -> str:
        with self._db.tx() as conn:
            if dedupe_key is not None:
                existing = conn.execute("SELECT id FROM jobs WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
                if existing is not None:
                    return str(existing["id"])

            now_ts = self._now_ts()
            now_iso = _ts_to_iso(now_ts)
            avail_iso = _to_iso(available_at, now_ts)
            job_id = new_id("job")
            payload_json = _serialize_json(payload or {})

            conn.execute(
                """
                INSERT INTO jobs (
                  id, workspace_id, investigation_id, kind, status, priority,
                  available_at, attempt, max_attempts, cancel_requested, generation,
                  dedupe_key, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    workspace_id,
                    investigation_id,
                    kind,
                    JobStatus.QUEUED.value,
                    int(priority),
                    avail_iso,
                    max_attempts,
                    generation,
                    dedupe_key,
                    payload_json,
                    now_iso,
                    now_iso,
                ),
            )
            return job_id

    def get(self, job_id: str) -> Job | None:
        row = self._db.query_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return _row_to_job(row) if row is not None else None

    def get_dependencies(self, waiter_id: str) -> list[JobDependency]:
        rows = self._db.query(
            "SELECT waiter_id, dependency_id, required, result_status FROM job_dependencies WHERE waiter_id = ?",
            (waiter_id,),
        )
        return [
            JobDependency(
                waiter_id=r["waiter_id"],
                dependency_id=r["dependency_id"],
                required=bool(r["required"]),
                result_status=JobStatus(r["result_status"]) if r["result_status"] else None,
            )
            for r in rows
        ]

    def is_cancel_requested(self, job_id: str) -> bool:
        row = self._db.query_one("SELECT cancel_requested FROM jobs WHERE id = ?", (job_id,))
        return bool(row["cancel_requested"]) if row is not None else False

    def claim(
        self,
        worker_id: str,
        lease_s: float = 60.0,
        kinds: Sequence[str] | None = None,
    ) -> Job | None:
        kind_list: list[str] | None = None
        if kinds is not None:
            kind_list = list(kinds)
            if not kind_list:
                return None

        with self._db.tx() as conn:
            now_ts = self._now_ts()
            now_iso = _ts_to_iso(now_ts)
            lease_until_iso = _ts_to_iso(now_ts + lease_s)

            sql = """
                SELECT j.*
                FROM jobs j
                WHERE j.status = 'queued'
                  AND j.available_at <= ?
                  AND j.cancel_requested = 0
                  AND NOT EXISTS (
                    SELECT 1
                    FROM job_dependencies d
                    JOIN jobs dep ON dep.id = d.dependency_id
                    WHERE d.waiter_id = j.id
                      AND d.required = 1
                      AND dep.status NOT IN ('succeeded', 'failed', 'cancelled')
                  )
            """
            params: list[Any] = [now_iso]
            if kind_list is not None:
                placeholders = ",".join("?" for _ in kind_list)
                sql += f" AND j.kind IN ({placeholders})"
                params.extend(kind_list)

            candidates = conn.execute(sql, tuple(params)).fetchall()
            if not candidates:
                return None

            def _sort_key(row: sqlite3.Row) -> tuple[float, str, str]:
                waited = max(0.0, now_ts - _iso_to_ts(row["available_at"]))
                aging_boost = int(waited // self.aging_s) if self.aging_s > 0 else 0
                eff_priority = int(row["priority"]) - aging_boost
                return (eff_priority, row["available_at"], row["id"])

            chosen = min(candidates, key=_sort_key)
            lease_token = new_id("lse")
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'running',
                    attempt = attempt + 1,
                    lease_owner = ?,
                    lease_token = ?,
                    lease_until = ?,
                    heartbeat_at = ?,
                    updated_at = ?
                WHERE id = ? AND status = 'queued'
                """,
                (worker_id, lease_token, lease_until_iso, now_iso, now_iso, chosen["id"]),
            )
            if cur.rowcount != 1:
                return None
            updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (chosen["id"],)).fetchone()
            return _row_to_job(updated) if updated is not None else None

    def heartbeat(self, job_id: str, lease_token: str, lease_s: float = 60.0) -> bool:
        with self._db.tx() as conn:
            now_ts = self._now_ts()
            now_iso = _ts_to_iso(now_ts)
            lease_until_iso = _ts_to_iso(now_ts + lease_s)
            cur = conn.execute(
                """
                UPDATE jobs
                SET heartbeat_at = ?,
                    lease_until = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status = 'running'
                  AND lease_token = ?
                """,
                (now_iso, lease_until_iso, now_iso, job_id, lease_token),
            )
            return cur.rowcount == 1

    def _check_lease_and_generation(
        self, conn: sqlite3.Connection, job_id: str, lease_token: str, now_iso: str
    ) -> tuple[sqlite3.Row | None, bool]:
        """Verify lease token and generation. Returns (row, ok); cancels stale patient-scoped jobs."""
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None or row["status"] != JobStatus.RUNNING.value or row["lease_token"] != lease_token:
            return None, False

        payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
        if payload.get("patient_scoped") is True:
            ws = conn.execute(
                "SELECT patient_generation FROM workspaces WHERE id = ?", (row["workspace_id"],)
            ).fetchone()
            if ws is not None and int(row["generation"]) < int(ws["patient_generation"]):
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled',
                        error = 'stale_generation',
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_until = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now_iso, job_id),
                )
                wake_ready_waiters_tx(conn, now_iso)
                return row, False
        return row, True

    def complete(self, job_id: str, lease_token: str, result: Any = None) -> bool:
        with self._db.tx() as conn:
            now_iso = self._now_iso()
            _, ok = self._check_lease_and_generation(conn, job_id, lease_token, now_iso)
            if not ok:
                return False

            result_json = _serialize_json(result) if result is not None else None
            conn.execute(
                """
                UPDATE jobs
                SET status = 'succeeded',
                    result_json = ?,
                    error = NULL,
                    lease_owner = NULL,
                    lease_token = NULL,
                    lease_until = NULL,
                    updated_at = ?
                WHERE id = ? AND lease_token = ?
                """,
                (result_json, now_iso, job_id, lease_token),
            )
            wake_ready_waiters_tx(conn, now_iso)
            return True

    def fail(self, job_id: str, lease_token: str, error: str, retryable: bool = True) -> bool:
        with self._db.tx() as conn:
            now_ts = self._now_ts()
            now_iso = _ts_to_iso(now_ts)
            row, ok = self._check_lease_and_generation(conn, job_id, lease_token, now_iso)
            if not ok or row is None:
                return False

            attempt = int(row["attempt"])
            max_attempts = int(row["max_attempts"])
            if retryable and attempt < max_attempts:
                delay_s = min((2**attempt) * 5, 600)
                next_avail_iso = _ts_to_iso(now_ts + delay_s)
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'queued',
                        available_at = ?,
                        error = ?,
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_until = NULL,
                        updated_at = ?
                    WHERE id = ? AND lease_token = ?
                    """,
                    (next_avail_iso, error, now_iso, job_id, lease_token),
                )
            else:
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'failed',
                        error = ?,
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_until = NULL,
                        updated_at = ?
                    WHERE id = ? AND lease_token = ?
                    """,
                    (error, now_iso, job_id, lease_token),
                )
                wake_ready_waiters_tx(conn, now_iso)
            return True

    def finish_cancelled(self, job_id: str, lease_token: str, reason: str = "cancelled") -> bool:
        """Transition a running job that observed cancel_requested to cancelled."""
        with self._db.tx() as conn:
            now_iso = self._now_iso()
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'cancelled',
                    error = ?,
                    lease_owner = NULL,
                    lease_token = NULL,
                    lease_until = NULL,
                    updated_at = ?
                WHERE id = ? AND status = 'running' AND lease_token = ?
                """,
                (reason, now_iso, job_id, lease_token),
            )
            if cur.rowcount != 1:
                return False
            wake_ready_waiters_tx(conn, now_iso)
            return True

    def wait_for(
        self,
        job_id: str,
        lease_token: str,
        dependency_ids: Sequence[str],
        reason: str = "waiting_for_dependencies",
    ) -> bool:
        with self._db.tx() as conn:
            now_iso = self._now_iso()
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None or row["status"] != JobStatus.RUNNING.value or row["lease_token"] != lease_token:
                return False

            for dep_id in dependency_ids:
                dep = conn.execute("SELECT status FROM jobs WHERE id = ?", (dep_id,)).fetchone()
                dep_status = (
                    dep["status"]
                    if dep is not None and dep["status"] in ("succeeded", "failed", "cancelled")
                    else None
                )
                conn.execute(
                    """
                    INSERT INTO job_dependencies (waiter_id, dependency_id, required, result_status)
                    VALUES (?, ?, 1, ?)
                    ON CONFLICT(waiter_id, dependency_id)
                    DO UPDATE SET result_status = COALESCE(excluded.result_status, job_dependencies.result_status)
                    """,
                    (job_id, dep_id, dep_status),
                )

            conn.execute(
                """
                UPDATE jobs
                SET status = 'waiting',
                    wait_reason = ?,
                    lease_owner = NULL,
                    lease_token = NULL,
                    lease_until = NULL,
                    updated_at = ?
                WHERE id = ? AND lease_token = ?
                """,
                (reason, now_iso, job_id, lease_token),
            )
            wake_ready_waiters_tx(conn, now_iso)
            return True

    def wake_ready_waiters(self) -> int:
        with self._db.tx() as conn:
            return wake_ready_waiters_tx(conn, self._now_iso())

    def cancel(self, job_id: str, reason: str = "cancelled") -> bool:
        with self._db.tx() as conn:
            now_iso = self._now_iso()
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return False

            status = row["status"]
            if status in (JobStatus.QUEUED.value, JobStatus.WAITING.value, JobStatus.PAUSED.value):
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled',
                        error = ?,
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_until = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (reason, now_iso, job_id),
                )
                wake_ready_waiters_tx(conn, now_iso)
                return True
            if status == JobStatus.RUNNING.value:
                conn.execute(
                    "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                    (now_iso, job_id),
                )
                return True
            return False

    def pause(self, job_id: str) -> bool:
        with self._db.tx() as conn:
            now_iso = self._now_iso()
            cur = conn.execute(
                """
                UPDATE jobs
                SET status = 'paused',
                    updated_at = ?
                WHERE id = ? AND status IN ('queued', 'waiting')
                """,
                (now_iso, job_id),
            )
            return cur.rowcount == 1

    def resume(self, job_id: str) -> bool:
        with self._db.tx() as conn:
            now_iso = self._now_iso()
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None or row["status"] != JobStatus.PAUSED.value:
                return False

            blocked = conn.execute(
                """
                SELECT 1
                FROM job_dependencies d
                JOIN jobs dep ON dep.id = d.dependency_id
                WHERE d.waiter_id = ?
                  AND d.required = 1
                  AND dep.status NOT IN ('succeeded', 'failed', 'cancelled')
                UNION ALL
                SELECT 1
                FROM information_request_waiters w
                JOIN information_requests r ON r.id = w.request_id
                WHERE w.job_id = ?
                  AND r.status = 'open'
                LIMIT 1
                """,
                (job_id, job_id),
            ).fetchone()
            next_status = JobStatus.WAITING.value if blocked is not None else JobStatus.QUEUED.value
            conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE id = ?",
                (next_status, now_iso, job_id),
            )
            return True

    def recover_expired_leases(self) -> int:
        with self._db.tx() as conn:
            now_iso = self._now_iso()
            cur_cancel = conn.execute(
                """
                UPDATE jobs
                SET status = 'cancelled',
                    error = 'cancelled',
                    lease_owner = NULL,
                    lease_token = NULL,
                    lease_until = NULL,
                    heartbeat_at = NULL,
                    updated_at = ?
                WHERE status = 'running'
                  AND cancel_requested = 1
                  AND lease_until IS NOT NULL
                  AND lease_until < ?
                """,
                (now_iso, now_iso),
            )
            cur_requeue = conn.execute(
                """
                UPDATE jobs
                SET status = 'queued',
                    lease_owner = NULL,
                    lease_token = NULL,
                    lease_until = NULL,
                    heartbeat_at = NULL,
                    updated_at = ?
                WHERE status = 'running'
                  AND cancel_requested = 0
                  AND lease_until IS NOT NULL
                  AND lease_until < ?
                """,
                (now_iso, now_iso),
            )
            if cur_cancel.rowcount > 0:
                wake_ready_waiters_tx(conn, now_iso)
            return cur_cancel.rowcount + cur_requeue.rowcount

    def bump_generation(self, workspace_id: str, cause: str, cause_ref: str | None = None) -> int:
        with self._db.tx() as conn:
            ws = conn.execute(
                "SELECT patient_generation FROM workspaces WHERE id = ?", (workspace_id,)
            ).fetchone()
            if ws is None:
                raise KeyError(f"workspace not found: {workspace_id}")

            old_gen = int(ws["patient_generation"])
            new_gen = old_gen + 1
            now_iso = self._now_iso()

            conn.execute(
                "UPDATE workspaces SET patient_generation = ? WHERE id = ?",
                (new_gen, workspace_id),
            )
            conn.execute(
                """
                INSERT INTO generation_events (
                  id, workspace_id, from_generation, to_generation, cause, cause_ref, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("gen"), workspace_id, old_gen, new_gen, cause, cause_ref, now_iso),
            )

            rows = conn.execute(
                """
                SELECT id, status, payload_json, kind, priority, investigation_id, dedupe_key, max_attempts
                FROM jobs
                WHERE workspace_id = ?
                  AND generation < ?
                  AND status IN ('queued', 'waiting', 'paused', 'running')
                """,
                (workspace_id, new_gen),
            ).fetchall()

            cancelled_any = False
            for row in rows:
                payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
                if payload.get("patient_scoped") is not True:
                    continue
                if row["status"] == JobStatus.RUNNING.value:
                    conn.execute(
                        "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                        (now_iso, row["id"]),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE jobs
                        SET status = 'cancelled',
                            error = 'stale_generation',
                            lease_owner = NULL,
                            lease_token = NULL,
                            lease_until = NULL,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (now_iso, row["id"]),
                    )
                    cancelled_any = True
                    if row["investigation_id"] is not None:
                        _requeue_on_generation_tx(conn, row, workspace_id, new_gen, now_iso)

            if cancelled_any:
                wake_ready_waiters_tx(conn, now_iso)
            return new_gen

    def counts(self, workspace_id: str | None = None) -> dict[str, int]:
        out = {s.value: 0 for s in JobStatus}
        if workspace_id is None:
            rows = self._db.query("SELECT status, COUNT(*) AS cnt FROM jobs GROUP BY status")
        else:
            rows = self._db.query(
                "SELECT status, COUNT(*) AS cnt FROM jobs WHERE workspace_id = ? GROUP BY status",
                (workspace_id,),
            )
        for row in rows:
            out[str(row["status"])] = int(row["cnt"])
        return out


def _requeue_on_generation_tx(
    conn: sqlite3.Connection, row: sqlite3.Row, workspace_id: str, new_gen: int, now_iso: str
) -> str:
    """Restart a cancelled stale investigation job on current inputs (spec §18, A15).

    The replacement starts fresh at the new generation (dependencies are not carried over);
    a paused job stays paused so auto-discovery restraint is preserved.
    """
    job_id = new_id("job")
    status = JobStatus.PAUSED.value if row["status"] == JobStatus.PAUSED.value else JobStatus.QUEUED.value
    dedupe = f"{row['dedupe_key']}:g{new_gen}" if row["dedupe_key"] else None
    conn.execute(
        """
        INSERT INTO jobs (
          id, workspace_id, investigation_id, kind, status, priority,
          available_at, attempt, max_attempts, cancel_requested, generation,
          dedupe_key, payload_json, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            workspace_id,
            row["investigation_id"],
            row["kind"],
            status,
            int(row["priority"]),
            now_iso,
            int(row["max_attempts"]),
            new_gen,
            dedupe,
            row["payload_json"],
            now_iso,
            now_iso,
        ),
    )
    conn.execute(
        "UPDATE investigations SET generation = ?, updated_at = ? WHERE id = ? AND generation < ?",
        (new_gen, now_iso, row["investigation_id"], new_gen),
    )
    return job_id
