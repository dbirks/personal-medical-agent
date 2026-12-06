# Connecting MyChart (Epic SMART on FHIR)

This is the full version of the setup guide shown at Settings → Record connections. It covers registering a free patient-facing app with Epic, configuring this app, connecting in the UI, testing against Epic's sandbox, and how tokens, reconnecting, and revocation work. Facts below are from Epic's documentation and from the live registration form as checked on 2026-12-06; links are at the end.

## 1. What you need

1. This app reachable at a stable HTTPS address. Local `http://127.0.0.1:8765` works for the Epic sandbox only — never for a real health system.
2. A free account at [fhir.epic.com](https://fhir.epic.com/).
3. About 15 minutes to register the app.
4. Up to 12 hours for a health system to recognise a newly registered app (see §3).

## 2. Register the app

Sign up (or sign in) at [fhir.epic.com](https://fhir.epic.com/), then go to **Build Apps** → **Create**. Work through the form top to bottom. The labels below are the labels on the form, as seen on 2026-12-06.

### Application Name

Any name you will recognise later. Do not include the word "Epic".

### Application Audience

**Patients**. This is a patient-facing app that reads one patient's own record.

### Incoming APIs

Epic shows one long, searchable list. Every resource appears several times: once per FHIR version, and once per category. Use the search box, type a resource name, and tick only the entries that end in **(R4)**. Skip the DSTU2 and STU3 variants. Tick **Read** and **Search** only — skip `Patient.$match`, `$summary`, and anything Create or Update. The connector is read-only and rejects a write scope if one ever shows up in the granted scopes.

Where a resource is offered in categories (Observation, Condition), tick **every R4 category variant** you are offered. If you tick only one, the server returns `insufficient_scope` for the rest of that resource.

| Resource | What to tick |
| --- | --- |
| `Patient` | `Patient.Read (R4)`, `Patient.Search (R4)` |
| `Observation` | `Observation.Read (R4)`, `Observation.Search (R4)`, and every R4 category variant: Labs, Vital Signs, Social History, Smoking History, Core Characteristics |
| `Condition` | `Condition.Read (R4)`, `Condition.Search (R4)`, and every R4 category variant: Problems, Encounter Diagnosis, Health Concerns, Medical History |
| `Encounter` | Read and Search (R4) |
| `MedicationRequest` | Read and Search (R4) |
| `MedicationStatement` | Read and Search (R4) |
| `MedicationDispense` | Read and Search (R4) |
| `Procedure` | Read and Search (R4) |
| `DiagnosticReport` | Read and Search (R4) |
| `AllergyIntolerance` | Read and Search (R4) |
| `Immunization` | Read and Search (R4) |
| `FamilyMemberHistory` | Read and Search (R4) |
| `CarePlan` | Read and Search (R4) |
| `RelatedPerson` | Read and Search (R4) |
| `DocumentReference` | `DocumentReference.Read (Clinical Notes)`, `DocumentReference.Search (Clinical Notes)` |
| `Binary` | `Binary.Read (Clinical Notes)` — the note text behind a `DocumentReference` attachment |
| `Practitioner` | `Practitioner.Read (R4)` |
| `Organization` | `Organization.Read (R4)` |

`DocumentReference` and `Binary` are labelled by category (Clinical Notes) rather than by version; tick them anyway — clinical notes are empty without them. The list above matches `SUPPORTED_RESOURCE_TYPES` in `src/health_research/connectors/fhir/sync.py`; if that constant grows, tick the new resource here too.

### Public Documentation URL

Optional. Your GitHub repository URL is fine.

### Automatic Client Distribution

Choose the **USCDI** option rather than **None**. With USCDI, health systems receive your client ID automatically. With None, a health system may have to activate your app by hand before its MyChart will let you sign in.

### Redirect URI (and Endpoint URI, if the form shows one)

Paste the callback URL from the Settings page — copy it, do not retype it. It is

```text
${PUBLIC_BASE_URL}/api/v1/connections/fhir/callback
```

Match it exactly, including case and the absence of a trailing slash. `FHIR_REDIRECT_URI` overrides the derived value if you must register something different. If the form shows an **Endpoint URI** field as well, give it the same URL.

### Client type and token questions

| Form question | Answer | Why |
| --- | --- | --- |
| Is Confidential Client | Yes | You want a client secret, so the app can renew access without a new sign-in |
| Requires persistent access | Yes | Access tokens last about 60 minutes |
| Uses rotating refresh tokens / discard the exchanged refresh token | Yes | The app saves the new refresh token that comes back on every refresh (`SmartClient.refresh` uses the returned `refresh_token`) |
| Can the app have indefinite access | Leave as offered | The option is often greyed out, and that is fine: the patient picks the access duration on the MyChart consent page, and Settings shows **Reconnect** when it expires |

The app still uses authorization code + PKCE (`S256`); the secret only buys you refresh tokens.

### JWK Set URLs

Leave **Non-production JWK Set URL** and **Production JWK Set URL** blank. They are for apps that authenticate with signed JWTs. This app uses a client secret.

### Client secrets

Press **Generate** next to the sandbox client secret and the production client secret. Each secret is displayed once. Save each in your password manager immediately and configure the corresponding variable below.

### SMART on FHIR version / SMART scope version

These may sit near the bottom of the form, or appear only after you have selected APIs. Choose **R4** and **SMART v2** if offered. If the form does not ask, nothing is lost: the app negotiates from the server's discovery document and falls back to v1 scopes on its own (`patient/<Type>.rs`, else `patient/<Type>.read`). It also requests `launch/patient`, plus `openid` and `fhirUser` when supported, and `offline_access` only when you tick "Keep access so records can sync without signing in again" and a client secret is configured.

### Data Use Questionnaire, Terms, Ready for Production

Complete the **Data Use Questionnaire**; without it patients see a warning on the consent page. Tick the Terms checkbox and mark the app **Ready for Production**. After that, only redirect URIs and JWK Set URLs can be changed — anything else needs a new app record.

### Two registrations (recommended)

- A dev app whose redirect URI is `http://127.0.0.1:8765/api/v1/connections/fhir/callback`, used only against the Epic sandbox. Never point it at real data.
- The real app whose redirect URI is your HTTPS callback.
## 3. Client IDs

Epic gives each app two client IDs:

| Client ID | Use |
| --- | --- |
| Non-production | Epic sandbox (`https://fhir.epic.com/interconnect-fhir-oauth/api/FHIR/R4`) |
| Production | Real health systems / MyChart |

A new or edited client record takes 30–60 minutes to reach the sandbox, and up to 12 hours to reach health systems. Sign-in failures right after registration are usually just this delay.

## 4. Configure the app

Configure both pairs to use the Epic sandbox and real health systems without changing settings. If the sandbox ID is unset, the app uses the production pair for the sandbox as well, preserving existing single-ID setups.

| Environment variable | Value |
| --- | --- |
| `FHIR_CLIENT_ID` | Production ID for real MyChart |
| `FHIR_CLIENT_SECRET` | Optional production confidential-client secret; enables refresh tokens |
| `FHIR_SANDBOX_CLIENT_ID` | Non-production ID for the Epic sandbox |
| `FHIR_SANDBOX_CLIENT_SECRET` | Optional sandbox confidential-client secret; enables refresh tokens |
| `PUBLIC_BASE_URL` | The external origin you open the app at; the callback URL is derived from it |
| `FHIR_REDIRECT_URI` | Optional override for the derived callback URL |

Restart the app after changing any of these; Settings then shows the redirect URI and stops listing what is missing.

On the home Kubernetes cluster, all four credential variables live in the SOPS-encrypted Secret `personal-medical-agent-fhir`, which the Deployment already consumes optionally; never commit real credentials. See [deploy-kubernetes.md](deploy-kubernetes.md#mychart-credentials).

## 5. Connect in the UI

1. Open Settings → Record connections; the **Connect your health system** section appears once either client ID and a redirect URI are configured (otherwise the page shows the setup steps above).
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
| `403` / `insufficient_scope` on a resource type | That API is not enabled on the app registration, a category variant of it is missing, or the change has not synced. Re-open the app's **Incoming APIs** list and check the (R4) Read and Search entries for that resource (see §2). |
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

## Appendix: end-to-end test without Epic (SMART Health IT sandbox)

To check the whole flow before Epic credentials exist, use the public SMART Health IT launcher, which accepts any
client ID and serves only synthetic patients. Set `FHIR_CLIENT_ID` to any placeholder. Create a **personal**
workspace for the test (never your real one). In Settings choose **Enter a FHIR address manually** and use
`https://launch.smarthealthit.org/v/r4/sim/e30/fhir`. The bare `/v/r4/fhir` base fails with "Invalid launch options",
because the launcher reads its options from the `sim/<base64 JSON>` path segment (`e30` is `{}`). Log in as any
practitioner and pick a patient; the app returns to Settings and imports automatically. Verified on the home cluster
2026-12-06. Replace the placeholder with the Epic IDs afterwards.
