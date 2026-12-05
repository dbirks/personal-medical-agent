"""Typed dependencies and service protocols for the research harness (spec §11.1)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from health_research.analysis.service import AnalysisService
from health_research.domain.common import Page
from health_research.domain.knowledge import ChangesetResult, ClaimView, GraphPath, KnowledgeChangeset
from health_research.domain.research import ResearchObjective
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.literature.service import LiteratureService
from health_research.operational.db import Database
from health_research.operational.executions import ExecutionLog
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.tool_effects import ToolEffectLedger
from health_research.research.guards import CallFingerprints


class RecordsReader(Protocol):
    """Protocol over connectors.fhir.timeline.Timeline."""

    def observations(
        self,
        workspace_id: str,
        *,
        code: str | None = None,
        text: str | None = None,
        start: str | None = None,
        end: str | None = None,
        include_superseded: bool = False,
        cursor: str | None = None,
        limit: int = 100,
    ) -> Page[Any]: ...

    def events(
        self,
        workspace_id: str,
        *,
        code: str | None = None,
        text: str | None = None,
        start: str | None = None,
        end: str | None = None,
        include_superseded: bool = False,
        cursor: str | None = None,
        limit: int = 100,
    ) -> Page[Any]: ...

    def documents(self, workspace_id: str) -> Page[Any] | list[Any]: ...


class KnowledgeReader(Protocol):
    """Protocol over knowledge.queries.KnowledgeQueries."""

    def search(
        self,
        workspace_id: str,
        text: str | None = None,
        kinds: list[str] | None = None,
        scope: str | None = None,
        current_only: bool = True,
        exclude_kinds: list[str] | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ) -> Page[ClaimView]: ...

    def get_claim(self, id: str) -> ClaimView: ...

    def neighbors(
        self,
        id: str,
        mode: Literal["association", "provenance", "dependency", "argument"],
        depth: int = 2,
        limit: int = 50,
    ) -> GraphPath: ...

    def root_evidence(self, version_id: str) -> list[dict[str, Any]]: ...


class KnowledgePublisher(Protocol):
    """Protocol over knowledge.service.KnowledgeService.commit."""

    def commit(
        self,
        changeset: KnowledgeChangeset,
        *,
        current_generation: int,
        author: str,
    ) -> ChangesetResult: ...


@dataclass
class ResearchDeps:
    workspace_id: str
    investigation_id: str
    job_id: str
    run_id: str
    generation: int
    objective: ResearchObjective
    db: Database
    investigations: InvestigationRepo
    jobs: JobQueue
    executions: ExecutionLog
    effects: ToolEffectLedger
    citations: CitationRegistry
    catalog: Catalog
    vault: Vault
    records: RecordsReader
    knowledge: KnowledgeReader | None
    publisher: KnowledgePublisher | None
    literature: LiteratureService | None
    known_identifiers: list[str]
    cancel_requested: Callable[[], bool]
    parent_execution_id: str | None = None
    accepted_claim_version_ids: set[str] = field(default_factory=set)
    fingerprints: CallFingerprints = field(default_factory=CallFingerprints)
    model_context_limit: int = 32768
    model_output_reserve: int = 4096
    analysis: AnalysisService | None = None
