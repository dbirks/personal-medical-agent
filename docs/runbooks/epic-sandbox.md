# Connecting MyChart (Epic SMART on FHIR)

This is the full version of the setup guide shown at Settings → Record connections. It covers registering a free patient-facing app with Epic, configuring this app, connecting in the UI, testing against Epic's sandbox, and how tokens, reconnecting, and revocation work. Facts below are from Epic's documentation as of 2026-12; links are at the end.

## 1. What you need

1. This app reachable at a stable HTTPS address. Local `http://127.0.0.1:8765` works for the Epic sandbox only — never for a real health system.
2. A free account at [fhir.epic.com](https://fhir.epic.com/).
3. About 15 minutes to register the app.
4. Up to 12 hours for a health system to recognise a newly registered app (see §3).

## 2. Register the app

1. Sign up (or sign in) at [fhir.epic.com](https://fhir.epic.com/), then go to **Build Apps** → **Create**.
2. Set an app name. Do not include the word "Epic" in it.
3. Set **Application Audience** to **Patients** (patient-facing app).
4. Select the read-only **FHIR R4** APIs, within **USCDI v3**. This app imports these resource types (see `SUPPORTED_RESOURCE_TYPES` in `src/health_research/connectors/fhir/sync.py`):
   - `Patient`
   - `Observation`
   - `Condition`
   - `Encounter`
   - `MedicationRequest`
   - `MedicationStatement`
   - `MedicationDispense`
   - `Procedure`
   - `DiagnosticReport`
   - `DocumentReference`
   - `AllergyIntolerance`
   - `Immunization`
   - `FamilyMemberHistory`
   - `CarePlan`
   - `RelatedPerson`

   Request read/search only. The connector never requests a write scope and rejects one if it appears in negotiated scopes.
5. Enable **Auto-download** and **USCDI v3**.
6. Choose the **SMART version 2** scope format. The app prefers v2: it requests `patient/<Type>.rs` when the server advertises SMART v2 (`permission-v2` or `.rs` scopes) and falls back to `patient/<Type>.read` (v1) when it does not. It also requests `launch/patient`, plus `openid` and `fhirUser` when the server supports them, and `offline_access` only when you tick "Keep access so records can sync without signing in again" and a client secret is configured.
7. Add the redirect URI, exactly and case-sensitively:
   ```text
   ${PUBLIC_BASE_URL}/api/v1/connections/fhir/callback
   ```
   The Settings page shows the value derived from your configuration with a **Copy** button — copy it from there rather than typing it. `FHIR_REDIRECT_URI` overrides the derived value if you need a different registered URI.
8. Complete the **Data Use Questionnaire**. Without it, patients see a warning on the consent page.
9. Client type: a **public client with PKCE (`S256`)** works with no secret at all and is enough to connect and sync. A **confidential client** (client secret) is required if you want refresh tokens, so syncs do not need a new sign-in every hour.
10. Recommended: register two apps.
    - A dev app whose redirect URI is `http://127.0.0.1:8765/api/v1/connections/fhir/callback`, used only against the Epic sandbox. Never use it for production data.
    - The real app whose redirect URI is your HTTPS callback.
11. Tick the Terms checkbox and mark the app **Ready for Production**. After that, only redirect URIs and JWK Set URLs can be changed — everything else needs a new app record.

## 3. Client IDs

Epic gives each app two client IDs:

| Client ID | Use |
| --- | --- |
| Non-production | Epic sandbox (`https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4`) |
| Production | Real health systems / MyChart |

A new or edited client record takes 30–60 minutes to reach the sandbox, and up to 12 hours to reach health systems. Sign-in failures right after registration are usually just this delay.

## 4. Configure the app

| Environment variable | Value |
| --- | --- |
| `FHIR_CLIENT_ID` | Non-production ID for sandbox testing, production ID for real MyChart |
| `FHIR_CLIENT_SECRET` | Optional. Confidential-client secret; enables refresh tokens. On Kubernetes put it in a Secret, never commit it |
| `PUBLIC_BASE_URL` | The external origin you open the app at; the callback URL is derived from it |
| `FHIR_REDIRECT_URI` | Optional override for the derived callback URL |

On Kubernetes, put `FHIR_CLIENT_SECRET` in the SOPS-encrypted Secret described in [deploy-kubernetes.md](deploy-kubernetes.md). Restart the app after changing any of these; Settings then shows the redirect URI and stops listing what is missing.

## 5. Connect in the UI

1. Open Settings → Record connections; the **Connect your health system** section appears once `FHIR_CLIENT_ID` and a redirect URI are configured (otherwise the page shows the setup steps above).
2. Search the built-in directory. It is built from Epic's public Brands bundle ([open.epic.com/Endpoints/Brands](https://open.epic.com/Endpoints/Brands)); the app never downloads it at runtime. To refresh it:
   ```bash
   uv run python scripts/build_fhir_directory.py https://open.epic.com/Endpoints/Brands -o fixtures/directory/epic-brands.json.gz
   ```
   Or drop a newer directory file at `$DATA_DIR/directory/epic-brands.json.gz` — a copy under the data directory takes precedence over the shipped fixture. If your system is not listed, use **Enter a FHIR address manually**, or **Try the Epic sandbox (test patients)**.
3. On **Review and sign in**, check the health system name and FHIR base URL. If a confidential client is configured you can tick "Keep access so records can sync without signing in again"; otherwise the page says access lasts about an hour.
4. Click **Continue to sign in**. You land on the health system's MyChart sign-in page. Sign in and approve access. MyChart lets you choose how long the app keeps access. This app never sees your password.
5. You are redirected back to Settings. The first import starts automatically and the connection appears with status `connected`.

## 6. Sandbox test logins

Epic publishes fictional test patients for the sandbox ([Sandbox Test Data](https://fhir.epic.com/Documentation?docId=testpatients)). Use your non-production client ID and the sandbox base URL:

```text
https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4
```

Logins: `fhircamila`, `fhirderrick`, `fhirdesiree`.

password: epicepic1 (Epic's public sandbox password)

The data is invented by Epic and is not anyone's medical record. Epic can change these accounts at any time.

## 7. Access duration and reconnecting

- Access tokens last about an hour.
- Without a confidential client there is no refresh token, so every later sync needs a new sign-in. The connection then shows **needs re-auth** with a **Reconnect** button, which restarts the same authorization flow and keeps the connection and its imported data.
- With a confidential client and `offline_access`, the app refreshes tokens on its own.

## 8. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| "Something went wrong trying to authorize the client" | Redirect URI does not match a registered URI exactly (case, trailing slash), the request is missing `aud`, or your registration change has not synced yet. Copy the URI from Settings and wait 30–60 minutes (sandbox) / up to 12 hours (health system). |
| `403` / `insufficient_scope` on a resource type | That API is not enabled on the app registration, or the change has not synced. Check the app's API list and USCDI v3 selection. |
| MyChart asks which patient | Your MyChart account manages several patients (e.g. a proxy or family access). Pick the one you want to import. |
| Some results missing | Records exist at the provider but have not been released to the patient yet. The provider controls release timing. |
| Settings still lists `FHIR_CLIENT_ID` as missing | The variable is unset or empty, or you did not restart after editing `.env`. |
| Sign-in works but nothing imports | Look at the connection row for an error message, then re-run sync from Settings. |

## 9. Privacy

- Everything is read-only. The connector cannot write to your chart and never requests write scopes.
- Tokens are stored on your machine under `$DATA_DIR/secrets/fhir/` (directory `0700`, files `0600`), separate from logs, the knowledge graph, and model context.
- **Forget** deletes the stored tokens for a connection and stops future syncs; it does not revoke the grant at the provider, and it leaves already-imported records on this machine. To revoke, use MyChart → **Linked apps** / **Manage Linked Apps**.
- Re-authorizing creates a new connection; syncing into the same workspace resumes import without discarding previously downloaded evidence.

## 10. Direct API use (optional)

The UI uses these endpoints, all under `/api/v1`. They are listed for scripting; nothing here replaces the UI flow above.

| Endpoint | Behaviour |
| --- | --- |
| `GET /connections/fhir/setup` | Configuration status, derived redirect URI, sandbox base URL |
| `POST /workspaces/{workspace_id}/connections/fhir/authorize` | Body `{"fhir_base_url": "<base>", "offline_access": false}`; returns `{"authorize_url", "state"}`, `409` when `FHIR_CLIENT_ID` or the redirect URI is unset |
| `POST /workspaces/{workspace_id}/connections/{connection_id}/reauthorize` | Same as above for an existing connection |
| `GET /connections/fhir/callback` | Consumes single-use PKCE state (15-minute TTL), exchanges `code` + `code_verifier`, stores tokens, redirects to `/settings?connected=<id>` or `/settings?connection_error=<code>` |
| `GET /workspaces/{workspace_id}/connections` | Lists connections (provider host, patient id, scopes, last sync, status); never returns tokens |
| `POST /workspaces/{workspace_id}/connections/{connection_id}/sync` | Queues a read-only `fhir.sync` job, `202 Accepted` with `job_id` |
| `DELETE /workspaces/{workspace_id}/connections/{connection_id}` | Forgets local tokens and removes the connection; imported records stay |

## Sources

- [App Creation & Request Process Overview](https://fhir.epic.com/Documentation?docId=epiconfhirrequestprocess)
- [Patient-Facing Apps](https://fhir.epic.com/Documentation?docId=patientfacingfhirapps)
- [OAuth 2.0 Authorization](https://fhir.epic.com/Documentation?docId=oauth2)
- [Sandbox Test Data](https://fhir.epic.com/Documentation?docId=testpatients)
- [Troubleshooting](https://fhir.epic.com/Documentation?docId=troubleshooting_eof)
- [Epic on FHIR home](https://fhir.epic.com/) · [Health system endpoints (Brands bundle)](https://open.epic.com/Endpoints/Brands)
