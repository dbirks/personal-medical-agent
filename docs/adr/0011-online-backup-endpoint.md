# ADR-0011: Online backup endpoint authenticated by bearer token

- Status: accepted
- Date: 2026-12-06
- Deciders: owner, orchestrator
- Amends: ADR-0008

## Context

The application is a single owning process (ADR-0001): SQLite, the LadybugDB graph and the vault all live under one `DATA_DIR`, and only the running server may write them. The offline `health-research backup` CLI therefore needs the server stopped, which the Kubernetes deployment cannot schedule nightly. ADR-0008 requires a trusted proxy identity on every API write except the health probes, and a browser same-origin `Origin`; a cluster CronJob has neither — it calls the Service by cluster DNS (`http://personal-medical-agent.<namespace>.svc:8765`), a Host the allowlist does not contain.

## Decision

Add `POST /api/v1/admin/backup` (`src/health_research/api/routes_admin.py`):

- The route exists only when `BACKUP_TOKEN` is set; without a configured token it answers 404, so the endpoint is undiscoverable when backups are off.
- The caller sends `Authorization: Bearer <BACKUP_TOKEN>`. Exactly one such header is accepted and the value is compared with `hmac.compare_digest` (constant time). The route re-validates the token itself, independently of any middleware decision. The CronJob sends no request body, which the JSON content-type rule (ADR-0006) exempts.
- ADR-0008 is amended for that one request shape: `POST` to the exact path `/api/v1/admin/backup` carrying a single bearer `Authorization` header skips the trusted-identity header requirement, the Host allowlist, and the `Origin` check (ADR-0006, ADR-0008). Everything else, including other methods on the same path and bearer-less requests to it, keeps ADR-0008 behavior.
- One backup runs at a time; a second concurrent request gets 409.
- The run calls `create_backup(..., pause_writes=commit_guard)`: pending publication intents are reconciled first, then writes are paused while the SQLite file is copied with the online backup API, the graph is exported, and vault rows are included.
- The result is verified with `verify_backup`. The response reports the backup id, path, size, verification status and problems, with 200 when verified and 500 when not.
- Pruning to `BACKUP_KEEP` (default 14) happens only after a verified backup, oldest completed backup directories first.
- `BACKUP_DIR` points at a separate ReadWriteOnce volume (`/backups`) so backups do not accumulate inside `DATA_DIR`, per [the Kubernetes runbook](../runbooks/deploy-kubernetes.md#backups).

## Consequences

- Anyone holding the token with network reach to the Service can trigger backups and prune old ones on the volume. They cannot read records: the response carries paths and counts, and no data-store read is exposed. Cluster network policy still restricts who reaches the pod, and the token stays in the SOPS-encrypted Secret `personal-medical-agent-secrets` (shared with the CronJob).
- The Host/Origin exemption widens the accepted request surface for exactly that path and method; the bearer token is the sole authentication for it.
- Nightly backups now run without stopping the pod. A leaked token can delete retained history by pruning, so backups must also be copied to separate protected storage.
- Restore stays offline: stop the application, run `health-research restore BACKUP_PATH TARGET_DATA_DIR` into a new empty directory, review the report, then repoint `DATA_DIR`. Provider credentials are excluded, so MyChart needs re-authorization after a restore. Procedure: [backup-restore.md](../runbooks/backup-restore.md).
