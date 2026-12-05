from __future__ import annotations

import json
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.usage import RequestUsage


def to_openai_messages(messages: list[ModelMessage], params: ModelRequestParameters) -> list[dict]:
    result: list[dict] = []
    # Instructions are request-scoped; only the latest applicable value is current.
    instructions = next(
        (
            m.instructions
            for m in reversed(messages)
            if isinstance(m, ModelRequest) and m.instructions is not None
        ),
        None,
    )
    if instructions is not None:
        result.append({"role": "system", "content": instructions})
    for message in messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, SystemPromptPart):
                    result.append({"role": "system", "content": part.content})
                elif isinstance(part, UserPromptPart):
                    if not isinstance(part.content, str):
                        for item in part.content:
                            if not isinstance(item, str):
                                raise NotImplementedError(f"Unsupported user content: {type(item).__name__}")
                        content = "".join(part.content)
                    else:
                        content = part.content
                    result.append({"role": "user", "content": content})
                elif isinstance(part, ToolReturnPart):
                    if part.outcome == "retried":
                        # 2.79 retry channel: the call's return carries the error; prefix it so the
                        # model sees a failure, not a plain result.
                        content = f"Error: {part.model_response_str(wrap_if_error=False)}"
                    else:
                        content = part.model_response_str()
                    result.append({"role": "tool", "tool_call_id": part.tool_call_id, "content": content})
                elif isinstance(part, RetryFeedbackPart):
                    result.append({"role": "user", "content": part.model_response()})
                elif isinstance(part, RetryPromptPart):
                    item = {"role": "tool" if part.tool_name else "user", "content": part.model_response()}
                    if part.tool_name:
                        item["tool_call_id"] = part.tool_call_id
                    result.append(item)
                else:
                    raise NotImplementedError(f"Unsupported request part: {type(part).__name__}")
        else:
            text_parts = []
            calls = []
            for part in message.parts:
                if isinstance(part, TextPart):
                    text_parts.append(part.content)
                elif isinstance(part, ToolCallPart):
                    args = part.args if isinstance(part.args, str) else json.dumps(part.args or {})
                    calls.append(
                        {
                            "id": part.tool_call_id,
                            "type": "function",
                            "function": {"name": part.tool_name, "arguments": args},
                        }
                    )
                elif not isinstance(part, ThinkingPart):
                    raise NotImplementedError(f"Unsupported response part: {type(part).__name__}")
            if text_parts or calls:
                item: dict[str, Any] = {
                    "role": "assistant",
                    "content": "".join(text_parts) if text_parts else None,
                }
                if calls:
                    item["tool_calls"] = calls
                result.append(item)
    return result


def to_openai_tools(params: ModelRequestParameters) -> list[dict]:
    result = []
    for tool in [*params.function_tools, *params.output_tools]:
        function: dict[str, Any] = {"name": tool.name, "parameters": tool.parameters_json_schema}
        if tool.description is not None:
            function["description"] = tool.description
        if tool.strict is not None:
            function["strict"] = tool.strict
        result.append({"type": "function", "function": function})
    return result


def to_response_format(params: ModelRequestParameters) -> dict | None:
    if params.output_mode != "native" or params.output_object is None:
        return None
    obj = params.output_object
    schema: dict[str, Any] = {"name": obj.name or "response", "schema": obj.json_schema}
    if obj.description is not None:
        schema["description"] = obj.description
    if obj.strict is not None:
        schema["strict"] = obj.strict
    return {"type": "json_schema", "json_schema": schema}


def from_openai_message(message: dict, usage: dict | None, model_name: str) -> ModelResponse:
    parts: list[Any] = []
    if message.get("content") is not None:
        parts.append(TextPart(message["content"]))
    for call in message.get("tool_calls") or []:
        function = call["function"]
        parts.append(ToolCallPart(function["name"], function.get("arguments"), call["id"]))
    kwargs: dict[str, Any] = {}
    if usage is None:
        kwargs["provider_details"] = {"usage_reported": False}
    else:
        kwargs["usage"] = RequestUsage(
            input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0)
        )
    return ModelResponse(parts=parts, model_name=model_name, **kwargs)
