from health_research.literature.privacy import check_outbound_query


def test_a29_privacy():
    for query in [
        "Testy McFixture cough",
        "test@example.com",
        "212-555-0199",
        "123-45-6789",
        "MRN 1234567",
        "123 Main Street",
    ]:
        assert not check_outbound_query(query, known_identifiers=["Testy McFixture"]).allowed
    assert check_outbound_query("metformin vitamin B12 deficiency").allowed
    result = check_outbound_query("cough 2020-04-23 and 03/04/2021")
    assert result.allowed and result.sanitized == "cough 2020 and 2021"
    assert check_outbound_query("PMID:12345678 NCT12345678").allowed
