# Synthetic FHIR fixtures (fictional — not real patient data)

Every resource carries `meta.tag = {system: "urn:synthetic", code: "fictional"}`. The patient "Testy McFixture"
(born 1980-01-01) and provider "Dr. Fiona Fixture" are invented. Fixtures are small and deterministic.

| Path | Purpose | Acceptance tests |
|---|---|---|
| `base/bundle.json` | Collection Bundle: Patient, 3 Encounters, 11 Observations (glucose series, HbA1c, BP panel with components, string, dataAbsentReason, period, month-only date, preliminary), Conditions (active, refuted, resolved), FamilyMemberHistory, MedicationRequest (order ≠ use), MedicationStatement, Allergy, Immunization, Procedure, DiagnosticReport, 2 DocumentReferences (inline base64 notes), one unsupported `Basic`, relative / urn:uuid / dangling references | A02, A05, A11 baseline |
| `base/notes/*.txt` | Plain-text notes byte-identical to the inline attachments. Note A: cough began ~March 2021 (also negation, family history, resolved childhood asthma). Note B: cough began early 2020 (conflict). Corrected note B: ~March 2021 | §19.4 demo, A05, A10 |
| `paged/page1.json`, `page2.json`, `page2-error.json` | searchset paging with `Bundle.link[next]`; OperationOutcome for partial failure | A04 |
| `two-providers/provider-a.json`, `provider-b.json` | same `Observation/obs-1` in two namespaces | A03 |
| `corrections/bundle-v2.json` | corrected glucose value (versionId 2), entered-in-error Condition, new later Observation, note B replacement (`relatesTo: replaces`) | A10, A11 |
| `ndjson/Observation.ndjson` | NDJSON input incl. one malformed line | reader robustness |

Larger realistic longitudinal data: generate a Synthea patient locally with `scripts/generate_synthea.sh` (output under
`data/synthea/`, never committed). See `synthea/README.md`.
