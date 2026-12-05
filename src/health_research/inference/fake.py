"""Deterministic in-process transport for offline tests and the fake model mode (spec §10.2)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from health_research.ids import canonical_json

from .envelope import ModelRequestEnvelope, ModelResponseEnvelope


class FakeTransport:
    def __init__(
        self,
        script: list[dict] | Callable[[ModelRequestEnvelope], dict] | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self._script = list(script) if isinstance(script, list) else None
        self._callable = script if callable(script) else None
        self.delay_s = delay_s
        self.calls: list[ModelRequestEnvelope] = []
        self.max_concurrent = 0
        self._in_flight = 0

    async def complete(self, env: ModelRequestEnvelope) -> ModelResponseEnvelope:
        self.calls.append(env)
        self._in_flight += 1
        self.max_concurrent = max(self.max_concurrent, self._in_flight)
        try:
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            if self._script is not None:
                if not self._script:
                    raise RuntimeError("fake script exhausted")
                message = self._script.pop(0)
            elif self._callable is not None:
                message = self._callable(env)
            else:
                message = {"role": "assistant", "content": "[fake] " + _last_user_content(env)}
            usage = {
                "prompt_tokens": len(canonical_json(env.messages)) // 4,
                "completion_tokens": len(canonical_json(message)) // 4,
            }
            return ModelResponseEnvelope(
                request_id=env.request_id, status="succeeded", message=message, usage=usage
            )
        finally:
            self._in_flight -= 1


def _last_user_content(env: ModelRequestEnvelope) -> str:
    for message in reversed(env.messages):
        if message.get("role") == "user":
            content = message.get("content", "")
            if isinstance(content, list):  # OpenAI multipart content
                return "".join(
                    part.get("text", "") if isinstance(part, dict) else str(part) for part in content
                )
            return str(content)
    return ""
