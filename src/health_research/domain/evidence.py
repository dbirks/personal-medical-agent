"""Evidence provenance contracts (spec §5.1-5.4).

A logical ``Source`` is provider-side identity (a resource, a document, an article). A ``SourceVersion`` is one
specifically acquired set of immutable bytes for that source, plus how it was obtained. Status lives separately
(``SourceStatusEvent``) so a version can acquire a new status without rewriting its bytes.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, get_args

from pydantic import Field

from health_research.domain.common import AccessLevel, Strict

SourceKind = Literal[
    "fhir",
    "clinical_document",
    "publication",
    "user_observation",
    "analysis_result",
    "manual_import",
]

AcquisitionOutcome = Literal["new_version", "reused", "anomaly"]

SOURCE_KINDS: tuple[str, ...] = get_args(SourceKind)
ACCESS_LEVELS: tuple[str, ...] = get_args(AccessLevel)
ACQUISITION_OUTCOMES: tuple[str, ...] = get_args(AcquisitionOutcome)


class SourceStatus(StrEnum):
    ACTIVE = "active"
    CORRECTED = "corrected"
    SUPERSEDED = "superseded"
    ENTERED_IN_ERROR = "entered_in_error"
    RETRACTED = "retracted"
    PARTIAL_CONCERN = "partial_concern"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


SOURCE_STATUSES: tuple[str, ...] = tuple(s.value for s in SourceStatus)


class Source(Strict):
    """Logical source identity; never merged on content hash alone (§5.2)."""

    id: str
    workspace_id: str
    kind: SourceKind
    origin_namespace: str
    external_key: str
    external_identifiers: dict[str, str] = Field(default_factory=dict)
    created_at: str


class SourceVersion(Strict):
    """Spec §5.2 contract: immutable acquired bytes for one source, plus acquisition metadata."""

    id: str
    workspace_id: str
    source_id: str
    kind: SourceKind
    origin_namespace: str
    external_identifiers: dict[str, str] = Field(default_factory=dict)
    raw_blob_sha256: str
    media_type: str
    acquired_at: datetime
    source_effective_time: str | None = None
    provider_version: str | None = None
    parent_source_version_ids: list[str] = Field(default_factory=list)
    acquisition_execution_id: str | None = None
    access_level: AccessLevel
    content_hash: str | None = None  # canonical-JSON hash for comparison; raw hash is the byte identity
    created_at: str


class SourceStatusEvent(Strict):
    """Attributed status change. Publication status is not a judgment of truth (§5.1)."""

    id: str
    source_version_id: str
    status: SourceStatus
    reported_by: str
    supporting_source_version_id: str | None = None
    scope: str | None = None  # e.g. "finding:ldl" for partial retractions
    note: str | None = None
    created_at: str


class Acquisition(Strict):
    """Receipt for one retrieval attempt against a version (new bytes, reused bytes, or an anomaly)."""

    id: str
    source_version_id: str
    acquired_at: str
    acquisition_uri: str | None = None  # sensitive query values already redacted
    execution_id: str | None = None
    outcome: AcquisitionOutcome
    note: str | None = None
