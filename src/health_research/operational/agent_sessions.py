"""Persistent Pydantic AI conversation snapshots with optimistic concurrency (spec §10.1, §10.3)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from pydantic import Field

from health_research.domain.common import Strict
from health_research.ids import new_id, sha256_bytes, utcnow_iso
from health_research.operational.db import Database

SessionStatus = Literal["active", "suspended", "completed", "abandoned"]


class StaleSession(RuntimeError):
    """Raised when saving a session whose persisted revision does not match expected_revision."""


class SessionRecord(Strict):
    id: str
    investigation_id: str | None = None
    job_id: str | None = None
    run_id: str
    revision: int
    conversation_json: bytes
    pending_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    notebook_version: int | None = None
    checkpoint_ref: str | None = None
    status: SessionStatus
    created_at: str
    updated_at: str


class SessionHistoryEntry(Strict):
    session_id: str
    revision: int
    conversation_sha256: str
    created_at: str


def _row_to_session(row: sqlite3.Row) -> SessionRecord:
    raw_conv = row["conversation_json"]
    conv_bytes = raw_conv.encode("utf-8") if isinstance(raw_conv, str) else bytes(raw_conv)
    return SessionRecord(
        id=row["id"],
        investigation_id=row["investigation_id"],
        job_id=row["job_id"],
        run_id=row["run_id"],
        revision=int(row["revision"]),
        conversation_json=conv_bytes,
        pending_tool_calls=json.loads(row["pending_tool_calls_json"])
        if row["pending_tool_calls_json"]
        else [],
        notebook_version=row["notebook_version"],
        checkpoint_ref=row["checkpoint_ref"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class AgentSessionStore:
    """Durable store for serialized Pydantic AI Conversation snapshots and revision history."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def save(
        self,
        run_id: str,
        investigation_id: str | None,
        job_id: str | None,
        conversation_json: bytes | str,
        pending_tool_calls: list[dict[str, Any]],
        notebook_version: int | None = None,
        status: SessionStatus = "suspended",
        expected_revision: int | None = None,
        *,
        checkpoint_ref: str | None = None,
    ) -> int:
        conv_bytes = (
            conversation_json.encode("utf-8")
            if isinstance(conversation_json, str)
            else bytes(conversation_json)
        )
        conv_text = conv_bytes.decode("utf-8")
        conv_sha256 = sha256_bytes(conv_bytes)
        pending_json = json.dumps(pending_tool_calls, separators=(",", ":"), sort_keys=True)
        now_iso = utcnow_iso()

        with self._db.tx() as conn:
            row = conn.execute(
                "SELECT id, revision FROM agent_sessions WHERE run_id = ?",
                (run_id,),
            ).fetchone()

            if row is None:
                if expected_revision is not None and expected_revision != 0:
                    raise StaleSession(
                        f"expected revision {expected_revision} for run {run_id}, but no session exists"
                    )
                session_id = new_id("ses")
                new_rev = 1
                conn.execute(
                    """
                    INSERT INTO agent_sessions (
                      id, investigation_id, job_id, run_id, revision,
                      conversation_json, pending_tool_calls_json, notebook_version,
                      checkpoint_ref, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        investigation_id,
                        job_id,
                        run_id,
                        new_rev,
                        conv_text,
                        pending_json,
                        notebook_version,
                        checkpoint_ref,
                        status,
                        now_iso,
                        now_iso,
                    ),
                )
            else:
                current_rev = int(row["revision"])
                if expected_revision is not None and current_rev != expected_revision:
                    raise StaleSession(
                        f"session for run {run_id} is at revision {current_rev}, expected {expected_revision}"
                    )
                session_id = str(row["id"])
                new_rev = current_rev + 1
                conn.execute(
                    """
                    UPDATE agent_sessions
                    SET investigation_id = ?,
                        job_id = ?,
                        revision = ?,
                        conversation_json = ?,
                        pending_tool_calls_json = ?,
                        notebook_version = ?,
                        checkpoint_ref = COALESCE(?, checkpoint_ref),
                        status = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        investigation_id,
                        job_id,
                        new_rev,
                        conv_text,
                        pending_json,
                        notebook_version,
                        checkpoint_ref,
                        status,
                        now_iso,
                        session_id,
                    ),
                )

            conn.execute(
                """
                INSERT INTO agent_session_history (
                  session_id, revision, conversation_sha256, created_at
                ) VALUES (?, ?, ?, ?)
                """,
                (session_id, new_rev, conv_sha256, now_iso),
            )
            return new_rev

    def load(self, run_id: str) -> SessionRecord | None:
        row = self._db.query_one("SELECT * FROM agent_sessions WHERE run_id = ?", (run_id,))
        return _row_to_session(row) if row is not None else None

    def mark(self, run_id: str, status: SessionStatus) -> None:
        now_iso = utcnow_iso()
        with self._db.tx() as conn:
            cur = conn.execute(
                "UPDATE agent_sessions SET status = ?, updated_at = ? WHERE run_id = ?",
                (status, now_iso, run_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"agent session not found for run_id: {run_id}")

    def list_suspended(self) -> list[SessionRecord]:
        rows = self._db.query(
            "SELECT * FROM agent_sessions WHERE status = 'suspended' ORDER BY updated_at ASC, id ASC"
        )
        return [_row_to_session(r) for r in rows]

    def mark_active_abandoned(self) -> int:
        now_iso = utcnow_iso()
        with self._db.tx() as conn:
            cur = conn.execute(
                "UPDATE agent_sessions SET status = 'abandoned', updated_at = ? WHERE status = 'active'",
                (now_iso,),
            )
            return cur.rowcount

    def history(self, run_id: str) -> list[SessionHistoryEntry]:
        rows = self._db.query(
            """
            SELECT h.*
            FROM agent_session_history h
            JOIN agent_sessions s ON s.id = h.session_id
            WHERE s.run_id = ?
            ORDER BY h.revision ASC
            """,
            (run_id,),
        )
        return [
            SessionHistoryEntry(
                session_id=r["session_id"],
                revision=int(r["revision"]),
                conversation_sha256=r["conversation_sha256"],
                created_at=r["created_at"],
            )
            for r in rows
        ]
