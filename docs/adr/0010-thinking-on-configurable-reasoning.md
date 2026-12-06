# ADR-0010: Keep MedGemma thinking on, with reasoning effort adjustable at runtime

- Status: accepted
- Date: 2026-12-06
- Deciders: owner, orchestrator
- Supersedes: ADR-0009 (the "reasoning off" recommendation; `MODEL_EXTRA_BODY` stays)

## Context

ADR-0009 switched MedGemma 2's hidden reasoning off with `{"reasoning_effort":"none"}`. Two things drove that choice. Small probe budgets returned empty answers, and the calls ran faster. The owner wants the model to think, and prefers medium effort or more.

The app does not set `max_tokens` on research requests, so reasoning cannot truncate answers there. The S0-A probe and the live tests now send budgets that leave room for reasoning. The endpoint accepts `low`, `medium`, `high` and `xhigh`.

With reasoning at `medium`, results improve over the reasoning-off configuration (docs/spikes/s0a-live.md):

- 8 of 9 probe checks pass. Strict `ToolOutput` now passes after about two retries. Only the malformed-tool-argument repair check still fails.
- All 5 live smoke tests pass.

## Decision

- Add `MODEL_REASONING_EFFORT` with values `omit|none|low|medium|high|xhigh` and default `medium`.
  - `OpenAICompatTransport` sends it as `reasoning_effort` on every request.
  - `omit` sends nothing, for endpoints that reject the field.
- It is an editable runtime setting stored in `app_settings`, changed with `PATCH /api/v1/settings` or the Settings page.
  - The transport reads the current value on each request, so a change applies without a restart.
  - The configured value is the default until it is changed.
- `MODEL_EXTRA_BODY` remains for other endpoint-specific fields. It overrides the setting if it also sets `reasoning_effort`, so do not set that key there.
- Output mode stays native JSON schema first (`MODEL_NATIVE_JSON_SCHEMA=true`), with bounded retries and local validation (ADR-0002).

## Consequences

- Calls are slower: about 2–4 s for short answers, compared with under 1 s with reasoning off. The owner accepts that for answer quality.
- Tool-call repair after malformed arguments is still unreliable, so local validation of tool arguments stays mandatory.
- The home deployment runs `high`.
