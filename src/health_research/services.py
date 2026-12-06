"""Process-wide service container. The orchestrator owns this file; workers expose constructors and the
orchestrator wires them here after review."""

from __future__ import annotations

import fcntl
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from health_research.config import Settings
from health_research.operational.db import Database


class DataDirLocked(RuntimeError):
    pass


@dataclass
class Services:
    settings: Settings
    db: Database
    extras: dict[str, Any] = field(default_factory=dict)
    _lock_fd: int | None = None

    def close(self) -> None:
        for svc in reversed(list(self.extras.values())):
            close = getattr(svc, "close", None)
            if callable(close):
                close()
        self.db.close()
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None


def acquire_data_dir(data_dir: Path) -> int:
    """Exclusive ownership of the data directory: one owning process (spec §3.2, §18.2)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(data_dir / ".owner.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as e:
        os.close(fd)
        raise DataDirLocked(f"data directory {data_dir} is owned by another process") from e
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    return fd


def build_services(settings: Settings, *, lock: bool = True, safe_mode=None) -> Services:
    lock_fd = acquire_data_dir(settings.data_dir) if lock else None
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.sqlite_path)
    db.migrate()
    services = Services(settings=settings, db=db, _lock_fd=lock_fd)
    from health_research.safe_mode import SafeMode

    services.extras["safe_mode"] = safe_mode if safe_mode is not None else SafeMode()
    _wire(services)
    return services


def _wire(services: Services) -> None:
    """Construct long-lived services. Order matters: dependencies first."""
    from health_research.knowledge.graph_db import GraphDB, IncompatibleGraphError
    from health_research.operational.events import EventBus

    services.extras["events"] = EventBus(services.db)
    try:
        graph = GraphDB(services.settings.graph_path)
        graph.migrate()
    except IncompatibleGraphError as exc:
        # Spec §18: never silently discard an incompatible graph; stay up read-only with instructions.
        services.extras["safe_mode"].enter(
            str(exc),
            [
                "The knowledge graph was not opened (newer schema or unreadable); nothing was deleted or modified.",
                (
                    f"Path: {exc.path}; stored version(s): {exc.stored_versions}; "
                    f"this code supports up to {exc.max_supported_version}."
                ),
                (
                    "Run the code version that wrote this graph or restore a compatible backup "
                    "(docs/runbooks/backup-restore.md), then restart."
                ),
            ],
        )
        return
    services.extras["graph"] = graph
    services.extras["broker"] = _build_broker(services)

    from health_research.evidence.catalog import Catalog
    from health_research.evidence.citations import CitationRegistry
    from health_research.evidence.vault import Vault
    from health_research.knowledge.service import KnowledgeService

    vault = Vault(services.settings.vault_dir, services.db)
    catalog = Catalog(services.db)
    citations = CitationRegistry(services.db, vault, catalog)
    services.extras.update(vault=vault, catalog=catalog, citations=citations)
    from health_research.analysis.runner import AnalysisRunner
    from health_research.analysis.service import AnalysisService
    from health_research.operational.executions import ExecutionLog

    services.extras["analysis"] = AnalysisService(
        AnalysisRunner(services.settings.workspaces_dir, services.settings.analysis_execution_enabled),
        services.db,
        vault,
        catalog,
        ExecutionLog(services.db),
    )
    knowledge = KnowledgeService(graph, citations=citations, catalog=catalog)
    services.extras["knowledge"] = knowledge

    from health_research.knowledge.publication import CommitGuard, PublicationCoordinator

    guard = CommitGuard()
    coordinator = PublicationCoordinator(
        services.db, graph, knowledge, guard, events=services.extras["events"]
    )
    coordinator.reconcile_pending()  # spec §18.2: reconcile before accepting new write work
    services.extras.update(commit_guard=guard, publication=coordinator)
    services.extras["publisher"] = CoordinatedPublisher(coordinator)
    services.extras["literature"] = _build_literature(services)
    services.extras["importer"] = _build_importer(services)


def _build_importer(services: Services):
    """FHIR importer that bumps generation under the commit guard and fires evidence triggers (§16, A10/A15)."""
    from health_research.connectors.fhir.importer import FhirImporter
    from health_research.operational.jobs import JobQueue
    from health_research.research.triggers import EvidenceTriggers

    triggers = EvidenceTriggers(services)
    services.extras["triggers"] = triggers

    def on_committed(report, workspace_id: str) -> None:
        triggers.on_import_committed(
            workspace_id,
            report.run_id,
            report.changed_source_version_ids,
            report.status_changes,
        )

    x = services.extras
    return FhirImporter(
        services.db,
        x["vault"],
        x["catalog"],
        JobQueue(services.db),
        x["events"],
        guard=x["commit_guard"],
        on_committed=on_committed,
    )


class CoordinatedPublisher:
    """Adapts PublicationCoordinator to the harness KnowledgePublisher protocol (cross-store, idempotent, §8.6).

    The coordinator re-reads the generation under the commit guard; ``current_generation`` is accepted for
    protocol compatibility only.
    """

    def __init__(self, coordinator) -> None:
        self._coordinator = coordinator

    def commit(self, changeset, *, current_generation: int, author: str):
        return self._coordinator.publish(changeset, author=author)


def _build_literature(services: Services):
    """External providers only when explicitly enabled; otherwise the offline fictional fixture library."""
    from pathlib import Path

    from health_research.literature.service import FixtureProvider, LiteratureService

    s = services.settings
    if s.external_literature_enabled:
        import httpx

        from health_research.literature.crossref import CrossrefProvider
        from health_research.literature.europepmc import EuropePMCProvider
        from health_research.literature.pubmed import PubMedProvider

        client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "health-research-local/0.1"})
        providers = {
            "europepmc": EuropePMCProvider(client),
            "pubmed": PubMedProvider(client),
            "crossref": CrossrefProvider(client),
        }
        return LiteratureService(providers, enabled=True)
    fixtures = Path(__file__).resolve().parents[2] / "fixtures" / "literature" / "fictional"
    return LiteratureService({"fixture": FixtureProvider(fixtures)}, enabled=True)


def _build_broker(services: Services):
    """The single inference broker (spec §10.2). Live mode never falls back to anything else."""
    from health_research.inference.broker import InferenceBroker
    from health_research.inference.demo_policy import demo_transport
    from health_research.inference.openai_compat import OpenAICompatTransport

    s = services.settings
    if s.model_mode == "live":
        if not s.model_base_url:
            # Spec §18/A01: stay usable and report the blocker; never substitute another model.
            transport = UnavailableTransport("MODEL_MODE=live but MODEL_BASE_URL is not set")
        else:
            key = s.model_api_key.get_secret_value() if s.model_api_key else None
            transport = OpenAICompatTransport(
                s.model_base_url,
                s.model_name,
                api_key=key,
                timeout_s=s.model_timeout_s,
                extra_body=s.model_extra_body,
                reasoning_effort=_reasoning_effort_getter(services.db, s.model_reasoning_effort),
            )
    else:
        transport = demo_transport()
    broker = InferenceBroker(services.db, transport, s.inference_concurrency, timeout_s=s.model_timeout_s)
    broker.recover_on_startup()
    return broker


def _reasoning_effort_getter(db, default: str):
    """Current reasoning effort: the Settings override in app_settings, else the configured default."""
    import json

    def current() -> str:
        try:
            row = db.query_one("SELECT value_json FROM app_settings WHERE key = 'model_reasoning_effort'")
        except Exception:  # noqa: BLE001 - a settings read must never break a model call
            return default
        if row is None:
            return default
        try:
            value = json.loads(row["value_json"])
        except json.JSONDecodeError:
            return default
        return value if isinstance(value, str) else default

    return current


class UnavailableTransport:
    """Live mode without an endpoint: every request fails fast with the configuration blocker (no fallback)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def complete(self, env):
        from health_research.inference.envelope import ModelResponseEnvelope

        return ModelResponseEnvelope(
            request_id=env.request_id, status="failed", message=None, error=self.reason
        )


async def start_worker_pool(services: Services):
    """Start the research worker pool (spec §10: research workers separate from inference concurrency)."""
    from health_research.operational.jobs import JobQueue
    from health_research.operational.worker_pool import WorkerPool
    from health_research.research.runner import ResearchRunner

    jobs = JobQueue(services.db)
    jobs.recover_expired_leases()
    runner = ResearchRunner(services, model_alias=services.settings.model_name)
    from health_research.connectors.fhir.sync import make_sync_handler

    handlers = {"research.run": runner.handle, "fhir.sync": make_sync_handler(services)}
    pool = WorkerPool(jobs, handlers, size=services.settings.research_workers)
    await pool.start()
    services.extras["worker_pool"] = pool
    return pool
