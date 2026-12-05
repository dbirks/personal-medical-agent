from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from health_research.api import routes_events
from health_research.api.routes_events import router as events_router
from health_research.app import create_app
from health_research.operational.events import EventBus
from health_research.services import Services


def _make_app(tmp_settings, db):
    bus = EventBus(db)
    services = Services(settings=tmp_settings, db=db, extras={"events": bus})
    app = create_app(tmp_settings, services=services)
    spa_routes = [r for r in app.router.routes if getattr(r, "path", None) == "/{path:path}"]
    for r in spa_routes:
        app.router.routes.remove(r)
    app.include_router(events_router, prefix="/api/v1")
    app.router.routes.extend(spa_routes)
    return app, bus


def test_event_bus_publish_since_and_atomic_tx(db):
    bus = EventBus(db)
    s1 = bus.publish(
        "investigation.created", {"investigation_id": "inv_1"}, workspace_id="ws_a", subject_id="inv_1"
    )
    s2 = bus.publish(
        "job.status", {"job_id": "job_1", "status": "queued"}, workspace_id="ws_b", subject_id="job_1"
    )

    with db.tx() as conn:
        s3 = bus.publish(
            "investigation.status",
            {"investigation_id": "inv_1", "status": "running", "api_key": "secret-should-redact"},
            workspace_id="ws_a",
            subject_id="inv_1",
            conn=conn,
        )

    with pytest.raises(RuntimeError), db.tx() as conn:
        bus.publish("job.status", {"job_id": "job_rolled_back"}, workspace_id="ws_a", conn=conn)
        raise RuntimeError("abort tx")

    assert [s1, s2, s3] == [1, 2, 3]

    all_from_0 = bus.since(0)
    assert [e.seq for e in all_from_0] == [1, 2, 3]
    assert all_from_0[2].payload["api_key"] == "[REDACTED]"

    after_1 = bus.since(1)
    assert [e.seq for e in after_1] == [2, 3]

    ws_a_only = bus.since(0, workspace_id="ws_a")
    assert [e.seq for e in ws_a_only] == [1, 3]
    assert bus.since(0, limit=2) == all_from_0[:2]


async def test_event_bus_subscribe_ordering_resumption_and_wakeup(db):
    bus = EventBus(db)
    bus.publish(
        "investigation.created", {"investigation_id": "inv_1"}, workspace_id="ws_1", subject_id="inv_1"
    )
    s2 = bus.publish(
        "job.status", {"job_id": "job_1", "status": "queued"}, workspace_id="ws_1", subject_id="job_1"
    )

    received = []
    sub = bus.subscribe(last_seq=1, workspace_id="ws_1", poll_s=5.0)
    t0 = time.monotonic()

    async def _publish_later():
        await asyncio.sleep(0.05)
        bus.publish(
            "investigation.status", {"investigation_id": "inv_1", "status": "running"}, workspace_id="ws_1"
        )
        bus.publish("job.status", {"job_id": "job_other"}, workspace_id="ws_other")
        await asyncio.sleep(0.02)
        bus.publish("knowledge.published", {"claim_id": "clm_1"}, workspace_id="ws_1")

    pub_task = asyncio.create_task(_publish_later())
    try:
        async for ev in sub:
            received.append(ev)
            if len(received) == 3:
                break
    finally:
        await sub.aclose()
        await pub_task

    elapsed = time.monotonic() - t0
    assert elapsed < 1.0  # woken immediately via asyncio.Event, not waiting 5s poll_s
    assert [e.seq for e in received] == [s2, 3, 5]
    assert [e.topic for e in received] == ["job.status", "investigation.status", "knowledge.published"]


def test_sse_events_resumes_from_last_event_id_header_and_query(tmp_settings, db):
    app, bus = _make_app(tmp_settings, db)
    s1 = bus.publish(
        "investigation.created", {"investigation_id": "inv_1"}, workspace_id="ws_1", subject_id="inv_1"
    )
    s2 = bus.publish(
        "job.status", {"job_id": "job_1", "status": "running"}, workspace_id="ws_1", subject_id="job_1"
    )
    bus.publish("job.status", {"job_id": "job_other"}, workspace_id="ws_2", subject_id="job_other")
    s4 = bus.publish(
        "investigation.status",
        {"investigation_id": "inv_1", "status": "completed"},
        workspace_id="ws_1",
        subject_id="inv_1",
    )

    with TestClient(app) as client:
        # Header Last-Event-ID takes precedence over query param last_event_id=0
        lines: list[str] = []
        with client.stream(
            "GET",
            "/api/v1/events",
            params={"workspace_id": "ws_1", "last_event_id": 0},
            headers={"Last-Event-ID": str(s1)},
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            for line in resp.iter_lines():
                lines.append(line)
                # Two events -> 2 * (id, event, data, empty) = 8 lines
                if len(lines) >= 8:
                    break

        assert lines[0] == f"id: {s2}"
        assert lines[1] == "event: job.status"
        data2 = json.loads(lines[2].removeprefix("data: "))
        assert data2["seq"] == s2
        assert data2["payload"] == {"job_id": "job_1", "status": "running"}
        assert lines[3] == ""

        assert lines[4] == f"id: {s4}"
        assert lines[5] == "event: investigation.status"
        data4 = json.loads(lines[6].removeprefix("data: "))
        assert data4["seq"] == s4
        assert data4["subject_id"] == "inv_1"
        assert lines[7] == ""

        # Query param works when header is absent
        q_lines: list[str] = []
        with client.stream(
            "GET",
            "/api/v1/events",
            params={"workspace_id": "ws_1", "last_event_id": s2},
        ) as resp:
            assert resp.status_code == 200
            for line in resp.iter_lines():
                q_lines.append(line)
                if len(q_lines) >= 4:
                    break

        assert q_lines[0] == f"id: {s4}"
        assert q_lines[1] == "event: investigation.status"


def test_sse_events_heartbeat_ping(tmp_settings, db, monkeypatch):
    monkeypatch.setattr(routes_events, "HEARTBEAT_INTERVAL_S", 0.05)
    monkeypatch.setattr(routes_events, "POLL_INTERVAL_S", 0.05)
    app, _bus = _make_app(tmp_settings, db)

    with TestClient(app) as client:
        seen: list[str] = []
        with client.stream("GET", "/api/v1/events") as resp:
            assert resp.status_code == 200
            for line in resp.iter_lines():
                seen.append(line)
                if line == ": ping":
                    break
        assert ": ping" in seen
