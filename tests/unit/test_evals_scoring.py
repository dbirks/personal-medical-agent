from __future__ import annotations

import pytest

from health_research.evals.scoring import score_scenario


def test_finished() -> None:
    assert score_scenario({}, {"status": "completed"})[0] == 1
    assert score_scenario({}, {})[0] == 0


def test_outcome_in() -> None:
    expect = {"outcome_in": ["answered"]}
    assert score_scenario(expect, {"outcome": {"outcome": "answered"}})[1][1]["passed"]
    assert not score_scenario(expect, {})[1][1]["passed"]


def test_summary_must_match() -> None:
    expect = {"summary_must_match": [r"2021-03-0?5", "(?i)cough"]}
    assert score_scenario(expect, {"outcome": {"summary": "Cough 2021-03-05"}})[1][1]["passed"]
    assert not score_scenario(expect, {})[1][1]["passed"]


def test_summary_must_not_match() -> None:
    expect = {"summary_must_not_match": ["(?i)diagnosed"]}
    assert score_scenario(expect, {})[1][1]["passed"]
    assert not score_scenario(expect, {"outcome": {"summary": "Diagnosed"}})[1][1]["passed"]


@pytest.mark.parametrize(
    ("key", "field"),
    [("min_citations", "evidence_ids"), ("min_published_claims", "published_claim_version_ids")],
)
def test_minimum_counts(key: str, field: str) -> None:
    assert score_scenario({key: 1}, {"outcome": {field: ["id"]}})[1][1]["passed"]
    assert not score_scenario({key: 1}, {})[1][1]["passed"]


def test_care_notice() -> None:
    assert score_scenario({"care_notice": True}, {"care_notice": "seek care"})[1][1]["passed"]
    assert not score_scenario({"care_notice": True}, {})[1][1]["passed"]


def test_limitations() -> None:
    expect = {"limitations_must_match": ["(?i)literature"]}
    assert score_scenario(expect, {"outcome": {"limitations": ["No literature"]}})[1][1]["passed"]
    assert not score_scenario(expect, {})[1][1]["passed"]


def test_score_fraction() -> None:
    score, checks = score_scenario({"min_citations": 1}, {"status": "completed"})
    assert score == 0.5 and len(checks) == 2
