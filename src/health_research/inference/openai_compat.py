"""OpenAI-compatible HTTP transport (spec §10.2). POST {base_url}/chat/completions, Bearer auth.

Errors never include the auth header: failed envelopes carry only the status code and a short
body excerpt.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from .envelope import ModelRequestEnvelope, ModelResponseEnvelope

_EXCERPT_CHARS = 300


class OpenAICompatTransport:
    def __init__(
        self,
        base_url: str,
        model_name: str,
        api_key: str | None = None,
        timeout_s: float = 600.0,
        client: httpx.AsyncClient | None = None,
        extra_body: dict | None = None,
        reasoning_effort: str | Callable[[], str | None] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.api_key = api_key
        self._client = client
        self._owns_client = client is None
        self._timeout_s = timeout_s
        # Endpoint-specific request fields (e.g. {"reasoning_effort": "none"} for thinking models).
        self.extra_body = dict(extra_body or {})
        # A value, or a getter read on every request so a runtime setting applies without restart.
        # "omit" or None sends no reasoning_effort field.
        self._reasoning_effort = reasoning_effort

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout_s)
        return self._client

    async def complete(self, env: ModelRequestEnvelope) -> ModelResponseEnvelope:
        effort = self._reasoning_effort() if callable(self._reasoning_effort) else self._reasoning_effort
        base: dict = {"reasoning_effort": effort} if effort and effort != "omit" else {}
        body: dict = {**base, **self.extra_body, "model": self.model_name, "messages": env.messages}
        if env.tools:
            body["tools"] = env.tools
        if env.response_format is not None:
            body["response_format"] = env.response_format
        body.update(env.settings)
        try:
            response = await self.client.post(
                f"{self.base_url}/chat/completions", json=body, headers=self._headers()
            )
        except httpx.HTTPError as exc:
            return ModelResponseEnvelope(
                request_id=env.request_id,
                status="failed",
                error=f"{type(exc).__name__}: {exc}",
            )
        if response.status_code >= 400:
            excerpt = " ".join(response.text.split())[:_EXCERPT_CHARS]
            return ModelResponseEnvelope(
                request_id=env.request_id,
                status="failed",
                error=f"HTTP {response.status_code}: {excerpt}"
                if excerpt
                else f"HTTP {response.status_code}",
            )
        data = response.json()
        choices = data.get("choices") or [{}]
        return ModelResponseEnvelope(
            request_id=env.request_id,
            status="succeeded",
            message=choices[0].get("message"),
            usage=data.get("usage"),
        )

    async def list_models(self) -> list[str]:
        response = await self.client.get(f"{self.base_url}/models", headers=self._headers())
        response.raise_for_status()
        data = response.json()
        return [entry["id"] for entry in data.get("data", [])]

    async def close(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _headers(self) -> dict[str, str]:
        if self.api_key:
            return {"Authorization": f"Bearer {self.api_key}"}
        return {}
