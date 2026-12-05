# Spike S0-E: End-to-End Import of Real Synthea R4 Output

Date: 2026-12-05

## Synthea Generator & Inputs

- **Generator**: `scripts/generate_synthea.sh 1 42` (`-p 1 -s 42`, R4 FHIR exporter enabled, hospital/practitioner export disabled).
- **JAR**: `data/synthea/synthea-with-dependencies.jar` (188 MiB, `Build-Version: 0857400`, `Build-Timestamp: 2026-11-25T14:31:17.679+0000`, `hapi-fhir-structures-r4 6.1.0`).
- **Bundles** (in gitignored `data/synthea/output/fhir/`):
  1. `Corie618_Sofia418_Harber290_ba419d35-0dfe-8af7-347c-eebf02485a56.json` (5.33 MiB / 5.4M, 1,837 resources)
  2. `Luanna919_Norman647_Casper496_4045b7b1-d3b5-1b4a-d68d-c2a6f6f31e53.json` (5.10 MiB / 5.2M, 1,398 resources)
  3. `Vonda514_Williemae619_Grimes165_d2a25b4b-3304-f139-6275-a56cab4720a3.json` (16.23 MiB / 17M, 5,910 resources)

## Commands Run

For each patient bundle into a fresh `DATA_DIR`:

```bash
DATA_DIR="$TMP_DIR" uv run health-research import-fhir "$BUNDLE" --namespace synthea
# Idempotency check (same DATA_DIR):
DATA_DIR="$TMP_DIR" uv run health-research import-fhir "$BUNDLE" --namespace synthea
```

For the 17 MB patient (`Vonda514`):

```bash
DATA_DIR="$TMP_DIR" RUN_WORKERS=false uv run health-research serve --port "$PORT"
```

## Per-Patient Resource Counts, Coverage, Time & Peak RSS

Peak RSS was measured per child invocation via `os.wait4(..., 0)` (`ru_maxrss`). All imports completed with `status: completed` and peak RSS well under the 2 GB ceiling.

| Patient Bundle | File Size | Total Resources | 1st Import Time | 1st Peak RSS | Re-import Time | Re-import Peak RSS | Re-import New / Reused |
|---|---|---|---|---|---|---|---|
| `Corie618_...json` | 5.33 MiB | 1,837 | 2.09 s | 164.80 MB | 0.89 s | 162.11 MB | 0 / 1,837 |
| `Luanna919_...json` | 5.10 MiB | 1,398 | 1.87 s | 162.21 MB | 0.83 s | 159.78 MB | 0 / 1,398 |
| `Vonda514_...json` | 16.23 MiB | 5,910 | 7.11 s | 242.51 MB | 1.79 s | 240.02 MB | 0 / 5,910 |

### Resource Counts & Coverage Statuses

Every import recorded 19 resource types, with 10 normalized/supported types (`complete`) and 9 archived-only types (`unsupported`):

| Resource Type | Coverage Status | Corie618 | Luanna919 | Vonda514 |
|---|---|---|---|---|
| `CarePlan` | `complete` | 9 | 6 | 6 |
| `Condition` | `complete` | 44 | 57 | 128 |
| `DiagnosticReport` | `complete` | 193 | 156 | 452 |
| `DocumentReference` | `complete` | 62 | 110 | 153 |
| `Encounter` | `complete` | 62 | 110 | 153 |
| `Immunization` | `complete` | 9 | 11 | 13 |
| `MedicationRequest` | `complete` | 66 | 15 | 437 |
| `Observation` | `complete` | 823 | 302 | 2,844 |
| `Patient` | `complete` | 1 | 1 | 1 |
| `Procedure` | `complete` | 220 | 304 | 434 |
| `CareTeam` | `unsupported` | 9 | 6 | 6 |
| `Claim` | `unsupported` | 128 | 125 | 590 |
| `Device` | `unsupported` | 7 | 9 | 18 |
| `ExplanationOfBenefit` | `unsupported` | 128 | 125 | 590 |
| `ImagingStudy` | `unsupported` | 11 | 5 | 13 |
| `Medication` | `unsupported` | 23 | 5 | 8 |
| `MedicationAdministration` | `unsupported` | 23 | 5 | 8 |
| `Provenance` | `unsupported` | 1 | 1 | 1 |
| `SupplyDelivery` | `unsupported` | 18 | 45 | 55 |

### Normalized Output Verification

- **Observations**:
  - `Corie618`: 1,054 rows (`219` `codeableconcept`, `824` `quantity`, `11` `string`); 253 component rows; 0 NULL codes/displays.
  - `Luanna919`: 576 rows (`255` `codeableconcept`, `307` `quantity`, `14` `string`); 301 component rows; 0 NULL codes/displays.
  - `Vonda514`: 3,916 rows (`1,818` `codeableconcept`, `2,047` `quantity`, `51` `string`); 1,175 component rows; 0 NULL codes/displays.
- **Clinical Events**:
  - `Corie618`: 625 rows; `Luanna919`: 769 rows; `Vonda514`: 1,776 rows; 0 NULL codes/displays across all kinds.
- **Documents** (`DocumentReference` base64 clinical notes):
  - `Corie618`: 62/62 `extraction_status='ok'`, `text_blob_sha256` populated.
  - `Luanna919`: 110/110 `extraction_status='ok'`, `text_blob_sha256` populated.
  - `Vonda514`: 153/153 `extraction_status='ok'`, `text_blob_sha256` populated.
- **Idempotency**: Re-importing each bundle yielded `new_versions: 0`, `reused_versions == total_resources`, and identical `new_version` / `reused` acquisition receipt counts (1,838 / 1,399 / 5,911 including the parent bundle source).

## Issues Found & Fixes

1. **`DocumentReference` `contentType` parameters (`text/plain; charset=utf-8`)**:
   - *Issue*: `FhirImporter._document` checked `media in ("text/plain", "text/html")` verbatim, so all Synthea notes (`text/plain; charset=utf-8`) were marked `extraction_status = 'unsupported'` with `text_blob_sha256 = NULL`. Additionally, Synthea omits `DocumentReference.description` (using `type` instead).
   - *Fix*: Added `_parse_media_type` in `src/health_research/connectors/fhir/importer.py` to strip media-type parameters and extract `charset`, and fell back to `coding(resource.get("type"))[2]` for `documents.title`.
2. **`Encounter.type` list, `CarePlan.category`, and `MedicationRequest.medicationReference`**:
   - *Issue*: `Encounter.type` is a JSON list in FHIR R4, causing `coding()` to return `(None, None, None)` for every Synthea encounter. `CarePlan` uses `category` (`assess-plan` + SNOMED plan concept) and `activity[].detail.code` rather than `code`, and `MedicationRequest` occasionally uses `medicationReference` to a `Medication` resource in the same bundle, leaving `code`/`display` as `NULL` in `clinical_events`. `DocumentReference` encounter timestamps live in `context.period`.
   - *Fix*: Updated `coding()` in `src/health_research/connectors/fhir/normalize.py` to accept `list` inputs, added `CarePlan` category/activity extraction, `DocumentReference.context.period` effective date extraction, and optional `resolve_resource` lookup for `MedicationRequest.medicationReference` wired in `FhirImporter`.
3. **Import $O(N^2)$ reference scan & redundant re-import I/O**:
   - *Issue*: `FhirImporter._run_import` scanned `all_resources` linearly for every reference in every resource and serialized canonical JSON twice in `reader._raw_resource` (`Vonda514` baseline: 17.51 s). Re-importing also rewrote and `fsync`ed every resource blob before checking `resource_versions`.
   - *Fix*: Replaced the linear scan with `known_keys` / `prior_index` $O(1)$ lookups, preloaded `resource_index` for `(workspace_id, namespace)`, avoided double canonical JSON serialization in `reader.py`, streamed `import_path` file reads, and reused verified existing blobs on idempotent re-import (`Vonda514` dropped to 7.11 s first import, 1.79 s re-import).
4. **Timeline API pagination & indexes**:
   - *Issue*: `/api/v1/workspaces/{w}/timeline` did not expose `obs_cursor`, `event_cursor`, or `limit` query parameters, and `normalized_observations` / `clinical_events` lacked `(workspace_id, superseded, id)` covering indexes.
   - *Fix*: Added `obs_cursor`, `event_cursor`, and `limit` (`1..500`, default `100`) to `src/health_research/api/routes_records.py` and created `src/health_research/operational/migrations/0010_fhir_timeline_indexes.sql`.

## Timeline API & Screenshot Verification (17 MB Patient)

- **Endpoint latency**: `GET /api/v1/workspaces/ws_01M92R7W8XKQ3RY4MD4J4NP0MG/timeline` returned `200` in **0.1521 s** (`obs: 100`, `events: 100`, `obs_next` & `event_next` cursors populated). A paginated page-2 request with `obs_cursor`, `event_cursor`, and `limit=25` returned `200` with 25 disjoint observations and 25 events.
- **Playwright screenshot** (full-viewport Chromium at `http://127.0.0.1:<port>/timeline`):
  - Renders the `SYNTHETIC WORKSPACE — fictional data for development and demonstration` banner, left navigation (`Timeline` active), `synthea` coverage card with all 19 resource types (`Complete` green pills for the 10 supported types and `Archived, not normalized` neutral pills with exact counts for the 9 unsupported types), search/date/kind filters, and `Observations 100` / `Events 100` tabs.
