"""Profile projection + Home profile API (spec §15.2, §16.2 Home)."""

from __future__ import annotations

import itertools
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_knowledge import router as knowledge_router
from health_research.api.routes_profile import CatalogLookup
from health_research.api.routes_profile import router as profile_router
from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.domain.research import InvestigationStatus, PriorityClass, ResearchObjective
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.service import KnowledgeService
from health_research.operational.events import EventBus
from health_research.operational.investigations import InvestigationRepo
from health_research.research.profile import PROFILE_LIMITATION, ProfileProjection

WS = "ws"
_counter = itertools.count(1)


@pytest.fixture
def real(db, tmp_path):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('ws', 'Fixture', 'synthetic')")
    vault = Vault(tmp_path / "vault", db)
    catalog = Catalog(db)
    registry = CitationRegistry(db, vault, catalog)
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    refs = []
    for kind, data, media, locator in [
        (
            "fhir",
            b'{"resourceType":"Observation","valueString":"fictional finding"}',
            "application/fhir+json",
            Locator(format="json_pointer", json_pointer="/valueString"),
        ),
        (
            "clinical_document",
            b"Fictional note text",
            "text/plain",
            Locator(format="text_span", start=0, end=14),
        ),
    ]:
        source = catalog.upsert_source(WS, kind, "fixture", kind)
        blob = vault.put(data, media)
        version, _ = catalog.add_version(
            workspace_id=WS, source_id=source, kind=kind, raw_blob_sha256=blob, media_type=media
        )
        refs.append(
            registry.issue(
                workspace_id=WS,
                investigation_id="inv",
                execution_id="exec",
                source_version_id=version,
                locator=locator,
            )
        )
    knowledge = KnowledgeService(graph, registry, catalog)
    yield SimpleNamespace(
        knowledge=knowledge,
        refs=refs,
        events=EventBus(db),
        db=db,
        catalog=catalog,
        vault=vault,
        registry=registry,
    )
    graph.close()


def publish(knowledge, refs, statement, kind="documented_fact", assertion_cites=None, claim_cites=None):
    n = next(_counter)
    claim = {
        "local_id": "lc",
        "statement": statement,
        "kind": kind,
        "subject": "patient",
        "scope": "personal",
        "polarity": "affirmed",
        "experiencer": "patient",
        "temporal_status": "current",
        "assessment": "unexamined",
        "assessment_reason": "fixture",
        "supporting_assertion_refs": ["la"],
        "evidence_citations": [refs[1]] if claim_cites is None else claim_cites,
    }
    if kind == "hypothesis":
        claim["motivation"] = "fixture motivation"
    changeset = KnowledgeChangeset(
        operation_id=f"op-profile-{n}",
        investigation_id="inv",
        workspace_id=WS,
        expected_patient_generation=1,
        payload={
            "rationale": "fixture",
            "create_assertions": [
                {
                    "local_id": "la",
                    "statement": statement,
                    "subject": "patient",
                    "experiencer": "patient",
                    "polarity": "affirmed",
                    "temporal_status": "current",
                    "citations": [refs[0]] if assertion_cites is None else assertion_cites,
                    "attributed_to": "Testy McFixture",
                }
            ],
            "create_claims": [claim],
        },
    )
    result = knowledge.commit(changeset, current_generation=1, author="fixture")
    assert result.status == "accepted", result
    return result.id_map["lc"]


def publish_unsupported_interpretation(knowledge):
    """Publish an interpretation with no citations and no supporting assertions (always provisional)."""
    n = next(_counter)
    changeset = KnowledgeChangeset(
        operation_id=f"op-profile-interpretation-{n}",
        investigation_id="inv",
        workspace_id=WS,
        expected_patient_generation=1,
        payload={
            "rationale": "fixture",
            "create_claims": [
                {
                    "local_id": "lc",
                    "statement": "Interpretation: the fictional symptom pattern may relate to sleep (fictional)",
                    "kind": "interpretation",
                    "subject": "patient",
                    "scope": "personal",
                    "polarity": "uncertain",
                    "experiencer": "patient",
                    "temporal_status": "current",
                    "assessment": "unexamined",
                    "assessment_reason": "Fixture: no evidence read yet",
                    "evidence_citations": [],
                    "supporting_assertion_refs": [],
                }
            ],
        },
    )
    result = knowledge.commit(changeset, current_generation=1, author="fixture")
    assert result.status == "accepted", result
    return result.id_map["lc"]


def fhir_ref(real, resource_type, rid):
    """Issue a citation for a FHIR source carrying a resource_type external identifier."""
    source = real.catalog.upsert_source(
        WS, "fhir", "fixture", rid, {"resource_type": resource_type, "id": rid}
    )
    payload = f'{{"resourceType": "{resource_type}", "id": "{rid}"}}'.encode()
    blob = real.vault.put(payload, "application/fhir+json")
    version, _ = real.catalog.add_version(
        workspace_id=WS,
        source_id=source,
        kind="fhir",
        raw_blob_sha256=blob,
        media_type="application/fhir+json",
    )
    return real.registry.issue(
        workspace_id=WS,
        investigation_id="inv",
        execution_id="exec",
        source_version_id=version,
        locator=Locator(format="json_pointer", json_pointer="/resourceType"),
    )


def projection(real):
    return ProfileProjection(
        real.knowledge, InvestigationRepo(real.db), real.events, sources=CatalogLookup(real.catalog)
    )


def create_investigation(db, question):
    repo = InvestigationRepo(db)
    return repo.create(
        WS,
        ResearchObjective(
            question=question,
            motivation="",
            expected_contribution="",
            mode="directed",
            context_policy="informed",
        ),
        origin="user",
        priority=PriorityClass.USER_DIRECTED,
        generation=1,
    )


def _app(real):
    app = FastAPI()
    app.state.services = SimpleNamespace(
        db=real.db, extras={"knowledge": real.knowledge, "events": real.events}
    )
    app.include_router(profile_router)
    app.include_router(knowledge_router)
    return TestClient(app)


def test_empty_workspace_profile(real):
    profile = projection(real).build(WS)
    for section in (
        "problems_history",
        "medications",
        "allergies",
        "results",
        "procedures",
        "immunizations",
        "other",
    ):
        assert getattr(profile, section) == []
    assert profile.hypotheses_detail_count == 0
    assert PROFILE_LIMITATION in profile.limitations
    assert profile.coverage is None  # timeline module is in progress -> graceful null
    assert profile.recent_changes == []
    assert profile.active_investigations.running == 0
    assert profile.active_investigations.waiting == 0
    assert profile.active_investigations.queued == 0
    assert profile.active_investigations.top == []
    assert profile.open_questions == 0
    assert profile.workspace_id == WS
    assert profile.generated_at


def test_sections_assignment(real):
    medication = publish(
        real.knowledge, real.refs, "Testy McFixture was prescribed amoxicillin 500 mg twice daily"
    )
    allergy = publish(real.knowledge, real.refs, "Documented allergy to penicillin (fictional)")
    lab = publish(real.knowledge, real.refs, "Lab result: fictional glucose 5.5 mmol/L")
    hypothesis = publish(
        real.knowledge,
        real.refs,
        "Hypothesis: the fictional symptom may relate to an earlier event",
        kind="hypothesis",
    )
    profile = projection(real).build(WS)
    assert [item.claim_id for item in profile.medications] == [medication]
    assert [item.claim_id for item in profile.allergies] == [allergy]
    assert [item.claim_id for item in profile.results] == [lab]
    assert profile.hypotheses_detail_count == 1
    assert profile.provisional_count == 1
    all_ids = {
        item.claim_id
        for name in (
            "problems_history",
            "medications",
            "allergies",
            "results",
            "procedures",
            "immunizations",
            "other",
        )
        for item in getattr(profile, name)
    }
    assert hypothesis not in all_ids
    item = profile.medications[0]
    assert item.statement.startswith("Testy McFixture was prescribed")
    assert item.kind == "documented_fact"
    assert item.assessment == "unexamined"
    assert item.staleness == "current"
    assert item.evidence_count >= 1
    assert item.independent_root_groups
    assert item.current_version_id
    assert item.updated_at


def test_unknown_statement_lands_in_other(real):
    unknown = publish(real.knowledge, real.refs, "Testy McFixture prefers decaffeinated tea (fictional)")
    profile = projection(real).build(WS)
    assert [item.claim_id for item in profile.other] == [unknown]


def test_stale_claim_shows_staleness(real):
    lab = publish(real.knowledge, real.refs, "Lab result: fictional glucose 5.5 mmol/L")
    real.knowledge.invalidate_from(
        [real.refs[1].source_version_id], reason="correction", operation_id=f"op-invalidate-{next(_counter)}"
    )
    profile = projection(real).build(WS)
    item = next(i for i in profile.results if i.claim_id == lab)
    assert item.staleness == "stale"


def test_recent_changes_investigations_and_questions(real):
    real.events.publish("knowledge.published", {"claim_id": "fixture"}, workspace_id=WS, subject_id="fixture")
    real.events.publish("job.status", {"job_id": "fixture"}, workspace_id=WS)  # not a tracked topic
    running = create_investigation(real.db, "Does the fictional symptom predate the fictional prescription?")
    repo = InvestigationRepo(real.db)
    repo.transition(running.id, InvestigationStatus.RUNNING)
    queued = create_investigation(real.db, "Why is the fictional glucose elevated?")
    with real.db.tx() as conn:
        conn.execute(
            "INSERT INTO information_requests (id, workspace_id, question, motivation, status, created_at) "
            "VALUES ('ir1', ?, 'When did the fictional symptom start?', 'fixture', 'open', '2026-01-01T00:00:00Z')",
            (WS,),
        )
    profile = projection(real).build(WS)
    assert [c.topic for c in profile.recent_changes] == ["knowledge.published"]
    assert profile.active_investigations.running == 1
    assert profile.active_investigations.queued == 1
    assert profile.active_investigations.waiting == 0
    assert {i.id for i in profile.active_investigations.top} == {running.id, queued.id}
    assert profile.open_questions == 1


def test_api_profile_shape(real):
    medication = publish(
        real.knowledge, real.refs, "Testy McFixture was prescribed amoxicillin 500 mg twice daily"
    )
    client = _app(real)
    response = client.get(f"/workspaces/{WS}/profile")
    assert response.status_code == 200
    body = response.json()
    for key in (
        "workspace_id",
        "problems_history",
        "medications",
        "allergies",
        "results",
        "procedures",
        "immunizations",
        "other",
        "hypotheses_detail_count",
        "provisional_count",
        "coverage",
        "recent_changes",
        "active_investigations",
        "open_questions",
        "generated_at",
        "limitations",
    ):
        assert key in body
    assert body["medications"][0]["claim_id"] == medication
    assert PROFILE_LIMITATION in body["limitations"]
    assert client.get("/workspaces/does-not-exist/profile").status_code == 404


def _assert_no_confidence_keys(value, path="$"):
    if isinstance(value, dict):
        for key, child in value.items():
            assert key.lower() not in {"confidence", "probability", "score"}, f"forbidden key {key} at {path}"
            _assert_no_confidence_keys(child, f"{path}.{key}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            _assert_no_confidence_keys(child, f"{path}[{i}]")


def test_provisional_interpretation_excluded_from_sections_and_counted(real):
    unsupported = publish_unsupported_interpretation(real.knowledge)
    supported = publish(
        real.knowledge,
        real.refs,
        "Interpretation: fictional symptoms cluster after the fictional prescription",
        kind="interpretation",
        claim_cites=[real.refs[1]],
    )
    profile = projection(real).build(WS)
    sectioned = {item.claim_id for name in SECTION_NAMES for item in getattr(profile, name)}
    assert unsupported not in sectioned  # unsupported interpretation never enters personal sections
    assert supported in sectioned  # supported interpretation is treated as a normal claim
    assert profile.provisional_count == 1
    assert profile.hypotheses_detail_count == 0


def test_knowledge_list_item_has_provisional_flag(real):
    unsupported = publish_unsupported_interpretation(real.knowledge)
    documented = publish(real.knowledge, real.refs, "Documented allergy to penicillin (fictional)")
    response = _app(real).get(f"/workspaces/{WS}/knowledge/search")
    assert response.status_code == 200
    by_id = {item["id"]: item for item in response.json()["items"]}
    assert by_id[unsupported]["provisional"] is True
    assert by_id[documented]["provisional"] is False


def test_no_numeric_confidence_fields(real):
    publish(real.knowledge, real.refs, "Testy McFixture was prescribed amoxicillin 500 mg twice daily")
    publish(real.knowledge, real.refs, "Documented allergy to penicillin (fictional)")
    profile = projection(real).build(WS)
    _assert_no_confidence_keys(profile.model_dump(mode="json"))
    body = _app(real).get(f"/workspaces/{WS}/profile").json()
    _assert_no_confidence_keys(json.loads(json.dumps(body)))


SECTION_NAMES = (
    "problems_history",
    "medications",
    "allergies",
    "results",
    "procedures",
    "immunizations",
    "other",
)


def test_general_medical_claim_excluded_from_sections_and_in_general_knowledge(real):
    general = publish(
        real.knowledge,
        real.refs,
        "Fictionalol timing cohort study reported symptom timing observations (TEST ARTIFACT)",
        kind="general_medical",
    )
    for i in range(10):  # push the list past the 10-item cap
        publish(
            real.knowledge,
            real.refs,
            f"General medical background note {i} (fictional literature)",
            kind="general_medical",
        )
    profile = projection(real).build(WS)
    sectioned = {item.claim_id for name in SECTION_NAMES for item in getattr(profile, name)}
    assert general not in sectioned
    assert len(profile.general_knowledge) == 10  # capped
    assert profile.general_knowledge_count == 11
    item = next(i for i in profile.general_knowledge if i.claim_id == general)
    assert item.section_reason == "general medical claim"
    for i in profile.general_knowledge:
        assert i.kind == "general_medical"


def test_section_from_source_resource_type_beats_keywords(real):
    # Statement is full of medication keywords, but the only FHIR source is a Condition:
    # the structured signal must win.
    cond = fhir_ref(real, "Condition", "cond-fixture-1")
    claim_id = publish(
        real.knowledge,
        real.refs,
        "Testy McFixture was prescribed amoxicillin (fictional chronology of onset)",
        assertion_cites=[cond],
    )
    profile = projection(real).build(WS)
    assert [i.claim_id for i in profile.problems_history] == [claim_id]
    assert all(i.claim_id != claim_id for i in profile.medications)
    item = profile.problems_history[0]
    assert item.section_reason.startswith("source:")
    assert "Condition" in item.section_reason


def test_section_majority_of_source_types_and_tie_goes_to_other(real):
    # Majority: 2x Observation + 1x MedicationRequest -> results.
    obs_a = fhir_ref(real, "Observation", "obs-fixture-a")
    obs_b = fhir_ref(real, "Observation", "obs-fixture-b")
    med = fhir_ref(real, "MedicationRequest", "med-fixture-1")
    majority = publish(
        real.knowledge,
        real.refs,
        "Testy McFixture fictional measurements recorded",
        assertion_cites=[obs_a, obs_b, med],
    )
    # Tie: 1x Condition + 1x MedicationRequest -> other.
    cond = fhir_ref(real, "Condition", "cond-fixture-2")
    med2 = fhir_ref(real, "MedicationRequest", "med-fixture-2")
    tie = publish(
        real.knowledge,
        real.refs,
        "Testy McFixture chronology entry (fictional)",
        assertion_cites=[cond, med2],
    )
    profile = projection(real).build(WS)
    majority_item = next(i for i in profile.results if i.claim_id == majority)
    assert majority_item.section_reason.startswith("source:")
    assert "tie" not in majority_item.section_reason
    assert "Observation" in majority_item.section_reason
    tie_item = next(i for i in profile.other if i.claim_id == tie)
    assert "tie" in tie_item.section_reason
    assert all(i.claim_id != tie for i in profile.problems_history)
    assert all(i.claim_id != tie for i in profile.medications)


def test_section_reason_present_for_every_item(real):
    general = publish(
        real.knowledge, real.refs, "General medical background (fictional)", kind="general_medical"
    )
    cond = fhir_ref(real, "Condition", "cond-reason-1")
    sourced = publish(
        real.knowledge,
        real.refs,
        "Testy McFixture fictional amoxicillin prescription record",
        assertion_cites=[cond],
    )
    keyword = publish(real.knowledge, real.refs, "Documented allergy to penicillin (fictional)")
    unknown = publish(real.knowledge, real.refs, "Testy McFixture prefers decaffeinated tea (fictional)")
    profile = projection(real).build(WS)
    all_items = [
        *profile.general_knowledge,
        *[item for name in SECTION_NAMES for item in getattr(profile, name)],
    ]
    assert all_items
    assert all(item.section_reason for item in all_items)
    by_id = {i.claim_id: i for i in all_items}
    assert by_id[general].section_reason == "general medical claim"
    assert by_id[sourced].section_reason.startswith("source:")
    assert by_id[keyword].section_reason.startswith("keyword:")
    assert by_id[unknown].section_reason == "no source or keyword signal"


def test_recent_change_labels_for_import_investigation_and_claim_revision(real):
    with real.db.tx() as conn:
        conn.execute(
            "INSERT INTO import_runs (id, workspace_id, namespace, status, requested_types_json, started_at) "
            "VALUES ('imp-label-1', ?, 'demo-base', 'completed', '[]', '2026-01-01T00:00:00Z')",
            (WS,),
        )
        conn.execute(
            "INSERT INTO publication_intents "
            "(operation_id, workspace_id, investigation_id, digest, expected_generation, payload_json, status, created_at, updated_at) "
            "VALUES ('op-label-1', ?, 'inv', 'd', 1, ?, 'applied', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            (
                WS,
                json.dumps(
                    {
                        "changeset": {
                            "payload": {
                                "revise_claims": [
                                    {
                                        "new": {
                                            "statement": "Fictional glucose revised to 6.1 mmol/L after corrected Note B (fictional)."
                                        }
                                    }
                                ]
                            }
                        },
                        "affected_jobs": [],
                    }
                ),
            ),
        )
    question = "Does the fictional symptom predate the fictional prescription?"
    inv = create_investigation(real.db, question)
    real.events.publish(
        "import.progress",
        {"status": "completed", "run_id": "imp-label-1"},
        workspace_id=WS,
        subject_id="imp-label-1",
    )
    real.events.publish(
        "investigation.status",
        {
            "investigation_id": inv.id,
            "from_status": "running",
            "to_status": "completed",
            "status": "completed",
        },
        workspace_id=WS,
        subject_id=inv.id,
    )
    real.events.publish(
        "knowledge.published",
        {"operation_id": "op-label-1", "status": "accepted"},
        workspace_id=WS,
        subject_id="op-label-1",
    )
    profile = projection(real).build(WS)
    labels = [c.label for c in profile.recent_changes]
    assert "Records imported (demo-base)" in labels
    assert f"Investigation completed: {question}" in labels
    statement = "Fictional glucose revised to 6.1 mmol/L after corrected Note B (fictional)."
    assert f"Claim revised: {statement[:60].rstrip()}…" in labels
    assert all(c.label for c in profile.recent_changes)
