# ADR-0007: Evidence-change review is blind first, then an informed reconciliation publishes

- Status: accepted
- Date: 2026-12-05
- Deciders: orchestrator
- Spec: §9.1 (objective modes/context policies), §11 (context independence), §16 (revision), A10, A23

## Context

When a source supporting an assessed personal claim is corrected, superseded, retracted or entered in error, the
claim must be re-examined. A23 requires that an *independent* review not see prior hypotheses or the
hypothesis-laden profile, so `fresh_evidence` withholds knowledge inspection and `propose_knowledge_changes`.
That left no system path from "review finished" to "claim revised": the first demo published a scripted revision
by hand, and the A10 review test could not pass.

## Decision

Two investigations, linked by parent id:

1. **Blind review** — `mode=independent_review`, `context_policy=fresh_evidence` (assessed personal claims) or
   `directed/targeted_challenge` (otherwise), enqueued once per (claim, cause event) by `EvidenceTriggers`.
   It reads primary evidence and produces an evidence-backed `ResearchResult`; it cannot see or edit the claim.
2. **Reconciliation** — when an `independent_review` completes, `research/review.py::enqueue_reconciliation`
   enqueues exactly one follow-up (dedupe `reconcile:<review_id>`), `mode=consolidation`,
   `context_policy=informed`, with the reviewed claim and the review's evidence ids. It re-reads the passages
   (fresh citation handles; the citation lock is never bypassed) and publishes a claim/argument revision — or an
   explicit confirmation — through the normal generation-checked cross-store publisher.

Both are patient-scoped and generation-tagged, so a newer import restarts them on current inputs
(stale jobs are re-queued at the new generation; see `JobQueue.bump_generation`). Neither is gated by
`auto_discovery` (that setting pauses only discovery), because correction-driven review is maintenance of
existing conclusions, not new speculative work.

## Consequences

- Independence and revisability coexist: the reviewer is blind; the reconciler is not, and the record keeps both.
- One extra model run per evidence-change review.
- Evidence: `tests/integration/test_review_reconcile.py`,
  `tests/integration/test_a10_correction_via_import.py::test_a10_review_job_records_revision`, demo step 3.
