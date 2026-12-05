# Epic Sandbox & Patient-Facing SMART on FHIR Runbook

This runbook explains how the system owner registers a patient-facing SMART on FHIR application with Epic for sandbox testing (and later MyChart/provider connectivity), and how authorization, refresh tokens, revocation, and reauthorization work.

---

## 1. What is blocked until Epic registration

Until you register an app and obtain a **Non-Production Client ID** from Epic:

- **Blocked**: Live OAuth login against Epic's R4 sandbox (`https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4`) and any production Epic/MyChart organization endpoint until an owner-registered `FHIR_CLIENT_ID` and `FHIR_REDIRECT_URI` are configured. (`SmartClient` and `TokenStore` live in `src/health_research/connectors/fhir/`, HTTP endpoints in `src/health_research/api/routes_connections.py`, and the `fhir.sync` worker in `src/health_research/connectors/fhir/sync.py`.)
- **Not blocked**: Offline development, `respx`-mocked SMART/FHIR unit and integration tests, synthetic FHIR JSON/NDJSON fixture imports, and Synthea data ingestion.

Never put real patient data or real credentials into fixtures, logs, screenshots, or commits.

---

## 2. Register a patient-facing app at `fhir.epic.com`

1. Sign in to [Epic on FHIR](https://fhir.epic.com/) and open **Build Apps** -> **Create**.
2. Choose **Patients** as the **Application Audience** (patient-facing app).
3. Configure the **Redirect URI** to match the local application callback exactly:
   ```text
   http://127.0.0.1:8765/api/v1/connections/fhir/callback
   ```
   (Do not use `localhost` here if you configure `127.0.0.1` in `FHIR_REDIRECT_URI`—Epic requires an exact string match.)
4. Select **FHIR R4** read/search APIs only (never request write scopes):
   - `Patient` (`Read`, `Search`)
   - `Observation` (`Read`, `Search`)
   - `Condition` (`Read`, `Search`)
   - `Encounter` (`Read`, `Search`)
   - `MedicationRequest` (`Read`, `Search`)
   - `MedicationStatement` / `MedicationDispense` (`Read`, `Search`, if offered)
   - `Procedure` (`Read`, `Search`)
   - `DiagnosticReport` (`Read`, `Search`)
   - `DocumentReference` (`Read`, `Search`)
   - `Binary` (`Read`)
   - `AllergyIntolerance` (`Read`, `Search`)
   - `Immunization` (`Read`, `Search`)
   - `CarePlan`, `FamilyMemberHistory`, `RelatedPerson` (`Read`, `Search`, optional)
5. Save the app and note your **Non-Production Client ID**.
   - **PKCE**: This connector always uses OAuth 2.0 Authorization Code flow with **PKCE `S256`**, `state`, and `aud`.
   - **Epic Sandbox FHIR R4 base URL**:
     ```text
     https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4
     ```

---

## 3. Configure environment variables

Set these variables in your local `.env` or shell environment (never commit `.env` or secrets):

```bash
export FHIR_CLIENT_ID="your-epic-non-production-client-id"
export FHIR_REDIRECT_URI="http://127.0.0.1:8765/api/v1/connections/fhir/callback"
```

Tokens and pending PKCE authorization requests are stored locally under:

```text
<data_dir>/secrets/fhir/<connection_id>.json
<data_dir>/secrets/fhir/<state>.pending.json
```

Directory permissions are `0o700` and file permissions are `0o600`. This directory is strictly segregated from agent tools, model context, graph storage, and logs.

---

## 4. Endpoints and testing against Epic sandbox test patients

Connection endpoints (all under `/api/v1`):

- `POST /api/v1/workspaces/{workspace_id}/connections/fhir/authorize` with body `{"fhir_base_url": "<fhir_base>", "offline_access": false}` (`offline_access` is optional and defaults to `false`) → discovers SMART config and CapabilityStatement, persists single-use PKCE state, returns `{"authorize_url", "state"}` (returns `409` if `FHIR_CLIENT_ID` or `FHIR_REDIRECT_URI` is not configured).
- `GET /api/v1/connections/fhir/callback?code=...&state=...` → consumes pending state, exchanges code + `code_verifier`, stores tokens in `TokenStore`, creates the connection, and redirects to `/settings?connected=<id>` (or `/settings?connection_error=<code>` on error).
- `GET /api/v1/workspaces/{workspace_id}/connections` → lists workspace connections (provider host, patient id, scopes, last sync, status; never returns tokens).
- `POST /api/v1/workspaces/{workspace_id}/connections/{connection_id}/sync` → queues a read-only `fhir.sync` job (`202 Accepted` with `job_id`).
- `DELETE /api/v1/workspaces/{workspace_id}/connections/{connection_id}` → forgets stored tokens and removes the connection while preserving all already-imported records.

Testing steps:

1. Start the local server on `127.0.0.1:8765` and call `POST /api/v1/workspaces/{workspace_id}/connections/fhir/authorize` with Epic's R4 sandbox base URL.
2. Open the returned `authorize_url` in your browser and log in using one of Epic's official **Sandbox Test Patients** documented on `fhir.epic.com` (see Epic's *Patient-Facing Apps* and *Sandbox Test Data* documentation).
3. Approve only the requested read-only scopes for the selected test patient.
4. Epic redirects back to `http://127.0.0.1:8765/api/v1/connections/fhir/callback` with `code` and `state`; the backend validates `state` (single-use, 15-minute expiry), exchanges `code` + `code_verifier`, verifies `patient` context is present, saves tokens in `TokenStore`, and redirects to `/settings?connected=<id>`.
5. Call `POST /api/v1/workspaces/{workspace_id}/connections/{connection_id}/sync` to queue a read-only sync into the workspace under the provider host namespace.

---

## 5. Refresh token caveats

- **Public vs. confidential clients**: Standalone patient-facing public clients typically receive short-lived access tokens **without** a refresh token (or with limited lifetime).
- **Confidential client requirement**: In Epic, `offline_access` / refresh tokens generally require a **confidential client** configuration (with a server-side client secret or asymmetric client assertion) and must be permitted for the app and target organization.
- **No assumed perpetual unattended access**: Epic automatic distribution and refresh eligibility depend on Epic's app-review / organization policies. The connector requests `offline_access` only when `offline_access: true` is supplied to the authorize endpoint and discovery permits it; the API does not configure confidential-client credentials; when a token expires without refresh support, the user simply re-authorizes via the browser.

---

## 6. Revocation and reauthorization

- **Local disconnect**: Deleting a FHIR connection deletes its stored tokens from `<data_dir>/secrets/fhir/<connection_id>.json` and prevents future syncs using that connection; it does not call the provider to revoke the grant. **Disconnecting does not delete local downloaded records or research**; deleting local workspace data is a separate, explicit operation.
- **Reauthorization preserves local data**: Authorizing again creates a new connection and token set; syncing it into the same workspace and provider host namespace resumes importing without discarding or overwriting previously downloaded FHIR evidence versions, timelines, or research claims.
