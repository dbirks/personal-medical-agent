# Chronology synthetic demonstration fixtures (§19.4)

**TEST ARTIFACT — synthetic fictional data only; not real clinical care or real scientific sources.**

All FHIR resources carry `meta.tag = {"system": "urn:synthetic", "code": "fictional"}` and belong to fictional patient **Testy McFixture** (DOB `1980-01-01`) and fictional provider **Dr. Fiona Fixture**.

- `bundle.json` — Chronology overlay:
  - `DocumentReference/chron-note-a`: Note A documenting symptom onset in early March 2021 (`2021-03-05`).
  - `DocumentReference/chron-note-b`: Note B documenting symptom onset after starting the medication in May 2021 (`2021-05-15`).
  - `MedicationRequest/chron-medreq-fictionalol`: Fictionalol order with `authoredOn = 2021-04-12` (actual use unknown).
  - `MedicationStatement/chron-medstmt-fictionalol`: Explicit unknown actual medication use.
  - `Observation/chron-obs-1..3`: Fictional cough severity observation series across 2021-03-10, 2021-04-20, 2021-05-25.
- `corrected/bundle.json` — Replacement for `DocumentReference/chron-note-b` (`versionId: "2"`, `relatesTo: replaces`) resolving symptom onset to early March 2021 (`2021-03-05`).
- `duplicate/bundle.json` — Byte-identical copy of Note A under a distinct resource ID (`DocumentReference/chron-note-a-dup`) for import into a separate namespace.
- `literature/paper.json` and `literature/retraction.json` — Fictional publication and retraction notice explicitly labelled **TEST ARTIFACT — not a real scientific source**.
