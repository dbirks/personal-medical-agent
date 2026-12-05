"""Full-stack integration: Agent -> BrokeredModel -> InferenceBroker -> FakeTransport -> temp Database.

Uses the REAL broker (no stubs) with the `db` fixture, so every model request is persisted and the
interception is provable from the `inference_requests` table.
"""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel
from pydantic_ai import Agent, CallDeferred, DeferredToolRequests
from pydantic_ai.conversation import ConversationTypeAdapter
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.output import ToolOutput

from health_research.inference.broker import InferenceBroker
from health_research.inference.envelope import Priority
from health_research.inference.fake import FakeTransport
from health_research.inference.pydantic_model import BrokeredModel, RequestContext
from health_research.inference.scripted import final_output, text, tool_call, tool_calls
from health_research.operational.db import Database


def make_broker(db: Database, transport: FakeTransport, concurrency: int = 2) -> InferenceBroker:
    return InferenceBroker(db, transport, concurrency)


def make_agent(broker: InferenceBroker, **agent_kwargs) -> Agent:
    model = BrokeredModel(broker, "offline", context=RequestContext(None, None, None, None, Priority.NORMAL))
    return Agent(model, **agent_kwargs)


class Item(BaseModel):
    name: str


class Answer(BaseModel):
    items: list[Item]


def lookup_tool(agent: Agent) -> None:
    @agent.tool_plain
    def lookup(value: str) -> str:
        return value


def row_statuses(db: Database) -> list[tuple[str, str]]:
    with db.tx() as conn:
        return [(r["id"], r["status"]) for r in conn.execute("SELECT id, status FROM inference_requests")]


async def test_tool_round_trip_nested_output(db):
    transport = FakeTransport(
        [
            tool_calls(tool_call("lookup", {"value": "fiction"}, "c1")),
            final_output("final_result", {"items": [{"name": "fiction"}]}),
        ]
    )
    agent = make_agent(make_broker(db, transport), output_type=ToolOutput(Answer))
    lookup_tool(agent)

    async with asyncio.timeout(10):
        result = await agent.run("Look up Testy McFixture")

    assert result.output.items[0].name == "fiction"
    # second request carried the first round trip's tool return
    assert any(m.get("role") == "tool" and m.get("tool_call_id") == "c1" for m in transport.calls[1].messages)


async def test_every_request_recorded(db):
    transport = FakeTransport(
        [
            tool_calls(tool_call("lookup", {"value": "fiction"}, "c1")),
            final_output("final_result", {"items": [{"name": "fiction"}]}),
        ]
    )
    agent = make_agent(make_broker(db, transport), output_type=ToolOutput(Answer))
    lookup_tool(agent)

    async with asyncio.timeout(10):
        await agent.run("Look up")

    rows = row_statuses(db)
    # interception proof: agent requests == transport calls == persisted rows
    assert len(rows) == len(transport.calls) == 2
    assert {r[0] for r in rows} == {c.request_id for c in transport.calls}
    assert all(status == "succeeded" for _, status in rows)


async def test_malformed_tool_args_retry_success(db):
    bad = tool_call("lookup", {}, "c1")
    bad["function"]["arguments"] = "{bad"
    transport = FakeTransport(
        [
            tool_calls(bad),
            tool_calls(tool_call("lookup", {"value": "ok"}, "c2")),
            final_output("final_result", {"items": [{"name": "ok"}]}),
        ]
    )
    agent = make_agent(make_broker(db, transport), output_type=ToolOutput(Answer), retries={"output": 1})
    lookup_tool(agent)

    async with asyncio.timeout(10):
        result = await agent.run("Look up")

    assert result.output.items[0].name == "ok"
    # 2.79 emits the failure as ToolReturnPart(outcome='retried'); our mapping sends it back as a
    # tool message the model can recognize as an error.
    retried = [
        m for m in transport.calls[1].messages if m.get("role") == "tool" and m.get("tool_call_id") == "c1"
    ]
    assert len(retried) == 1 and retried[0]["content"].startswith("Error: ")
    assert len(row_statuses(db)) == len(transport.calls) == 3


async def test_invalid_output_retry_success(db):
    bad = tool_call("final_result", {"items": "not-a-list"}, "c1")
    transport = FakeTransport(
        [
            tool_calls(bad),
            final_output("final_result", {"items": [{"name": "ok"}]}),
        ]
    )
    agent = make_agent(make_broker(db, transport), output_type=ToolOutput(Answer), retries={"output": 1})

    async with asyncio.timeout(10):
        result = await agent.run("Go")

    assert result.output.items[0].name == "ok"
    # invalid output lands on the output tool call as outcome='retried', mapped to an error tool message
    retried = [
        m for m in transport.calls[1].messages if m.get("role") == "tool" and m.get("tool_call_id") == "c1"
    ]
    assert len(retried) == 1 and retried[0]["content"].startswith("Error: ")


async def test_broker_failure_raises(db):
    def boom(env) -> dict:
        raise RuntimeError("endpoint down")

    broker = make_broker(db, FakeTransport(boom))
    agent = make_agent(broker)

    async with asyncio.timeout(10):
        with pytest.raises(UnexpectedModelBehavior, match="endpoint down"):
            await agent.run("Go")

    assert row_statuses(db) and all(status == "failed" for _, status in row_statuses(db))


async def test_broker_cancel_raises_cancelled(db):
    transport = FakeTransport(delay_s=5.0)
    broker = make_broker(db, transport)
    agent = make_agent(broker)

    run = asyncio.create_task(agent.run("Go"))
    try:
        async with asyncio.timeout(10):
            for _ in range(1000):
                if transport.calls:
                    break
                await asyncio.sleep(0.001)
            assert transport.calls
            await broker.cancel(transport.calls[0].request_id)
            with pytest.raises(asyncio.CancelledError):
                await run
    finally:
        if not run.done():
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run

    assert all(status == "cancelled" for _, status in row_statuses(db))


async def test_deferred_tool_resume(db):
    transport = FakeTransport(
        [
            tool_calls(tool_call("delegate", {"value": "x"}, "c1")),
            text("done"),
        ]
    )
    agent = make_agent(make_broker(db, transport), output_type=[str, DeferredToolRequests])

    @agent.tool_plain
    def delegate(value: str) -> str:
        raise CallDeferred()

    async with asyncio.timeout(10):
        result = await agent.run("Go")

    conversation = ConversationTypeAdapter.validate_json(
        ConversationTypeAdapter.dump_json(result.conversation)
    )
    pending = conversation.deferred_tool_requests
    assert pending is not None
    answers = pending.build_results(calls={"c1": "ok"})
    resumed = await agent.run(conversation=conversation, deferred_tool_results=answers)
    assert resumed.output == "done"
    assert len(transport.calls) == 2
    assert len(row_statuses(db)) == 2


async def test_request_stream_not_implemented(db):
    model = BrokeredModel(
        make_broker(db, FakeTransport([])),
        "offline",
        context=RequestContext(None, None, None, None, Priority.NORMAL),
    )
    with pytest.raises(NotImplementedError, match="ADR-0002"):
        async with model.request_stream(None, None, None):
            pass


async def test_concurrency_capped(db):
    transport = FakeTransport(delay_s=0.3)
    broker = make_broker(db, transport, concurrency=2)
    agents = [make_agent(broker) for _ in range(5)]

    async def one(i: int) -> str:
        async with asyncio.timeout(15):
            result = await agents[i].run(f"Go {i}")
        return result.output

    outputs = await asyncio.gather(*(one(i) for i in range(5)))
    assert all(o.startswith("[fake]") for o in outputs)
    assert transport.max_concurrent <= 2
    assert broker.stats()["max_observed_in_flight"] <= 2
