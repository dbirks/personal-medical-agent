# ADR-0008: Trusted identity proxy for network access

- Status: accepted
- Date: 2026-12-05
- Deciders: orchestrator
- Amends: ADR-0006

## Context

ADR-0006 requires an authentication proxy for remote access. TLS can terminate at the proxy, so the application's HTTP origin differs from the browser's HTTPS origin.

## Decision

Configure `PUBLIC_BASE_URL` as the external origin. Its host is accepted and its origin is permitted for API writes alongside the existing same-origin rule. Forwarded protocol headers are not trusted. Configure `AUTH_USER_HEADER` and `AUTH_ALLOWED_USERS` to require a trusted proxy identity on every request except the exact health and readiness paths. The proxy must authenticate users, remove any client-supplied identity header and set its own value. No route to the application may bypass that proxy, apart from Kubernetes probes. GET probes on the two health paths accept arbitrary Host headers.

## Consequences

Local use without configured identity authentication retains ADR-0006 behavior. Network deployments depend on proxy configuration and network isolation: an attacker who can reach the application directly can forge the identity header. OAuth callbacks also require the proxy identity. See [the Kubernetes runbook](../runbooks/deploy-kubernetes.md).
