from __future__ import annotations

import asyncio
import inspect
import json
from enum import Enum

from _s0_common import RecordingModel
from pydantic import BaseModel, ConfigDict
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.output import NativeOutput, PromptedOutput, ToolOutput
from pydantic_ai.usage import RequestUsage


class Level(str, Enum):
    low = "low"
    high = "high"


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    level: Level


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[Item]


async def main() -> None:
    calls = 0

    async def broker(messages, settings, params):
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelResponse(
                parts=[ToolCallPart("lookup", {"code": "fictional"}, "lookup-1")],
                usage=RequestUsage(input_tokens=2, output_tokens=1),
            )
        assert any(
            isinstance(p, ToolReturnPart) and p.tool_name == "lookup" for m in messages for p in m.parts
        )
        return ModelResponse(parts=[TextPart("found")], usage=RequestUsage(input_tokens=3, output_tokens=2))

    model = RecordingModel(broker)
    agent = Agent(model)

    @agent.tool
    async def lookup(ctx: RunContext[None], code: str) -> dict:
        return {"code": code, "description": "synthetic"}

    result = await agent.run("Find a code")
    assert result.output == "found" and calls == len(model.requests) == 2
    assert result.usage.requests == 2 and result.usage.input_tokens == 5
    print("PASS tool round trip, broker interception, usage")
    print("SIGNATURE", inspect.signature(RecordingModel.request))
    messages, settings, params = model.requests[0]
    print(
        "REQUEST",
        json.dumps(
            {
                "messages": json.loads(ModelMessagesTypeAdapter.dump_json(messages)),
                "settings": settings,
                "function_tools": [
                    {"name": t.name, "parameters_json_schema": t.parameters_json_schema}
                    for t in params.function_tools
                ],
                "output_mode": params.output_mode,
                "output_object": str(params.output_object),
            },
            default=str,
        ),
    )
    history = ModelMessagesTypeAdapter.validate_json(result.all_messages_json())
    assert history == result.all_messages()
    calls = 1
    continued = await agent.run("Continue", message_history=history)
    assert continued.output == "found" and len(continued.all_messages()) > len(history)
    print("PASS message JSON round trip and continuation")

    async def tool_broker(messages, settings, params):
        t = params.output_tools[0]
        assert t.parameters_json_schema["additionalProperties"] is False
        print("OUTPUT TOOL SCHEMA", json.dumps(t.parameters_json_schema))
        return ModelResponse(
            parts=[ToolCallPart(t.name, {"items": [{"name": "fictional", "level": "low"}]}, "output-1")]
        )

    structured = await Agent(RecordingModel(tool_broker), output_type=ToolOutput(Answer, strict=True)).run(
        "Structure"
    )
    assert structured.output.items[0].level == Level.low
    print("PASS nested strict tool output")

    async def native_broker(messages, settings, params):
        assert params.output_mode == "native" and params.output_object is not None
        print("NATIVE OUTPUT SCHEMA", json.dumps(params.output_object.json_schema))
        return ModelResponse(parts=[TextPart('{"items":[{"name":"fictional","level":"low"}]}')])

    native = await Agent(RecordingModel(native_broker), output_type=NativeOutput(Answer, strict=True)).run(
        "Structure"
    )
    assert native.output.items[0].level == Level.low
    print("PASS native schema output (simulated capability)")

    attempts = 0

    async def prompt_broker(messages, settings, params):
        nonlocal attempts
        attempts += 1
        assert params.output_mode == "prompted"
        if attempts == 1:
            return ModelResponse(parts=[TextPart("{bad json")])
        assert any(
            "invalid" in str(p.content).lower() for m in messages for p in m.parts if hasattr(p, "content")
        )
        return ModelResponse(parts=[TextPart('{"items":[{"name":"fictional","level":"high"}]}')])

    prompted = await Agent(
        RecordingModel(prompt_broker), output_type=PromptedOutput(Answer), retries={"output": 1}
    ).run("Structure")
    assert prompted.output.items[0].level == Level.high and attempts == 2
    print("PASS prompted output, malformed JSON retry (retries={output: 1})")


if __name__ == "__main__":
    asyncio.run(main())
