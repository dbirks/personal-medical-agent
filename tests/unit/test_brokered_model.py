from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel
from pydantic_ai import Agent, CallDeferred, DeferredToolRequests
from pydantic_ai.conversation import ConversationTypeAdapter
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.output import ToolOutput

from health_research.inference.envelope import ModelResponseEnvelope, Priority
from health_research.inference.pydantic_model import BrokeredModel, RequestContext
from health_research.inference.scripted import final_output, text, tool_call, tool_calls


class StubBroker:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []

    async def submit(self, env):
        self.calls.append(env)
        reply = next(self.replies)
        return ModelResponseEnvelope(request_id=env.request_id, **reply)


def model(broker):
    return BrokeredModel(broker, "offline", context=RequestContext(None, None, None, None, Priority.NORMAL))


class Item(BaseModel):
    name: str


class Answer(BaseModel):
    items: list[Item]


async def test_tool_and_nested_output():
    broker = StubBroker(
        [
            {"status": "succeeded", "message": tool_calls(tool_call("lookup", {"value": "fiction"}, "c1"))},
            {
                "status": "succeeded",
                "message": final_output("final_result", {"items": [{"name": "fiction"}]}),
            },
        ]
    )
    agent = Agent(model(broker), output_type=ToolOutput(Answer))

    @agent.tool_plain
    def lookup(value: str) -> str:
        return value

    result = await agent.run("Look up")
    assert result.output.items[0].name == "fiction"
    assert len(broker.calls) == 2
    assert any(m["role"] == "tool" for m in broker.calls[1].messages)


async def test_malformed_retry():
    call = tool_call("final_result", {}, "c1")
    call["function"]["arguments"] = "{bad"
    broker = StubBroker(
        [
            {"status": "succeeded", "message": tool_calls(call)},
            {"status": "succeeded", "message": final_output("final_result", {"items": []})},
        ]
    )
    result = await Agent(model(broker), output_type=ToolOutput(Answer), retries={"output": 1}).run("Go")
    assert result.output.items == [] and len(broker.calls) == 2


async def test_failure_and_cancel():
    for status, exc in [("failed", UnexpectedModelBehavior), ("cancelled", asyncio.CancelledError)]:
        broker = StubBroker([{"status": status, "error": "offline error"}])
        with pytest.raises(exc):
            await Agent(model(broker)).run("Go")
    with pytest.raises(NotImplementedError, match="ADR-0002"):
        async with model(StubBroker([])).request_stream(None, None, None):
            pass


async def test_deferred_conversation():
    broker = StubBroker(
        [
            {"status": "succeeded", "message": tool_calls(tool_call("delegate", {"value": "x"}, "c1"))},
            {"status": "succeeded", "message": text("done")},
        ]
    )
    agent = Agent(model(broker), output_type=[str, DeferredToolRequests])

    @agent.tool_plain
    def delegate(value: str) -> str:
        raise CallDeferred()

    result = await agent.run("Go")
    conversation = ConversationTypeAdapter.validate_json(
        ConversationTypeAdapter.dump_json(result.conversation)
    )
    pending = conversation.deferred_tool_requests
    assert pending is not None
    answers = pending.build_results(calls={"c1": "ok"})
    resumed = await agent.run(conversation=conversation, deferred_tool_results=answers)
    assert resumed.output == "done" and len(broker.calls) == 2


def test_runner_native_json_schema_setting(tmp_path):
    from health_research.config import Settings

    assert Settings(data_dir=tmp_path).model_native_json_schema is False
    assert Settings(data_dir=tmp_path, model_native_json_schema=True).model_native_json_schema is True
