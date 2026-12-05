# Test fixtures overview

Clinical fixtures in this tree are **synthetic** and contain no real patient data. Recorded literature responses contain public bibliographic data.

## Rules

- **Synthetic only.** Clinical fixtures are hand-authored or locally generated; nothing is imported from real patient records.
- **Conspicuously fictional identities.** Patient **Testy McFixture** (DOB `1980-01-01`) and provider **Dr. Fiona Fixture**
  appear throughout; drugs are invented (e.g. "Fictionalol").
- **`fictional` meta tag.** Core and chronology FHIR entries carry a `meta.tag` with `{"system": "urn:synthetic", "code": "fictional"}`; bundle wrappers and some Synthea-shaped entries do not
  (see `fixtures/fhir/README.md` and `fixtures/scenarios/chronology/README.md`).
- **Literature fixtures are labelled.** Fictional publications are marked **FICTIONAL TEST ARTIFACT**; the chronology paper and retraction use
  **"TEST ARTIFACT — not a real scientific source"**.
- **Recorded API fixtures contain no patient data.** `fixtures/literature/recorded/` holds redacted public API
  responses (PubMed / Europe PMC / Crossref) used only to replay provider parsing offline — bibliographic metadata,
  no clinical or personal data.
- **Synthea output is never committed.** Larger realistic longitudinal bundles are generated locally into
  `data/synthea/` (gitignored, see `.gitignore` line `data/`) via `scripts/generate_synthea.sh`; see
  `fixtures/fhir/synthea/README.md` and the spike writeup `docs/spikes/s0e-synthea.md`.

## Directories

| Path | Contents | Used by |
|---|---|---|
| `fhir/` | Core synthetic FHIR R4 import fixtures; details in [`fhir/README.md`](fhir/README.md) | see rows below |
| `fhir/base/` | Collection `bundle.json` (Patient, Encounters, Observations, Conditions, MedicationRequest/Statement, Allergy, Immunization, Procedure, DiagnosticReport, DocumentReferences, unsupported `Basic`, odd references) + `notes/*.txt` plaintext notes (incl. corrected note B) | `tests/unit/test_fhir_reader.py`, `tests/integration/test_fhir_import.py`, `tests/integration/test_a10_correction_via_import.py`, `tests/integration/test_review_reconcile.py`, `tests/unit/test_api_security.py` (negative path probe), demo step 1 via `src/health_research/demo.py` (`demo-base` namespace), `tests/integration/test_demo_scenario.py` |
| `fhir/paged/` | searchset paging `page1.json` / `page2.json` + `page2-error.json` (OperationOutcome partial failure) — A04 | `tests/unit/test_fhir_reader.py`, `tests/integration/test_fhir_import.py` |
| `fhir/two-providers/` | `provider-a.json` / `provider-b.json`: same `Observation/obs-1` in two namespaces — A03 | `tests/unit/test_fhir_reader.py`, `tests/integration/test_fhir_import.py` |
| `fhir/corrections/` | `bundle-v2.json`: corrected glucose (versionId 2), entered-in-error Condition, later Observation, note-B replacement (`relatesTo: replaces`) — A10/A11 | `tests/unit/test_fhir_reader.py`, `tests/integration/test_fhir_import.py`, `tests/integration/test_a10_correction_via_import.py`, `tests/integration/test_review_reconcile.py` |
| `fhir/ndjson/` | `Observation.ndjson` incl. one malformed line (reader robustness) | `tests/unit/test_fhir_reader.py` |
| `fhir/synthea-shape/` | Small hand-authored bundle shaped like Synthea output (import contract without Docker) | `tests/integration/test_synthea_shape_import.py` |
| `fhir/synthea/` | Docs only (`README.md`): how to run `scripts/generate_synthea.sh` locally; output goes to gitignored `data/synthea/`, never committed | referenced by [`docs/spikes/s0e-synthea.md`](../docs/spikes/s0e-synthea.md) |
| `literature/fictional/` | `paper1.json`–`paper3.json`: fictional publication records (incl. a retraction status) for `FixtureProvider` | `tests/unit/test_literature_providers.py`, `tests/unit/test_literature_service.py`, `tests/integration/test_revision_workflows.py`, `tests/integration/test_a12_new_paper.py` |
| `literature/recorded/` | Redacted public API responses: `pubmed_search.json`, `pubmed_summary.json`, `pubmed_fetch.xml`, `europepmc_search.json`, `europepmc_fulltext.xml`, `crossref_normal.json`, `crossref_retracted.json` — **no patient data** | `tests/unit/test_literature_providers.py` |
| `scenarios/chronology/` | §19.4 demo scenario; details in [`scenarios/chronology/README.md`](scenarios/chronology/README.md): `bundle.json` (Note A/B onset conflict, Fictionalol order/statement, cough severity Observations) | demo step 1 (`demo-chronology`) via `src/health_research/demo.py`, `tests/integration/test_demo_scenario.py` |
| `scenarios/chronology/corrected/` | Replacement Note B (`versionId: "2"`, `relatesTo: replaces`) resolving onset to March 2021 | demo (`demo-chronology` correction import), `tests/integration/test_demo_scenario.py` |
| `scenarios/chronology/duplicate/` | Byte-identical Note A under a new resource ID for a separate namespace | demo step 4 (`demo-duplicate`), `tests/integration/test_demo_scenario.py` |
| `scenarios/chronology/literature/` | `paper.json` + `retraction.json`, both labelled TEST ARTIFACT | demo literature steps, `tests/integration/test_demo_scenario.py` |

## Related docs

- [`fixtures/fhir/README.md`](fhir/README.md) — per-file map of the core FHIR fixtures and their acceptance tests
- [`fixtures/fhir/synthea/README.md`](fhir/synthea/README.md) and [`docs/spikes/s0e-synthea.md`](../docs/spikes/s0e-synthea.md) — local Synthea generation (output under gitignored `data/synthea/`, never committed)
- [`fixtures/scenarios/chronology/README.md`](scenarios/chronology/README.md) — chronology demo scenario (§19.4)
