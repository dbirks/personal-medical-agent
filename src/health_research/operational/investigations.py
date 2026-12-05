"""Investigation repository, lifecycle transitions, tree cancellation, and notes (§9)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from pydantic import BaseModel

from health_research.domain.common import Page
from health_research.domain.research import (
    Investigation,
    InvestigationStatus,
    JobStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.ids import new_id, utcnow_iso
from health_research.operational.db import Database
from health_research.operational.jobs import wake_ready_waiters_tx


class InvalidTransitionError(ValueError):
    """Raised when an investigation status transition violates the lifecycle state machine."""


ALLOWED_TRANSITIONS: dict[InvestigationStatus, frozenset[InvestigationStatus]] = {
    InvestigationStatus.QUEUED: frozenset(
        {
            InvestigationStatus.RUNNING,
            InvestigationStatus.WAITING,
            InvestigationStatus.PAUSED,
            InvestigationStatus.FAILED,
            InvestigationStatus.CANCELLED,
        }
    ),
    InvestigationStatus.RUNNING: frozenset(
        {
            InvestigationStatus.QUEUED,
            InvestigationStatus.WAITING,
            InvestigationStatus.PAUSED,
            InvestigationStatus.COMPLETED,
            InvestigationStatus.FAILED,
            InvestigationStatus.CANCELLED,
        }
    ),
    InvestigationStatus.WAITING: frozenset(
        {
            InvestigationStatus.QUEUED,
            InvestigationStatus.RUNNING,
            InvestigationStatus.PAUSED,
            InvestigationStatus.COMPLETED,
            InvestigationStatus.FAILED,
            InvestigationStatus.CANCELLED,
        }
    ),
    InvestigationStatus.PAUSED: frozenset(
        {
            InvestigationStatus.QUEUED,
            InvestigationStatus.CANCELLED,
        }
    ),
    InvestigationStatus.COMPLETED: frozenset(),
    InvestigationStatus.FAILED: frozenset(
        {
            InvestigationStatus.QUEUED,
            InvestigationStatus.CANCELLED,
        }
    ),
    InvestigationStatus.CANCELLED: frozenset(),
}

_TERMINAL_INV_STATUSES: frozenset[InvestigationStatus] = frozenset(
    {
        InvestigationStatus.COMPLETED,
        InvestigationStatus.FAILED,
        InvestigationStatus.CANCELLED,
    }
)


def _normalize_question(question: str) -> str:
    return " ".join(question.casefold().split())


def _serialize_json(value: Any) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    elif isinstance(value, list):
        value = [item.model_dump(mode="json") if isinstance(item, BaseModel) else item for item in value]
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _row_to_investigation(row: sqlite3.Row) -> Investigation:
    return Investigation(
        id=row["id"],
        workspace_id=row["workspace_id"],
        objective=ResearchObjective.model_validate_json(row["objective_json"]),
        origin=row["origin"],
        parent_id=row["parent_id"],
        priority=row["priority"],
        generation=row["generation"],
        dedupe_key=row["dedupe_key"],
        status=InvestigationStatus(row["status"]),
        outcome=(
            ResearchResult.model_validate_json(row["outcome_json"])
            if row["outcome_json"] is not None
            else None
        ),
        termination_reason=row["termination_reason"],
        reopened_from_id=row["reopened_from_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class InvestigationRepo:
    """Persistent repository for research investigations, state history, and notes."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        workspace_id: str,
        objective: ResearchObjective,
        origin: Literal["user", "system_event", "parent_job"],
        priority: int | PriorityClass,
        generation: int,
        parent_id: str | None = None,
        dedupe_key: str | None = None,
        *,
        reopened_from_id: str | None = None,
        event_reason: str = "created",
    ) -> Investigation:
        with self._db.tx() as conn:
            if dedupe_key is not None:
                existing = conn.execute(
                    "SELECT * FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
                    (workspace_id, dedupe_key),
                ).fetchone()
                if existing is not None:
                    return _row_to_investigation(existing)

            inv_id = new_id("inv")
            now_iso = utcnow_iso()
            objective_json = objective.model_dump_json()

            conn.execute(
                """
                INSERT INTO investigations (
                  id, workspace_id, parent_id, objective_json, origin, priority,
                  generation, dedupe_key, status, reopened_from_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    inv_id,
                    workspace_id,
                    parent_id,
                    objective_json,
                    origin,
                    int(priority),
                    generation,
                    dedupe_key,
                    InvestigationStatus.QUEUED.value,
                    reopened_from_id,
                    now_iso,
                    now_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO investigation_events (
                  id, investigation_id, from_status, to_status, reason, created_at
                ) VALUES (?, ?, NULL, ?, ?, ?)
                """,
                (new_id("iev"), inv_id, InvestigationStatus.QUEUED.value, event_reason, now_iso),
            )
            row = conn.execute("SELECT * FROM investigations WHERE id = ?", (inv_id,)).fetchone()
            assert row is not None
            return _row_to_investigation(row)

    def get(self, investigation_id: str) -> Investigation | None:
        row = self._db.query_one("SELECT * FROM investigations WHERE id = ?", (investigation_id,))
        return _row_to_investigation(row) if row is not None else None

    def list(
        self,
        workspace_id: str,
        status: InvestigationStatus | str | None = None,
        parent_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> Page[Investigation]:
        sql = "SELECT * FROM investigations WHERE workspace_id = ?"
        params: list[Any] = [workspace_id]

        if status is not None:
            sql += " AND status = ?"
            params.append(InvestigationStatus(status).value)
        if parent_id is not None:
            sql += " AND parent_id = ?"
            params.append(parent_id)
        if cursor is not None:
            cursor_ts, cursor_id = cursor.split("|", 1)
            sql += " AND (created_at < ? OR (created_at = ? AND id < ?))"
            params.extend([cursor_ts, cursor_ts, cursor_id])

        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit + 1)

        rows = self._db.query(sql, tuple(params))
        has_more = len(rows) > limit
        page_rows = rows[:limit]
        items = [_row_to_investigation(r) for r in page_rows]
        next_cursor = f"{items[-1].created_at}|{items[-1].id}" if has_more and items else None
        return Page[Investigation](items=items, next_cursor=next_cursor)

    def transition(
        self,
        investigation_id: str,
        to_status: InvestigationStatus | str,
        reason: str = "",
    ) -> Investigation:
        target = InvestigationStatus(to_status)
        with self._db.tx() as conn:
            row = conn.execute("SELECT * FROM investigations WHERE id = ?", (investigation_id,)).fetchone()
            if row is None:
                raise KeyError(f"investigation not found: {investigation_id}")

            current = InvestigationStatus(row["status"])
            if target not in ALLOWED_TRANSITIONS[current]:
                raise InvalidTransitionError(
                    f"cannot transition investigation {investigation_id} from {current.value} to {target.value}"
                )

            now_iso = utcnow_iso()
            termination_reason = row["termination_reason"]
            if target in _TERMINAL_INV_STATUSES and reason:
                termination_reason = reason

            conn.execute(
                """
                UPDATE investigations
                SET status = ?,
                    termination_reason = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (target.value, termination_reason, now_iso, investigation_id),
            )
            conn.execute(
                """
                INSERT INTO investigation_events (
                  id, investigation_id, from_status, to_status, reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (new_id("iev"), investigation_id, current.value, target.value, reason or None, now_iso),
            )
            updated = conn.execute(
                "SELECT * FROM investigations WHERE id = ?", (investigation_id,)
            ).fetchone()
            assert updated is not None
            return _row_to_investigation(updated)

    def reopen(
        self,
        investigation_id: str,
        reason: str = "",
        *,
        objective: ResearchObjective | None = None,
        priority: int | PriorityClass | None = None,
        generation: int | None = None,
    ) -> Investigation:
        orig = self.get(investigation_id)
        if orig is None:
            raise KeyError(f"investigation not found: {investigation_id}")

        event_reason = f"reopened from {orig.id}: {reason}".strip(": ")
        return self.create(
            workspace_id=orig.workspace_id,
            objective=objective or orig.objective,
            origin=orig.origin,
            priority=orig.priority if priority is None else priority,
            generation=orig.generation if generation is None else generation,
            parent_id=orig.parent_id,
            dedupe_key=None,
            reopened_from_id=orig.id,
            event_reason=event_reason,
        )

    def children(self, investigation_id: str) -> list[Investigation]:
        rows = self._db.query(
            "SELECT * FROM investigations WHERE parent_id = ? ORDER BY created_at ASC, rowid ASC",
            (investigation_id,),
        )
        return [_row_to_investigation(r) for r in rows]

    def descendants(self, investigation_id: str) -> list[Investigation]:
        rows = self._db.query(
            """
            WITH RECURSIVE tree(id) AS (
              SELECT id FROM investigations WHERE parent_id = ?
              UNION ALL
              SELECT i.id FROM investigations i JOIN tree t ON i.parent_id = t.id
            )
            SELECT inv.*
            FROM investigations inv
            JOIN tree t ON inv.id = t.id
            ORDER BY inv.created_at ASC, inv.rowid ASC
            """,
            (investigation_id,),
        )
        return [_row_to_investigation(r) for r in rows]

    def cancel_tree(self, investigation_id: str, reason: str = "tree cancelled") -> list[str]:
        """Cancel investigation and owned descendants, preserving shared children awaited outside."""
        with self._db.tx() as conn:
            root = conn.execute("SELECT id FROM investigations WHERE id = ?", (investigation_id,)).fetchone()
            if root is None:
                raise KeyError(f"investigation not found: {investigation_id}")

            tree_rows = conn.execute(
                """
                WITH RECURSIVE tree(id) AS (
                  SELECT ?
                  UNION ALL
                  SELECT i.id FROM investigations i JOIN tree t ON i.parent_id = t.id
                )
                SELECT inv.id, inv.status
                FROM investigations inv
                JOIN tree t ON inv.id = t.id
                """,
                (investigation_id,),
            ).fetchall()
            tree_inv_ids = {r["id"] for r in tree_rows}
            inv_status_by_id = {r["id"]: InvestigationStatus(r["status"]) for r in tree_rows}

            placeholders = ",".join("?" for _ in tree_inv_ids)
            tree_id_tuple = tuple(tree_inv_ids)
            job_rows = conn.execute(
                f"SELECT id, investigation_id, status FROM jobs WHERE investigation_id IN ({placeholders})",
                tree_id_tuple,
            ).fetchall()
            tree_job_ids = {r["id"] for r in job_rows}

            protected_job_ids: set[str] = set()
            if tree_job_ids:
                job_ph = ",".join("?" for _ in tree_job_ids)
                ext_waiters = conn.execute(
                    f"""
                    SELECT DISTINCT d.dependency_id
                    FROM job_dependencies d
                    JOIN jobs w ON w.id = d.waiter_id
                    LEFT JOIN investigations wi ON wi.id = w.investigation_id
                    WHERE d.dependency_id IN ({job_ph})
                      AND w.status NOT IN ('succeeded', 'failed', 'cancelled')
                      AND (w.investigation_id IS NULL OR w.investigation_id NOT IN ({placeholders}))
                      AND (wi.id IS NULL OR wi.status != 'cancelled')
                    """,
                    tuple(tree_job_ids) + tree_id_tuple,
                ).fetchall()
                protected_job_ids.update(r["dependency_id"] for r in ext_waiters)

                # Propagate protection transitively to dependencies of live protected jobs in the tree.
                frontier = list(protected_job_ids)
                while frontier:
                    cur_ph = ",".join("?" for _ in frontier)
                    deps = conn.execute(
                        f"""
                        SELECT d.dependency_id
                        FROM job_dependencies d
                        JOIN jobs w ON w.id = d.waiter_id
                        WHERE d.waiter_id IN ({cur_ph})
                          AND w.status NOT IN ('succeeded', 'failed', 'cancelled')
                          AND d.dependency_id IN ({job_ph})
                        """,
                        tuple(frontier) + tuple(tree_job_ids),
                    ).fetchall()
                    next_frontier: list[str] = []
                    for dep_row in deps:
                        dep_id = dep_row["dependency_id"]
                        if dep_id not in protected_job_ids:
                            protected_job_ids.add(dep_id)
                            next_frontier.append(dep_id)
                    frontier = next_frontier

            protected_inv_ids: set[str] = {
                r["investigation_id"]
                for r in job_rows
                if r["id"] in protected_job_ids
                and r["investigation_id"] is not None
                and r["investigation_id"] != investigation_id
            }

            now_iso = utcnow_iso()
            cancelled_inv_ids: list[str] = []
            for inv_id in tree_inv_ids:
                if inv_id in protected_inv_ids:
                    continue
                cur_status = inv_status_by_id[inv_id]
                if cur_status in _TERMINAL_INV_STATUSES:
                    continue
                conn.execute(
                    """
                    UPDATE investigations
                    SET status = 'cancelled',
                        termination_reason = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (reason, now_iso, inv_id),
                )
                conn.execute(
                    """
                    INSERT INTO investigation_events (
                      id, investigation_id, from_status, to_status, reason, created_at
                    ) VALUES (?, ?, ?, 'cancelled', ?, ?)
                    """,
                    (new_id("iev"), inv_id, cur_status.value, reason, now_iso),
                )
                cancelled_inv_ids.append(inv_id)

            cancelled_any_job = False
            for job_row in job_rows:
                job_id = job_row["id"]
                if job_id in protected_job_ids:
                    continue
                j_status = job_row["status"]
                if j_status in (JobStatus.QUEUED.value, JobStatus.WAITING.value, JobStatus.PAUSED.value):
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
                    cancelled_any_job = True
                elif j_status == JobStatus.RUNNING.value:
                    conn.execute(
                        "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?",
                        (now_iso, job_id),
                    )

            if cancelled_any_job:
                wake_ready_waiters_tx(conn, now_iso)

            return cancelled_inv_ids

    def set_outcome(self, investigation_id: str, result: ResearchResult) -> Investigation:
        with self._db.tx() as conn:
            row = conn.execute("SELECT id FROM investigations WHERE id = ?", (investigation_id,)).fetchone()
            if row is None:
                raise KeyError(f"investigation not found: {investigation_id}")
            now_iso = utcnow_iso()
            conn.execute(
                """
                UPDATE investigations
                SET outcome_json = ?,
                    termination_reason = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (result.model_dump_json(), result.termination_reason, now_iso, investigation_id),
            )
            updated = conn.execute(
                "SELECT * FROM investigations WHERE id = ?", (investigation_id,)
            ).fetchone()
            assert updated is not None
            return _row_to_investigation(updated)

    def add_note(
        self,
        investigation_id: str,
        author: str,
        content: Any,
        source_refs: list[Any] | None = None,
    ) -> int:
        with self._db.tx() as conn:
            row = conn.execute("SELECT id FROM investigations WHERE id = ?", (investigation_id,)).fetchone()
            if row is None:
                raise KeyError(f"investigation not found: {investigation_id}")
            ver_row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS next_ver FROM research_notes WHERE investigation_id = ?",
                (investigation_id,),
            ).fetchone()
            assert ver_row is not None
            version = int(ver_row["next_ver"])
            now_iso = utcnow_iso()
            conn.execute(
                """
                INSERT INTO research_notes (
                  id, investigation_id, version, author, content_json, source_refs_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("note"),
                    investigation_id,
                    version,
                    author,
                    _serialize_json(content),
                    _serialize_json(source_refs or []),
                    now_iso,
                ),
            )
            return version

    def events(self, investigation_id: str) -> list[dict[str, Any]]:
        rows = self._db.query(
            "SELECT * FROM investigation_events WHERE investigation_id = ? ORDER BY created_at ASC, rowid ASC",
            (investigation_id,),
        )
        return [dict(r) for r in rows]

    def ancestor_chain(self, investigation_id: str) -> list[Investigation]:
        chain: list[Investigation] = []
        seen: set[str] = set()
        cur_id: str | None = investigation_id
        while cur_id is not None:
            if cur_id in seen:
                break
            seen.add(cur_id)
            inv = self.get(cur_id)
            if inv is None:
                break
            chain.append(inv)
            cur_id = inv.parent_id
        return chain

    def would_duplicate_ancestor(self, parent_id: str | None, objective: ResearchObjective) -> bool:
        if parent_id is None:
            return False
        target = _normalize_question(objective.question)
        return any(
            _normalize_question(anc.objective.question) == target for anc in self.ancestor_chain(parent_id)
        )
