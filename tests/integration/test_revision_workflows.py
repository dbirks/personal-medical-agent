"""Integration tests for revision triggers, discovery objectives, and review restraint (A10, A12, A14, A26)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from health_research.config import Settings
from health_research.domain.common import Locator, Page
from health_research.domain.evidence import SourceStatus
from health_research.domain.knowledge import (
    Assessment,
    ClaimKind,
    Experiencer,
    KnowledgeChangeset,
    KnowledgeChangesetPayload,
    Polarity,
    RelType,
    Scope,
    TemporalStatus,
)
from health_research.domain.research import (
    InvestigationStatus,
    JobStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.ids import new_id
from health_research.inference.broker import InferenceBroker
from health_research.inference.fake import FakeTransport
from health_research.inference.scripted import final_output
from health_research.operational.events import EventBus
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.worker_pool import WorkerPool
from health_research.operational.workspaces import WorkspaceRepo
from health_research.research.discovery import (
    enqueue_initial_discovery,
    initial_discovery_objectives,
)
from health_research.research.review import ReviewPolicy
from health_research.research.runner import ResearchRunner
from health_research.research.triggers import MAX_NEW_SOURCE_REVIEWS, EvidenceTriggers
from health_research.services import Services, build_services

FIXTURES_LIT_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "literature" / "fictional"


@pytest.fixture
def svc(tmp_settings: Settings) -> Services:
    services = build_services(tmp_settings, lock=False)
    try:
        yield services
    finally:
        services.close()


def _create_workspace(services: Services) -> tuple[str, int]:
    ws = WorkspaceRepo(services.db).create("Testy McFixture", "synthetic")
    return ws.id, ws.patient_generation


def _add_source_and_cite(
    services: Services,
    workspace_id: str,
    *,
    kind: str,
    external_key: str,
    raw_bytes: bytes,
    media_type: str,
    locator: Locator,
    investigation_id: str = "inv_setup",
    access_level: str = "record",
):
    vault = services.extras["vault"]
    catalog = services.extras["catalog"]
    citations = services.extras["citations"]

    source_id = catalog.upsert_source(workspace_id, kind, "fixture", external_key)
    blob_sha = vault.put(raw_bytes, media_type)
    version_id, _ = catalog.add_version(
        workspace_id=workspace_id,
        source_id=source_id,
        kind=kind,
        raw_blob_sha256=blob_sha,
        media_type=media_type,
        content_hash=blob_sha,
        access_level=access_level,
    )
    ref = citations.issue(
        workspace_id=workspace_id,
        investigation_id=investigation_id,
        execution_id="exec_setup",
        source_version_id=version_id,
        locator=locator,
    )
    return source_id, version_id, ref


class _FakeTimeline:
    """Fixture-like Timeline fake covering observations, events, and clinical documents."""

    def __init__(
        self,
        *,
        observations: list[dict] | None = None,
        events: list[dict] | None = None,
        documents: list[dict] | None = None,
    ) -> None:
        self._observations = observations or []
        self._events = events or []
        self._documents = documents or []

    def observations(self, workspace_id: str, **kwargs) -> Page[dict]:
        limit = int(kwargs.get("limit", 100))
        return Page(items=self._observations[:limit])

    def events(self, workspace_id: str, **kwargs) -> Page[dict]:
        limit = int(kwargs.get("limit", 100))
        return Page(items=self._events[:limit])

    def documents(self, workspace_id: str) -> Page[dict]:
        return Page(items=self._documents)


def test_a10_correction(svc: Services) -> None:
    ws_id, gen = _create_workspace(svc)
    coordinator = svc.extras["publication"]
    knowledge = svc.extras["knowledge"]
    catalog = svc.extras["catalog"]
    vault = svc.extras["vault"]
    events: EventBus = svc.extras["events"]
    investigations = InvestigationRepo(svc.db)
    jobs = JobQueue(svc.db)

    _, e1_ver, ref1 = _add_source_and_cite(
        svc,
        ws_id,
        kind="fhir",
        external_key="obs-glucose-1",
        raw_bytes=b'{"resourceType":"Observation","valueQuantity":{"value":142,"unit":"mg/dL"}}',
        media_type="application/fhir+json",
        locator=Locator(format="json_pointer", json_pointer="/valueQuantity/value"),
    )
    _, _e2_ver, ref2 = _add_source_and_cite(
        svc,
        ws_id,
        kind="clinical_document",
        external_key="note-tea-1",
        raw_bytes=b"Testy McFixture reports drinking chamomile tea in the evening.",
        media_type="text/plain",
        locator=Locator(format="text_span", start=0, end=60),
    )

    changeset = KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id="inv_setup",
        workspace_id=ws_id,
        expected_patient_generation=gen,
        payload=KnowledgeChangesetPayload(
            rationale="Initial fixture claims",
            create_assertions=[
                {
                    "local_id": "local:a1",
                    "statement": "Glucose measurement was 142 mg/dL",
                    "subject": "Testy McFixture",
                    "experiencer": Experiencer.PATIENT,
                    "polarity": Polarity.AFFIRMED,
                    "temporal_status": TemporalStatus.CURRENT,
                    "citations": [ref1],
                    "attributed_to": "Fixture Lab",
                },
                {
                    "local_id": "local:a2",
                    "statement": "Patient drinks chamomile tea in the evening",
                    "subject": "Testy McFixture",
                    "experiencer": Experiencer.PATIENT,
                    "polarity": Polarity.AFFIRMED,
                    "temporal_status": TemporalStatus.CURRENT,
                    "citations": [ref2],
                    "attributed_to": "Testy McFixture",
                },
            ],
            create_claims=[
                {
                    "local_id": "local:c1",
                    "statement": "Fasting glucose was elevated at 142 mg/dL",
                    "kind": ClaimKind.PERSONAL_OBSERVATION,
                    "subject": "Testy McFixture",
                    "scope": Scope.PERSONAL,
                    "polarity": Polarity.AFFIRMED,
                    "experiencer": Experiencer.PATIENT,
                    "temporal_status": TemporalStatus.CURRENT,
                    "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                    "assessment_reason": "Single lab value",
                    "supporting_assertion_refs": ["local:a1"],
                },
                {
                    "local_id": "local:c2",
                    "statement": "Patient drinks chamomile tea in the evening",
                    "kind": ClaimKind.DOCUMENTED_FACT,
                    "subject": "Testy McFixture",
                    "scope": Scope.PERSONAL,
                    "polarity": Polarity.AFFIRMED,
                    "experiencer": Experiencer.PATIENT,
                    "temporal_status": TemporalStatus.CURRENT,
                    "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                    "assessment_reason": "Documented in clinical note",
                    "supporting_assertion_refs": ["local:a2"],
                },
            ],
            create_relationships=[
                {
                    "rel_type": RelType.RELATED_TO,
                    "from_ref": "local:c1",
                    "to_ref": "local:c2",
                    "rationale": "Same clinical context, association-only",
                }
            ],
        ),
    )
    pub_res = coordinator.publish(changeset, author="fixture")
    assert pub_res.status == "accepted"
    c1_id = pub_res.id_map["local:c1"]
    c2_id = pub_res.id_map["local:c2"]

    cause_id = catalog.add_status_event(e1_ver, SourceStatus.CORRECTED, "fhir_sync", note="Lab correction")
    triggers = EvidenceTriggers(svc)

    report = triggers.on_source_status_changed(ws_id, e1_ver, SourceStatus.CORRECTED, cause_event_id=cause_id)
    assert report.affected_claim_ids == [c1_id]
    assert len(report.investigation_ids) == 1
    assert len(report.job_ids) == 1
    assert not report.deduped

    c1 = knowledge.get_claim(c1_id)
    c2 = knowledge.get_claim(c2_id)
    assert c1.staleness == "stale"
    assert c2.staleness == "current"

    inv = investigations.get(report.investigation_ids[0])
    assert inv is not None
    assert inv.origin == "system_event"
    assert inv.priority == PriorityClass.NORMAL
    assert inv.dedupe_key == f"review:{c1_id}:{cause_id}"
    assert inv.objective.mode == "independent_review"
    assert "corrected" in inv.objective.question
    assert c1.current.statement in inv.objective.question

    # Idempotency: second trigger with same cause_event_id queues no new work.
    report_again = triggers.on_source_status_changed(
        ws_id, e1_ver, SourceStatus.CORRECTED, cause_event_id=cause_id
    )
    assert report_again.deduped is True
    assert report_again.investigation_ids == []
    assert len(investigations.list(ws_id).items) == 1
    assert jobs.counts(ws_id)["queued"] == 1
    review_events = [e for e in events.since(0, workspace_id=ws_id) if e.topic == "review.queued"]
    assert len(review_events) == 1

    # Original evidence and claim history remain intact and readable.
    ver = catalog.get_version(e1_ver, ws_id)
    assert b"142" in vault.get(ver.raw_blob_sha256)
    assert len(knowledge.claim_history(c1_id)) == 1


def test_a12_new_paper(svc: Services) -> None:
    ws_id, gen = _create_workspace(svc)
    coordinator = svc.extras["publication"]
    events: EventBus = svc.extras["events"]
    investigations = InvestigationRepo(svc.db)

    paper1_bytes = (FIXTURES_LIT_DIR / "paper1.json").read_bytes()
    paper2_bytes = (FIXTURES_LIT_DIR / "paper2.json").read_bytes()

    _, _p1_ver, ref_p1 = _add_source_and_cite(
        svc,
        ws_id,
        kind="publication",
        external_key="10.5555/fictional.1",
        raw_bytes=paper1_bytes,
        media_type="application/json",
        locator=Locator(format="json_pointer", json_pointer="/abstract"),
        access_level="full_text",
    )
    _, _other_ver, ref_other = _add_source_and_cite(
        svc,
        ws_id,
        kind="clinical_document",
        external_key="unrelated-note",
        raw_bytes=b"Testy McFixture had a routine dental cleaning in 2020.",
        media_type="text/plain",
        locator=Locator(format="text_span", start=0, end=52),
    )

    changeset = KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id="inv_setup",
        workspace_id=ws_id,
        expected_patient_generation=gen,
        payload=KnowledgeChangesetPayload(
            rationale="Setup matching and unrelated claims",
            create_claims=[
                {
                    "local_id": "local:c_match",
                    "statement": "Fictionalol improves fictional symptoms in adults",
                    "kind": ClaimKind.GENERAL_MEDICAL,
                    "subject": "adults",
                    "scope": Scope.GENERAL,
                    "polarity": Polarity.AFFIRMED,
                    "experiencer": Experiencer.OTHER,
                    "temporal_status": TemporalStatus.CURRENT,
                    "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                    "assessment_reason": "Supported by paper1",
                    "evidence_citations": [ref_p1],
                },
                {
                    "local_id": "local:c_unrelated",
                    "statement": "Testy McFixture had a routine dental cleaning in 2020",
                    "kind": ClaimKind.DOCUMENTED_FACT,
                    "subject": "Testy McFixture",
                    "scope": Scope.PERSONAL,
                    "polarity": Polarity.AFFIRMED,
                    "experiencer": Experiencer.PATIENT,
                    "temporal_status": TemporalStatus.HISTORICAL,
                    "assessment": Assessment.UNEXAMINED,
                    "assessment_reason": "Clinical note",
                    "evidence_citations": [ref_other],
                },
            ],
        ),
    )
    pub_res = coordinator.publish(changeset, author="fixture")
    assert pub_res.status == "accepted"
    c_match_id = pub_res.id_map["local:c_match"]
    c_unrelated_id = pub_res.id_map["local:c_unrelated"]

    catalog = svc.extras["catalog"]
    vault = svc.extras["vault"]
    p2_src = catalog.upsert_source(ws_id, "publication", "fixture", "10.5555/fictional.2")
    p2_blob = vault.put(paper2_bytes, "application/json")
    p2_ver, _ = catalog.add_version(
        workspace_id=ws_id,
        source_id=p2_src,
        kind="publication",
        raw_blob_sha256=p2_blob,
        media_type="application/json",
        content_hash=p2_blob,
        access_level="full_text",
    )

    triggers = EvidenceTriggers(svc)
    seq_before = events.since(0, workspace_id=ws_id)[-1].seq if events.since(0, workspace_id=ws_id) else 0
    report = triggers.on_new_source(ws_id, p2_ver, cause_event_id="manual-add-paper2")

    assert report.affected_claim_ids == [c_match_id]
    assert c_unrelated_id not in report.affected_claim_ids
    assert len(report.investigation_ids) == 1

    inv = investigations.get(report.investigation_ids[0])
    assert inv is not None
    assert inv.objective.mode == "directed"
    assert inv.dedupe_key == f"newsrc:{c_match_id}:{p2_ver}"
    assert "conflict" in inv.objective.question.casefold()
    assert inv.objective.relevant_claim_ids == [c_match_id]

    new_events = events.since(seq_before, workspace_id=ws_id)
    topics = [e.topic for e in new_events]
    assert topics == ["review.queued"]
    assert "question.created" not in topics
    assert "knowledge.published" not in topics

    # Idempotent on repeat trigger.
    report_dup = triggers.on_new_source(ws_id, p2_ver, cause_event_id="manual-add-paper2")
    assert report_dup.deduped is True
    assert report_dup.investigation_ids == []


def test_a14_retraction(svc: Services) -> None:
    ws_id, gen = _create_workspace(svc)
    coordinator = svc.extras["publication"]
    knowledge = svc.extras["knowledge"]
    catalog = svc.extras["catalog"]
    vault = svc.extras["vault"]
    investigations = InvestigationRepo(svc.db)

    paper3_bytes = (FIXTURES_LIT_DIR / "paper3.json").read_bytes()
    _, pub_ver, ref_pub = _add_source_and_cite(
        svc,
        ws_id,
        kind="publication",
        external_key="10.5555/fictional.3",
        raw_bytes=paper3_bytes,
        media_type="application/json",
        locator=Locator(format="json_pointer", json_pointer="/abstract"),
        access_level="full_text",
    )

    changeset = KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id="inv_setup",
        workspace_id=ws_id,
        expected_patient_generation=gen,
        payload=KnowledgeChangesetPayload(
            rationale="General claim backed by publication",
            create_claims=[
                {
                    "local_id": "local:c_gen",
                    "statement": "Fictionalol alters fictional outcomes",
                    "kind": ClaimKind.GENERAL_MEDICAL,
                    "subject": "general population",
                    "scope": Scope.GENERAL,
                    "polarity": Polarity.AFFIRMED,
                    "experiencer": Experiencer.OTHER,
                    "temporal_status": TemporalStatus.CURRENT,
                    "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                    "assessment_reason": "Backed by fictional.3",
                    "evidence_citations": [ref_pub],
                }
            ],
        ),
    )
    pub_res = coordinator.publish(changeset, author="fixture")
    assert pub_res.status == "accepted"
    c_gen_id = pub_res.id_map["local:c_gen"]

    cause_id = catalog.add_status_event(
        pub_ver,
        SourceStatus.RETRACTED,
        "retraction_notice",
        note="Explicit fictional retraction notice",
    )
    triggers = EvidenceTriggers(svc)
    report = triggers.on_source_status_changed(
        ws_id, pub_ver, SourceStatus.RETRACTED, cause_event_id=cause_id
    )

    assert report.affected_claim_ids == [c_gen_id]
    assert len(report.investigation_ids) == 1

    ev_rows = knowledge.graph.read(
        "MATCH (e:EvidenceVersion {id: $id}) RETURN e.status AS status, e.eligibility AS eligibility",
        {"id": pub_ver},
    )
    assert len(ev_rows) == 1
    assert ev_rows[0]["status"] == "retracted"
    assert ev_rows[0]["eligibility"] == "ineligible"

    claim = knowledge.get_claim(c_gen_id)
    assert claim.staleness == "stale"

    inv = investigations.get(report.investigation_ids[0])
    assert inv is not None
    assert inv.objective.mode == "directed"
    assert "retracted" in inv.objective.question

    # Original evidence bytes and catalog version remain readable after retraction.
    stored_ver = catalog.get_version(pub_ver, ws_id)
    assert catalog.current_status(pub_ver) == SourceStatus.RETRACTED
    assert json.loads(vault.get(stored_ver.raw_blob_sha256))["ids"]["doi"] == "10.5555/fictional.3"


def test_a26_notification_restraint(svc: Services) -> None:
    ws_id, gen = _create_workspace(svc)
    coordinator = svc.extras["publication"]
    events: EventBus = svc.extras["events"]
    investigations = InvestigationRepo(svc.db)

    _, _ver, ref = _add_source_and_cite(
        svc,
        ws_id,
        kind="clinical_document",
        external_key="note-fact-1",
        raw_bytes=b"Documented fasting glucose 98 mg/dL on 2022-01-15.",
        media_type="text/plain",
        locator=Locator(format="text_span", start=0, end=49),
    )

    changeset = KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id="inv_setup",
        workspace_id=ws_id,
        expected_patient_generation=gen,
        payload=KnowledgeChangesetPayload(
            rationale="Publish one hypothesis and one documented fact",
            create_claims=[
                {
                    "local_id": "local:c_hyp",
                    "statement": "Possible benign dietary variation",
                    "kind": ClaimKind.HYPOTHESIS,
                    "subject": "Testy McFixture",
                    "scope": Scope.PERSONAL,
                    "polarity": Polarity.UNCERTAIN,
                    "experiencer": Experiencer.PATIENT,
                    "temporal_status": TemporalStatus.CURRENT,
                    "assessment": Assessment.INCONCLUSIVE,
                    "assessment_reason": "Speculative hypothesis only",
                    "motivation": "Explore non-pathologic explanations first",
                },
                {
                    "local_id": "local:c_fact",
                    "statement": "Fasting glucose documented at 98 mg/dL on 2022-01-15",
                    "kind": ClaimKind.DOCUMENTED_FACT,
                    "subject": "Testy McFixture",
                    "scope": Scope.PERSONAL,
                    "polarity": Polarity.AFFIRMED,
                    "experiencer": Experiencer.PATIENT,
                    "temporal_status": TemporalStatus.HISTORICAL,
                    "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                    "assessment_reason": "Directly documented in clinical note",
                    "evidence_citations": [ref],
                },
            ],
        ),
    )
    pub_res = coordinator.publish(changeset, author="fixture")
    assert pub_res.status == "accepted"
    hyp_cv_id, fact_cv_id = pub_res.accepted_version_ids

    policy = ReviewPolicy(svc)

    hyp_result = ResearchResult(
        summary="Speculative hypothesis noted; no confirmed clinical finding.",
        outcome="answered",
        evidence_ids=[ref.handle],
        published_claim_version_ids=[hyp_cv_id],
        termination_reason="Completed exploratory hypothesis generation",
    )
    assert policy.classify(hyp_result, ["hypothesis"]) == "detail_only"

    inconclusive_result = ResearchResult(
        summary="Insufficient evidence to decide.",
        outcome="inconclusive",
        evidence_ids=[ref.handle],
        published_claim_version_ids=[fact_cv_id],
        termination_reason="Inconclusive",
    )
    assert policy.classify(inconclusive_result, ["documented_fact"]) == "detail_only"

    no_evidence_result = ResearchResult(
        summary="No direct evidence ids attached.",
        outcome="answered",
        evidence_ids=[],
        published_claim_version_ids=[fact_cv_id],
        termination_reason="Missing citations",
    )
    assert policy.classify(no_evidence_result, ["documented_fact"]) == "detail_only"

    fact_result = ResearchResult(
        summary="Documented fasting glucose verified from primary note.",
        outcome="answered",
        evidence_ids=[ref.handle],
        published_claim_version_ids=[fact_cv_id],
        termination_reason="Documented fact verified",
    )
    assert policy.classify(fact_result, ["documented_fact"]) == "notify"

    inv_hyp = investigations.create(
        ws_id,
        ResearchObjective(
            question="Explore glucose variation",
            motivation="Exploratory",
            expected_contribution="Hypotheses",
            mode="discovery",
            context_policy="informed",
        ),
        origin="system_event",
        priority=PriorityClass.BACKGROUND,
        generation=gen,
    )
    inv_fact = investigations.create(
        ws_id,
        ResearchObjective(
            question="Verify documented fasting glucose",
            motivation="Verification",
            expected_contribution="Documented fact",
            mode="directed",
            context_policy="informed",
        ),
        origin="user",
        priority=PriorityClass.USER_DIRECTED,
        generation=gen,
    )

    assert policy.record_outcome(inv_hyp, hyp_result) == "detail_only"
    assert policy.record_outcome(inv_fact, fact_result) == "notify"

    bus_events = events.since(0, workspace_id=ws_id)
    topics_by_subject = {e.subject_id: e.topic for e in bus_events}
    assert topics_by_subject[inv_hyp.id] == "investigation.detail_only"
    assert topics_by_subject[inv_fact.id] == "investigation.notify"


def test_discovery_objectives_and_auto_discovery_pause(svc: Services) -> None:
    ws_id, _ = _create_workspace(svc)
    investigations = InvestigationRepo(svc.db)
    jobs = JobQueue(svc.db)

    # 8 observation codes with >=3 values + 1 document + 1 medication request => capped at 6.
    observations = []
    for idx in range(8):
        for val_idx in range(3):
            observations.append(
                {
                    "id": f"obs_{idx}_{val_idx}",
                    "code": f"LOINC-{idx}",
                    "display": f"Synthetic Marker {idx}",
                    "value": 10 + val_idx,
                    "source_version_id": f"sver_obs_{idx}_{val_idx}",
                }
            )
    # Include an observation code with only 2 values (should not trigger trend objective).
    observations.extend(
        [
            {"id": "obs_rare_0", "code": "LOINC-RARE", "display": "Rare Marker", "value": 1},
            {"id": "obs_rare_1", "code": "LOINC-RARE", "display": "Rare Marker", "value": 2},
        ]
    )
    timeline = _FakeTimeline(
        observations=observations,
        events=[
            {
                "id": "evt_med_1",
                "resource_type": "MedicationRequest",
                "display": "Fictionalol 10 mg oral tablet",
                "source_version_id": "sver_med_1",
            }
        ],
        documents=[
            {"id": "doc_1", "title": "Note A", "source_version_id": "sver_doc_1"},
            {"id": "doc_2", "title": "Note B", "source_version_id": "sver_doc_2"},
        ],
    )

    objectives = initial_discovery_objectives(ws_id, timeline)
    assert 1 <= len(objectives) <= 6
    assert objectives[0].mode == "extraction"
    assert objectives[0].question == "Extract attributed assertions from 2 clinical documents"
    assert any(o.question == "Clarify documented medication orders versus reported use" for o in objectives)
    assert any(o.question.startswith("Review the longitudinal trend of Synthetic Marker") for o in objectives)
    assert not any("Rare Marker" in o.question for o in objectives)
    for obj in objectives:
        assert "relevance" in obj.motivation.casefold()
        assert "investigab" in obj.motivation.casefold()
        assert "diagnosis" not in obj.question.casefold()
        assert "diabetes" not in obj.question.casefold()

    # auto_discovery defaults to False on tmp_settings -> investigations & jobs created paused.
    assert svc.settings.auto_discovery is False
    triggers = EvidenceTriggers(svc)
    report = triggers.on_import_committed(
        ws_id,
        "imp_first",
        changed_source_version_ids=["sver_doc_1"],
        status_changes=[],
        timeline=timeline,
    )
    assert len(report.investigation_ids) == len(objectives)
    for inv_id in report.investigation_ids:
        inv = investigations.get(inv_id)
        assert inv is not None
        assert inv.status == InvestigationStatus.PAUSED
    assert jobs.counts(ws_id)["paused"] == len(objectives)
    assert jobs.counts(ws_id)["queued"] == 0

    # Subsequent import with no status changes does not recreate discovery objectives.
    report_second = triggers.on_import_committed(
        ws_id,
        "imp_second",
        changed_source_version_ids=[],
        status_changes=[],
        timeline=timeline,
    )
    assert report_second.investigation_ids == []
    assert len(investigations.list(ws_id).items) == len(objectives)

    # Calling enqueue_initial_discovery when auto_discovery=True creates queued investigations.
    ws2_id, _ = _create_workspace(svc)
    svc.settings.auto_discovery = True
    queued_invs = enqueue_initial_discovery(svc, ws2_id, timeline=timeline, cause_event_id="imp_auto")
    assert len(queued_invs) == len(objectives)
    assert all(inv.status == InvestigationStatus.QUEUED for inv in queued_invs)
    assert jobs.counts(ws2_id)["queued"] == len(objectives)


@pytest.mark.parametrize(
    ("status", "expected_eligibility"),
    [
        (SourceStatus.ENTERED_IN_ERROR, "ineligible"),
        (SourceStatus.SUPERSEDED, "superseded"),
        (SourceStatus.PARTIAL_CONCERN, "limited"),
    ],
)
def test_status_mapping_unexamined_mode_and_depth_guard(
    svc: Services,
    status: SourceStatus,
    expected_eligibility: str,
) -> None:
    ws_id, gen = _create_workspace(svc)
    coordinator = svc.extras["publication"]
    knowledge = svc.extras["knowledge"]
    investigations = InvestigationRepo(svc.db)

    _, ver_id, ref = _add_source_and_cite(
        svc,
        ws_id,
        kind="fhir",
        external_key=f"obs-{status.value}",
        raw_bytes=b'{"resourceType":"Observation","valueString":"unexamined fixture"}',
        media_type="application/fhir+json",
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )
    pub = coordinator.publish(
        KnowledgeChangeset(
            operation_id=new_id("op"),
            investigation_id="inv_setup",
            workspace_id=ws_id,
            expected_patient_generation=gen,
            payload=KnowledgeChangesetPayload(
                rationale="Unexamined personal claim",
                create_claims=[
                    {
                        "local_id": "local:c_unex",
                        "statement": "Unexamined personal observation",
                        "kind": ClaimKind.PERSONAL_OBSERVATION,
                        "subject": "Testy McFixture",
                        "scope": Scope.PERSONAL,
                        "polarity": Polarity.AFFIRMED,
                        "experiencer": Experiencer.PATIENT,
                        "temporal_status": TemporalStatus.CURRENT,
                        "assessment": Assessment.UNEXAMINED,
                        "assessment_reason": "Not yet examined",
                        "evidence_citations": [ref],
                    }
                ],
            ),
        ),
        author="fixture",
    )
    assert pub.status == "accepted"
    claim_id = pub.id_map["local:c_unex"]

    triggers = EvidenceTriggers(svc, max_depth=3)

    # Depth at or above max_depth is bounded and skips without side effects.
    blocked = triggers.on_source_status_changed(
        ws_id, ver_id, status, cause_event_id=f"too-deep-{status.value}", depth=3
    )
    assert blocked.skipped_reason == "max_depth_reached"
    assert blocked.investigation_ids == []

    report = triggers.on_source_status_changed(ws_id, ver_id, status, cause_event_id=f"cause-{status.value}")
    assert report.affected_claim_ids == [claim_id]
    assert len(report.investigation_ids) == 1

    ev_rows = knowledge.graph.read(
        "MATCH (e:EvidenceVersion {id: $id}) RETURN e.eligibility AS eligibility", {"id": ver_id}
    )
    assert ev_rows[0]["eligibility"] == expected_eligibility

    inv = investigations.get(report.investigation_ids[0])
    assert inv is not None
    # Unexamined personal claim uses 'directed' rather than 'independent_review'.
    assert inv.objective.mode == "directed"


def test_import_committed_routes_status_changes_and_caps_new_source_reviews(svc: Services) -> None:
    ws_id, gen = _create_workspace(svc)
    coordinator = svc.extras["publication"]
    catalog = svc.extras["catalog"]
    vault = svc.extras["vault"]
    investigations = InvestigationRepo(svc.db)

    _, ver_old, ref_old = _add_source_and_cite(
        svc,
        ws_id,
        kind="clinical_document",
        external_key="doc-old",
        raw_bytes=b"Fictionalin dosing was 5 mg daily.",
        media_type="text/plain",
        locator=Locator(format="text_span", start=0, end=33),
    )

    claims_payload = [
        {
            "local_id": f"local:c_{i}",
            "statement": f"Fictionalin observation {i} noted in clinical summary",
            "kind": ClaimKind.DOCUMENTED_FACT,
            "subject": "Testy McFixture",
            "scope": Scope.PERSONAL,
            "polarity": Polarity.AFFIRMED,
            "experiencer": Experiencer.PATIENT,
            "temporal_status": TemporalStatus.CURRENT,
            "assessment": Assessment.PROVISIONALLY_SUPPORTED,
            "assessment_reason": "Fixture seed",
            "evidence_citations": [ref_old],
        }
        for i in range(12)
    ]
    pub = coordinator.publish(
        KnowledgeChangeset(
            operation_id=new_id("op"),
            investigation_id="inv_setup",
            workspace_id=ws_id,
            expected_patient_generation=gen,
            payload=KnowledgeChangesetPayload(rationale="Seed 12 claims", create_claims=claims_payload),
        ),
        author="fixture",
    )
    assert pub.status == "accepted"

    triggers = EvidenceTriggers(svc)
    timeline = _FakeTimeline(
        documents=[{"id": "doc_1", "title": "Note", "source_version_id": ver_old}],
    )
    # First import runs discovery.
    first_report = triggers.on_import_committed(ws_id, "imp_1", [ver_old], [], timeline=timeline)
    assert len(first_report.investigation_ids) == 1

    # Second import routes status change without re-running discovery.
    evt_id = catalog.add_status_event(ver_old, SourceStatus.ENTERED_IN_ERROR, "fhir_sync")
    status_ev = catalog.status_events(ver_old)[-1]
    second_report = triggers.on_import_committed(
        ws_id,
        "imp_2",
        [],
        [status_ev],
        timeline=timeline,
    )
    assert len(second_report.affected_claim_ids) == 12
    assert len(second_report.investigation_ids) == 12
    assert any(
        inv.dedupe_key == f"review:{pub.id_map['local:c_0']}:{evt_id}"
        for inv in investigations.list(ws_id, limit=50).items
    )

    # New source lexical search caps queued reviews at MAX_NEW_SOURCE_REVIEWS (10).
    new_src = catalog.upsert_source(ws_id, "publication", "fixture", "10.5555/fictionalin.99")
    new_bytes = json.dumps(
        {
            "title": "Fictionalin dosing review",
            "abstract": "Fictionalin observation outcomes vary across fictional cohorts.",
        }
    ).encode()
    new_blob = vault.put(new_bytes, "application/json")
    new_ver, _ = catalog.add_version(
        workspace_id=ws_id,
        source_id=new_src,
        kind="publication",
        raw_blob_sha256=new_blob,
        media_type="application/json",
        content_hash=new_blob,
    )
    new_report = triggers.on_new_source(ws_id, new_ver, cause_event_id="manual-fictionalin")
    assert len(new_report.investigation_ids) == MAX_NEW_SOURCE_REVIEWS


async def test_review_job_executes_through_research_runner(svc: Services) -> None:
    ws_id, gen = _create_workspace(svc)
    coordinator = svc.extras["publication"]
    catalog = svc.extras["catalog"]
    investigations = InvestigationRepo(svc.db)
    jobs = JobQueue(svc.db)

    _, ver_id, ref = _add_source_and_cite(
        svc,
        ws_id,
        kind="fhir",
        external_key="obs-run-1",
        raw_bytes=b'{"resourceType":"Observation","valueString":"fictional lab"}',
        media_type="application/fhir+json",
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )
    pub = coordinator.publish(
        KnowledgeChangeset(
            operation_id=new_id("op"),
            investigation_id="inv_setup",
            workspace_id=ws_id,
            expected_patient_generation=gen,
            payload=KnowledgeChangesetPayload(
                rationale="Seed claim for runner execution",
                create_claims=[
                    {
                        "local_id": "local:c_run",
                        "statement": "Fictional lab value observed",
                        "kind": ClaimKind.PERSONAL_OBSERVATION,
                        "subject": "Testy McFixture",
                        "scope": Scope.PERSONAL,
                        "polarity": Polarity.AFFIRMED,
                        "experiencer": Experiencer.PATIENT,
                        "temporal_status": TemporalStatus.CURRENT,
                        "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                        "assessment_reason": "Initial lab",
                        "evidence_citations": [ref],
                    }
                ],
            ),
        ),
        author="fixture",
    )
    assert pub.status == "accepted"

    cause_id = catalog.add_status_event(ver_id, SourceStatus.CORRECTED, "fhir_sync")
    triggers = EvidenceTriggers(svc)
    report = triggers.on_source_status_changed(ws_id, ver_id, SourceStatus.CORRECTED, cause_event_id=cause_id)
    assert len(report.job_ids) == 1
    job_id = report.job_ids[0]
    inv_id = report.investigation_ids[0]

    transport = FakeTransport(
        [
            final_output(
                "complete_investigation",
                {
                    "summary": "Re-review completed with inconclusive remaining evidence.",
                    "outcome": "inconclusive",
                    "evidence_ids": [],
                    "published_claim_version_ids": [],
                    "challenged_argument_ids": [],
                    "unresolved_gap_ids": [],
                    "limitations": ["Original lab value marked corrected; updated value not yet imported."],
                    "termination_reason": "Awaiting replacement lab observation.",
                    "reopening_conditions": ["New lab source version imported."],
                    "suggested_followups": [],
                },
            )
        ]
    )
    svc.extras["broker"] = InferenceBroker(svc.db, transport, concurrency=2)
    runner = ResearchRunner(svc, model_alias=svc.settings.model_name)
    pool = WorkerPool(jobs, {"research.run": runner.handle}, size=1, poll_s=0.02)
    await pool.start()
    try:
        async with asyncio.timeout(10):
            for _ in range(200):
                job = jobs.get(job_id)
                if job is not None and job.status in (
                    JobStatus.SUCCEEDED,
                    JobStatus.FAILED,
                    JobStatus.CANCELLED,
                ):
                    break
                await asyncio.sleep(0.02)
    finally:
        await pool.stop(grace_s=1.0)

    finished_job = jobs.get(job_id)
    assert finished_job is not None
    assert finished_job.status == JobStatus.SUCCEEDED
    finished_inv = investigations.get(inv_id)
    assert finished_inv is not None
    assert finished_inv.status == InvestigationStatus.COMPLETED
    assert finished_inv.outcome is not None
    assert ReviewPolicy(svc).record_outcome(finished_inv, finished_inv.outcome) == "detail_only"
