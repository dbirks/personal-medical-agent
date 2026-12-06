"""Unit tests for the OpenAI-compatible transport (respx-mocked, no real network)."""

from __future__ import annotations

import asyncio
import json

import httpx
import respx

from health_research.inference.envelope import ModelRequestEnvelope, Priority
from health_research.inference.openai_compat import OpenAICompatTransport

BASE = "http://model.test/v1"


def TIMEOUT():
    return asyncio.timeout(10)


def make_env(**overrides) -> ModelRequestEnvelope:
    base = {
        "request_id": "inf_test",
        "model_alias": "fake",
        "priority": Priority.INTERACTIVE,
        "messages": [{"role": "user", "content": "hello"}],
    }
    base.update(overrides)
    return ModelRequestEnvelope(**base)


@respx.mock
async def test_success_maps_message_tools_and_usage():
    async with TIMEOUT():
        route = respx.post(f"{BASE}/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "hi there",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "f", "arguments": "{}"},
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                },
            )
        )
        transport = OpenAICompatTransport(BASE, "fake-model", api_key="sk-test")
        env = make_env(
            tools=[{"type": "function", "function": {"name": "f", "parameters": {}}}],
            response_format={"type": "json_object"},
            settings={"temperature": 0.2, "max_tokens": 64},
        )
        result = await transport.complete(env)
        assert result.status == "succeeded"
        assert result.request_id == "inf_test"
        assert result.message["content"] == "hi there"
        assert result.message["tool_calls"][0]["id"] == "call_1"  # tool_calls passthrough
        assert result.usage == {"prompt_tokens": 3, "completion_tokens": 2}

        sent = route.calls.last.request
        body = json.loads(sent.content)
        assert body["model"] == "fake-model"
        assert body["messages"] == env.messages
        assert body["tools"] == env.tools
        assert body["response_format"] == {"type": "json_object"}
        assert body["temperature"] == 0.2 and body["max_tokens"] == 64
        assert sent.headers["authorization"] == "Bearer sk-test"
        await transport.close()


@respx.mock
async def test_tools_and_response_format_omitted_when_empty():
    async with TIMEOUT():
        route = respx.post(f"{BASE}/chat/completions").mock(
            return_value=httpx.Response(
                200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
            )
        )
        transport = OpenAICompatTransport(BASE, "fake-model")
        result = await transport.complete(make_env())
        assert result.status == "succeeded"
        body = json.loads(route.calls.last.request.content)
        assert "tools" not in body and "response_format" not in body
        assert "authorization" not in route.calls.last.request.headers
        await transport.close()


@respx.mock
async def test_http_500_failed_with_excerpt_and_no_api_key():
    async with TIMEOUT():
        respx.post(f"{BASE}/chat/completions").mock(
            return_value=httpx.Response(500, text="Internal error: something blew up")
        )
        transport = OpenAICompatTransport(BASE, "fake-model", api_key="sk-secret-key")
        result = await transport.complete(make_env())
        assert result.status == "failed"
        assert result.message is None
        assert result.error is not None
        assert "HTTP 500" in result.error
        assert "something blew up" in result.error
        assert "sk-secret-key" not in result.error  # never the auth header
        await transport.close()


@respx.mock
async def test_error_body_excerpt_is_truncated():
    async with TIMEOUT():
        respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(502, text="x" * 10_000))
        transport = OpenAICompatTransport(BASE, "fake-model")
        result = await transport.complete(make_env())
        assert result.status == "failed"
        assert len(result.error or "") <= 360  # "HTTP 502: " + 300-char excerpt
        await transport.close()


@respx.mock
async def test_list_models():
    async with TIMEOUT():
        respx.get(f"{BASE}/models").mock(
            return_value=httpx.Response(200, json={"data": [{"id": "medgemma-27b"}, {"id": "other"}]})
        )
        transport = OpenAICompatTransport(BASE, "medgemma-27b", api_key="sk-test")
        assert await transport.list_models() == ["medgemma-27b", "other"]
        await transport.close()


@respx.mock
async def test_extra_body_merged_and_overridden_by_request_settings():
    async with TIMEOUT():
        route = respx.post(f"{BASE}/chat/completions").mock(
            return_value=httpx.Response(
                200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
            )
        )
        transport = OpenAICompatTransport(
            BASE,
            "fake-model",
            extra_body={"reasoning_effort": "none", "temperature": 1, "model": "other", "messages": []},
        )
        await transport.complete(make_env(settings={"temperature": 0}))
        body = json.loads(route.calls.last.request.content)
        assert body["reasoning_effort"] == "none"
        assert body["temperature"] == 0
        assert body["model"] == "fake-model"
        assert body["messages"] == [{"role": "user", "content": "hello"}]
        await transport.close()


def test_model_extra_body_parsed_from_env(monkeypatch):
    from health_research.config import Settings

    monkeypatch.setenv("MODEL_EXTRA_BODY", '{"reasoning_effort": "none"}')
    assert Settings().model_extra_body == {"reasoning_effort": "none"}


@respx.mock
async def test_reasoning_effort_value_getter_omit_and_extra_body_precedence():
    async with TIMEOUT():
        route = respx.post(f"{BASE}/chat/completions").mock(
            return_value=httpx.Response(
                200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
            )
        )
        current = {"value": "high"}
        transport = OpenAICompatTransport(BASE, "m", reasoning_effort=lambda: current["value"])
        await transport.complete(make_env())
        assert json.loads(route.calls.last.request.content)["reasoning_effort"] == "high"
        current["value"] = "omit"
        await transport.complete(make_env())
        assert "reasoning_effort" not in json.loads(route.calls.last.request.content)
        await transport.close()
        transport = OpenAICompatTransport(
            BASE, "m", reasoning_effort="medium", extra_body={"reasoning_effort": "none"}
        )
        await transport.complete(make_env())
        assert json.loads(route.calls.last.request.content)["reasoning_effort"] == "none"
        await transport.close()
