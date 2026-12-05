from __future__ import annotations

from pathlib import Path

import pytest

from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset, KnowledgeChangesetPayload
from health_research.ids import new_id
from health_research.operational.workspaces import WorkspaceRepo
from health_research.services import build_services

LIT = Path(__file__).resolve().parents[2] / "fixtures" / "literature" / "fictional"


@pytest.fixture
def paper_case(tmp_settings):
    svc = build_services(tmp_settings)
    try:
        ws = WorkspaceRepo(svc.db).create("Testy McFixture", "synthetic").id
        catalog, vault = svc.extras["catalog"], svc.extras["vault"]

        def add(name):
            raw = (LIT / name).read_bytes()
            source = catalog.upsert_source(ws, "publication", "fixture", name)
            sha = vault.put(raw, "application/json")
            return catalog.add_version(
                workspace_id=ws,
                source_id=source,
                kind="publication",
                raw_blob_sha256=sha,
                media_type="application/json",
                content_hash=sha,
                access_level="full_text",
            )[0]

        first = add("paper1.json")
        ref = svc.extras["citations"].issue(
            workspace_id=ws,
            investigation_id="inv_setup",
            execution_id="exec_setup",
            source_version_id=first,
            locator=Locator(format="json_pointer", json_pointer="/abstract"),
        )
        claims = []
        for local_id, statement in [
            ("match", "Fictionalol improves fictional symptoms in adults"),
            ("other", "Routine dental cleaning occurred"),
        ]:
            claims.append(
                {
                    "local_id": f"local:{local_id}",
                    "statement": statement,
                    "kind": "general_medical",
                    "subject": "adults",
                    "scope": "general",
                    "polarity": "affirmed",
                    "experiencer": "other",
                    "temporal_status": "current",
                    "assessment": "provisionally_supported",
                    "assessment_reason": "Fixture",
                    "evidence_citations": [ref],
                }
            )
        gen = WorkspaceRepo(svc.db).generation(ws)
        cs = KnowledgeChangeset(
            operation_id=new_id("op"),
            investigation_id="inv_setup",
            workspace_id=ws,
            expected_patient_generation=gen,
            payload=KnowledgeChangesetPayload(rationale="Fixture", create_claims=claims),
        )
        result = svc.extras["publisher"].commit(cs, current_generation=gen, author="fixture")
        assert result.status == "accepted", result.errors
        second = add("paper2.json")
        yield svc, ws, second, result.id_map
    finally:
        svc.close()


def test_a12_matching_claim_gets_conflict_review(paper_case):
    svc, ws, source, ids = paper_case
    report = svc.extras["triggers"].on_new_source(ws, source, cause_event_id="manual-paper")
    assert report.affected_claim_ids == [ids["local:match"]]
    row = svc.db.query_one(
        "SELECT objective_json FROM investigations WHERE id=?", (report.investigation_ids[0],)
    )
    assert "conflict" in row["objective_json"]


def test_a12_no_monitor_and_repeated_event_deduped(paper_case):
    svc, ws, source, _ = paper_case
    assert not svc.db.query("SELECT id FROM investigations WHERE workspace_id=?", (ws,))
    triggers = svc.extras["triggers"]
    first = triggers.on_new_source(ws, source, cause_event_id="manual-paper")
    assert len(first.job_ids) == 1
    assert len(svc.db.query("SELECT id FROM jobs WHERE workspace_id=?", (ws,))) == 1
    again = triggers.on_new_source(ws, source, cause_event_id="another-event")
    assert again.deduped and not again.job_ids
    assert len(svc.db.query("SELECT id FROM jobs WHERE workspace_id=?", (ws,))) == 1


def test_a12_unrelated_claim_untouched(paper_case):
    svc, ws, source, ids = paper_case
    knowledge = svc.extras["knowledge"]
    before = knowledge.get_claim(ids["local:other"])
    report = svc.extras["triggers"].on_new_source(ws, source, cause_event_id="manual-paper")
    assert ids["local:other"] not in report.affected_claim_ids
    assert knowledge.get_claim(ids["local:other"]) == before
