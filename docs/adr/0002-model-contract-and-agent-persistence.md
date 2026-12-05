# ADR-0002: Model contract — BrokeredModel, output modes, conversation snapshots

- Status: accepted
- Date: 2026-12-05

## Context
Spec §10.2, §10.3, §11.1. Spike S0-A/S0-B (docs/spikes/s0a-s0b-pydantic-ai.md) against pydantic-ai-slim 2.79.0
showed: a custom `Model.request(messages, model_settings, model_request_parameters)` intercepts every
non-streamed request; `ToolOutput`/`NativeOutput`/`PromptedOutput` select output modes; `retries={'output': n}`
bounds repair; `ConversationTypeAdapter` serializes the whole conversation including usage and pending
`DeferredToolRequests` and resumes in a new process; there is **no** `StepPersistence` in 2.79.
OpenAIChatModel's message mapping is private API.

## Decision
- `BrokeredModel(Model)` is the only path from Pydantic AI to a model. Its `request()` maps Pydantic AI
  messages/tool definitions/output schema to an OpenAI chat-completions envelope in our own
  `inference/openai_mapping.py` (version-pinned, tested), submits it to the `InferenceBroker`, and maps the reply
  back to `ModelResponse`. `request_stream`, token counting and batch paths raise `NotImplementedError`.
- Output mode order for a live endpoint is decided by probing: native JSON schema → tool output → prompted JSON,
  always with local Pydantic validation and bounded `retries={'output': 2}`. The fake model uses tool output.
- Suspension persists `ConversationTypeAdapter` JSON in `agent_sessions` (SQLite) plus app-owned
  `tool_effects` rows keyed `(run_id, tool_call_id)` with argument hash and UNIQUE constraint. Recovery that
  cannot continue exactly restarts from the notebook/artifact checkpoint with an explicit recovery event.

## Consequences
- A Pydantic AI upgrade requires re-running the S0-A/B spikes and the mapping tests.
- Streaming is not supported initially (spec allows nonstreaming inference + streamed job events).
