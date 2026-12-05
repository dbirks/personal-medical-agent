from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from health_research.ids import new_id
from health_research.inference.envelope import ModelRequestEnvelope, Priority
from health_research.inference.openai_mapping import (
    from_openai_message,
    to_openai_messages,
    to_openai_tools,
    to_response_format,
)


@dataclass
class RequestContext:
    workspace_id: str | None
    job_id: str | None
    run_id: str | None
    generation: int | None
    priority: Priority


class BrokeredModel(Model):
    def __init__(
        self,
        broker,
        model_alias: str,
        *,
        context: RequestContext | Callable[[], RequestContext],
        default_settings: dict | None = None,
        profile=None,
        native_json_schema: bool = False,
    ):
        model_profile = {
            "default_structured_output_mode": "tool",
            "supports_json_schema_output": native_json_schema,
        }
        if profile is not None:
            model_profile.update(profile)
        model_profile["supports_json_schema_output"] = native_json_schema
        super().__init__(settings=default_settings, profile=model_profile)
        self.broker = broker
        self._model_alias = model_alias
        self.context = context

    @property
    def model_name(self) -> str:
        return self._model_alias

    @property
    def system(self) -> str:
        return "brokered"

    async def request(self, messages, model_settings, model_request_parameters):
        settings, params = self.prepare_request(model_settings, model_request_parameters)
        context = self.context() if callable(self.context) else self.context
        env = ModelRequestEnvelope(
            request_id=new_id("inf"),
            workspace_id=context.workspace_id,
            job_id=context.job_id,
            run_id=context.run_id,
            generation=context.generation,
            priority=context.priority,
            model_alias=self.model_name,
            messages=to_openai_messages(messages, params),
            tools=to_openai_tools(params),
            response_format=to_response_format(params),
            settings={
                k: v
                for k, v in (settings or {}).items()
                if k in {"temperature", "max_tokens", "top_p", "seed"} and v is not None
            },
        )
        response = await self.broker.submit(env)
        if response.status == "cancelled":
            raise asyncio.CancelledError(response.error)
        if response.status == "failed" or response.message is None:
            raise UnexpectedModelBehavior(response.error or "Broker returned no assistant message")
        return from_openai_message(response.message, response.usage, self.model_name)

    def request_stream(self, *args: Any, **kwargs: Any):
        raise NotImplementedError("streaming disabled by ADR-0002")

    async def count_tokens(self, *args: Any, **kwargs: Any):
        raise NotImplementedError("streaming disabled by ADR-0002")

    def batch_encode(self, *args: Any, **kwargs: Any):
        raise NotImplementedError("streaming disabled by ADR-0002")

    batch_decode = batch_encode
    batch_create = batch_encode
    batch_status = batch_encode
    batch_results = batch_encode
    batch_cancel = batch_encode
    batch_request_size = batch_encode
