"""Structured execution trace log with parent/child nesting, redaction, and metrics (spec §18.1)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import Field

from health_research.domain.common import Page, Strict
from health_research.ids import new_id, utcnow_iso
from health_research.operational.db import Database
from health_research.operational.redaction import redact

ExecutionType = Literal[
    "agent_run",
    "model_request",
    "tool_call",
    "analysis",
    "import",
    "literature",
    "validation",
    "publication",
]

ExecutionStatus = Literal["running", "succeeded", "failed", "cancelled", "abandoned"]

_EXECUTION_TYPES: tuple[str, ...] = get_args(ExecutionType)
_EXECUTION_STATUSES: tuple[str, ...] = get_args(ExecutionStatus)

_CONTENT_METADATA_KEYS = frozenset(
    {"content", "output_content", "prompt", "raw_prompt", "prompt_text", "messages", "response_text"}
)


class ExecutionRecord(Strict):
    id: str
    workspace_id: str | None = None
    investigation_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    parent_execution_id: str | None = None
    child_count: int = 0
    type: ExecutionType
    name: str
    status: ExecutionStatus
    started_at: str
    ended_at: str | None = None
    duration_ms: int | None = None
    input_refs: list[Any] | dict[str, Any] | None = None
    output_refs: list[Any] | dict[str, Any] | None = None
    error_class: str | None = None
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    usage: dict[str, Any] | None = None
    prompt_version: str | None = None
    tool_schema_version: str | None = None
    model_alias: str | None = None


class ExecutionNode(Strict):
    execution: ExecutionRecord
    children: list[ExecutionNode] = Field(default_factory=list)


def _dump_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _compute_duration_ms(started_at: str, ended_at: str) -> int:
    delta = datetime.fromisoformat(ended_at) - datetime.fromisoformat(started_at)
    return max(0, round(delta.total_seconds() * 1000))


def _row_to_record(row: sqlite3.Row) -> ExecutionRecord:
    return ExecutionRecord(
        id=row["id"],
        workspace_id=row["workspace_id"],
        investigation_id=row["investigation_id"],
        job_id=row["job_id"],
        run_id=row["run_id"],
        parent_execution_id=row["parent_execution_id"],
        child_count=row["child_count"] if "child_count" in row.keys() else 0,  # noqa: SIM118
        type=row["type"],
        name=row["name"],
        status=row["status"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        duration_ms=row["duration_ms"],
        input_refs=json.loads(row["input_refs_json"]) if row["input_refs_json"] is not None else None,
        output_refs=json.loads(row["output_refs_json"]) if row["output_refs_json"] is not None else None,
        error_class=row["error_class"],
        error=row["error"],
        metadata=json.loads(row["metadata_json"]) if row["metadata_json"] is not None else {},
        usage=json.loads(row["usage_json"]) if row["usage_json"] is not None else None,
        prompt_version=row["prompt_version"],
        tool_schema_version=row["tool_schema_version"],
        model_alias=row["model_alias"],
    )


class ExecutionLog:
    """Durable execution trace repository with mandatory secret redaction."""

    def __init__(self, db: Database, *, store_content: bool = False) -> None:
        self._db = db
        self.store_content = store_content

    def _prepare_metadata(
        self,
        metadata: dict[str, Any] | None,
        content: Any,
        *,
        content_key: str = "content",
    ) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        if metadata:
            for k, v in metadata.items():
                if not self.store_content and k in _CONTENT_METADATA_KEYS:
                    continue
                cleaned[k] = v
        if self.store_content and content is not None:
            cleaned[content_key] = content
        redacted = redact(cleaned)
        return redacted if isinstance(redacted, dict) else {}

    def start(
        self,
        type: ExecutionType,
        name: str,
        *,
        workspace_id: str | None = None,
        investigation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        parent_execution_id: str | None = None,
        input_refs: list[Any] | dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        content: Any = None,
        prompt_version: str | None = None,
        tool_schema_version: str | None = None,
        model_alias: str | None = None,
    ) -> str:
        exec_id = new_id("exe")
        started_at = utcnow_iso()
        redacted_inputs = redact(input_refs) if input_refs is not None else None
        redacted_meta = self._prepare_metadata(metadata, content, content_key="content")

        with self._db.tx() as conn:
            conn.execute(
                """
                INSERT INTO executions (
                  id, workspace_id, investigation_id, job_id, run_id, parent_execution_id,
                  type, name, status, started_at, input_refs_json, metadata_json,
                  prompt_version, tool_schema_version, model_alias
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?)
                """,
                (
                    exec_id,
                    workspace_id,
                    investigation_id,
                    job_id,
                    run_id,
                    parent_execution_id,
                    type,
                    name,
                    started_at,
                    _dump_json(redacted_inputs) if redacted_inputs is not None else None,
                    _dump_json(redacted_meta),
                    prompt_version,
                    tool_schema_version,
                    model_alias,
                ),
            )
        return exec_id

    def finish(
        self,
        execution_id: str,
        status: ExecutionStatus = "succeeded",
        *,
        output_refs: list[Any] | dict[str, Any] | None = None,
        error: BaseException | str | None = None,
        error_class: str | None = None,
        usage: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        content: Any = None,
    ) -> None:
        ended_at = utcnow_iso()
        if isinstance(error, BaseException):
            resolved_error_class = error_class or type(error).__name__
            resolved_error = redact(str(error))
        elif error is not None:
            resolved_error_class = error_class
            resolved_error = redact(str(error))
        else:
            resolved_error_class = error_class
            resolved_error = None

        redacted_outputs = redact(output_refs) if output_refs is not None else None
        redacted_usage = redact(usage) if usage is not None else None
        added_meta = self._prepare_metadata(metadata, content, content_key="output_content")

        with self._db.tx() as conn:
            row = conn.execute(
                "SELECT started_at, metadata_json FROM executions WHERE id = ?", (execution_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"execution not found: {execution_id}")

            existing_meta = json.loads(row["metadata_json"]) if row["metadata_json"] is not None else {}
            merged_meta = {**existing_meta, **added_meta}
            duration_ms = _compute_duration_ms(row["started_at"], ended_at)

            conn.execute(
                """
                UPDATE executions
                SET status = ?,
                    ended_at = ?,
                    duration_ms = ?,
                    output_refs_json = COALESCE(?, output_refs_json),
                    error_class = ?,
                    error = ?,
                    metadata_json = ?,
                    usage_json = COALESCE(?, usage_json)
                WHERE id = ?
                """,
                (
                    status,
                    ended_at,
                    duration_ms,
                    _dump_json(redacted_outputs) if redacted_outputs is not None else None,
                    resolved_error_class,
                    resolved_error,
                    _dump_json(merged_meta),
                    _dump_json(redacted_usage) if redacted_usage is not None else None,
                    execution_id,
                ),
            )

    @contextmanager
    def span(
        self,
        type: ExecutionType,
        name: str,
        *,
        workspace_id: str | None = None,
        investigation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        parent_execution_id: str | None = None,
        input_refs: list[Any] | dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        content: Any = None,
        prompt_version: str | None = None,
        tool_schema_version: str | None = None,
        model_alias: str | None = None,
    ) -> Iterator[str]:
        exec_id = self.start(
            type,
            name,
            workspace_id=workspace_id,
            investigation_id=investigation_id,
            job_id=job_id,
            run_id=run_id,
            parent_execution_id=parent_execution_id,
            input_refs=input_refs,
            metadata=metadata,
            content=content,
            prompt_version=prompt_version,
            tool_schema_version=tool_schema_version,
            model_alias=model_alias,
        )
        try:
            yield exec_id
        except BaseException as exc:
            status: ExecutionStatus = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
            self.finish(exec_id, status, error=exc)
            raise
        else:
            row = self._db.query_one("SELECT status FROM executions WHERE id = ?", (exec_id,))
            if row is not None and row["status"] == "running":
                self.finish(exec_id, "succeeded")

    def get(self, execution_id: str) -> ExecutionRecord | None:
        row = self._db.query_one("SELECT * FROM executions WHERE id = ?", (execution_id,))
        return _row_to_record(row) if row is not None else None

    def list_for_investigation(
        self,
        investigation_id: str,
        cursor: str | None = None,
        limit: int = 50,
        parent: str | None = None,
    ) -> Page[ExecutionRecord]:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        sql = (
            "SELECT e.*, (SELECT COUNT(*) FROM executions c WHERE "
            "c.parent_execution_id = e.id AND c.investigation_id = e.investigation_id) AS child_count "
            "FROM executions e WHERE investigation_id = ?"
        )
        params: list[Any] = [investigation_id]
        if parent == "root":
            sql += " AND parent_execution_id IS NULL"
        elif parent is not None:
            sql += " AND parent_execution_id = ?"
            params.append(parent)
        if cursor is not None:
            cursor_ts, cursor_id = cursor.split("|", 1)
            sql += " AND (started_at > ? OR (started_at = ? AND id > ?))"
            params.extend([cursor_ts, cursor_ts, cursor_id])
        sql += " ORDER BY started_at ASC, id ASC LIMIT ?"
        params.append(limit + 1)

        rows = self._db.query(sql, tuple(params))
        has_more = len(rows) > limit
        items = [_row_to_record(r) for r in rows[:limit]]
        next_cursor = f"{items[-1].started_at}|{items[-1].id}" if has_more and items else None
        return Page[ExecutionRecord](items=items, next_cursor=next_cursor)

    def tree(self, run_id: str) -> list[ExecutionNode]:
        rows = self._db.query(
            "SELECT * FROM executions WHERE run_id = ? ORDER BY started_at ASC, id ASC",
            (run_id,),
        )
        nodes: dict[str, ExecutionNode] = {}
        ordered: list[ExecutionNode] = []
        for row in rows:
            rec = _row_to_record(row)
            node = ExecutionNode(execution=rec)
            nodes[rec.id] = node
            ordered.append(node)

        roots: list[ExecutionNode] = []
        for node in ordered:
            parent_id = node.execution.parent_execution_id
            if parent_id is not None and parent_id in nodes:
                nodes[parent_id].children.append(node)
            else:
                roots.append(node)
        return roots

    def mark_running_abandoned(self) -> int:
        now_iso = utcnow_iso()
        with self._db.tx() as conn:
            rows = conn.execute("SELECT id, started_at FROM executions WHERE status = 'running'").fetchall()
            for row in rows:
                duration_ms = _compute_duration_ms(row["started_at"], now_iso)
                conn.execute(
                    """
                    UPDATE executions
                    SET status = 'abandoned',
                        ended_at = COALESCE(ended_at, ?),
                        duration_ms = COALESCE(duration_ms, ?)
                    WHERE id = ?
                    """,
                    (now_iso, duration_ms, row["id"]),
                )
            return len(rows)

    def metrics(self, workspace_id: str | None = None) -> dict[str, Any]:
        where = "WHERE workspace_id = ?" if workspace_id is not None else ""
        params: tuple[Any, ...] = (workspace_id,) if workspace_id is not None else ()

        by_type = {t: 0 for t in _EXECUTION_TYPES}
        for row in self._db.query(
            f"SELECT type, COUNT(*) AS cnt FROM executions {where} GROUP BY type", params
        ):
            by_type[str(row["type"])] = int(row["cnt"])

        by_status = {s: 0 for s in _EXECUTION_STATUSES}
        for row in self._db.query(
            f"SELECT status, COUNT(*) AS cnt FROM executions {where} GROUP BY status", params
        ):
            by_status[str(row["status"])] = int(row["cnt"])

        tool_where = f"{where} AND type = 'tool_call'" if where else "WHERE type = 'tool_call'"
        tool_calls_by_name: dict[str, int] = {}
        for row in self._db.query(
            f"SELECT name, COUNT(*) AS cnt FROM executions {tool_where} GROUP BY name ORDER BY name",
            params,
        ):
            tool_calls_by_name[str(row["name"])] = int(row["cnt"])

        fail_where = f"{where} AND status = 'failed'" if where else "WHERE status = 'failed'"
        failures_by_error_class: dict[str, int] = {}
        for row in self._db.query(
            f"SELECT COALESCE(error_class, 'unknown') AS err_cls, COUNT(*) AS cnt "
            f"FROM executions {fail_where} GROUP BY err_cls ORDER BY err_cls",
            params,
        ):
            failures_by_error_class[str(row["err_cls"])] = int(row["cnt"])

        return {
            "workspace_id": workspace_id,
            "total": sum(by_status.values()),
            "by_type": by_type,
            "by_status": by_status,
            "tool_calls_by_name": tool_calls_by_name,
            "literature_searches": by_type["literature"],
            "failures": by_status["failed"],
            "failures_by_error_class": failures_by_error_class,
        }
