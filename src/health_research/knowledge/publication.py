"""Cross-store publication coordinator (spec §8.6, spike S0-D).

Publishes knowledge changesets across the operational SQLite store and the
epistemic LadybugDB graph idempotently. The graph's ``PublicationReceipt`` node
is the authoritative witness that a given operation committed to the graph;
``reconcile_pending`` treats it that way and finalizes the operational side
exactly once after a crash at any boundary.

Protocol (per spec §8.6)::

    SQLite tx:    create intent (pending, digest, expected_generation, payload)
    guard:        verify patient_generation; if changed -> reject (stale_input)
    graph tx:     apply changes + insert receipt (operation_id, digest)   [knowledge.commit]
    SQLite tx:    mark applied + result; outbox rows; enqueue jobs; publish event
    release guard

Only short transactions run under the guard; no model/network/``await`` is ever
performed inside it.

Generation-bump coordination: the importer MUST call
``jobs.JobQueue.bump_generation`` under ``with coordinator.guard:`` so that a
generation change is serialized against the generation check + graph commit that
``publish`` performs. Otherwise a bump could slip in between the check and the
commit and a stale changeset would be published as current.

This is not a distributed transaction; the outbox + receipt reconciliation is
the recovery mechanism.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from typing import Protocol, Self

from pydantic import Field

from health_research.domain.common import Strict
from health_research.domain.knowledge import (
    ChangesetResult,
    ChangesetStatus,
    FieldError,
    KnowledgeChangeset,
)
from health_research.ids import canonical_hash, new_id, utcnow_iso
from health_research.knowledge.graph_db import GraphDB
from health_research.operational.db import Database
from health_research.operational.events import EventBus
from health_research.operational.jobs import JobQueue

_PUBLISHED_EVENT = "knowledge.published"


class KnowledgeCommitter(Protocol):
    """Anything that can durably commit a changeset to the graph (spec §8.6).

    The real implementation is ``knowledge.service.KnowledgeService.commit``;
    tests inject a minimal fake. Idempotency by ``operation_id`` is required so
    a reconciled re-run never writes the graph twice.
    """

    def commit(
        self,
        changeset: KnowledgeChangeset,
        *,
        current_generation: int,
        author: str,
    ) -> ChangesetResult: ...


class CommitGuard:
    """Process-wide lock serializing graph commits against generation bumps.

    Held by ``PublicationCoordinator`` across the generation check, the graph
    commit, and the SQLite finalization. ``JobQueue.bump_generation`` must also
    be invoked while holding a ``CommitGuard`` (see module docstring).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def __enter__(self) -> Self:
        self._lock.acquire()
        return self

    def __exit__(self, *exc: object) -> bool:
        self._lock.release()
        return False


class ReconcileReport(Strict):
    """Counts and integrity errors from one startup reconciliation pass."""

    total_pending: int = 0
    finalized: int = 0
    rerun: int = 0
    rejected: int = 0
    quarantined: int = 0
    integrity_errors: list[str] = Field(default_factory=list)


def _digest(changeset: KnowledgeChangeset) -> str:
    return canonical_hash(changeset.payload.model_dump(mode="json"))


def _payload_blob(changeset: KnowledgeChangeset, affected_jobs: Sequence[dict]) -> str:
    return json.dumps(
        {
            "changeset": changeset.model_dump(mode="json"),
            "affected_jobs": [dict(job) for job in affected_jobs],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _changeset_from_blob(payload_json: str) -> KnowledgeChangeset:
    data = json.loads(payload_json)
    return KnowledgeChangeset.model_validate(data["changeset"])


def _affected_from_blob(payload_json: str) -> list[dict]:
    data = json.loads(payload_json)
    return list(data.get("affected_jobs", []))


class PublicationCoordinator:
    """Idempotent cross-store publisher for knowledge changesets (spec §8.6)."""

    def __init__(
        self,
        db: Database,
        graph: GraphDB,
        knowledge: KnowledgeCommitter,
        guard: CommitGuard,
        events: EventBus | None = None,
        crash_hook: Callable[[str], None] | None = None,
    ) -> None:
        self._db = db
        self._graph = graph
        self._knowledge = knowledge
        self.guard = guard
        self._events = events
        self._crash_hook = crash_hook
        self._jobs = JobQueue(db)

    # -- receipt lookup (spec §8.6: the graph receipt is authoritative) ------

    def receipt(self, operation_id: str) -> dict | None:
        """Return the graph ``PublicationReceipt`` for an operation, or ``None``."""
        rows = self._graph.read(
            "MATCH (r:PublicationReceipt {operation_id: $id})"
            " RETURN r.operation_id AS operation_id, r.digest AS digest,"
            " r.workspace_id AS workspace_id, r.revision_id AS revision_id,"
            " r.created_at AS created_at",
            {"id": operation_id},
        )
        if not rows:
            return None
        return dict(rows[0])

    # -- publish -------------------------------------------------------------

    def publish(
        self,
        changeset: KnowledgeChangeset,
        *,
        author: str,
        affected_jobs: Sequence[dict] = (),
    ) -> ChangesetResult:
        """Publish one changeset idempotently; returns the (possibly stored) result."""
        op_id = changeset.operation_id
        digest = _digest(changeset)
        affected = [dict(job) for job in affected_jobs]

        with self._db.tx() as conn:
            existing = conn.execute(
                "SELECT status FROM publication_intents WHERE operation_id = ?", (op_id,)
            ).fetchone()
            if existing is None:
                now = utcnow_iso()
                conn.execute(
                    "INSERT INTO publication_intents"
                    " (operation_id, workspace_id, investigation_id, job_id, digest,"
                    "  expected_generation, payload_json, status, created_at, updated_at)"
                    " VALUES (?, ?, ?, NULL, ?, ?, ?, 'pending', ?, ?)",
                    (
                        op_id,
                        changeset.workspace_id,
                        changeset.investigation_id,
                        digest,
                        int(changeset.expected_patient_generation),
                        _payload_blob(changeset, affected),
                        now,
                        now,
                    ),
                )

        row = self._db.query_one(
            "SELECT * FROM publication_intents WHERE operation_id = ?", (op_id,)
        )
        assert row is not None
        status = str(row["status"])
        if status in ("applied", "rejected", "quarantined"):
            return ChangesetResult.model_validate_json(str(row["result_json"]))

        # New or pending: reconcile (finalizes from receipt, or re-runs, or rejects).
        return self._reconcile_intent(
            row, changeset=changeset, author=author, affected_jobs=affected
        )

    # -- startup reconciliation (call BEFORE accepting writes) --------------

    def reconcile_pending(self) -> ReconcileReport:
        """Reconcile every pending intent and flag integrity errors. Spec §8.6."""
        report = ReconcileReport()
        pending = self._db.query("SELECT * FROM publication_intents WHERE status = 'pending'")
        report.total_pending = len(pending)
        for row in pending:
            changeset = _changeset_from_blob(str(row["payload_json"]))
            affected = _affected_from_blob(str(row["payload_json"]))
            self._reconcile_intent(row, changeset=changeset, author="", affected_jobs=affected, report=report)

        for row in self._db.query("SELECT * FROM publication_intents WHERE status = 'applied'"):
            if self.receipt(str(row["operation_id"])) is None:
                report.integrity_errors.append(
                    f"applied intent {row['operation_id']} has no graph receipt (integrity error; not auto-fixed)"
                )
        return report

    # -- internals -----------------------------------------------------------

    def _reconcile_intent(
        self,
        row,
        *,
        changeset: KnowledgeChangeset,
        author: str,
        affected_jobs: list[dict],
        report: ReconcileReport | None = None,
    ) -> ChangesetResult:
        op_id = str(row["operation_id"])
        receipt = self.receipt(op_id)
        if receipt is not None:
            if receipt.get("digest") != row["digest"]:
                self._quarantine(op_id, "integrity: receipt digest mismatch")
                if report is not None:
                    report.quarantined += 1
                return _invalid(op_id, "digest", "integrity", "receipt digest mismatch")
            result = self._finalize(op_id, changeset, receipt, affected_jobs)
            if report is not None:
                report.finalized += 1
            return result

        # Receipt absent: re-validate generation/versions and (re)run, or reject.
        result = self._execute(changeset, author=author, affected_jobs=affected_jobs)
        if report is not None:
            if result.status == ChangesetStatus.ACCEPTED:
                report.rerun += 1
            else:
                report.rejected += 1
        return result

    def _execute(
        self,
        changeset: KnowledgeChangeset,
        *,
        author: str,
        affected_jobs: list[dict],
    ) -> ChangesetResult:
        op_id = changeset.operation_id
        expected = int(changeset.expected_patient_generation)
        with self.guard:
            gen_row = self._db.query_one(
                "SELECT patient_generation FROM workspaces WHERE id = ?", (changeset.workspace_id,)
            )
            current_gen = int(gen_row["patient_generation"]) if gen_row is not None else expected
            if current_gen != expected:
                self._mark_rejected(op_id, current_gen)
                return ChangesetResult(
                    status=ChangesetStatus.STALE_INPUT,
                    operation_id=op_id,
                    errors=[
                        FieldError(
                            path="expected_patient_generation",
                            code="stale_input",
                            message=f"expected generation {expected} but current is {current_gen}",
                        )
                    ],
                )
            self._crash("before_graph")
            result = self._knowledge.commit(
                changeset, current_generation=current_gen, author=author
            )
            self._crash("after_graph")
            self._apply_finalization(
                op_id,
                result,
                affected_jobs,
                workspace_id=changeset.workspace_id,
                event_payload={"operation_id": op_id, "status": result.status.value},
            )
            self._crash("after_sql")
        return result

    def _finalize(
        self,
        op_id: str,
        changeset: KnowledgeChangeset,
        receipt: dict,
        affected_jobs: list[dict],
    ) -> ChangesetResult:
        """Finalize the operational side from an authoritative graph receipt.

        The graph already committed (receipt present + digest match), so no second
        graph write happens; only the SQLite intent + outbox + jobs are settled.
        """
        result = ChangesetResult(
            status=ChangesetStatus.ACCEPTED,
            operation_id=op_id,
            revision_id=receipt.get("revision_id"),
        )
        self._apply_finalization(
            op_id,
            result,
            affected_jobs,
            workspace_id=changeset.workspace_id,
            event_payload={"operation_id": op_id, "status": result.status.value},
        )
        return result

    def _apply_finalization(
        self,
        op_id: str,
        result: ChangesetResult,
        affected_jobs: list[dict],
        *,
        workspace_id: str,
        event_payload: dict,
    ) -> None:
        """Step 4: mark applied + outbox + event in one atomic tx, then enqueue jobs.

        The SQLite work is one transaction so it either fully lands or not. Job
        enqueues are idempotent by ``dedupe_key`` and the outbox rows are the
        durable record of what the operation owes, so a crash in the tiny window
        between them is reconcilable (jobs re-derivable from the outbox).
        """
        result_json = result.model_dump_json()
        with self._db.tx() as conn:
            conn.execute(
                "UPDATE publication_intents SET status = 'applied', result_json = ?,"
                " error = NULL, updated_at = ? WHERE operation_id = ?",
                (result_json, utcnow_iso(), op_id),
            )
            self._ensure_outbox(
                conn,
                op_id,
                _PUBLISHED_EVENT,
                event_payload,
                f"{op_id}:{_PUBLISHED_EVENT}:",
            )
            if self._events is not None:
                self._events.publish(
                    _PUBLISHED_EVENT,
                    event_payload,
                    workspace_id=workspace_id,
                    subject_id=op_id,
                    conn=conn,
                )
            for job in affected_jobs:
                kind = str(job.get("kind", "job"))
                objective_key = str(job.get("objective_key", ""))
                self._ensure_outbox(
                    conn,
                    op_id,
                    f"job.{kind}",
                    job.get("payload", {}),
                    f"{op_id}:{kind}:{objective_key}",
                )
        # Enqueue affected jobs idempotently (JobQueue dedupes by dedupe_key).
        for job in affected_jobs:
            kind = str(job.get("kind", "job"))
            objective_key = str(job.get("objective_key", ""))
            self._jobs.enqueue(
                kind,
                workspace_id,
                payload=job.get("payload"),
                investigation_id=job.get("investigation_id"),
                generation=int(job.get("generation", 0)),
                dedupe_key=f"{op_id}:{kind}:{objective_key}",
            )

    def _ensure_outbox(
        self,
        conn,
        op_id: str,
        kind: str,
        payload: dict,
        dedupe_key: str,
    ) -> str:
        existing = conn.execute(
            "SELECT id FROM outbox WHERE dedupe_key = ?", (dedupe_key,)
        ).fetchone()
        if existing is not None:
            return str(existing["id"])
        out_id = new_id("out")
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        conn.execute(
            "INSERT INTO outbox (id, operation_id, kind, payload_json, dedupe_key, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (out_id, op_id, kind, payload_json, dedupe_key, utcnow_iso()),
        )
        return out_id

    def _mark_rejected(self, op_id: str, current_gen: int) -> None:
        result = _stale(op_id, current_gen)
        with self._db.tx() as conn:
            conn.execute(
                "UPDATE publication_intents SET status = 'rejected', error = 'stale_input',"
                " result_json = ?, updated_at = ? WHERE operation_id = ?",
                (result.model_dump_json(), utcnow_iso(), op_id),
            )

    def _quarantine(self, op_id: str, error: str) -> None:
        with self._db.tx() as conn:
            conn.execute(
                "UPDATE publication_intents SET status = 'quarantined', error = ?,"
                " updated_at = ? WHERE operation_id = ?",
                (error, utcnow_iso(), op_id),
            )

    def _crash(self, point: str) -> None:
        if self._crash_hook is not None:
            self._crash_hook(point)


def _stale(op_id: str, current_gen: int) -> ChangesetResult:
    return ChangesetResult(
        status=ChangesetStatus.STALE_INPUT,
        operation_id=op_id,
        errors=[
            FieldError(
                path="expected_patient_generation",
                code="stale_input",
                message=f"expected generation no longer matches current {current_gen}",
            )
        ],
    )


def _invalid(op_id: str, path: str, code: str, message: str) -> ChangesetResult:
    return ChangesetResult(
        status=ChangesetStatus.INVALID,
        operation_id=op_id,
        errors=[FieldError(path=path, code=code, message=message)],
    )
