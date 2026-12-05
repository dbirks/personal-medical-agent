from __future__ import annotations

import pytest
from pydantic_ai import Agent, CallDeferred, DeferredToolRequests, RunContext
from pydantic_ai.conversation import ConversationTypeAdapter
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

from health_research.ids import sha256_bytes
from health_research.operational.agent_sessions import AgentSessionStore, StaleSession
from health_research.operational.db import Database


def test_optimistic_concurrency_history_and_lifecycle(db: Database) -> None:
    store = AgentSessionStore(db)

    with pytest.raises(StaleSession):
        store.save("run_1", "inv_1", "job_1", b'{"step":1}', [], notebook_version=1, expected_revision=1)

    rev1 = store.save("run_1", "inv_1", "job_1", b'{"step":1}', [{"tool_call_id": "tc1"}], notebook_version=1)
    assert rev1 == 1

    rec = store.load("run_1")
    assert rec is not None
    assert rec.revision == 1
    assert rec.status == "suspended"
    assert rec.conversation_json == b'{"step":1}'
    assert rec.pending_tool_calls == [{"tool_call_id": "tc1"}]
    assert rec.notebook_version == 1

    rev2 = store.save(
        "run_1",
        "inv_1",
        "job_1",
        b'{"step":2}',
        [],
        notebook_version=2,
        status="active",
        expected_revision=1,
    )
    assert rev2 == 2

    with pytest.raises(StaleSession):
        store.save("run_1", "inv_1", "job_1", b'{"step":3}', [], notebook_version=3, expected_revision=1)

    history = store.history("run_1")
    assert [h.revision for h in history] == [1, 2]
    assert history[0].conversation_sha256 == sha256_bytes(b'{"step":1}')
    assert history[1].conversation_sha256 == sha256_bytes(b'{"step":2}')

    store.save("run_2", "inv_2", "job_2", b'{"s":2}', [], status="suspended")
    suspended = store.list_suspended()
    assert [s.run_id for s in suspended] == ["run_2"]

    abandoned = store.mark_active_abandoned()
    assert abandoned == 1
    rec1_after = store.load("run_1")
    assert rec1_after is not None and rec1_after.status == "abandoned"

    store.mark("run_2", "completed")
    rec2_after = store.load("run_2")
    assert rec2_after is not None and rec2_after.status == "completed"
    assert store.list_suspended() == []

    with pytest.raises(KeyError):
        store.mark("run_missing", "completed")


def _make_agent(model: FunctionModel) -> Agent[None, str | DeferredToolRequests]:
    agent = Agent(model, output_type=[str, DeferredToolRequests])

    @agent.tool
    async def spawn_child(ctx: RunContext[None], question: str) -> str:
        _ = (ctx, question)
        raise CallDeferred(metadata={"kind": "child"})

    return agent


async def test_pydantic_ai_conversation_snapshot_roundtrip_and_resume(db: Database) -> None:
    store = AgentSessionStore(db)
    run_id = "run_deferred_roundtrip"
    call_id = "call_spawn_1"

    def phase1_model(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[
                ToolCallPart("spawn_child", {"question": "Check ferritin trend for Testy McFixture"}, call_id)
            ],
            usage=RequestUsage(input_tokens=4, output_tokens=3),
        )

    agent1 = _make_agent(FunctionModel(phase1_model))

    result1 = await agent1.run("Investigate ferritin", run_id=run_id)
    assert isinstance(result1.output, DeferredToolRequests)
    assert len(result1.output.calls) == 1
    assert result1.output.calls[0].tool_call_id == call_id

    snapshot = ConversationTypeAdapter.dump_json(result1.conversation)
    pending_calls = [
        {
            "tool_call_id": c.tool_call_id,
            "tool_name": c.tool_name,
            "args": result1.output.validated_args[c.tool_call_id],
        }
        for c in result1.output.calls
    ]
    rev = store.save(
        run_id,
        "inv_roundtrip",
        "job_roundtrip",
        snapshot,
        pending_calls,
        notebook_version=1,
        status="suspended",
    )
    assert rev == 1

    # Resume in a completely fresh Agent / FunctionModel from the persisted session.
    loaded = store.load(run_id)
    assert loaded is not None and loaded.status == "suspended"
    conversation = ConversationTypeAdapter.validate_json(loaded.conversation_json)
    pending = conversation.deferred_tool_requests
    assert pending is not None and pending.calls[0].tool_call_id == call_id

    def phase2_model(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        assert any(
            isinstance(part, ToolReturnPart)
            and part.tool_call_id == call_id
            and "child_done" in str(part.content)
            for msg in messages
            for part in msg.parts
        )
        return ModelResponse(
            parts=[TextPart("Completed synthesis using child result.")],
            usage=RequestUsage(input_tokens=6, output_tokens=5),
        )

    agent2 = _make_agent(FunctionModel(phase2_model))

    answers = pending.build_results(calls={call_id: {"status": "child_done", "finding": "normal"}})
    resumed = await agent2.run(conversation=conversation, deferred_tool_results=answers)

    assert resumed.output == "Completed synthesis using child result."
    assert resumed.usage.requests == 2
    assert resumed.usage.input_tokens == 10
    assert resumed.usage.output_tokens == 8

    store.mark(run_id, "completed")
    final_rec = store.load(run_id)
    assert final_rec is not None and final_rec.status == "completed"
