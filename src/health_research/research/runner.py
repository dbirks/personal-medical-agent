"""Job handler (`research.run`) orchestrating agent runs, suspension, and resume (spec §9, §11)."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic_ai import DeferredToolRequests, DeferredToolResults
from pydantic_ai.conversation import ConversationTypeAdapter
from pydantic_ai.exceptions import UnexpectedModelBehavior

from health_research.domain.common import Page
from health_research.domain.research import (
    Investigation,
    InvestigationStatus,
    Job,
    JobStatus,
    PriorityClass,
    ResearchResult,
)
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.inference.broker import InferenceBroker
from health_research.inference.envelope import Priority
from health_research.inference.pydantic_model import BrokeredModel, RequestContext
from health_research.operational.agent_sessions import AgentSessionStore
from health_research.operational.db import Database
from health_research.operational.events import EventBus
from health_research.operational.executions import ExecutionLog
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.tool_effects import ToolEffectLedger
from health_research.operational.worker_pool import JobContext
from health_research.research.agent import build_agent
from health_research.research.context import build_initial_context
from health_research.research.deps import ResearchDeps
from health_research.research.guards import NoProgressError
from health_research.research.prompts import PROMPT_VERSION, TOOL_SCHEMA_VERSION
from health_research.research.review import ReviewPolicy

_TERMINAL_INV_STATUSES = frozenset(
    {
        InvestigationStatus.COMPLETED,
        InvestigationStatus.FAILED,
        InvestigationStatus.CANCELLED,
    }
)


class _EmptyRecordsReader:
    """Fallback RecordsReader when Timeline is unavailable."""

    def observations(self, workspace_id: str, **kwargs: Any) -> Page[Any]:
        return Page(items=[], limitations=["Records timeline unavailable."])

    def events(self, workspace_id: str, **kwargs: Any) -> Page[Any]:
        return Page(items=[], limitations=["Records timeline unavailable."])

    def documents(self, workspace_id: str) -> Page[Any]:
        return Page(items=[], limitations=["Records timeline unavailable."])


def _to_inference_priority(priority: int) -> Priority:
    if priority <= int(PriorityClass.INTERACTIVE):
        return Priority.INTERACTIVE
    if priority == int(PriorityClass.USER_DIRECTED):
        return Priority.USER_DIRECTED
    if priority == int(PriorityClass.NORMAL):
        return Priority.NORMAL
    return Priority.BACKGROUND


def _usage_dict(result: Any) -> dict[str, Any] | None:
    usage = getattr(result, "usage", None)
    if usage is None:
        return None
    return {
        "requests": getattr(usage, "requests", 0),
        "input_tokens": getattr(usage, "input_tokens", 0),
        "output_tokens": getattr(usage, "output_tokens", 0),
    }


def _resolve_extra(services_like: Any, name: str, default: Any = None) -> Any:
    val = getattr(services_like, name, None)
    if val is not None:
        return val
    extras = getattr(services_like, "extras", None)
    if isinstance(extras, dict) and name in extras:
        return extras[name]
    return default


def _default_records_reader(db: Database) -> Any:
    try:
        from health_research.connectors.fhir.timeline import Timeline  # type: ignore[import-not-found]

        return Timeline(db)
    except ImportError:
        return _EmptyRecordsReader()


class ResearchRunner:
    """Executes `research.run` jobs through BrokeredModel, persisting suspension and outcomes."""

    def __init__(
        self,
        services_like: Any,
        *,
        model_alias: str,
        broker: InferenceBroker | None = None,
    ) -> None:
        self.services = services_like
        self.model_alias = model_alias
        self.db: Database = services_like.db
        self.settings = getattr(services_like, "settings", None)
        resolved_broker = broker or _resolve_extra(services_like, "broker")
        if resolved_broker is None:
            raise ValueError("ResearchRunner requires an InferenceBroker")
        self.broker: InferenceBroker = resolved_broker

        self.investigations: InvestigationRepo = _resolve_extra(
            services_like, "investigations"
        ) or InvestigationRepo(self.db)
        self.jobs: JobQueue = _resolve_extra(services_like, "jobs") or JobQueue(self.db)
        self.executions: ExecutionLog = _resolve_extra(services_like, "executions") or ExecutionLog(
            self.db,
            store_content=bool(getattr(self.settings, "trace_content", False)),
        )
        self.effects: ToolEffectLedger = _resolve_extra(services_like, "effects") or ToolEffectLedger(self.db)
        self.sessions: AgentSessionStore = _resolve_extra(services_like, "sessions") or AgentSessionStore(
            self.db
        )
        self.events: EventBus = _resolve_extra(services_like, "events") or EventBus(self.db)

        vault = _resolve_extra(services_like, "vault")
        if vault is None:
            if self.settings is None:
                raise ValueError("ResearchRunner requires vault or settings.vault_dir")
            self.settings.data_dir.mkdir(parents=True, exist_ok=True)
            vault = Vault(self.settings.vault_dir, self.db)
        self.vault: Vault = vault

        self.catalog: Catalog = _resolve_extra(services_like, "catalog") or Catalog(self.db)
        self.citations: CitationRegistry = _resolve_extra(services_like, "citations") or CitationRegistry(
            self.db, self.vault, self.catalog
        )

        self.records = _resolve_extra(services_like, "records") or _default_records_reader(self.db)
        self.knowledge = _resolve_extra(services_like, "knowledge")
        self.publisher = _resolve_extra(services_like, "publisher") or (
            self.knowledge if hasattr(self.knowledge, "commit") else None
        )
        self.literature = _resolve_extra(services_like, "literature")

    def _known_identifiers_for(self, workspace_id: str) -> list[str]:
        raw = _resolve_extra(self.services, "known_identifiers", [])
        if callable(raw):
            return list(raw(workspace_id))
        return list(raw or [])

    def _workspace_generation(self, workspace_id: str) -> int | None:
        row = self.db.query_one(
            "SELECT patient_generation FROM workspaces WHERE id = ?",
            (workspace_id,),
        )
        return int(row["patient_generation"]) if row is not None else None

    def _publish_status(
        self,
        inv: Investigation,
        from_status: InvestigationStatus,
        *,
        outcome: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "investigation_id": inv.id,
            "from_status": from_status.value,
            "to_status": inv.status.value,
            "status": inv.status.value,
        }
        if outcome is not None:
            payload["outcome"] = outcome
        self.events.publish(
            "investigation.status",
            payload,
            workspace_id=inv.workspace_id,
            subject_id=inv.id,
        )

    def _transition_and_publish(
        self,
        inv: Investigation,
        to_status: InvestigationStatus,
        reason: str,
        *,
        outcome: str | None = None,
    ) -> Investigation:
        prev = inv.status
        updated = self.investigations.transition(inv.id, to_status, reason=reason)
        self._publish_status(updated, prev, outcome=outcome)
        return updated

    def _build_deferred_results(
        self,
        workspace_id: str,
        pending: DeferredToolRequests,
    ) -> DeferredToolResults:
        calls: dict[str, Any] = {}
        for call in pending.calls:
            meta = pending.metadata.get(call.tool_call_id, {})
            kind = meta.get("kind")
            if kind == "await_investigations" or "child_ids" in meta:
                children_summary: list[dict[str, Any]] = []
                for child_id in meta.get("child_ids", []):
                    child = self.investigations.get(child_id)
                    if child is None:
                        children_summary.append(
                            {"investigation_id": child_id, "status": "missing", "outcome": None}
                        )
                    else:
                        children_summary.append(
                            {
                                "investigation_id": child.id,
                                "status": child.status.value,
                                "termination_reason": child.termination_reason,
                                "outcome": child.outcome.model_dump(mode="json")
                                if child.outcome is not None
                                else None,
                            }
                        )
                calls[call.tool_call_id] = {
                    "policy": meta.get("policy", "all"),
                    "children": children_summary,
                }
            elif kind == "request_information" or "information_request_id" in meta:
                req_id = meta.get("information_request_id")
                row = self.db.query_one(
                    "SELECT id, status, answer_source_version_id, answered_at "
                    "FROM information_requests WHERE id = ? AND workspace_id = ?",
                    (req_id, workspace_id),
                )
                if row is None:
                    calls[call.tool_call_id] = {
                        "information_request_id": req_id,
                        "status": "missing",
                    }
                else:
                    calls[call.tool_call_id] = {
                        "information_request_id": str(row["id"]),
                        "status": str(row["status"]),
                        "answer_source_version_id": row["answer_source_version_id"],
                        "answered_at": row["answered_at"],
                    }
            else:
                calls[call.tool_call_id] = {"status": "resumed"}
        return pending.build_results(calls=calls)

    def _collect_wait_dependencies(
        self,
        pending: DeferredToolRequests,
    ) -> tuple[list[str], str]:
        dep_job_ids: list[str] = []
        reasons: list[str] = []

        for call in pending.calls:
            meta = pending.metadata.get(call.tool_call_id, {})
            kind = meta.get("kind")
            if kind == "await_investigations" or "child_ids" in meta:
                policy = meta.get("policy", "all")
                child_ids = list(meta.get("child_ids", []))
                reasons.append(f"waiting for child investigations ({', '.join(child_ids)})")
                child_jobs: list[tuple[str, str]] = []
                for child_id in child_ids:
                    row = self.db.query_one(
                        """
                        SELECT id, status
                        FROM jobs
                        WHERE investigation_id = ? AND kind = 'research.run'
                        ORDER BY created_at DESC, rowid DESC
                        LIMIT 1
                        """,
                        (child_id,),
                    )
                    if row is not None:
                        child_jobs.append((str(row["id"]), str(row["status"])))
                if policy == "any":
                    terminal = [
                        jid
                        for jid, st in child_jobs
                        if st
                        in (JobStatus.SUCCEEDED.value, JobStatus.FAILED.value, JobStatus.CANCELLED.value)
                    ]
                    if terminal:
                        dep_job_ids.extend(terminal[:1])
                        continue
                dep_job_ids.extend(jid for jid, _ in child_jobs)
            elif kind == "request_information" or "information_request_id" in meta:
                req_id = meta.get("information_request_id")
                reasons.append(f"waiting for information request ({req_id})")

        unique_deps = list(dict.fromkeys(dep_job_ids))
        reason = "; ".join(reasons) if reasons else "waiting for deferred tool results"
        return unique_deps, reason

    def _is_broker_failure(self, run_id: str, exc: UnexpectedModelBehavior) -> bool:
        if "Exceeded maximum" in str(exc):
            return False
        row = self.db.query_one(
            """
            SELECT status
            FROM inference_requests
            WHERE run_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT 1
            """,
            (run_id,),
        )
        if row is not None and row["status"] == "failed":
            return True
        return "Broker" in str(exc)

    async def handle(self, job: Job, ctx: JobContext) -> dict[str, Any] | None:
        """Handle a `research.run` job."""
        inv_id = job.investigation_id or job.payload.get("investigation_id")
        if not inv_id:
            self.jobs.fail(job.id, ctx._lease_token, "missing investigation_id", retryable=False)
            return None

        inv = self.investigations.get(inv_id)
        if inv is None:
            self.jobs.fail(job.id, ctx._lease_token, f"investigation not found: {inv_id}", retryable=False)
            return None

        if ctx.cancel_requested():
            if inv.status not in _TERMINAL_INV_STATUSES:
                self._transition_and_publish(inv, InvestigationStatus.CANCELLED, "cancelled")
            raise asyncio.CancelledError("cancelled")

        if inv.status == InvestigationStatus.CANCELLED:
            self.jobs.finish_cancelled(job.id, ctx._lease_token, "investigation_cancelled")
            return None

        if inv.status in (InvestigationStatus.COMPLETED, InvestigationStatus.FAILED):
            return inv.outcome.model_dump(mode="json") if inv.outcome else None

        ws_gen = self._workspace_generation(inv.workspace_id)
        if (
            ws_gen is not None
            and (inv.generation < ws_gen or job.generation < ws_gen)
            and job.payload.get("patient_scoped", True)
        ):
            self._transition_and_publish(inv, InvestigationStatus.CANCELLED, "stale_generation")
            self.jobs.finish_cancelled(job.id, ctx._lease_token, "stale_generation")
            return None

        if inv.status in (InvestigationStatus.QUEUED, InvestigationStatus.WAITING):
            inv = self._transition_and_publish(
                inv, InvestigationStatus.RUNNING, "worker claimed research.run"
            )

        run_id = f"run_{inv.id}"
        req_ctx = RequestContext(
            workspace_id=inv.workspace_id,
            job_id=job.id,
            run_id=run_id,
            generation=inv.generation,
            priority=_to_inference_priority(inv.priority),
        )
        model = BrokeredModel(
            self.broker,
            self.model_alias,
            context=req_ctx,
            native_json_schema=bool(getattr(self.settings, "model_native_json_schema", False)),
        )

        deps = ResearchDeps(
            workspace_id=inv.workspace_id,
            investigation_id=inv.id,
            job_id=job.id,
            run_id=run_id,
            generation=inv.generation,
            objective=inv.objective,
            db=self.db,
            investigations=self.investigations,
            jobs=self.jobs,
            executions=self.executions,
            effects=self.effects,
            citations=self.citations,
            catalog=self.catalog,
            vault=self.vault,
            records=self.records,
            knowledge=self.knowledge,
            publisher=self.publisher,
            literature=self.literature,
            analysis=_resolve_extra(self.services, "analysis"),
            known_identifiers=self._known_identifiers_for(inv.workspace_id),
            cancel_requested=ctx.cancel_requested,
            model_context_limit=int(getattr(self.settings, "model_context_limit", 32768)),
            model_output_reserve=int(getattr(self.settings, "model_output_reserve", 4096)),
        )

        agent_exec_id = self.executions.start(
            "agent_run",
            "research.run",
            workspace_id=inv.workspace_id,
            investigation_id=inv.id,
            job_id=job.id,
            run_id=run_id,
            input_refs={"objective": inv.objective.model_dump(mode="json")},
            prompt_version=PROMPT_VERSION,
            tool_schema_version=TOOL_SCHEMA_VERSION,
            model_alias=self.model_alias,
        )
        deps.parent_execution_id = agent_exec_id

        session = self.sessions.load(run_id)
        agent = build_agent(
            deps, model=model, output_retries=int(getattr(self.settings, "model_output_retries", 3))
        )

        try:
            if session is not None and session.status == "suspended":
                conversation = ConversationTypeAdapter.validate_json(session.conversation_json)
                pending = conversation.deferred_tool_requests
                if pending is None:
                    raise RuntimeError(f"suspended session {run_id} has no deferred_tool_requests")
                deferred_results = self._build_deferred_results(inv.workspace_id, pending)
                result = await agent.run(
                    conversation=conversation,
                    deferred_tool_results=deferred_results,
                    deps=deps,
                    retries={"output": 2, "tools": 2},
                )
            else:
                initial_context = build_initial_context(deps)
                result = await agent.run(
                    initial_context,
                    deps=deps,
                    run_id=run_id,
                    retries={"output": 2, "tools": 2},
                )
        except NoProgressError as exc:
            blocked_result = ResearchResult(
                summary="Investigation halted because repeated identical tool calls made no progress.",
                outcome="blocked",
                termination_reason=str(exc),
                limitations=["Terminated by repeated-call no-progress guard."],
                reopening_conditions=["Provide new data, distinct search queries, or manual guidance."],
            )
            inv = self.investigations.set_outcome(inv.id, blocked_result)
            inv = self._transition_and_publish(
                inv, InvestigationStatus.COMPLETED, blocked_result.termination_reason, outcome="blocked"
            )
            if session is not None:
                self.sessions.mark(run_id, "completed")
            self.executions.finish(
                agent_exec_id,
                "succeeded",
                output_refs={"outcome": "blocked", "termination_reason": blocked_result.termination_reason},
            )
            return blocked_result.model_dump(mode="json")
        except asyncio.CancelledError as exc:
            if inv.status not in _TERMINAL_INV_STATUSES:
                self._transition_and_publish(inv, InvestigationStatus.CANCELLED, "cancelled")
            if session is not None and session.status != "completed":
                self.sessions.mark(run_id, "abandoned")
            self.executions.finish(agent_exec_id, "cancelled", error=exc)
            raise
        except UnexpectedModelBehavior as exc:
            if self._is_broker_failure(run_id, exc):
                self.executions.finish(agent_exec_id, "failed", error=exc, error_class=type(exc).__name__)
                raise
            reason = f"validation failed after retries: {exc}"
            self.executions.finish(agent_exec_id, "failed", error=exc, error_class=type(exc).__name__)
            if inv.status not in _TERMINAL_INV_STATUSES:
                self._transition_and_publish(inv, InvestigationStatus.FAILED, reason)
            if session is not None and session.status != "completed":
                self.sessions.mark(run_id, "abandoned")
            self.jobs.fail(job.id, ctx._lease_token, reason, retryable=False)
            return None
        except Exception as exc:
            self.executions.finish(agent_exec_id, "failed", error=exc, error_class=type(exc).__name__)
            raise

        output = result.output
        if isinstance(output, DeferredToolRequests):
            pending_calls = [
                {
                    "tool_call_id": c.tool_call_id,
                    "tool_name": c.tool_name,
                    "args": output.validated_args.get(c.tool_call_id),
                    "metadata": output.metadata.get(c.tool_call_id, {}),
                }
                for c in output.calls
            ]
            conv_bytes = ConversationTypeAdapter.dump_json(result.conversation)
            self.sessions.save(
                run_id,
                inv.id,
                job.id,
                conv_bytes,
                pending_calls,
                status="suspended",
                expected_revision=session.revision if session is not None else None,
            )
            dep_job_ids, wait_reason = self._collect_wait_dependencies(output)
            self._transition_and_publish(inv, InvestigationStatus.WAITING, wait_reason)
            self.executions.finish(
                agent_exec_id,
                "succeeded",
                usage=_usage_dict(result),
                metadata={"suspended": True, "wait_reason": wait_reason},
            )
            ctx.wait_for(dep_job_ids, reason=wait_reason)

        assert isinstance(output, ResearchResult)
        if result.conversation is not None:
            conv_bytes = ConversationTypeAdapter.dump_json(result.conversation)
            self.sessions.save(
                run_id,
                inv.id,
                job.id,
                conv_bytes,
                [],
                status="completed",
                expected_revision=session.revision if session is not None else None,
            )
        # Claims accepted by publishing tools in this run count even if the final answer omits their IDs.
        accepted_ids = [
            vid
            for vid in sorted(deps.accepted_claim_version_ids)
            if vid.startswith("cv_") and vid not in output.published_claim_version_ids
        ]
        if accepted_ids:
            output = output.model_copy(
                update={"published_claim_version_ids": [*output.published_claim_version_ids, *accepted_ids]}
            )
        inv = self.investigations.set_outcome(inv.id, output)
        inv = self._transition_and_publish(
            inv,
            InvestigationStatus.COMPLETED,
            output.termination_reason,
            outcome=output.outcome,
        )
        ReviewPolicy(self).record_outcome(
            inv,
            output,
            knowledge=self.knowledge,
            events=self.events,
        )
        self.executions.finish(
            agent_exec_id,
            "succeeded",
            output_refs={
                "outcome": output.outcome,
                "published_claim_version_ids": list(output.published_claim_version_ids),
                "evidence_ids": list(output.evidence_ids),
            },
            usage=_usage_dict(result),
        )
        return output.model_dump(mode="json")
