"""Knowledge graph and publication contracts."""

from __future__ import annotations

import re
import unicodedata
from enum import StrEnum
from typing import Any

from pydantic import Field, ValidationError, model_validator

from health_research.domain.common import CitationRef, CodeRef, Strict, TimeRange


class ClaimKind(StrEnum):
    DOCUMENTED_FACT = "documented_fact"
    PERSONAL_OBSERVATION = "personal_observation"
    GENERAL_MEDICAL = "general_medical"
    DERIVED_RESULT = "derived_result"
    HYPOTHESIS = "hypothesis"
    ASSUMPTION = "assumption"
    PREDICTION = "prediction"
    INTERPRETATION = "interpretation"


class Assessment(StrEnum):
    UNEXAMINED = "unexamined"
    PROVISIONALLY_SUPPORTED = "provisionally_supported"
    CONTESTED = "contested"
    INCONCLUSIVE = "inconclusive"
    CONTRADICTED = "contradicted"


class Staleness(StrEnum):
    CURRENT = "current"
    STALE = "stale"
    UNDER_REVIEW = "under_review"


class Lifecycle(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    MERGED = "merged"
    WITHDRAWN = "withdrawn"


class Scope(StrEnum):
    PERSONAL = "personal"
    GENERAL = "general"
    METHODOLOGICAL = "methodological"


class Polarity(StrEnum):
    AFFIRMED = "affirmed"
    NEGATED = "negated"
    UNCERTAIN = "uncertain"
    CONDITIONAL = "conditional"


class Experiencer(StrEnum):
    PATIENT = "patient"
    FAMILY_MEMBER = "family_member"
    OTHER = "other"
    UNKNOWN = "unknown"


class TemporalStatus(StrEnum):
    CURRENT = "current"
    HISTORICAL = "historical"
    HYPOTHETICAL = "hypothetical"
    FUTURE = "future"
    UNKNOWN = "unknown"


class ArgumentRelation(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    UNDERCUTS = "undercuts"


class RelType(StrEnum):
    EXTRACTED_FROM = "EXTRACTED_FROM"
    ASSERTS = "ASSERTS"
    DERIVED_FROM = "DERIVED_FROM"
    HAS_VERSION = "HAS_VERSION"
    SUPERSEDES = "SUPERSEDES"
    HAS_PREMISE = "HAS_PREMISE"
    HAS_BACKING = "HAS_BACKING"
    CONCLUDES = "CONCLUDES"
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    UNDERCUTS = "UNDERCUTS"
    DEPENDS_ON = "DEPENDS_ON"
    EXPLAINS = "EXPLAINS"
    COMPETES_WITH = "COMPETES_WITH"
    REFINES = "REFINES"
    EQUIVALENT_TO = "EQUIVALENT_TO"
    RELATED_TO = "RELATED_TO"
    IN_TOPIC = "IN_TOPIC"
    REQUIRES_INFORMATION = "REQUIRES_INFORMATION"


class ChangesetStatus(StrEnum):
    ACCEPTED = "accepted"
    INVALID = "invalid"
    STALE_INPUT = "stale_input"
    CONFLICT = "conflict"
    RETRYABLE_FAILURE = "retryable_failure"


class EquivalenceVerdict(StrEnum):
    EQUIVALENT = "equivalent"
    MORE_SPECIFIC = "more_specific"
    LESS_SPECIFIC = "less_specific"
    CONTRADICTORY = "contradictory"
    COMPLEMENTARY = "complementary"
    UNRELATED = "unrelated"
    UNCERTAIN = "uncertain"


# Allowed (from, to) node types per relationship. This is the single source of truth: the LadybugDB schema
# (knowledge/schema.py) generates one concrete rel table per pair from this mapping (ADR-0003).
REL_ENDPOINTS: dict[RelType, set[tuple[str, str]]] = {
    RelType.EXTRACTED_FROM: {("Assertion", "EvidenceVersion")},
    RelType.ASSERTS: {("Assertion", "ClaimVersion")},
    # Derived version -> input version (acyclic). Analysis results derive from observations; derived source
    # versions (e.g. an analysis output artifact) derive from input source versions.
    RelType.DERIVED_FROM: {
        ("Assertion", "Assertion"),
        ("Assertion", "EvidenceVersion"),
        ("ClaimVersion", "ClaimVersion"),
        ("ClaimVersion", "Assertion"),
        ("EvidenceVersion", "EvidenceVersion"),
    },
    RelType.HAS_VERSION: {("Claim", "ClaimVersion"), ("Argument", "ArgumentVersion")},
    RelType.SUPERSEDES: {
        ("ClaimVersion", "ClaimVersion"),
        ("ArgumentVersion", "ArgumentVersion"),
        ("EvidenceVersion", "EvidenceVersion"),
    },
    RelType.HAS_PREMISE: {("ArgumentVersion", "ClaimVersion"), ("ArgumentVersion", "Assertion")},
    RelType.HAS_BACKING: {("ArgumentVersion", "EvidenceVersion"), ("ArgumentVersion", "ClaimVersion")},
    RelType.CONCLUDES: {("ArgumentVersion", "ClaimVersion")},
    RelType.SUPPORTS: {(a, "ClaimVersion") for a in ("ArgumentVersion", "Assertion", "ClaimVersion")},
    RelType.CONTRADICTS: {(a, "ClaimVersion") for a in ("ArgumentVersion", "Assertion", "ClaimVersion")},
    RelType.UNDERCUTS: {("ArgumentVersion", "ArgumentVersion")},
    RelType.DEPENDS_ON: {
        ("ClaimVersion", "ClaimVersion"),
        ("ClaimVersion", "Assertion"),
        ("ClaimVersion", "EvidenceVersion"),
    },
    RelType.EXPLAINS: {("ClaimVersion", "ClaimVersion"), ("ClaimVersion", "Assertion")},
    RelType.COMPETES_WITH: {("Claim", "Claim")},
    RelType.REFINES: {("Claim", "Claim")},
    RelType.EQUIVALENT_TO: {("Claim", "Claim")},
    RelType.RELATED_TO: {
        ("Claim", "Claim"),
        ("Claim", "Argument"),
        ("Claim", "EvidenceVersion"),
        ("Claim", "Gap"),
        ("Assertion", "Claim"),
        ("Assertion", "Assertion"),
    },
    RelType.IN_TOPIC: {(a, "Topic") for a in ("Claim", "Argument", "Assertion", "EvidenceVersion", "Gap")},
    RelType.REQUIRES_INFORMATION: {(a, "Gap") for a in ("Claim", "ClaimVersion", "Argument")},
}
# Provenance edges point from derived/source object to its input; these must be acyclic.
PROVENANCE_RELS = {RelType.DERIVED_FROM, RelType.EXTRACTED_FROM}
# Invalidation flows from a dependency edge's target to its source.
DEPENDENCY_RELS = {
    RelType.EXTRACTED_FROM,
    RelType.ASSERTS,
    RelType.DERIVED_FROM,
    RelType.HAS_PREMISE,
    RelType.HAS_BACKING,
    RelType.CONCLUDES,
    RelType.DEPENDS_ON,
}
# Associations do not cause invalidation in either direction.
ASSOCIATION_RELS = {
    RelType.RELATED_TO,
    RelType.IN_TOPIC,
    RelType.COMPETES_WITH,
    RelType.REFINES,
    RelType.EQUIVALENT_TO,
}
# Argument edges retain their specified source-to-target meaning.
ARGUMENT_RELS = {
    RelType.SUPPORTS,
    RelType.CONTRADICTS,
    RelType.UNDERCUTS,
    RelType.HAS_PREMISE,
    RelType.CONCLUDES,
    RelType.HAS_BACKING,
}


class AssertionInput(Strict):
    statement: str = Field(min_length=1, max_length=2000)
    subject: str
    experiencer: Experiencer
    polarity: Polarity
    temporal_status: TemporalStatus
    effective_time: TimeRange | None = None
    qualifiers: list[str] = Field(default_factory=list)
    concept_codes: list[CodeRef] = Field(default_factory=list)
    citations: list[CitationRef] = Field(min_length=1)
    attributed_to: str
    caveat: str | None = None


class AssertionProposal(AssertionInput):
    local_id: str


class ClaimVersionInput(Strict):
    statement: str = Field(min_length=1, max_length=2000)
    kind: ClaimKind
    subject: str
    scope: Scope
    polarity: Polarity
    experiencer: Experiencer
    temporal_status: TemporalStatus
    effective_time: TimeRange | None = None
    concept_codes: list[CodeRef] = Field(default_factory=list)
    qualifiers: list[str] = Field(default_factory=list)
    assessment: Assessment
    assessment_reason: str
    evidence_citations: list[CitationRef] = Field(default_factory=list)
    argument_ids: list[str] = Field(default_factory=list)
    unresolved_gap_ids: list[str] = Field(default_factory=list)
    motivation: str | None = None
    supporting_assertion_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_support(self) -> ClaimVersionInput:
        missing = self.kind in {
            ClaimKind.DOCUMENTED_FACT,
            ClaimKind.PERSONAL_OBSERVATION,
            ClaimKind.DERIVED_RESULT,
        } and not (self.evidence_citations or self.supporting_assertion_refs)
        missing |= (
            self.kind == ClaimKind.GENERAL_MEDICAL
            and self.scope == Scope.GENERAL
            and self.assessment != Assessment.UNEXAMINED
            and not self.evidence_citations
        )
        if missing:
            raise ValidationError.from_exception_data(
                type(self).__name__,
                [
                    {
                        "type": "value_error",
                        "loc": ("evidence_citations",),
                        "input": self.evidence_citations,
                        "ctx": {
                            "error": ValueError("claim requires evidence or applicable assertion support")
                        },
                    }
                ],
            )
        if (
            self.kind in {ClaimKind.INTERPRETATION, ClaimKind.PREDICTION}
            and not (self.evidence_citations or self.supporting_assertion_refs)
            and self.assessment != Assessment.UNEXAMINED
        ):
            raise ValidationError.from_exception_data(
                type(self).__name__,
                [
                    {
                        "type": "value_error",
                        "loc": ("assessment",),
                        "input": self.assessment,
                        "ctx": {
                            "error": ValueError("unsupported interpretation/prediction must stay unexamined")
                        },
                    }
                ],
            )
        if self.kind in {ClaimKind.HYPOTHESIS, ClaimKind.ASSUMPTION} and not (
            self.motivation and self.motivation.strip()
        ):
            raise ValidationError.from_exception_data(
                type(self).__name__,
                [
                    {
                        "type": "value_error",
                        "loc": ("motivation",),
                        "input": self.motivation,
                        "ctx": {"error": ValueError("hypothesis or assumption requires motivation")},
                    }
                ],
            )
        return self


class ClaimProposal(ClaimVersionInput):
    local_id: str


class ArgumentInput(Strict):
    conclusion_ref: str
    premise_refs: list[str] = Field(min_length=1)
    backing_citations: list[CitationRef] = Field(default_factory=list)
    warrant: str = Field(min_length=1)
    assumption_refs: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    counterargument_refs: list[str] = Field(default_factory=list)
    relation: ArgumentRelation
    target_argument_ref: str | None = None
    applicability: str

    @model_validator(mode="after")
    def check_argument(self) -> ArgumentInput:
        if not self.warrant.strip():
            raise ValueError("warrant must not be blank")
        if self.relation == ArgumentRelation.UNDERCUTS and not self.target_argument_ref:
            raise ValueError("undercuts requires target_argument_ref")
        return self


class ArgumentProposal(ArgumentInput):
    local_id: str


class RelationshipProposal(Strict):
    rel_type: RelType
    from_ref: str
    to_ref: str
    rationale: str = ""

    @model_validator(mode="after")
    def check_rationale(self) -> RelationshipProposal:
        structural = {
            RelType.EXTRACTED_FROM,
            RelType.ASSERTS,
            RelType.DERIVED_FROM,
            RelType.HAS_VERSION,
            RelType.SUPERSEDES,
            RelType.HAS_PREMISE,
            RelType.HAS_BACKING,
            RelType.CONCLUDES,
        }
        if self.rel_type not in structural and not self.rationale.strip():
            raise ValueError("non-structural relationship requires rationale")
        return self


class ClaimRevisionProposal(Strict):
    claim_id: str
    expected_current_version_id: str
    new: ClaimVersionInput
    reason: str
    unchanged_aspects: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ArgumentRevisionProposal(Strict):
    argument_id: str
    expected_current_version_id: str
    new: ArgumentInput
    reason: str


class EquivalenceProposal(Strict):
    claim_a: str
    claim_b: str
    verdict: EquivalenceVerdict
    subject_comparison: str
    temporal_comparison: str
    polarity_comparison: str
    attribution_comparison: str
    rationale: str


class VersionRef(Strict):
    id: str
    version_id: str


class KnowledgeChangesetPayload(Strict):
    read_versions: list[VersionRef] = Field(default_factory=list)
    create_assertions: list[AssertionProposal] = Field(default_factory=list)
    create_claims: list[ClaimProposal] = Field(default_factory=list)
    create_arguments: list[ArgumentProposal] = Field(default_factory=list)
    create_relationships: list[RelationshipProposal] = Field(default_factory=list)
    revise_claims: list[ClaimRevisionProposal] = Field(default_factory=list)
    revise_arguments: list[ArgumentRevisionProposal] = Field(default_factory=list)
    merge_candidates: list[EquivalenceProposal] = Field(default_factory=list)
    rationale: str
    trigger_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_local_refs(self) -> KnowledgeChangesetPayload:
        proposals = [*self.create_assertions, *self.create_claims, *self.create_arguments]
        local_ids = [item.local_id for item in proposals]
        if len(local_ids) != len(set(local_ids)):
            raise ValueError("duplicate local IDs")
        defined = set(local_ids)
        ref_fields = {
            "id",
            "version_id",
            "claim_id",
            "argument_id",
            "expected_current_version_id",
            "conclusion_ref",
            "premise_refs",
            "assumption_refs",
            "counterargument_refs",
            "target_argument_ref",
            "argument_ids",
            "unresolved_gap_ids",
            "supporting_assertion_refs",
            "from_ref",
            "to_ref",
            "claim_a",
            "claim_b",
            "trigger_refs",
        }

        def visit(value: Any, key: str = "") -> None:
            if isinstance(value, dict):
                for child_key, child in value.items():
                    visit(child, child_key)
            elif isinstance(value, list):
                for child in value:
                    visit(child, key)
            elif (
                key in ref_fields
                and isinstance(value, str)
                and value.startswith("local:")
                and value not in defined
            ):
                raise ValueError(f"undefined local ref: {value}")

        visit(self.model_dump())
        return self


class KnowledgeChangeset(Strict):
    operation_id: str
    investigation_id: str
    workspace_id: str
    expected_patient_generation: int
    payload: KnowledgeChangesetPayload


class FieldError(Strict):
    path: str
    code: str
    message: str


class ChangesetResult(Strict):
    status: ChangesetStatus
    operation_id: str
    errors: list[FieldError] = Field(default_factory=list)
    id_map: dict[str, str] = Field(default_factory=dict)
    accepted_version_ids: list[str] = Field(default_factory=list)
    revision_id: str | None = None


class AssertionView(AssertionInput):
    id: str
    extraction_execution_id: str


class ClaimVersionView(ClaimVersionInput):
    id: str
    claim_id: str
    revision: int
    staleness: Staleness
    created_at: str
    operation_id: str
    author: str | None = None
    job_id: str | None = None
    prior_version_id: str | None = None


class ClaimView(Strict):
    id: str
    kind: ClaimKind
    scope: Scope
    lifecycle: Lifecycle
    staleness: Staleness
    current: ClaimVersionView
    version_count: int
    provisional: bool = False


# Spec §8: generated statements are provisional unless supported. Hypotheses, assumptions and
# predictions are always provisional; an interpretation is provisional until it gains support.
PROVISIONAL_KINDS = frozenset(
    {
        ClaimKind.HYPOTHESIS,
        ClaimKind.ASSUMPTION,
        ClaimKind.PREDICTION,
        ClaimKind.INTERPRETATION,
    }
)


def is_provisional(kind: ClaimKind, version: ClaimVersionInput | ClaimVersionView) -> bool:
    """Whether a claim version must stay visibly provisional in the UI and profile."""
    if kind not in PROVISIONAL_KINDS:
        return False
    if kind is ClaimKind.INTERPRETATION:
        return not (version.evidence_citations or version.supporting_assertion_refs)
    return True


class ArgumentVersionView(ArgumentInput):
    id: str
    argument_id: str
    revision: int
    staleness: Staleness
    created_at: str
    operation_id: str


class ArgumentView(Strict):
    id: str
    lifecycle: Lifecycle
    staleness: Staleness
    current: ArgumentVersionView
    version_count: int


class RevisionView(Strict):
    id: str
    operation_id: str
    author: str
    reason: str
    trigger: str
    changed_ids: list[str] = Field(default_factory=list)
    created_at: str


class GraphEdge(Strict):
    rel_type: RelType
    from_id: str
    from_type: str
    to_id: str
    to_type: str
    rationale: str
    active: bool


class GraphPath(Strict):
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


def normalize_statement(s: str) -> str:
    normalized = re.sub(r"\s+", " ", s.casefold()).strip()
    while normalized and unicodedata.category(normalized[-1]).startswith("P"):
        normalized = normalized[:-1].rstrip()
    return normalized
