# Synthetic Chronology Demonstration (§19.4)

This demonstration runs completely offline using the deterministic fake/demo model (`DemoPolicy`) and conspicuously fictional records for **Testy McFixture** (DOB `1980-01-01`) and **Dr. Fiona Fixture**. All literature artifacts used in the retraction step are explicitly labelled **TEST ARTIFACT — not a real scientific source**.

## How to run

Stop the server first, then run against a fresh or existing `DATA_DIR` via the CLI (`--reset` is the default):

```bash
uv run health-research demo --reset
```

Or via Python directly:

```bash
DATA_DIR=$(mktemp -d) uv run python -c "
from health_research.config import load_settings
from health_research.demo import run_demo
run_demo(load_settings(), reset=True)
"
```

To also exercise sandboxed Python chronology analysis (`run_python` via bubblewrap), set `ANALYSIS_EXECUTION_ENABLED=true`. When disabled, `run_python` rejects cleanly and the investigation proceeds using the primary cited notes.

## Expected Result Narrative (Step by Step)

0. **Reset (`Demo (synthetic)` workspace)**
   - If `--reset` is set, any prior `"Demo (synthetic)"` workspace is cleared across SQLite, the LadybugDB knowledge graph, and workspace analysis directories, then recreated fresh. Other personal or synthetic workspaces in the same `DATA_DIR` are never modified.
   - If `--no-reset` is set, an existing `"Demo (synthetic)"` workspace is reused (or created if absent).

1. **Import Base + Chronology Overlay**
   - Imports `fixtures/fhir/base` (namespace `demo-base`, 29 FHIR resources) and `fixtures/scenarios/chronology` (namespace `demo-chronology`, 8 FHIR resources) via `FhirImporter`.
   - The overlay supplies Note A (`chron-note-a`, cough onset in early March 2021 / `2021-03-05`), Note B (`chron-note-b`, onset recalled as after starting the medication in May 2021 / `2021-05-15`), `MedicationRequest/chron-medreq-fictionalol` (`authoredOn: 2021-04-12`), `MedicationStatement/chron-medstmt-fictionalol` (`taken: unknown`), and an Observation series (`chron-obs-1..3`).

2. **Initial Chronology Investigation**
   - Creates the investigation `"Does the documented symptom onset predate the prescription?"` and runs it to completion through `ResearchRunner` and `WorkerPool` using `DemoPolicy`.
   - The agent searches clinical events, reads Note A, Note B, and the prescription order (issuing tracked `CitationRef` handles with exact locators), optionally executes the chronology script via `run_python`, and publishes an evidence-backed `Claim` (`assessment="contested"`), supporting `Assertion`s, and a formal `Argument`.
   - Investigation outcome is `partially_answered` with an explicit information gap (`unresolved_gap_ids`) noting the conflicting onset dates (`2021-03-05`, `2021-05-15`) and unknown actual medication use, without causal language.

3. **Corrected Note B, Argument Invalidation, Blind Review, Reconciliation, and Claim Revision**
   - Imports `fixtures/scenarios/chronology/corrected` (`DocumentReference/chron-note-b` `versionId: "2"`, `relatesTo: replaces`), marking Note B v1 as `corrected` (`superseded` in graph).
   - Graph invalidation marks the dependent `Assertion`, `Argument`, and `Claim` as `stale`, and `EvidenceTriggers` queues **exactly one** `independent_review` investigation (`fresh_evidence` policy, withholding prior hypotheses/knowledge proposals).
   - When the `independent_review` completes after reading Note A and corrected Note B (`2021-03-05`), `ReviewPolicy` automatically enqueues **one** follow-on `consolidation` reconciliation investigation (`informed` policy, `dedupe_key="reconcile:<review_inv_id>"`, parent = the review investigation).
   - The reconciliation run re-reads the review's active sources (obtaining fresh citation handles), inspects the stale claim and argument, and publishes a `ClaimRevisionProposal` and `ArgumentRevisionProposal` through `propose_knowledge_changes`: the claim advances to revision 2 with `assessment="provisionally_supported"` (qualified: onset predates the `2021-04-12` order; actual medication use remains unknown), while revision 1 remains preserved in `claim_history` and the argument returns to `current`.

4. **Byte-Identical Duplicate Import**
   - Imports `fixtures/scenarios/chronology/duplicate` (`DocumentReference/chron-note-a-dup` in namespace `demo-duplicate`) containing byte-identical Note A attachment bytes.
   - `Vault` deduplicates the blob hash while `Catalog` keeps provenance separate; the claim's `independent_roots` count remains unchanged.

5. **Persistence Across Service Stop and Rebuild**
   - Stops the worker pool, enqueues a child investigation and `research.run` job, closes all services (`services.close()`), and rebuilds services from the same `DATA_DIR` (`build_services`).
   - Confirms the child job is still `queued` after restart, then starts a fresh worker pool and runs the child job to `succeeded` / `completed`.

6. **Fictional Literature Retraction (TEST ARTIFACT — not a real scientific source)**
   - Publishes a general claim backed by `fixtures/scenarios/chronology/literature/paper.json`, then records a `retracted` status event supported by `retraction.json` (both explicitly labelled `TEST ARTIFACT — not a real scientific source`).
   - `EvidenceTriggers` invalidates the claim (`EvidenceVersion` marked `ineligible`) and queues a targeted review; the review revises the claim to `inconclusive` (support withdrawn) while preserving the prior claim version and original archived paper bytes.

7. **Summary and Trace Locations**
   - Prints the final claim statement and assessment, independent root count, claim revision count, and paths for `operational.sqlite`, `knowledge.lbdb`, `vault/`, and `workspaces/`, followed by a JSON report and a command to open the UI.
