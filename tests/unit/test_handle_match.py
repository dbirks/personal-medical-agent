from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai import ModelRetry

from health_research.domain.common import CitationRef, Locator
from health_research.domain.research import ResearchResult
from health_research.evidence.handle_match import normalize_handle, repair_ids, resolve_near_miss
from health_research.research.agent import validate_research_result

HANDLE = "cit_01M94Z9QX3EZ8724AQW59NS4VH"
OTHER = "cit_01K5H8TW2PJ6YD3RBC4MNZ0QF7"


def _miscopied(handle: str, *edits: tuple[int, str]) -> str:
    """Apply (index, replacement) edits to ``handle``; an empty replacement deletes the character."""
    chars = list(handle)
    for index, replacement in sorted(edits, key=lambda e: e[0], reverse=True):
        chars[index : index + 1] = list(replacement)
    return "".join(chars)


def test_exact_match_returns_candidate() -> None:
    assert resolve_near_miss(HANDLE, [HANDLE, OTHER]) == HANDLE


@pytest.mark.parametrize(
    "candidate",
    [
        _miscopied(HANDLE, (9, "")),  # one dropped character
        _miscopied(HANDLE, (12, "Z")),  # one substituted character
        _miscopied(HANDLE, (9, ""), (14, "Q"), (20, "5")),  # three edits
        _miscopied(HANDLE, (10, "Q9"), (12, "")),  # adjacent transposition (two substitutions)
    ],
)
def test_short_near_miss_resolves(candidate: str) -> None:
    assert candidate != HANDLE
    assert resolve_near_miss(candidate, [OTHER, HANDLE]) == HANDLE


def test_ambiguous_equal_distance_returns_none() -> None:
    known = ["cit_aaaa", "cit_0000"]
    assert resolve_near_miss("cit_xxxx", known) is None


def test_different_prefix_never_resolves() -> None:
    assert resolve_near_miss("sver_01M94Z9QX3EZ8724AQW59NS4V", [HANDLE]) is None
    assert resolve_near_miss(HANDLE, ["cv_01M94Z9QX3EZ8724AQW59NS4VH"]) is None
    assert (
        resolve_near_miss("cit_01M94Z9QX3EZ8724AQW59NS4V", ["noregistry_01M94Z9QX3EZ8724AQW59NS4VH"]) is None
    )


def test_distance_beyond_max_returns_none() -> None:
    assert resolve_near_miss("cit_aaaaa", ["cit_00000"]) is None
    assert resolve_near_miss("cit_01M94Z9QX3EZ8724AQW59NS4VH"[:20], [HANDLE]) is None


def test_length_difference_beyond_four_returns_none() -> None:
    assert resolve_near_miss("cit_aaaa", ["cit_00000000000000000000000000"]) is None


def test_no_underscore_returns_none() -> None:
    assert resolve_near_miss("cit", [HANDLE]) is None


def test_max_distance_is_configurable() -> None:
    candidate = _miscopied(HANDLE, (9, ""), (10, ""))
    assert resolve_near_miss(candidate, [HANDLE], max_distance=1) is None
    assert resolve_near_miss(candidate, [HANDLE], max_distance=2) == HANDLE

    five_edits = _miscopied(HANDLE, (4, "Z"), (5, "Z"), (6, "Z"), (7, "Z"), (8, "Z"))
    assert resolve_near_miss(five_edits, [HANDLE]) is None
    assert resolve_near_miss(five_edits, [HANDLE], max_distance=5) == HANDLE

    # length difference is still capped at four, however large max_distance is
    assert resolve_near_miss("cit_aaaa", ["cit_000000000000"], max_distance=9) is None


@pytest.mark.parametrize(
    "noisy",
    [f'"{HANDLE}"', f"`{HANDLE}`", f"{HANDLE},", f"{HANDLE}:", f"  '{HANDLE}'  ", f"“{HANDLE}”:"],
)
def test_surrounding_noise_is_stripped_before_matching(noisy: str) -> None:
    assert normalize_handle(noisy) == HANDLE
    assert resolve_near_miss(noisy, [HANDLE]) == HANDLE


def test_empty_known_set_returns_none() -> None:
    assert resolve_near_miss(HANDLE, []) is None


def test_repair_ids_repairs_miscopies_and_reports_the_rest() -> None:
    forged = "cit_ffffffffffffffffffffffff"
    fixed, unresolved = repair_ids([HANDLE, _miscopied(OTHER, (9, "")), forged], [HANDLE, OTHER])
    assert fixed == [HANDLE, OTHER, forged]
    assert unresolved == [forged]


def test_repair_ids_passes_through_exact_ids() -> None:
    fixed, unresolved = repair_ids([HANDLE, OTHER], {HANDLE, OTHER})
    assert fixed == [HANDLE, OTHER]
    assert unresolved == []


def _citation_ref(handle: str, source_version_id: str) -> CitationRef:
    return CitationRef(
        handle=handle,
        source_version_id=source_version_id,
        artifact_hash="0" * 64,
        locator=Locator(format="text_span", start=0, end=10),
        excerpt="Testy McFixture LDL cholesterol 168 mg/dL",
        retrieved_by_execution_id="exec_1",
        access_level="record",
    )


def _run_deps(
    refs: list[CitationRef],
    accepted: set[str],
) -> Any:
    return SimpleNamespace(
        investigation_id="inv_test_1",
        run_id="run_test_1",
        accepted_claim_version_ids=accepted,
        db=SimpleNamespace(query=lambda sql, params: []),
        citations=SimpleNamespace(handles_for_investigation=lambda investigation_id: list(refs)),
    )


def _result(**kwargs: Any) -> ResearchResult:
    return ResearchResult(
        summary="Testy McFixture lipid review.",
        outcome="answered",
        termination_reason="Done",
        **kwargs,
    )


def test_output_validator_repairs_miscopied_evidence_id() -> None:
    deps = _run_deps([_citation_ref(HANDLE, "sver_1"), _citation_ref(OTHER, "sver_2")], set())
    result = _result(evidence_ids=[_miscopied(HANDLE, (9, "")), OTHER])

    repaired = validate_research_result(deps, result)

    assert repaired.evidence_ids == [HANDLE, OTHER]
    assert repaired.model_dump() != result.model_dump()


def test_output_validator_repairs_miscopied_claim_version_id() -> None:
    claim_id = "cv_01M94Z9QX3EZ8724AQW59NS4VH"
    deps = _run_deps([], {claim_id})

    repaired = validate_research_result(
        deps, _result(published_claim_version_ids=[_miscopied(claim_id, (10, ""))])
    )

    assert repaired.published_claim_version_ids == [claim_id]


def test_output_validator_still_rejects_unread_evidence_and_lists_valid_handles() -> None:
    deps = _run_deps([_citation_ref(HANDLE, "sver_1")], set())
    forged = "cit_ffffffffffffffffffffffff"

    with pytest.raises(ModelRetry) as exc_info:
        validate_research_result(deps, _result(evidence_ids=[HANDLE, forged]))

    message = str(exc_info.value.message)
    assert "evidence_ids contains IDs not read in this investigation" in message
    assert forged in message
    assert "Valid handles include:" in message
    assert HANDLE in message


def test_output_validator_rejects_unaccepted_claim_version_id() -> None:
    deps = _run_deps([], {"cv_01M94Z9QX3EZ8724AQW59NS4VH"})

    with pytest.raises(ModelRetry) as exc_info:
        validate_research_result(deps, _result(published_claim_version_ids=["cv_forged_123"]))

    assert "not accepted in this run" in str(exc_info.value.message)


def test_output_validator_leaves_clean_result_untouched() -> None:
    deps = _run_deps([_citation_ref(HANDLE, "sver_1")], set())
    result = _result(evidence_ids=[HANDLE, "sver_1"])

    assert validate_research_result(deps, result) is result
