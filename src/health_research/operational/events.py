"""Durable, resumable SQLite-backed event stream with in-process asyncio wakeup (spec §16.4, §18.1)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from pydantic import BaseModel, Field

from health_research.domain.common import Strict
from health_research.ids import new_id, utcnow_iso
from health_research.operational.db import Database
from health_research.operational.redaction import redact

EVENT_TOPICS: tuple[str, ...] = (
    "investigation.created",
    "investigation.status",
    "job.status",
    "inference.status",
    "import.progress",
    "knowledge.published",
    "question.created",
)


class Event(Strict):
    """A persisted domain event in the resumable stream."""

    seq: int
    id: str
    workspace_id: str | None = None
    topic: str
    subject_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


def _normalize_payload(payload: Mapping[str, Any] | BaseModel | None) -> dict[str, Any]:
    if payload is None:
        raw: Any = {}
    elif isinstance(payload, BaseModel):
        raw = payload.model_dump(mode="json")
    else:
        raw = dict(payload)
    cleaned = redact(raw)
    return cleaned if isinstance(cleaned, dict) else {}


def _row_to_event(row: sqlite3.Row) -> Event:
    return Event(
        seq=int(row["seq"]),
        id=str(row["id"]),
        workspace_id=row["workspace_id"],
        topic=str(row["topic"]),
        subject_id=row["subject_id"],
        payload=json.loads(row["payload_json"]) if row["payload_json"] else {},
        created_at=str(row["created_at"]),
    )


class EventBus:
    """Durable event bus backed by SQLite with immediate in-process subscriber wakeups."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._lock = threading.Lock()
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()

    def _notify(self) -> None:
        with self._lock:
            targets = list(self._subscribers)
        for loop, wakeup in targets:
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(wakeup.set)
                except RuntimeError:
                    pass

    def _insert(
        self,
        conn: sqlite3.Connection,
        topic: str,
        payload_dict: dict[str, Any],
        *,
        workspace_id: str | None,
        subject_id: str | None,
    ) -> int:
        event_id = new_id("evt")
        created_at = utcnow_iso()
        payload_json = json.dumps(payload_dict, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
        cur = conn.execute(
            """
            INSERT INTO events (id, workspace_id, topic, subject_id, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_id, workspace_id, topic, subject_id, payload_json, created_at),
        )
        assert cur.lastrowid is not None
        return int(cur.lastrowid)

    def publish(
        self,
        topic: str,
        payload: Mapping[str, Any] | BaseModel | None = None,
        *,
        workspace_id: str | None = None,
        subject_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        """Persist an event (inside `conn` if given for atomic outbox publish) and wake subscribers."""
        payload_dict = _normalize_payload(payload)
        if conn is not None:
            seq = self._insert(
                conn,
                topic,
                payload_dict,
                workspace_id=workspace_id,
                subject_id=subject_id,
            )
        else:
            with self._db.tx() as tx_conn:
                seq = self._insert(
                    tx_conn,
                    topic,
                    payload_dict,
                    workspace_id=workspace_id,
                    subject_id=subject_id,
                )
        self._notify()
        return seq

    def since(
        self,
        seq: int,
        workspace_id: str | None = None,
        limit: int = 200,
    ) -> list[Event]:
        """Return persisted events with `event.seq > seq` in ascending sequence order."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        if workspace_id is None:
            rows = self._db.query(
                """
                SELECT seq, id, workspace_id, topic, subject_id, payload_json, created_at
                FROM events
                WHERE seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (seq, limit),
            )
        else:
            rows = self._db.query(
                """
                SELECT seq, id, workspace_id, topic, subject_id, payload_json, created_at
                FROM events
                WHERE workspace_id = ? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (workspace_id, seq, limit),
            )
        return [_row_to_event(row) for row in rows]

    @asynccontextmanager
    async def waiter(self) -> AsyncIterator[asyncio.Event]:
        """Register a loop-safe wakeup event for the duration of an async stream."""
        loop = asyncio.get_running_loop()
        ev = asyncio.Event()
        entry = (loop, ev)
        with self._lock:
            self._subscribers.add(entry)
        try:
            yield ev
        finally:
            with self._lock:
                self._subscribers.discard(entry)

    async def subscribe(
        self,
        last_seq: int,
        workspace_id: str | None = None,
        poll_s: float = 0.5,
    ) -> AsyncIterator[Event]:
        """Yield events with `seq > last_seq`, waking on `publish()` or after `poll_s`."""
        cursor = last_seq
        async with self.waiter() as wakeup:
            while True:
                wakeup.clear()
                events = self.since(cursor, workspace_id=workspace_id)
                if events:
                    for ev in events:
                        cursor = ev.seq
                        yield ev
                    continue
                try:
                    await asyncio.wait_for(wakeup.wait(), timeout=poll_s)
                except TimeoutError:
                    pass
