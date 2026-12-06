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
| `FHIR_CLIENT_ID` | SMART on FHIR registered client ID |
| `FHIR_CLIENT_SECRET` | Optional confidential-client secret; put it in a Kubernetes Secret. Confidential clients can receive refresh tokens. |
| `FHIR_REDIRECT_URI` | Optional callback override |
| `MODEL_*` | Model configuration; fake mode is the default |

Register `${PUBLIC_BASE_URL}/api/v1/connections/fhir/callback` exactly with the FHIR provider unless using an explicit registered `FHIR_REDIRECT_URI` override. Run `health-research backup` to write backups to `/data/backups`; copy and protect backups outside the volume.

## Nightly online backups

Configure `BACKUP_TOKEN` from a Kubernetes Secret and deploy the CronJob in the [backup and restore runbook](backup-restore.md#online-backup-kubernetes-cronjob). `BACKUP_KEEP` controls retention on the data volume; copy backups to separate protected storage. For recovery, stop the application and follow the runbook's offline restore procedure into a new empty data directory.
