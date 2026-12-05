"""Request/response envelopes and transport contract for the inference broker (spec §10.2)."""

from __future__ import annotations

from enum import IntEnum
from typing import Literal, Protocol

from pydantic import Field

from health_research.domain.common import Strict


class Priority(IntEnum):
    """Small priority set (spec §9.5); lower value = more urgent."""

    INTERACTIVE = 0
    USER_DIRECTED = 1
    NORMAL = 2
    BACKGROUND = 3


class ModelRequestEnvelope(Strict):
    request_id: str
    workspace_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    generation: int | None = None
    model_alias: str
    priority: Priority = Priority.NORMAL
    messages: list[dict]  # OpenAI chat-format messages
    tools: list[dict] = Field(default_factory=list)  # OpenAI tool schemas
    response_format: dict | None = None
    settings: dict = Field(default_factory=dict)  # temperature, max_tokens, ...


class ModelResponseEnvelope(Strict):
    request_id: str
    status: Literal["succeeded", "failed", "cancelled"]
    message: dict | None = None  # OpenAI-format assistant message (content, tool_calls)
    usage: dict | None = None
    error: str | None = None
    latency_ms: int | None = None
    queued_ms: int | None = None


class ModelTransport(Protocol):
    """A model endpoint adapter. Never called directly by app code — only via the broker."""

    async def complete(self, env: ModelRequestEnvelope) -> ModelResponseEnvelope: ...
