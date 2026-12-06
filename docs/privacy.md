# Privacy Policy

Effective date: 2026-12-06

## Who we are

There is no company behind this app. **Personal Medical Agent** (Python package:
`health-research`) is open-source, self-hosted software. The person who runs the server — the
**operator** — is usually the same person whose health records it analyzes. There is no hosted
service, no user accounts, and no developer access to anyone's data.

## What data exists and where it lives

All data stays inside the operator's own data directory (`DATA_DIR`) on infrastructure they
control: a SQLite database, a knowledge graph, a content-addressed file vault, and backups (under
`<DATA_DIR>/backups` by default, or `BACKUP_DIR`). The web app binds to `127.0.0.1` by default, so it is reachable only from
the operator's machine or a private network they set up. Backups go only to operator-controlled
storage.

## Health records (MyChart connection)

Record import is optional and patient-authorized via **SMART on FHIR with read-only scopes**: the
connector requests only `launch/patient` plus per-resource read scopes (`patient/<Type>.read`, or
their SMART v2 equivalents) and rejects any write, create, update, delete, or wildcard scope. The flow uses OAuth 2.0
authorization code with **PKCE (S256)**. Tokens are stored locally as files readable only by the
server process (mode `0600` inside a `0700` directory under `<DATA_DIR>/secrets/fhir`) and are
never exposed to agent tools, model prompts, logs, or UI state. The operator can disconnect at any
time via **DELETE `/api/v1/workspaces/{workspace}/connections/{connection_id}`**, which deletes
the stored tokens and the connection record; access can also be revoked directly in MyChart.

## Language model

Research runs against a language-model endpoint the **operator configures** (`MODEL_BASE_URL`,
ADR-0002 / ADR-0010) — commonly a model they run themselves. Record content and research context
are sent to that endpoint for analysis and are subject to that endpoint's own terms. No other
cloud model is called.

## External literature search

Searching Europe PMC, PubMed, and Crossref is **off by default**. When the operator enables it,
only de-identified concept queries are sent: a privacy guard blocks queries containing names,
email addresses, phone numbers, SSN-like or MRN-like numbers, street addresses, or raw text dumps,
and reduces dates to their year.

## No tracking

No analytics, no advertising, no tracking, no third-party scripts, and no sale or sharing of
personal data. The app makes no outbound network calls except the operator-configured model
endpoint and (if explicitly enabled) the literature APIs above.

## Your rights

Because the operator *is* the data subject and controls the server, access, correction, and
deletion are performed directly by them on their own instance (disconnect routes above; backup and
data-directory deletion).

## Contact

Open an issue on the GitHub repository:
<https://github.com/dbirks/personal-medical-agent>.
