# ADR-0006: Local web surface — loopback bind, Host allowlist, JSON-only writes, strict CSP

- Status: accepted
- Date: 2026-12-05
- Deciders: orchestrator
- Spec: §17 (security boundaries), §3.2 (single local process)

## Context

The app is a single-user server holding health records, reachable from the owner's browser. Any web page
the owner visits can make the browser send requests to `127.0.0.1:8765` (CSRF), and a hostile DNS name
can be rebound to 127.0.0.1 to read responses (DNS rebinding). There is no login: the trust boundary is
"processes and pages on this machine that are not ours".

## Decision

- Bind `127.0.0.1` by default; any other bind address is a reported readiness warning. Docker publishes
  on `127.0.0.1` only in docs.
- `install_security(app, settings)` (`api/security.py`):
  - **Host allowlist**: loopback names, the configured listen host, and `ALLOWED_HOSTS` (JSON list).
    Anything else → 421. Defeats DNS rebinding.
  - **Writes are JSON-only**: POST/PATCH/PUT/DELETE under `/api/v1` with a body must be
    `application/json` (→ 415), which forces a CORS preflight that we never approve; a present `Origin`
    must be same-origin (→ 403). Bodyless writes without a content type are allowed (no form can send them
    cross-site without a content type).
  - **Headers**: strict CSP (`script-src 'self'`, `frame-ancestors 'none'`, …), `nosniff`,
    `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Cache-Control: no-store` on the API.
- Raw source content is never served as `text/html`; the UI renders sources as text.
- API path imports are confined to `DATA_DIR/imports` and the repo `fixtures/` tree (symlinks resolved).
  The `import-fhir` CLI is unrestricted (it runs as the local operator).
- Tests run with `ALLOWED_HOSTS=["testserver"]` (set in `tests/conftest.py`) for Starlette's TestClient.

## Consequences

- No authentication is added; a local malicious *process* running as the same user is out of scope
  (it could read the data directory directly).
- Remote access (e.g. from a phone) requires an explicit reverse proxy with auth and an `ALLOWED_HOSTS`
  entry; not supported by default.
- Evidence: `tests/unit/test_api_security.py`, e2e flow passing with the middleware enabled.
