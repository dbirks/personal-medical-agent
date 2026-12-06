# ADR-0009: Live MedGemma 2 settings: reasoning off, native JSON schema

- Status: superseded by ADR-0010
- Date: 2026-12-06
- Deciders: orchestrator
- Refines: ADR-0002

## Context

MedGemma 2 (`david-birks/medgemma2-26b-a4b`) appeared on the owner's OpenAI-compatible LLM collective on
2026-12-05. The S0-A live probe ([docs/spikes/s0a-live.md](../spikes/s0a-live.md)) showed that it is a
reasoning model: it writes hidden reasoning to `reasoning_content` before the answer, and that reasoning
counts against `max_tokens`. With small budgets it returns empty `content`. Reasoning can be switched off
per request with `"reasoning_effort": "none"` or `"chat_template_kwargs": {"enable_thinking": false}`.
With reasoning off, native JSON schema output, tool round trips, prompted JSON and a ≈16k-token prompt
all pass; strict `ToolOutput` fails within two output retries. With reasoning on, strict `ToolOutput` passes
after about two retries, but calls take 4–15× longer.

## Decision

- Add `MODEL_EXTRA_BODY`, a JSON object that `OpenAICompatTransport` merges into every
  `/chat/completions` body. Per-request settings override it, and it can never replace `model` or
  `messages`. It carries endpoint-specific fields only. It never selects another model, and it has no
  fallback behaviour.
- Recommended live configuration for this endpoint is `MODEL_EXTRA_BODY='{"reasoning_effort":"none"}'`
  with `MODEL_NATIVE_JSON_SCHEMA=true`. Following ADR-0002, `BrokeredModel` then prefers native JSON
  schema output, with bounded output retries and local validation unchanged.
- The default stays `MODEL_MODE=fake`. Tests never need the live model.

## Consequences

Two end-to-end directed investigations on synthetic data completed through the app with these settings
(see the spike doc). Tool-call repair after malformed arguments is not reliable, so local validation of
tool arguments stays mandatory. If the endpoint changes its reasoning controls, rerun the probe and
adjust `MODEL_EXTRA_BODY`. Neither code nor tests change for that.
