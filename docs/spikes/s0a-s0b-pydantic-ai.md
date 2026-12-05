# S0-A / S0-B: offline Pydantic AI harness proof

Environment: Python 3.14.10, `pydantic-ai-slim` 2.79.0, `pydantic-graph` 2.79.0, Pydantic 2.14.4, `openai` 3.65.0. Run `uv run python spikes/s0a_pydantic_ai.py` and `uv run python spikes/s0b_persistence.py`. These are simulated models, not a test of the actual endpoint or its schema support.

## S0-A findings

**PASS — interception and tool round trip.** For a non-streamed `Agent.run`, the custom `Model` has abstract `model_name`, `system`, and the following method. The spike asserts both requests pass through the broker callable, with a `lookup` call and corresponding `ToolReturnPart` between them. This does not establish interception of streaming, token counting, batching, or compaction: those have separate methods and must be explicitly implemented or rejected.

```python
async def request(
    self, messages: list[ModelMessage],
    model_settings: ModelSettings | None,
    model_request_parameters: ModelRequestParameters,
) -> ModelResponse:
    settings, params = self.prepare_request(model_settings, model_request_parameters)
    return await self.broker(messages, settings, params)
```

**PASS — request inspection.** The script prints the actual message JSON, settings, function tool names and `parameters_json_schema`, output mode, and full output schemas for tool and native modes. `ModelRequestParameters.function_tools`, `output_tools`, `output_mode`, and `output_object.json_schema` distinguish schemas. These Pydantic AI objects are not an OpenAI request envelope: message conversion, tool definitions, response format, model settings, provider-specific options, and response/usage conversion must be handled. A complete durable broker request must include those fields and application context, not just messages. `ModelMessagesTypeAdapter.dump_json(messages)` is a history serializer, not an OpenAI mapper.

**PASS — three structured modes, simulated capability.** Select with `ToolOutput(Answer, strict=True)`, `NativeOutput(Answer, strict=True)`, or `PromptedOutput(Answer)`. Bare model output defaults to tool mode under the default profile; explicit wrappers remove ambiguity. Native mode supplies `params.output_object.json_schema`; tool mode supplies `params.output_tools`; prompted mode sends schema instructions and validates text locally. The spike checks nested lists, enums, and `extra='forbid'` on both models, and prints both schemas. `strict=True` on the output wrapper requests provider schema enforcement; it does not guarantee endpoint compliance. Setting Pydantic `ConfigDict(strict=True)` separately makes Python-mode tool argument validation reject string enum values, as observed in this spike; choose field validation deliberately and test wire representations.

```python
class Item(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str
    level: Level

class Answer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    items: list[Item]

agent = Agent(model, output_type=ToolOutput(Answer, strict=True))
```

**PASS — malformed output retry.** `Agent(..., retries={'output': 1})` permits one validation retry; an invalid JSON text response produces validation feedback in the next request and a valid response succeeds. In this model's prepared messages the feedback is a `UserPromptPart`, not necessarily a `RetryPromptPart`. `ToolOutput(..., max_retries=...)` additionally provides an output-tool-specific limit. Validate all outputs regardless of provider promises; exhaustion raises `UnexpectedModelBehavior`.

**PASS — serialization, continuation and usage.** `result.all_messages_json()` uses `ModelMessagesTypeAdapter`; `validate_json` reconstructs equal messages and `message_history=` continues them. `result.usage` is a property (`.usage()` is deprecated); the test supplies `RequestUsage` on both model responses and checks two requests and summed input tokens. Counts depend on the adapter/provider reporting them.

```python
history_bytes = result.all_messages_json()
history = ModelMessagesTypeAdapter.validate_json(history_bytes)
assert history == result.all_messages()
next_result = await agent.run('Continue', message_history=history)
assert result.usage.requests == 2
assert result.usage.input_tokens == 5
```

**OpenAI adapter evaluation (source inspection, not transport proof).** In 2.79 the code is `pydantic_ai.models.openai._chat_model`, not `models/openai.py`. `OpenAIChatModel._map_messages(self, messages, model_request_parameters, *, model_settings=None)` and `_map_tool_definition(self, f, model_settings)` are private methods, not a stable standalone complete-request mapper. `OpenAIChatModel(model_name, *, provider=..., profile=None, settings=None)` accepts `OpenAIProvider(openai_client=AsyncOpenAI(...))` or `OpenAIProvider(base_url=..., api_key=..., http_client=...)`. An injected HTTP client/transport could intercept fully mapped Chat Completions requests and responses, but routing retries, cancellation, usage, context and all SDK traffic through the app broker must be proven; it is not proven here. Avoid relying on private mapping methods as a stable API. The architecture contract requires a `BrokeredModel` subclass and broker envelopes; implement and test an explicit pinned-version mapping layer or a broker-controlled OpenAIChatModel integration satisfying that contract. Do not allow alternate provider, streaming, batch, or retry paths to bypass the broker.

## S0-B findings

**PASS — suspension, fresh processes, resume and usage.** The script starts phase A and waits for its exit, then starts phase B in another Python process. A `@agent.tool` raises `CallDeferred(metadata=...)`; `Agent(..., output_type=[str, DeferredToolRequests])` returns pending calls and validated arguments. The full `result.conversation` is serialized, including message history, usage, pending call IDs, metadata and validated arguments. Phase B loads it and submits the matching result. The final answer and one ledger row are asserted; the resumed result reports two requests, eight input and six output tokens across phases.

```python
result = await agent.run('Delegate', run_id=run_id)
pending = result.output  # DeferredToolRequests
snapshot = ConversationTypeAdapter.dump_json(result.conversation)
# In a new process:
conversation = ConversationTypeAdapter.validate_json(snapshot)
pending = conversation.deferred_tool_requests
answers = pending.build_results(calls={call_id: {'status': 'completed'}})
resumed = await agent.run(conversation=conversation, deferred_tool_results=answers)
```

**PASS — simulated effect-before-snapshot reconciliation.** The file ledger records `(run_id, tool_call_id)`, canonical JSON SHA-256 argument hash and child ID. After recording the effect, the script repeats reconciliation before saving the conversation, verifies the existing receipt is reused, and checks exactly one row again after restart. This simulates the crash window; it does not terminate a process at that exact instruction or establish durable atomicity. Production needs a unique database constraint, transactional child creation/receipt where possible, durable snapshots, and explicit handling of hash mismatch and unknown outcomes. A retry must recover the same call ID from a durable pre-effect message/checkpoint; regenerating a model response may produce a different ID. External effects need their own idempotency key or reconciliation against the external system; a local ledger alone cannot establish exactly-once behavior.

**Persistence API assessment.** No `StepPersistence` exists in the installed `pydantic_ai` or `pydantic_graph` Python source. Do not assume an older graph snapshot API exists in this version. `ConversationTypeAdapter` is the tested portable snapshot. `ConversationStore` defines an append/branch message log (`ConversationEntry`) plus `ConversationRecord`, which carries usage and pending `DeferredToolRequests`; the installed `InMemoryConversationStore` is not durable across processes. A durable store implementation or app-owned serialized snapshot is needed. Messages alone omit pending request classification/metadata and complete usage. A settled conversation snapshot does not persist an in-flight model request, arbitrary tool side effects, notebook, or artifacts.

## Recommended harness

Use a single explicit `BrokeredModel.request` path under the architecture's broker contract and reject unimplemented request variants. Capture request/response and usage at the broker boundary. Probe the actual endpoint before selecting native strict JSON schema; fall back explicitly to strict tool output, then prompted JSON with local validation and bounded `retries={'output': n}`. Persist versioned `ConversationTypeAdapter` JSON and app-owned run/effect records at suspension; use stable call IDs and argument hashes to reconcile child creation before retry. Store snapshots and effect receipts atomically where feasible, persist artifacts independently, and restart from a durable checkpoint with an explicit recovery event when exact continuation cannot be established. No endpoint compatibility, actual HTTP mapping, power-loss durability, concurrent ledger access, or production transaction behavior is established by these spikes.
