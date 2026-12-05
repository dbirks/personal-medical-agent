"""Provisional knowledge kinds: is_provisional table + support validation (spec §8, §22)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from health_research.domain.common import CitationRef, Locator
from health_research.domain.knowledge import (
    PROVISIONAL_KINDS,
    Assessment,
    ClaimKind,
    ClaimVersionInput,
    ClaimVersionView,
    is_provisional,
)


def make_citation() -> CitationRef:
    return CitationRef(
        source_version_id="sv-fixture-1",
        artifact_hash="sha256-fixture",
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
        excerpt="Fictional passage",
    )


def version(
    kind: ClaimKind,
    *,
    assessment: Assessment = Assessment.UNEXAMINED,
    citations: list[CitationRef] | None = None,
    refs: list[str] | None = None,
    motivation: str | None = None,
) -> ClaimVersionInput:
    return ClaimVersionInput(
        statement="Fictional fixture statement (Testy McFixture)",
        kind=kind,
        subject="patient",
        scope="personal",
        polarity="affirmed",
        experiencer="patient",
        temporal_status="current",
        assessment=assessment,
        assessment_reason="fixture",
        evidence_citations=citations or [],
        supporting_assertion_refs=refs or [],
        motivation=motivation,
    )


def view(
    kind: ClaimKind, *, citations: list[CitationRef] | None = None, refs: list[str] | None = None
) -> ClaimVersionView:
    return ClaimVersionView(
        **version(kind, citations=citations, refs=refs, motivation="fixture").model_dump(),
        id="cv-fixture",
        claim_id="cl-fixture",
        revision=1,
        staleness="current",
        created_at="2026-01-01T00:00:00Z",
        operation_id="op-fixture",
    )


def test_provisional_kinds_membership() -> None:
    assert PROVISIONAL_KINDS == {
        ClaimKind.HYPOTHESIS,
        ClaimKind.ASSUMPTION,
        ClaimKind.PREDICTION,
        ClaimKind.INTERPRETATION,
    }


@pytest.mark.parametrize(
    ("kind", "citations", "refs", "expected"),
    [
        (ClaimKind.HYPOTHESIS, [], [], True),
        (ClaimKind.HYPOTHESIS, [make_citation()], ["la"], True),  # still provisional once supported
        (ClaimKind.ASSUMPTION, [], [], True),
        (ClaimKind.ASSUMPTION, [make_citation()], [], True),
        (ClaimKind.PREDICTION, [], [], True),
        (ClaimKind.PREDICTION, [make_citation()], ["la"], True),
        (ClaimKind.INTERPRETATION, [], [], True),
        (ClaimKind.INTERPRETATION, [make_citation()], [], False),
        (ClaimKind.INTERPRETATION, [], ["la"], False),
        (ClaimKind.DOCUMENTED_FACT, [make_citation()], [], False),
        (ClaimKind.PERSONAL_OBSERVATION, [make_citation()], [], False),
        (ClaimKind.GENERAL_MEDICAL, [make_citation()], [], False),
        (ClaimKind.DERIVED_RESULT, [], ["la"], False),
    ],
)
def test_is_provisional_table(kind, citations, refs, expected) -> None:
    assert (
        is_provisional(kind, version(kind, citations=citations, refs=refs, motivation="fixture")) is expected
    )


def test_is_provisional_reads_claim_version_view() -> None:
    unsupported = view(ClaimKind.INTERPRETATION)
    assert is_provisional(ClaimKind.INTERPRETATION, unsupported) is True
    via_citations = view(ClaimKind.INTERPRETATION, citations=[make_citation()])
    assert is_provisional(ClaimKind.INTERPRETATION, via_citations) is False
    via_assertions = view(ClaimKind.INTERPRETATION, refs=["la"])
    assert is_provisional(ClaimKind.INTERPRETATION, via_assertions) is False


@pytest.mark.parametrize("kind", [ClaimKind.INTERPRETATION, ClaimKind.PREDICTION])
@pytest.mark.parametrize("assessment", [a for a in Assessment if a is not Assessment.UNEXAMINED])
def test_unsupported_interpretation_or_prediction_rejected_without_unexamined(kind, assessment) -> None:
    with pytest.raises(ValidationError) as exc_info:
        version(kind, assessment=assessment)
    assert "unsupported interpretation/prediction must stay unexamined" in str(exc_info.value)


@pytest.mark.parametrize("kind", [ClaimKind.INTERPRETATION, ClaimKind.PREDICTION])
def test_unsupported_interpretation_or_prediction_accepted_unexamined(kind) -> None:
    claim = version(kind)
    assert claim.assessment is Assessment.UNEXAMINED
    assert is_provisional(kind, claim)


@pytest.mark.parametrize("support", ["citations", "assertions"])
def test_supported_interpretation_accepted_with_provisionally_supported(support) -> None:
    citations = [make_citation()] if support == "citations" else None
    refs = ["la"] if support == "assertions" else None
    claim = version(
        ClaimKind.INTERPRETATION,
        assessment=Assessment.PROVISIONALLY_SUPPORTED,
        citations=citations,
        refs=refs,
    )
    assert not is_provisional(ClaimKind.INTERPRETATION, claim)


def test_assumption_without_support_is_accepted() -> None:
    claim = version(ClaimKind.ASSUMPTION, motivation="Fictional motivation")
    assert not claim.evidence_citations
    assert not claim.supporting_assertion_refs
    assert is_provisional(ClaimKind.ASSUMPTION, claim)
