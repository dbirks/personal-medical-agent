"""Notification restraint policy for completed investigations (spec §9.3, §15.1, A26)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from health_research.domain.knowledge import ClaimKind
from health_research.domain.research import Investigation, ResearchResult
from health_research.operational.events import EventBus

NotificationLevel = Literal["notify", "detail_only"]

_NOTIFIABLE_OUTCOMES: frozenset[str] = frozenset({"answered", "partially_answered"})
_SPECULATIVE_KINDS: frozenset[str] = frozenset(
    {
        ClaimKind.HYPOTHESIS.value,
        ClaimKind.INTERPRETATION.value,
        ClaimKind.ASSUMPTION.value,
        ClaimKind.PREDICTION.value,
    }
)


def _resolve_extra(services_like: Any, name: str, default: Any = None) -> Any:
    if services_like is None:
        return default
    val = getattr(services_like, name, None)
    if val is not None:
        return val
    extras = getattr(services_like, "extras", None)
    if isinstance(extras, dict) and name in extras:
        return extras[name]
    return default


def _kind_name(kind: Any) -> str:
    raw = kind.value if hasattr(kind, "value") else kind
    return str(raw).strip().casefold()


class ReviewPolicy:
    """Classifies completed investigations into user-facing notifications vs detail-only."""

    def __init__(self, services_like: Any = None) -> None:
        self.knowledge = _resolve_extra(services_like, "knowledge")
        self.events: EventBus | None = _resolve_extra(services_like, "events")
        if (
            self.events is None
            and services_like is not None
            and getattr(services_like, "db", None) is not None
        ):
            self.events = EventBus(services_like.db)

    @staticmethod
    def classify(
        result: ResearchResult,
        published_kinds: Sequence[str],
    ) -> NotificationLevel:
        """Return 'notify' only for non-speculative, evidence-backed answered outcomes (A26)."""
        if result.outcome not in _NOTIFIABLE_OUTCOMES:
            return "detail_only"
        if not result.evidence_ids:
            return "detail_only"
        has_substantive_claim = any(_kind_name(k) not in _SPECULATIVE_KINDS for k in published_kinds)
        if not has_substantive_claim:
            return "detail_only"
        return "notify"

    def resolve_published_kinds(
        self,
        result: ResearchResult,
        *,
        knowledge: Any = None,
    ) -> list[str]:
        """Look up ClaimKind values for claim version IDs referenced in a ResearchResult."""
        reader = knowledge or self.knowledge
        if reader is None or not result.published_claim_version_ids:
            return []
        kinds: list[str] = []
        for version_id in result.published_claim_version_ids:
            try:
                version = reader.get_claim_version(version_id)
            except KeyError:
                continue
            kinds.append(_kind_name(version.kind))
        return kinds

    def record_outcome(
        self,
        investigation: Investigation,
        result: ResearchResult,
        *,
        published_kinds: Sequence[str] | None = None,
        knowledge: Any = None,
        events: EventBus | None = None,
    ) -> NotificationLevel:
        """Classify a completed investigation outcome and publish the notification decision event."""
        kinds = (
            [_kind_name(k) for k in published_kinds]
            if published_kinds is not None
            else self.resolve_published_kinds(result, knowledge=knowledge)
        )
        decision = self.classify(result, kinds)
        topic = "investigation.notify" if decision == "notify" else "investigation.detail_only"
        bus = events or self.events
        if bus is not None:
            bus.publish(
                topic,
                {
                    "investigation_id": investigation.id,
                    "workspace_id": investigation.workspace_id,
                    "decision": decision,
                    "outcome": result.outcome,
                    "summary": result.summary,
                    "published_claim_version_ids": list(result.published_claim_version_ids),
                    "published_kinds": kinds,
                    "evidence_ids": list(result.evidence_ids),
                    "limitations": list(result.limitations),
                },
                workspace_id=investigation.workspace_id,
                subject_id=investigation.id,
            )
        return decision
