from __future__ import annotations

import pytest
from pydantic import ValidationError

from health_research.domain.knowledge import (
    ASSOCIATION_RELS,
    DEPENDENCY_RELS,
    REL_ENDPOINTS,
    ArgumentProposal,
    Assessment,
    ClaimKind,
    ClaimProposal,
    KnowledgeChangeset,
    KnowledgeChangesetPayload,
    RelType,
    normalize_statement,
)


def claim(**changes: object) -> dict:
    data = {
        "local_id": "local:c1",
        "statement": "A fictional hypothesis",
        "kind": "hypothesis",
        "subject": "patient",
        "scope": "personal",
        "polarity": "uncertain",
        "experiencer": "patient",
        "temporal_status": "current",
        "assessment": "unexamined",
        "assessment_reason": "Not yet evaluated",
        "motivation": "A fictional observation",
    }
    data.update(changes)
    return data


def argument(**changes: object) -> dict:
    data = {
        "local_id": "local:arg1",
        "conclusion_ref": "local:c1",
        "premise_refs": ["local:c1"],
        "warrant": "The premise bears on the conclusion.",
        "relation": "supports",
        "applicability": "Fictional example",
    }
    data.update(changes)
    return data


def test_enum_values_and_relationship_coverage() -> None:
    assert {v.value for v in ClaimKind} == {
        "documented_fact",
        "personal_observation",
        "general_medical",
        "derived_result",
        "hypothesis",
        "assumption",
        "prediction",
        "interpretation",
    }
    assert {v.value for v in Assessment} == {
        "unexamined",
        "provisionally_supported",
        "contested",
        "inconclusive",
        "contradicted",
    }
    assert set(REL_ENDPOINTS) == set(RelType)
    assert all(REL_ENDPOINTS.values())
    assert ASSOCIATION_RELS.isdisjoint(DEPENDENCY_RELS)


def test_extra_fields_rejected() -> None:
    with pytest.raises(ValidationError, match="Extra inputs"):
        ClaimProposal(**claim(unexpected=True))


def test_fact_requires_support_with_precise_path() -> None:
    with pytest.raises(ValidationError) as exc:
        KnowledgeChangesetPayload.model_validate(
            {
                "rationale": "Fictional test",
                "create_claims": [claim(kind="documented_fact")],
            }
        )
    assert exc.value.errors()[0]["loc"] == ("create_claims", 0, "evidence_citations")


def test_hypothesis_and_undercut() -> None:
    assert ClaimProposal(**claim()).evidence_citations == []
    with pytest.raises(ValidationError, match="target_argument_ref"):
        ArgumentProposal(**argument(relation="undercuts"))


def test_local_references_and_duplicates() -> None:
    with pytest.raises(ValidationError, match="undefined local ref"):
        KnowledgeChangesetPayload.model_validate({"rationale": "test", "create_arguments": [argument()]})
    with pytest.raises(ValidationError, match="duplicate local IDs"):
        KnowledgeChangesetPayload.model_validate(
            {
                "rationale": "test",
                "create_claims": [claim(), claim()],
            }
        )


def test_full_changeset_json_round_trip() -> None:
    data = {
        "operation_id": "op-1",
        "investigation_id": "inv-1",
        "workspace_id": "ws-1",
        "expected_patient_generation": 1,
        "payload": {
            "rationale": "Fictional test",
            "read_versions": [{"id": "c-old", "version_id": "v-old"}],
            "create_assertions": [
                {
                    "local_id": "local:a1",
                    "statement": "Fictional note",
                    "subject": "patient",
                    "experiencer": "patient",
                    "polarity": "affirmed",
                    "temporal_status": "current",
                    "attributed_to": "Testy McFixture",
                    "citations": [
                        {
                            "source_version_id": "source-1",
                            "artifact_hash": "hash",
                            "locator": {"format": "user_message"},
                            "excerpt": "Fictional note",
                        }
                    ],
                }
            ],
            "create_claims": [claim(supporting_assertion_refs=["local:a1"])],
            "create_arguments": [argument(premise_refs=["local:a1"])],
            "create_relationships": [{"rel_type": "ASSERTS", "from_ref": "local:a1", "to_ref": "local:c1"}],
            "revise_claims": [
                {
                    "claim_id": "c-old",
                    "expected_current_version_id": "v-old",
                    "new": {k: v for k, v in claim().items() if k != "local_id"},
                    "reason": "review",
                }
            ],
            "revise_arguments": [
                {
                    "argument_id": "arg-old",
                    "expected_current_version_id": "av-old",
                    "new": {k: v for k, v in argument().items() if k != "local_id"},
                    "reason": "review",
                }
            ],
            "merge_candidates": [
                {
                    "claim_a": "local:c1",
                    "claim_b": "c-old",
                    "verdict": "uncertain",
                    "subject_comparison": "same",
                    "temporal_comparison": "unknown",
                    "polarity_comparison": "same",
                    "attribution_comparison": "unknown",
                    "rationale": "Needs review",
                }
            ],
            "trigger_refs": ["local:a1"],
        },
    }
    changeset = KnowledgeChangeset.model_validate(data)
    assert KnowledgeChangeset.model_validate_json(changeset.model_dump_json()) == changeset
    assert normalize_statement("  TEST  Statement...  ") == "test statement"
