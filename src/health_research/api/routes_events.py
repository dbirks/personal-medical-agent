"""Server-Sent Events endpoint backed by the durable EventBus (spec §16.4)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from health_research.operational.events import Event, EventBus
from health_research.services import Services

router = APIRouter(tags=["events"])

HEARTBEAT_INTERVAL_S = 15.0
POLL_INTERVAL_S = 0.5


def _services(request: Request) -> Services:
    return request.app.state.services


def _event_bus(services: Services) -> EventBus:
    bus = services.extras.get("events")
    return bus if bus is not None else EventBus(services.db)


def _format_sse(event: Event) -> str:
    return f"id: {event.seq}\nevent: {event.topic}\ndata: {event.model_dump_json()}\n\n"


def _resolve_since_seq(request: Request, last_event_id: int | None) -> int:
    header_val = request.headers.get("last-event-id")
    if header_val is not None and header_val.strip() != "":
        try:
            return max(0, int(header_val.strip()))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid Last-Event-ID") from exc
    if last_event_id is not None:
        return max(0, last_event_id)
    return 0


@router.get("/events")
async def stream_events(
    request: Request,
    workspace_id: str | None = None,
    last_event_id: int | None = None,
) -> StreamingResponse:
    services = _services(request)
    bus = _event_bus(services)
    since_seq = _resolve_since_seq(request, last_event_id)

    async def event_stream() -> AsyncIterator[str]:
        cursor = since_seq
        last_ping = time.monotonic()
        async with bus.waiter() as wakeup:
            while not await request.is_disconnected():
                wakeup.clear()
                events = bus.since(cursor, workspace_id=workspace_id)
                if events:
                    for ev in events:
                        cursor = ev.seq
                        yield _format_sse(ev)
                    last_ping = time.monotonic()
                    continue

                now = time.monotonic()
                remaining_ping = HEARTBEAT_INTERVAL_S - (now - last_ping)
                if remaining_ping <= 0:
                    yield ": ping\n\n"
                    last_ping = time.monotonic()
                    continue

                try:
                    await asyncio.wait_for(wakeup.wait(), timeout=min(POLL_INTERVAL_S, remaining_ping))
                except TimeoutError:
                    pass

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
