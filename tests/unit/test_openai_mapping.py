from __future__ import annotations

import json

import pytest
from pydantic_ai._warnings import PydanticAIDeprecationWarning
from pydantic_ai.messages import (
    BinaryContent,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryInfo,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.output import OutputObjectDefinition
from pydantic_ai.tools import ToolDefinition

from health_research.inference.openai_mapping import (
    from_openai_message,
    to_openai_messages,
    to_openai_tools,
    to_response_format,
)


def test_parts_and_reply_mapping():
    params = ModelRequestParameters()
    messages = [
        ModelRequest([SystemPromptPart("system"), UserPromptPart("hello")], instructions="rules"),
        ModelResponse([ThinkingPart("private"), TextPart("text"), ToolCallPart("lookup", {"x": 1}, "c1")]),
        ModelRequest(
            [
                ToolReturnPart("lookup", {"x": 2}, "c1"),
                ToolReturnPart(
                    "lookup",
                    [{"type": "json_invalid", "loc": [], "msg": "Invalid JSON", "input": "{bad"}],
                    "c2",
                    outcome="retried",
                    retry=RetryInfo(cause="validation_error"),
                ),
                RetryFeedbackPart("fix the output", retry=RetryInfo(cause="validation_error")),
            ]
        ),
    ]
    wire = to_openai_messages(messages, params)
    assert [m["role"] for m in wire] == ["system", "system", "user", "assistant", "tool", "tool", "user"]
    assert json.loads(wire[3]["tool_calls"][0]["function"]["arguments"]) == {"x": 1}
    assert json.loads(wire[4]["content"]) == {"x": 2}
    # retried tool return: error channel with the tool_call_id and an "Error:" prefix
    assert wire[5]["tool_call_id"] == "c2"
    assert wire[5]["content"].startswith("Error: ")
    assert "json_invalid" in wire[5]["content"]
    # retry feedback: user message carrying the feedback text
    assert "fix the output" in wire[6]["content"]
    response = from_openai_message(
        {"content": "hello", "tool_calls": [{"id": "c", "function": {"name": "f", "arguments": "{broken"}}]},
        {"prompt_tokens": 4, "completion_tokens": 2},
        "test",
    )
    assert response.parts[1].args == "{broken"
    assert response.usage.input_tokens == 4 and response.usage.output_tokens == 2
    assert from_openai_message({"content": "x"}, None, "test").provider_details == {"usage_reported": False}


def test_retry_prompt_part_still_supported():
    # Deprecated in 2.79 (construction warns); support is kept for old serialized histories.
    with pytest.warns(PydanticAIDeprecationWarning):
        messages = [
            ModelRequest(
                [
                    RetryPromptPart("bad args", tool_name="lookup", tool_call_id="c2"),
                    RetryPromptPart("again"),
                ]
            )
        ]
    wire = to_openai_messages(messages, ModelRequestParameters())
    assert wire[0]["role"] == "tool" and wire[0]["tool_call_id"] == "c2"
    assert wire[1]["role"] == "user"


def test_non_text_rejected():
    with pytest.raises(NotImplementedError, match="BinaryContent"):
        to_openai_messages(
            [ModelRequest([UserPromptPart([BinaryContent(data=b"x", media_type="image/png")])])],
            ModelRequestParameters(),
        )


def test_tools_and_native_schema():
    schema = {"type": "object", "properties": {}}
    params = ModelRequestParameters(
        function_tools=[ToolDefinition(name="f", parameters_json_schema=schema)],
        output_tools=[ToolDefinition(name="out", parameters_json_schema=schema, strict=True)],
        output_mode="native",
        output_object=OutputObjectDefinition(schema, name="answer", strict=True),
    )
    tools = to_openai_tools(params)
    assert [t["function"]["name"] for t in tools] == ["f", "out"]
    assert tools[1]["function"]["strict"] is True
    assert to_response_format(params) == {
        "type": "json_schema",
        "json_schema": {"name": "answer", "schema": schema, "strict": True},
    }
