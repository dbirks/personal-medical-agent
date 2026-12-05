from __future__ import annotations

import pytest

from health_research.literature.privacy import check_outbound_query


@pytest.mark.parametrize(
    ("query", "identifiers", "reason"),
    [
        ("TESTY mcfixture cough", ["Testy McFixture"], "contains a known identifier"),
        ("test@example.com", [], "contains an email address"),
        ("212-555-0199", [], "contains a phone number"),
        ("123-45-6789", [], "contains an SSN-like number"),
        ("123 Main Street", [], "contains a street address"),
        ("MRN 1234567", [], "contains a long identifying number"),
        ("x" * 301, [], "contains a raw-text dump"),
    ],
)
def test_blocked_categories(query, identifiers, reason):
    result = check_outbound_query(query, known_identifiers=identifiers)
    assert not result.allowed
    assert reason in result.reasons


@pytest.mark.parametrize(
    "query", ["metformin vitamin B12 deficiency", "NCT01234567 outcomes", "PMID 12345678"]
)
def test_allowed_queries(query):
    result = check_outbound_query(query)
    assert result.allowed
    assert result.sanitized == query
    assert result.reasons == []


@pytest.mark.parametrize(("date", "year"), [("2020-04-23", "2020"), ("03/04/2021", "2021")])
def test_date_redacted(date, year):
    result = check_outbound_query(f"cough {date}")
    assert result.allowed
    assert result.sanitized == f"cough {year}"


def test_identifier_substring_is_allowed():
    assert check_outbound_query("metformin", known_identifiers=["formin"]).allowed
