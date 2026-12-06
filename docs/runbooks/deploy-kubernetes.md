# Kubernetes deployment

Deploy `ghcr.io/dbirks/personal-medical-agent:main`, published by CI after green checks, with one replica and the `Recreate` strategy. Mount a ReadWriteOnce persistent volume at `/data`; run as UID 10001 and expose container port 8765. Configure HTTP GET liveness and readiness probes on `/api/v1/health` and `/api/v1/ready` respectively.

Terminate HTTPS at a Tailscale ingress or serve proxy that authenticates tailnet users and overwrites the identity header, removing any client-supplied value. Never expose the pod through a path that bypasses the proxy: the application trusts this header. Restrict pod and service access to the proxy and Kubernetes probes.

| Environment variable | Configuration |
| --- | --- |
| `DATA_DIR` | `/data` |
| `PUBLIC_BASE_URL` | External HTTPS origin, e.g. `https://medical.example.ts.net` |
| `ALLOWED_HOSTS` | JSON list of any additional accepted host names |
| `AUTH_USER_HEADER` | `Tailscale-User-Login`, set by Tailscale serve/ingress for tailnet users |
| `AUTH_ALLOWED_USERS` | JSON list of allowed Tailscale login identities |
| `FHIR_CLIENT_ID` | SMART on FHIR registered client ID; from the `personal-medical-agent-fhir` Secret (see [MyChart credentials](#mychart-credentials)) |
| `FHIR_CLIENT_SECRET` | Optional confidential-client secret; same Secret. Confidential clients can receive refresh tokens |
| `FHIR_SANDBOX_CLIENT_ID` | Epic non-production client ID; same Secret |
| `FHIR_SANDBOX_CLIENT_SECRET` | Optional sandbox confidential-client secret; same Secret |
| `FHIR_REDIRECT_URI` | Optional callback override |
| `MODEL_*` | Model configuration; fake mode is the default (see [Live model](#live-model)) |

Register `${PUBLIC_BASE_URL}/api/v1/connections/fhir/callback` exactly with the FHIR provider unless using an explicit registered `FHIR_REDIRECT_URI` override. The model endpoint and MyChart credentials are configured through the environment too; see [Live model](#live-model), [Backups](#backups), and [MyChart credentials](#mychart-credentials).

## Live model

The container runs the scripted fake model unless the environment says otherwise. Put the non-secret model settings in a ConfigMap and the key in the SOPS-encrypted Secret `personal-medical-agent-secrets`.

| Key | Where | Value on the home cluster |
| --- | --- | --- |
| `MODEL_MODE` | ConfigMap | `live` |
| `MODEL_BASE_URL` | ConfigMap | The serving endpoint's base URL, e.g. `http://inference.example.svc:8000/v1` |
| `MODEL_NAME` | ConfigMap | `david-birks/medgemma2-26b-a4b` |
| `MODEL_NATIVE_JSON_SCHEMA` | ConfigMap | `true` |
| `MODEL_REASONING_EFFORT` | ConfigMap | `high` |
| `MODEL_API_KEY` | Secret `personal-medical-agent-secrets` | `<api-key>` placeholder; omitted only if the endpoint is unauthenticated |
| `BACKUP_TOKEN` | Secret `personal-medical-agent-secrets` | `<random-token>` placeholder; also consumed by the backup CronJob |

```yaml
envFrom:
  - configMapRef:
      name: personal-medical-agent-model
  - secretRef:
      name: personal-medical-agent-secrets
```

Live mode has no fallback: if the endpoint is missing, down, or slow, model calls fail and everything else keeps working. `MODEL_NATIVE_JSON_SCHEMA=true` asks the endpoint for a native JSON-schema response format — set it only after the S0-A probe says the endpoint supports it. Check after every change with `uv run health-research doctor --network`, which fails the `model` check when `MODEL_NAME` is not in the endpoint's `/models` list. Full behaviour: [live-model.md](live-model.md).

## Backups

Online backups are written by the app itself and are triggered by a CronJob that POSTs `/api/v1/admin/backup` with a bearer token.

- Mount a second ReadWriteOnce volume, PVC `personal-medical-agent-backups`, at `/backups`, and set `BACKUP_DIR=/backups`. Backups then survive on a volume of their own instead of accumulating inside `/data`.
- Set `BACKUP_TOKEN` on the application from the `personal-medical-agent-secrets` Secret. The endpoint accepts that bearer token without proxy identity, so keep the Secret private and restrict cluster network access to the pod.
- Run one job nightly at 03:15 America/New_York: `schedule: "15 3 * * *"`, `timeZone: "America/New_York"`, `concurrencyPolicy: Forbid`, one curl container posting to `http://personal-medical-agent.<namespace>.svc:8765/api/v1/admin/backup` with `Authorization: Bearer $BACKUP_TOKEN`. The complete manifest is in the [backup and restore runbook](backup-restore.md#online-backup-kubernetes-cronjob).
- `BACKUP_KEEP` (default 14) prunes the oldest completed backup directories under `BACKUP_DIR`, and only after a verified run. Copy backups to separate protected storage; in-cluster copies are not an off-volume backup.
- Restore is offline: stop the application, then run `health-research restore BACKUP_PATH TARGET_DATA_DIR` into a new empty directory, review the report, and only then point `DATA_DIR` at the restored copy. Provider credentials are not part of a backup, so re-authorize MyChart afterwards. Exact procedure: [backup-restore.md](backup-restore.md).

## MyChart credentials

The production and sandbox credential pairs go in the SOPS-encrypted Secret `personal-medical-agent-fhir`, which the Deployment already references with `optional: true` — the app starts and everything except the MyChart connection works while the Secret is absent, and Settings lists the missing variables.

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: personal-medical-agent-fhir
type: Opaque
stringData:
  FHIR_CLIENT_ID: "<production-client-id>"
  FHIR_CLIENT_SECRET: "<production-client-secret>"
  FHIR_SANDBOX_CLIENT_ID: "<sandbox-client-id>"
  FHIR_SANDBOX_CLIENT_SECRET: "<sandbox-client-secret>"
```

Never commit a real value; encrypt the manifest with SOPS like the other Secrets. Registering the app and choosing between the two client IDs: [epic-sandbox.md](epic-sandbox.md).
