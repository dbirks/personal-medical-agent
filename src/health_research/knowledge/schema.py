"""LadybugDB graph schema: versioned DDL migrations (spec §7.1, §7.3).

Node tables mirror the §7.1 knowledge objects; rel tables carry the §7.3
relationship vocabulary. JSON blobs and ISO-8601 timestamps are STRING.

Ladybug DDL caveats (spike S0-C):

- Rel-table properties go *after* the endpoint pairs:
  ``CREATE REL TABLE R(FROM A TO B, id STRING, ...)``.
- Rel tables with multiple FROM/TO pairs work for DDL and queries, but
  ``EXPORT DATABASE`` (the only supported backup mechanism, spec §10) rejects
  them ("connects multiple node pairs ... not supported for icebug-disk CSR
  export yet"). Every rel table here therefore has exactly one endpoint pair;
  a vocabulary entry with several endpoint types maps to several concrete
  tables, named ``<REL>_<FROM>_TO_<TO>`` (see ``REL_TABLES``).
"""

from __future__ import annotations

REL_PROPERTIES = "id STRING, active BOOLEAN, rationale STRING, operation_id STRING, created_at STRING"

#: §7.3 relationship vocabulary: name -> endpoint (source, target) pairs.
RELATIONS: dict[str, list[tuple[str, str]]] = {
    "EXTRACTED_FROM": [("Assertion", "EvidenceVersion")],
    "ASSERTS": [("Assertion", "ClaimVersion")],
    "DERIVED_FROM": [("ClaimVersion", "ClaimVersion")],
    "HAS_VERSION": [("Claim", "ClaimVersion"), ("Argument", "ArgumentVersion")],
    "SUPERSEDES": [("ClaimVersion", "ClaimVersion"), ("ArgumentVersion", "ArgumentVersion")],
    "HAS_PREMISE": [("ArgumentVersion", "ClaimVersion"), ("ArgumentVersion", "Assertion")],
    "HAS_BACKING": [("ArgumentVersion", "EvidenceVersion"), ("ArgumentVersion", "ClaimVersion")],
    "CONCLUDES": [("ArgumentVersion", "ClaimVersion")],
    "SUPPORTS": [
        ("ArgumentVersion", "ClaimVersion"),
        ("Assertion", "ClaimVersion"),
        ("ClaimVersion", "ClaimVersion"),
    ],
    "CONTRADICTS": [
        ("ArgumentVersion", "ClaimVersion"),
        ("Assertion", "ClaimVersion"),
        ("ClaimVersion", "ClaimVersion"),
    ],
    "UNDERCUTS": [("ArgumentVersion", "ArgumentVersion")],
    "DEPENDS_ON": [("ClaimVersion", "ClaimVersion")],
    "EXPLAINS": [("ClaimVersion", "ClaimVersion")],
    "COMPETES_WITH": [("Claim", "Claim")],
    "REFINES": [("Claim", "Claim")],
    "EQUIVALENT_TO": [("Claim", "Claim")],
    "RELATED_TO": [
        ("Claim", "Claim"),
        ("Claim", "ClaimVersion"),
        ("Claim", "Argument"),
        ("Claim", "EvidenceVersion"),
        ("Claim", "Topic"),
        ("Assertion", "Claim"),
    ],
    "IN_TOPIC": [
        ("Claim", "Topic"),
        ("ClaimVersion", "Topic"),
        ("Argument", "Topic"),
        ("Assertion", "Topic"),
        ("EvidenceVersion", "Topic"),
    ],
    "REQUIRES_INFORMATION": [
        ("Claim", "Gap"),
        ("ClaimVersion", "Gap"),
        ("Argument", "Gap"),
    ],
}

NODE_TABLES: list[str] = [
    (
        "CREATE NODE TABLE EvidenceVersion(id STRING PRIMARY KEY, workspace_id STRING, kind STRING,"
        " status STRING, eligibility STRING, catalog_version_id STRING)"
    ),
    (
        "CREATE NODE TABLE Assertion(id STRING PRIMARY KEY, workspace_id STRING, statement STRING,"
        " subject STRING, polarity STRING, qualifiers_json STRING, effective_time_json STRING,"
        " citations_json STRING, extraction_execution_id STRING, caveat STRING, created_at STRING)"
    ),
    (
        "CREATE NODE TABLE Claim(id STRING PRIMARY KEY, workspace_id STRING, kind STRING, scope STRING,"
        " current_version_id STRING, lifecycle STRING, staleness STRING, created_at STRING)"
    ),
    (
        "CREATE NODE TABLE ClaimVersion(id STRING PRIMARY KEY, claim_id STRING, workspace_id STRING,"
        " revision INT64, statement STRING, kind STRING, subject STRING, scope STRING, polarity STRING,"
        " qualifiers_json STRING, effective_time_json STRING, concept_codes_json STRING,"
        " assessment STRING, assessment_reason STRING, staleness STRING, author STRING,"
        " operation_id STRING, created_at STRING)"
    ),
    (
        "CREATE NODE TABLE Argument(id STRING PRIMARY KEY, workspace_id STRING,"
        " current_version_id STRING, lifecycle STRING, staleness STRING, created_at STRING)"
    ),
    (
        "CREATE NODE TABLE ArgumentVersion(id STRING PRIMARY KEY, argument_id STRING, workspace_id STRING,"
        " revision INT64, relation STRING, warrant STRING, applicability STRING, limitations_json STRING,"
        " staleness STRING, operation_id STRING, created_at STRING)"
    ),
    (
        "CREATE NODE TABLE Revision(id STRING PRIMARY KEY, workspace_id STRING, operation_id STRING,"
        " author STRING, reason STRING, trigger STRING, changed_ids_json STRING, created_at STRING)"
    ),
    (
        "CREATE NODE TABLE PublicationReceipt(operation_id STRING PRIMARY KEY, digest STRING,"
        " workspace_id STRING, revision_id STRING, created_at STRING)"
    ),
    "CREATE NODE TABLE Topic(id STRING PRIMARY KEY, workspace_id STRING, label STRING, created_at STRING)",
    (
        "CREATE NODE TABLE Gap(id STRING PRIMARY KEY, workspace_id STRING, question STRING, why STRING,"
        " status STRING, reopen_condition STRING, created_at STRING)"
    ),
]


def rel_table_name(rel: str, source: str, target: str) -> str:
    """Concrete rel-table name for one endpoint pair of a vocabulary entry."""
    if len(RELATIONS[rel]) == 1:
        return rel
    return f"{rel}_{source}_TO_{target}"


REL_TABLE_NAMES: dict[str, list[str]] = {
    rel: [rel_table_name(rel, source, target) for source, target in pairs] for rel, pairs in RELATIONS.items()
}

REL_TABLES: list[str] = [
    f"CREATE REL TABLE {rel_table_name(rel, source, target)}(FROM {source} TO {target}, {REL_PROPERTIES})"
    for rel, pairs in RELATIONS.items()
    for source, target in pairs
]

MIGRATIONS: list[tuple[int, str, list[str]]] = [(1, "initial", [*NODE_TABLES, *REL_TABLES])]
