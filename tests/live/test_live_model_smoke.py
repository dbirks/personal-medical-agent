"""Live model smoke tests (spec §11.1, S0-A): run only against the owner's configured endpoint.

Deselected by default (``-m 'not live'`` in pyproject addopts) and additionally skipped when
MODEL_BASE_URL / MODEL_NAME are unset. Only the configured MODEL_NAME is ever requested; the API key
is read from the environment and never printed or asserted on. Endpoint capability probing lives in
spikes/s0a_live_probe.py — these tests guard our plumbing (transport, broker, mapping, agent) while
the endpoint is reachable, and skip (never fail) on capabilities the endpoint lacks.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.output import ToolOutput

from health_research.ids import new_id
from health_research.inference.broker import InferenceBroker
from health_research.inference.envelope import ModelRequestEnvelope, Priority
from health_research.inference.openai_compat import OpenAICompatTransport
from health_research.inference.pydantic_model import BrokeredModel, RequestContext
from health_research.operational.db import Database

pytestmark = [pytest.mark.live, pytest.mark.timeout(120)]

_TIMEOUT_S = 110.0  # every body stays inside the 120 s per-test ceiling

PLAIN_PROMPT = "Reply with exactly one short sentence about a fictional patient named Testy McFixture."
TOOL_PROMPT = (
    "Call the lookup_code tool for the fictional code E123, then answer with one short sentence "
    "quoting the description it returned."
)
AGENT_PROMPT = (
    "Call lookup_code for the fictional code E123, then report the result as structured output for "
    "subject Testy McFixture with exactly one finding and no gaps."
)


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    status: Literal["supported", "contested", "unclear"]
    confidence: float = Field(ge=0.0, le=1.0)


class Answer(BaseModel):
    """Nested strict output contract (mirrors spikes/s0a_live_probe.py); synthetic content only."""

    model_config = ConfigDict(extra="forbid")
    subject: str
    findings: list[Finding]
    gaps: list[str] = Field(default_factory=list)


def _live_endpoint() -> tuple[str, str, str | None]:
    base_url = os.environ.get("MODEL_BASE_URL")
    model_name = os.environ.get("MODEL_NAME")
    if not base_url or not model_name:
        pytest.skip("MODEL_BASE_URL and MODEL_NAME are not set; live model smoke tests are disabled")
    return base_url.rstrip("/"), model_name, os.environ.get("MODEL_API_KEY")


@asynccontextmanager
async def live_transport() -> AsyncIterator[tuple[OpenAICompatTransport, str]]:
    """Transport pinned to the configured model name; no other model is ever addressed."""
    base_url, model_name, api_key = _live_endpoint()
    extra_body = json.loads(os.environ.get("MODEL_EXTRA_BODY") or "{}")
    transport = OpenAICompatTransport(
        base_url,
        model_name,
        api_key=api_key,
        timeout_s=_TIMEOUT_S,
        extra_body=extra_body,
        reasoning_effort=os.environ.get("MODEL_REASONING_EFFORT", "medium"),
    )
    try:
        yield transport, model_name
    finally:
        await transport.close()


def _broker(db: Database, transport: OpenAICompatTransport) -> InferenceBroker:
    return InferenceBroker(db, transport, concurrency=1, timeout_s=_TIMEOUT_S - 10)


def _envelope(model_name: str, prompt: str, **overrides: Any) -> ModelRequestEnvelope:
    payload: dict[str, Any] = {
        "request_id": new_id("inf"),
        "model_alias": model_name,
        "priority": Priority.INTERACTIVE,
        "messages": [{"role": "user", "content": prompt}],
        "settings": {"temperature": 0, "max_tokens": 4096},
    }
    payload.update(overrides)
    return ModelRequestEnvelope(**payload)


def _content(message: dict | None) -> str:
    content = (message or {}).get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return (content or "").strip()


def _agent(
    db: Database,
    transport: OpenAICompatTransport,
    model_name: str,
    output_type: object | None,
    on_tool_call: Callable[[str], None] | None = None,
) -> Agent:
    """Agent whose only model path is BrokeredModel -> InferenceBroker (ADR-0002)."""
    model = BrokeredModel(
        _broker(db, transport),
        model_name,
        context=RequestContext(None, None, None, None, Priority.INTERACTIVE),
        default_settings={"temperature": 0, "max_tokens": 4096},
    )
    kwargs: dict[str, Any] = {"retries": {"output": 2}}
    if output_type is not None:
        kwargs["output_type"] = output_type
    agent: Agent = Agent(model, **kwargs)

    @agent.tool_plain
    async def lookup_code(code: str) -> dict:
        """Look up one fictional procedure code and return a synthetic description."""
        if on_tool_call is not None:
            on_tool_call(code)
        return {"code": code, "description": "synthetic fixture description"}

    return agent


async def test_live_lists_configured_model() -> None:
    async with live_transport() as (transport, model_name):
        async with asyncio.timeout(_TIMEOUT_S):
            try:
                models = await transport.list_models()
            except httpx.HTTPStatusError as exc:
                pytest.skip(f"endpoint exposes no usable /models listing: HTTP {exc.response.status_code}")
        assert model_name in models, f"{model_name} missing from {sorted(models)[:10]}"


async def test_live_plain_completion_through_broker(db: Database) -> None:
    async with live_transport() as (transport, model_name):
        async with asyncio.timeout(_TIMEOUT_S):
            response = await _broker(db, transport).submit(_envelope(model_name, PLAIN_PROMPT))
        assert response.status == "succeeded", response.error
        assert _content(response.message), "endpoint returned empty assistant content"
        assert response.latency_ms is not None and response.latency_ms >= 0


async def test_live_tool_round_trip_through_brokered_model(db: Database) -> None:
    """Proves our OpenAI mapping survives a native tool call; skips when the endpoint lacks tool calling."""
    calls: list[str] = []
    async with live_transport() as (transport, model_name):
        agent = _agent(db, transport, model_name, None, on_tool_call=calls.append)
        async with asyncio.timeout(_TIMEOUT_S):
            result = await agent.run(TOOL_PROMPT)
        assert isinstance(result.output, str) and result.output.strip(), "agent returned no answer"
        if not calls:
            pytest.skip("model answered without emitting a tool call; native tool calling unsupported here")
        assert calls == ["E123"], calls
        rows = db.query("SELECT status, COUNT(*) AS n FROM inference_requests GROUP BY status")
        assert {row["status"] for row in rows} == {"succeeded"}, [dict(r) for r in rows]


async def test_live_nested_tool_output_agent_run(db: Database) -> None:
    """Nested strict ToolOutput must validate locally; output retries stay bounded at 2."""
    async with live_transport() as (transport, model_name):
        agent = _agent(db, transport, model_name, ToolOutput(Answer, strict=True))
        try:
            async with asyncio.timeout(_TIMEOUT_S):
                result = await agent.run(AGENT_PROMPT)
        except UnexpectedModelBehavior as exc:
            pytest.skip(f"endpoint produced no schema-valid nested output within retries: {exc}")
        assert isinstance(result.output, Answer)
        assert len(result.output.findings) >= 1
        assert result.output.findings[0].status in {"supported", "contested", "unclear"}
        assert json.loads(result.output.model_dump_json())["subject"] == result.output.subject


async def test_live_broker_records_request_rows(db: Database) -> None:
    async with live_transport() as (transport, model_name):
        env = _envelope(model_name, PLAIN_PROMPT)
        async with asyncio.timeout(_TIMEOUT_S):
            response = await _broker(db, transport).submit(env)
        assert response.status == "succeeded", response.error

        row = db.query_one("SELECT * FROM inference_requests WHERE id = ?", (env.request_id,))
        assert row is not None
        assert row["status"] == "succeeded"
        assert row["model_alias"] == model_name  # only the configured model alias is ever recorded
        assert len(row["payload_sha256"]) == 64
        assert row["created_at"] and row["started_at"] and row["finished_at"]
        assert row["latency_ms"] is not None and row["queued_ms"] is not None
        assert json.loads(row["response_json"])["role"] == "assistant"
        stored = json.loads(row["payload_json"])
        assert stored["messages"][0]["content"] == PLAIN_PROMPT
        assert db.query("SELECT COUNT(*) AS n FROM inference_requests")[0]["n"] == 1
