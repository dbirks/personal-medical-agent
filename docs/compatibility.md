# Compatibility report

Exact versions, commands and results of the Phase-0 spikes (spec §19.1) and later compatibility findings.
Detailed spike write-ups live in `docs/spikes/`.

## Platform

| Component | Version |
|---|---|
| OS | Arch Linux, kernel 7.3.6, x86_64 |
| Python | 3.14.10 (system), managed by uv 0.13.10 |
| Node / pnpm | 26.13.1 / 12.23.0 |
| Docker | 29.10.1 |
| bubblewrap | /usr/bin/bwrap (unprivileged user namespaces available) |

## Pinned key libraries (see uv.lock / pnpm-lock.yaml for the full set)

| Library | Version |
|---|---|
| fastapi | 0.165.1 |
| uvicorn | 0.55.0 |
| pydantic | 2.14.4 |
| pydantic-ai-slim[openai] | 2.79.0 |
| ladybug | 0.23.1 (cp314 manylinux wheel) |
| httpx | 0.29.0 |
| react / react-dom | 19.3 |
| vite | 8.4 |
| typescript | 7.0 |

## Spike results

| Spike | Result | Details |
|---|---|---|
| S0-A Pydantic AI + endpoint | PASS (scripted model); live endpoint **blocked** | docs/spikes/s0a-s0b-pydantic-ai.md |
| S0-B Persistence and delegation | PASS (ConversationTypeAdapter snapshot + effect ledger, cross-process) | docs/spikes/s0a-s0b-pydantic-ai.md |
| S0-C LadybugDB | pending | docs/spikes/s0c-ladybug.md |
| S0-D Cross-store recovery | pending | |
| S0-E FHIR | pending | |
| S0-F Script runner | pending | docs/spikes/s0f-runner.md |

## Model endpoint

As of 2026-12-05 the owner's LLM collective (OpenAI-compatible) lists no MedGemma model. S0-A live is
**blocked**; all development uses the scripted fake transport.
