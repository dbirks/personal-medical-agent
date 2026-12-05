from __future__ import annotations

from collections.abc import Awaitable, Callable

from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.settings import ModelSettings


class RecordingModel(Model):
    def __init__(self, broker: Callable[..., Awaitable[ModelResponse]]) -> None:
        super().__init__(profile={"supports_json_schema_output": True, "supports_json_object_output": True})
        self.broker = broker
        self.requests: list[tuple[list[ModelMessage], ModelSettings | None, ModelRequestParameters]] = []

    @property
    def model_name(self) -> str:
        return "offline-broker"

    @property
    def system(self) -> str:
        return "offline"

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        model_settings, model_request_parameters = self.prepare_request(
            model_settings, model_request_parameters
        )
        self.requests.append((list(messages), model_settings, model_request_parameters))
        return await self.broker(messages, model_settings, model_request_parameters)
