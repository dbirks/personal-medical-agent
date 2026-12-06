"""Branch (Research focus pane) view: ``GET /investigations/{id}/branch``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_branch import router as branch_router
from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.domain.research import (
    InvestigationStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.ids import new_id, utcnow_iso
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.service import KnowledgeService
from health_research.operational.db import Database
from health_research.operational.investigations import InvestigationRepo
from health_research.research.branch import BranchClaim, BranchService, evidence_word
from health_research.services import Services

WS = "ws_branch"


@dataclass
class Env:
    """Fixture harness: real catalog/vault/citation/knowledge services on temp storage."""

    client: TestClient
    db: Database
    vault: Vault
    catalog: Catalog
    registry: CitationRegistry
    knowledge: KnowledgeService
    graph: GraphDB
    operations: int = 0

    # --- evidence --------------------------------------------------------------------------------

    def source(
        self,
        *,
        kind: str = "fhir",
        text: str | bytes = "Fictional clinic note about chamomile.",
        media_type: str = "text/plain",
        identifiers: dict[str, str] | None = None,
        effective: str | None = None,
    ) -> str:
        payload = text.encode() if isinstance(text, str) else text
        blob = self.vault.put(payload, media_type)
        source_id = self.catalog.upsert_source(
            WS, kind, "fixture", new_id("key"), identifiers or {"title": "Fictional source"}
        )
        version, _ = self.catalog.add_version(
            workspace_id=WS,
            source_id=source_id,
            kind=kind,
            raw_blob_sha256=blob,
            media_type=media_type,
            source_effective_time=effective,
        )
        return version

    def cite(
        self, investigation_id: str, version_id: str, *, start: int = 0, end: int = 12
    ) -> dict[str, Any]:
        ref = self.registry.issue(
            workspace_id=WS,
            investigation_id=investigation_id,
            execution_id="exec_fixture",
            source_version_id=version_id,
            locator=Locator(format="text_span", start=start, end=end),
        )
        return ref.model_dump(mode="json")

    def cite_pointer(self, investigation_id: str, version_id: str, pointer: str) -> dict[str, Any]:
        ref = self.registry.issue(
            workspace_id=WS,
            investigation_id=investigation_id,
            execution_id="exec_fixture",
            source_version_id=version_id,
            locator=Locator(format="json_pointer", json_pointer=pointer),
        )
        return ref.model_dump(mode="json")

    def forget_source(self, version_id: str) -> None:
        """Drop a source version and everything that pins it, as if the record were withdrawn."""
        with self.db.tx() as conn:
            conn.execute("DELETE FROM acquisitions WHERE source_version_id = ?", (version_id,))
            conn.execute("DELETE FROM source_status_events WHERE source_version_id = ?", (version_id,))
            conn.execute("DELETE FROM citation_handles WHERE source_version_id = ?", (version_id,))
            conn.execute("DELETE FROM source_versions WHERE id = ?", (version_id,))

    def gap(self, question: str) -> str:
        gap_id = new_id("gap")
        with self.graph.write() as tx:
            tx.run(
                "CREATE (n:Gap {id: $id, workspace_id: $ws, question: $q, why: 'fixture',"
                " status: 'open', reopen_condition: '', created_at: $now})",
                {"id": gap_id, "ws": WS, "q": question, "now": utcnow_iso()},
            )
        return gap_id

    # --- knowledge ---------------------------------------------------------------------------------

    def publish(
        self,
        investigation_id: str,
        claims: list[dict[str, Any]],
        arguments: list[dict[str, Any]] | None = None,
    ) -> list[str]:
        self.operations += 1
        payload: dict[str, Any] = {"rationale": "fixture", "create_claims": claims}
        if arguments:
            payload["create_arguments"] = arguments
        result = self.knowledge.commit(
            KnowledgeChangeset(
                operation_id=f"op{self.operations}",
                investigation_id=investigation_id,
                workspace_id=WS,
                expected_patient_generation=1,
                payload=payload,
            ),
            current_generation=1,
            author="fixture",
        )
        assert result.status.value == "accepted", result.errors
        return list(result.accepted_version_ids)

    # --- investigations ----------------------------------------------------------------------------

    def investigation(
        self,
        *,
        question: str = "Does chamomile steady the pulse?",
        motivation: str = "Curious whether it is worth tracking",
        status: str = "running",
        mode: str = "directed",
        origin: str = "user",
        parent_id: str | None = None,
        outcome: dict[str, Any] | None = None,
    ) -> str:
        repo = InvestigationRepo(self.db)
        inv = repo.create(
            workspace_id=WS,
            objective=ResearchObjective(
                question=question,
                motivation=motivation,
                expected_contribution="fixture",
                mode=mode,
                context_policy="informed",
            ),
            origin=origin,
            priority=PriorityClass.NORMAL,
            generation=1,
            parent_id=parent_id,
        )
        if status != InvestigationStatus.QUEUED.value:
            repo.transition(inv.id, InvestigationStatus.RUNNING)
            if status != InvestigationStatus.RUNNING.value:
                repo.transition(inv.id, InvestigationStatus(status))
        if outcome is not None:
            repo.set_outcome(inv.id, ResearchResult.model_validate(outcome))
        return inv.id

    def finish(self, investigation_id: str, claims: list[str], **result: Any) -> dict[str, Any]:
        """Close an investigation with an outcome and return its branch view."""
        repo = InvestigationRepo(self.db)
        inv = repo.get(investigation_id)
        assert inv is not None
        if inv.status is not InvestigationStatus.COMPLETED:
            repo.transition(investigation_id, InvestigationStatus.COMPLETED, reason="fixture")
        repo.set_outcome(investigation_id, ResearchResult.model_validate(outcome(claims=claims, **result)))
        return branch(self, investigation_id)

    def execution(self, investigation_id: str, name: str, status: str = "succeeded") -> None:
        with self.db.tx() as conn:
            conn.execute(
                "INSERT INTO executions (id, workspace_id, investigation_id, type, name, status, started_at)"
                " VALUES (?, ?, ?, 'tool_call', ?, ?, ?)",
                (new_id("exe"), WS, investigation_id, name, status, utcnow_iso()),
            )

    def effect(self, investigation_id: str, accepted: list[str]) -> None:
        self.execution(investigation_id, "publish_finding")
        with self.db.tx() as conn:
            conn.execute(
                "UPDATE executions SET output_refs_json = ? WHERE investigation_id = ? AND name = ?",
                (json.dumps({"accepted_version_ids": accepted}), investigation_id, "publish_finding"),
            )


def claim_proposal(
    citation: dict[str, Any],
    *,
    local_id: str = "local:c",
    statement: str = "Fictional claim about chamomile",
    kind: str = "documented_fact",
    scope: str = "personal",
    assessment: str = "unexamined",
    polarity: str = "affirmed",
    argument_ids: list[str] | None = None,
    unresolved_gap_ids: list[str] | None = None,
    motivation: str | None = None,
) -> dict[str, Any]:
    return {
        "local_id": local_id,
        "statement": statement,
        "kind": kind,
        "subject": "patient",
        "scope": scope,
        "polarity": polarity,
        "experiencer": "patient",
        "temporal_status": "current",
        "assessment": assessment,
        "assessment_reason": "fixture",
        "evidence_citations": [citation],
        "argument_ids": argument_ids or [],
        "unresolved_gap_ids": unresolved_gap_ids or [],
        "motivation": motivation,
    }


def argument_proposal(
    citation: dict[str, Any],
    *,
    conclusion_ref: str = "local:c",
    relation: str = "supports",
    limitations: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "local_id": "local:arg",
        "conclusion_ref": conclusion_ref,
        "premise_refs": [conclusion_ref],
        "backing_citations": [citation],
        "warrant": "fixture warrant",
        "limitations": limitations or [],
        "relation": relation,
        "applicability": "fixture applicability",
    }


def outcome(
    name: str = "answered",
    *,
    summary: str = "Chamomile looked steady on the days it was taken",
    claims: list[str] | None = None,
    limitations: list[str] | None = None,
    reopening: list[str] | None = None,
    gaps: list[str] | None = None,
    termination: str = "criteria met",
) -> dict[str, Any]:
    return {
        "summary": summary,
        "outcome": name,
        "published_claim_version_ids": claims or [],
        "unresolved_gap_ids": gaps or [],
        "limitations": limitations or [],
        "termination_reason": termination,
        "reopening_conditions": reopening or [],
    }


def branch(env: Env, investigation_id: str) -> dict[str, Any]:
    response = env.client.get(f"/api/v1/investigations/{investigation_id}/branch")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def env(db: Database, tmp_settings: Any, tmp_path: Path) -> Env:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind, patient_generation) VALUES (?, 'Testy McFixture',"
            " 'synthetic', 1)",
            (WS,),
        )
    vault = Vault(tmp_path / "vault", db)
    catalog = Catalog(db)
    registry = CitationRegistry(db, vault, catalog)
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    knowledge = KnowledgeService(graph, registry, catalog)
    app = FastAPI()
    app.state.services = Services(
        settings=tmp_settings,
        db=db,
        extras={"catalog": catalog, "vault": vault, "knowledge": knowledge},
    )
    app.include_router(branch_router, prefix="/api/v1")
    harness = Env(
        client=TestClient(app),
        db=db,
        vault=vault,
        catalog=catalog,
        registry=registry,
        knowledge=knowledge,
        graph=graph,
    )
    try:
        yield harness
    finally:
        graph.close()


# --- identity / header --------------------------------------------------------------------------------


def test_branch_unknown_investigation_is_404(env: Env) -> None:
    assert env.client.get("/api/v1/investigations/inv_gone/branch").status_code == 404


def test_branch_minimal_running_investigation(env: Env) -> None:
    view = branch(env, env.investigation())
    assert view["kind"] == "exploring"
    assert view["state"] == "running"
    assert view["origin"] == "you_asked"
    assert view["title"] == "Does chamomile steady the pulse?"
    assert view["workspace_id"] == WS
    assert view["why"] == "Curious whether it is worth tracking"
    assert view["outcome"] is None
    assert view["summary"] is None
    assert view["toward"] == []
    assert view["away"] == []
    assert view["claims"] == []
    assert view["breadcrumb"] == []
    assert view["would_change"] == []
    assert view["limitations"] == []


def test_branch_noticed_origin_and_updated_stamps(env: Env) -> None:
    inv = env.investigation(origin="system_event")
    view = branch(env, inv)
    assert view["origin"] == "noticed"
    assert view["created_at"] and view["updated_at"]


def test_branch_finding_with_record_source(env: Env) -> None:
    inv = env.investigation()
    version = env.source(
        identifiers={"resource_type": "Observation", "title": "Fictional note"}, effective="2024-03-12"
    )
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, version, end=19))])[0]
    view = env.finish(inv, [claim_id])
    assert view["kind"] == "finding"
    assert view["outcome"] == "answered"
    assert view["state"] == "settled"
    assert view["termination_reason"] == "criteria met"
    assert view["summary"] == "Chamomile looked steady on the days it was taken"
    assert view["away"] == []
    source = view["toward"][0]
    assert source["source_version_id"] == version
    assert source["general"] is False
    assert source["meta"] == "Observation · 12 Mar 2024 · your record"
    assert source["quote"] == "Fictional clinic no"
    assert source["claim_id"] == view["claims"][0]["claim_id"]
    assert source["note"] is None


def test_branch_fhir_json_excerpt_reads_as_summary(env: Env) -> None:
    inv = env.investigation()
    resource = {
        "resourceType": "Observation",
        "status": "final",
        "code": {
            "coding": [
                {
                    "system": "http://loinc.org",
                    "code": "2345-7",
                    "display": "Glucose [Mass/volume] in Serum or Plasma",
                }
            ]
        },
        "valueQuantity": {"value": 104, "unit": "mg/dL"},
    }
    payload = json.dumps(resource)
    version = env.source(
        kind="fhir",
        text=payload,
        media_type="application/fhir+json",
        identifiers={"resource_type": "Observation", "title": "Fictional lab"},
    )
    citation = env.cite(inv, version, start=0, end=len(payload))
    claim_id = env.publish(inv, [claim_proposal(citation)])[0]
    source = env.finish(inv, [claim_id])["toward"][0]
    assert source["quote"] == "Glucose [Mass/volume] in Serum or Plasma 104 mg/dL"
    assert source["highlight"] == "Glucose [Mass/volume] in Serum or Plasma"


def test_branch_text_excerpt_highlight_is_the_cited_span(env: Env) -> None:
    inv = env.investigation()
    long_note = "Fictional clinic note about chamomile. " * 10  # 400 chars
    version = env.source(text=long_note)
    citation = env.cite(inv, version, start=0, end=len(long_note))
    claim_id = env.publish(inv, [claim_proposal(citation)])[0]
    source = env.finish(inv, [claim_id])["toward"][0]
    assert source["quote"] == long_note
    highlight = source["highlight"]
    assert highlight is not None and len(highlight) == 160
    assert long_note.startswith(highlight)


def test_branch_negated_claim_points_away(env: Env) -> None:
    inv = env.investigation()
    version = env.source()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, version), polarity="negated")])[0]
    view = env.finish(inv, [claim_id])
    assert [item["source_version_id"] for item in view["away"]] == [version]
    assert view["toward"] == []


@pytest.mark.parametrize(("relation", "side"), [("supports", "toward"), ("contradicts", "away")])
def test_branch_argument_backing_citation_side(env: Env, relation: str, side: str) -> None:
    inv = env.investigation()
    claim_source = env.source(text="Fictional claim evidence text.")
    backing = env.source(text="Fictional warrant backing text.")
    claim_id = env.publish(
        inv,
        [claim_proposal(env.cite(inv, claim_source), argument_ids=["local:arg"])],
        [
            argument_proposal(
                env.cite(inv, backing),
                relation=relation,
                limitations=["Single clinic only", "Short follow-up"],
            )
        ],
    )[0]
    view = env.finish(inv, [claim_id])
    other = "away" if side == "toward" else "toward"
    by_side = {side: [item["source_version_id"] for item in view[side]] for side in ("toward", "away")}
    assert claim_source in by_side["toward"]
    assert backing in by_side[side]
    assert backing not in by_side[other]
    entry = next(item for item in view[side] if item["source_version_id"] == backing)
    assert entry["note"] == "Single clinic only; Short follow-up"


def test_branch_literature_source_is_general(env: Env) -> None:
    inv = env.investigation()
    body = {
        "title": "Fictionalol improves fictional symptoms",
        "abstract": "Fictional abstract.",
        "year": 2024,
    }
    version = env.source(
        kind="publication",
        text=json.dumps(body),
        media_type="application/json",
        identifiers={"doi": "10.5555/fictional"},
    )
    citation = env.cite_pointer(inv, version, "/abstract")
    claim_id = env.publish(inv, [claim_proposal(citation, kind="general_medical", scope="general")])[0]
    source = env.finish(inv, [claim_id])["toward"][0]
    assert source["general"] is True
    assert source["meta"] == "Paper · 2024 · general knowledge"
    assert source["quote"] == "Fictional abstract."


def test_branch_sources_are_deduplicated_per_side(env: Env) -> None:
    inv = env.investigation()
    version = env.source(text="Fictional duplicated citation text.")
    claim_id = env.publish(
        inv,
        [
            claim_proposal(env.cite(inv, version, start=0, end=10)),
            claim_proposal(env.cite(inv, version, start=10, end=20), local_id="local:d"),
        ],
    )[0]
    view = env.finish(inv, [claim_id])
    assert [item["source_version_id"] for item in view["toward"]] == [version]


def test_branch_max_twelve_sources_per_side(env: Env) -> None:
    inv = env.investigation()
    claims = []
    for index in range(14):
        version = env.source(text=f"Fictional passage number {index} of many.")
        claims.append(
            claim_proposal(
                env.cite(inv, version, start=0, end=9),
                local_id=f"local:c{index}",
                statement=f"Fictional claim {index}",
            )
        )
    claim_ids = env.publish(inv, claims)
    assert len(env.finish(inv, claim_ids)["toward"]) == 12


def test_branch_quote_is_truncated_at_400_chars(env: Env) -> None:
    text = "Fictional " + "chamomile tea " * 60
    inv = env.investigation()
    version = env.source(text=text)
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, version, end=len(text)))])[0]
    quote = env.finish(inv, [claim_id])["toward"][0]["quote"]
    assert quote.startswith("Fictional chamomile tea")
    assert len(quote) == 401
    assert quote.endswith("…")


def test_branch_empty_excerpt_falls_back_to_title(env: Env) -> None:
    body = {"title": "Fictional empty abstract", "abstract": ""}
    inv = env.investigation()
    version = env.source(
        kind="publication",
        text=json.dumps(body),
        media_type="application/json",
        identifiers={"doi": "10.5555/fictional-empty"},
    )
    citation = env.cite_pointer(inv, version, "/abstract")
    assert citation["excerpt"] == ""
    claim_id = env.publish(inv, [claim_proposal(citation)])[0]
    source = env.finish(inv, [claim_id])["toward"][0]
    assert source["quote"] == "Fictional empty abstract"


# --- appraisal -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("assessment", "word"),
    [
        ("provisionally_supported", "Supported so far"),
        ("contested", "Contested"),
        ("contradicted", "Contradicted"),
        ("inconclusive", "Thin"),
        ("unexamined", "Thin"),
    ],
)
def test_branch_appraisal_evidence_word(env: Env, assessment: str, word: str) -> None:
    inv = env.investigation()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()), assessment=assessment)])[0]
    chips = {chip["label"]: chip["value"] for chip in env.finish(inv, [claim_id])["appraisal"]}
    assert chips["Evidence"] == word


def test_branch_appraisal_unknown_assessment_is_unclear() -> None:
    claim = BranchClaim(
        claim_id="clm_1",
        version_id="cv_1",
        statement="Fictional claim",
        kind="documented_fact",
        assessment="someday_supported",
        provisional=False,
    )
    assert evidence_word([claim]) == "Unclear"


def test_branch_appraisal_highest_word_wins(env: Env) -> None:
    inv = env.investigation()
    first = env.publish(inv, [claim_proposal(env.cite(inv, env.source()), assessment="unexamined")])[0]
    second = env.publish(
        inv,
        [claim_proposal(env.cite(inv, env.source()), assessment="contested", local_id="local:d")],
    )[0]
    chips = {chip["label"]: chip["value"] for chip in env.finish(inv, [first, second])["appraisal"]}
    assert chips["Evidence"] == "Contested"


def test_branch_appraisal_values_are_words_not_numbers(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(
        inv, [claim_proposal(env.cite(inv, env.source()), assessment="provisionally_supported")]
    )[0]
    view = env.finish(inv, [claim_id], limitations=["One clinic only"])
    assert view["appraisal"]
    for chip in view["appraisal"]:
        assert not any(char.isdigit() for char in chip["value"]), chip
        assert "%" not in chip["value"]


def test_branch_applies_to_you_from_records(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()))])[0]
    chips = {chip["label"]: chip for chip in env.finish(inv, [claim_id])["appraisal"]}
    assert chips["Applies to you"] == {
        "label": "Applies to you",
        "value": "Yes, from your records",
        "missing": False,
    }


def test_branch_applies_to_you_general_only(env: Env) -> None:
    inv = env.investigation()
    body = {"title": "Fictional trial of tea", "abstract": "Fictional general abstract."}
    version = env.source(
        kind="publication",
        text=json.dumps(body),
        media_type="application/json",
        identifiers={"doi": "10.5555/fictional-two"},
    )
    claim_id = env.publish(
        inv,
        [
            claim_proposal(
                env.cite_pointer(inv, version, "/abstract"), kind="general_medical", scope="general"
            )
        ],
    )[0]
    chips = {chip["label"]: chip["value"] for chip in env.finish(inv, [claim_id])["appraisal"]}
    assert chips["Applies to you"] == "General knowledge only"
    assert "Evidence" in chips


@pytest.mark.parametrize("missing_from", ["gap", "limitation"])
def test_branch_missing_chip(env: Env, missing_from: str) -> None:
    inv = env.investigation()
    gap_id = env.gap("Which clinic recorded the dose?") if missing_from == "gap" else None
    claim_id = env.publish(
        inv,
        [claim_proposal(env.cite(inv, env.source()), unresolved_gap_ids=[gap_id] if gap_id else [])],
    )[0]
    view = env.finish(
        inv,
        [claim_id],
        gaps=[gap_id] if gap_id else [],
        limitations=[] if gap_id else ["Only one clinic was reachable"],
    )
    chips = {chip["label"]: chip for chip in view["appraisal"]}
    assert chips["Missing"]["missing"] is True
    assert chips["Missing"]["value"] == (
        "Which clinic recorded the dose?" if missing_from == "gap" else "Only one clinic was reachable"
    )


def test_branch_no_missing_chip_without_gap_or_limitation(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()))])[0]
    labels = [chip["label"] for chip in env.finish(inv, [claim_id])["appraisal"]]
    assert "Missing" not in labels


# --- kind ----------------------------------------------------------------------------------------------


def test_branch_hypothesis_for_discovery_mode_adds_plausible_first(env: Env) -> None:
    view = branch(env, env.investigation(mode="discovery"))
    assert view["kind"] == "hypothesis"
    assert view["appraisal"][0] == {"label": "Plausible", "value": "Worth checking", "missing": False}


def test_branch_hypothesis_for_falsification_mode(env: Env) -> None:
    assert branch(env, env.investigation(mode="falsification"))["kind"] == "hypothesis"


def test_branch_hypothesis_for_provisional_claim(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(
        inv,
        [
            claim_proposal(
                env.cite(inv, env.source()),
                kind="hypothesis",
                assessment="provisionally_supported",
                motivation="Fixture motivation",
            )
        ],
    )[0]
    env.effect(inv, [claim_id])
    view = branch(env, inv)
    assert view["kind"] == "hypothesis"
    assert view["claims"][0]["provisional"] is True
    assert view["appraisal"][0]["label"] == "Plausible"


def test_branch_completed_is_finding_even_with_provisional_claim(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(
        inv,
        [
            claim_proposal(
                env.cite(inv, env.source()),
                kind="hypothesis",
                assessment="provisionally_supported",
                motivation="Fixture motivation",
            )
        ],
    )[0]
    view = env.finish(inv, [claim_id])
    assert view["kind"] == "finding"
    assert "Plausible" not in [chip["label"] for chip in view["appraisal"]]


# --- breadcrumb ----------------------------------------------------------------------------------------


def test_branch_breadcrumb_is_root_first_and_excludes_self(env: Env) -> None:
    root = env.investigation(question="Root fictional question?")
    middle = env.investigation(question="Middle fictional question?", parent_id=root)
    leaf = env.investigation(question="Leaf fictional question?", parent_id=middle)
    view = branch(env, leaf)
    assert view["breadcrumb"] == [
        {"id": root, "title": "Root fictional question?"},
        {"id": middle, "title": "Middle fictional question?"},
    ]


# --- steps ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "outcome_name", "state", "reopen"),
    [
        ("Answered child", "answered", "done", None),
        ("Reframed child", "reframed", "done", None),
        ("Dead end child", "inconclusive", "dead_end", "If a second device appears"),
        ("Blocked child", "blocked", "dead_end", None),
    ],
)
def test_branch_child_step_states(
    env: Env, label: str, outcome_name: str, state: str, reopen: str | None
) -> None:
    parent = env.investigation()
    child = env.investigation(
        question=f"{label}?",
        status="completed",
        parent_id=parent,
        outcome=outcome(outcome_name, reopening=[reopen] if reopen else []),
    )
    step = branch(env, parent)["steps"][0]
    assert step["id"] == child
    assert step["investigation_id"] == child
    assert step["label"] == f"{label}?"
    assert step["state"] == state
    assert step["reopen"] == reopen
    assert step["meta"].startswith(
        {
            "answered": "Answered",
            "reframed": "Reframed",
            "inconclusive": "Inconclusive",
            "blocked": "Blocked",
        }[outcome_name]
    )
    assert step["meta"].endswith(utcnow_iso()[:10])


@pytest.mark.parametrize(
    ("status", "state"), [("running", "now"), ("paused", "queued"), ("waiting", "queued")]
)
def test_branch_child_step_live_states(env: Env, status: str, state: str) -> None:
    parent = env.investigation()
    env.investigation(question="Live fictional child?", status=status, parent_id=parent)
    step = branch(env, parent)["steps"][0]
    assert step["state"] == state
    assert step["reopen"] is None


def test_branch_children_are_ordered_by_created_at(env: Env) -> None:
    parent = env.investigation()
    first = env.investigation(question="First child?", parent_id=parent)
    second = env.investigation(question="Second child?", parent_id=parent)
    assert [step["id"] for step in branch(env, parent)["steps"][:2]] == [first, second]


def test_branch_child_investigation_limit_is_twenty(env: Env) -> None:
    parent = env.investigation()
    for index in range(23):
        env.investigation(question=f"Child {index}?", parent_id=parent)
    assert len(branch(env, parent)["steps"]) == 20


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("search_records", "Searched your records"),
        ("search_literature", "Read papers"),
        ("run_python", "Ran an analysis"),
        ("publish_finding", "Wrote up findings"),
        ("request_information", "Asked you a question"),
        ("await_investigations", "Waited on related threads"),
        ("some_new_tool", "Some new tool"),
    ],
)
def test_branch_tool_steps_are_grouped(env: Env, name: str, label: str) -> None:
    inv = env.investigation()
    env.execution(inv, name)
    env.execution(inv, name)
    steps = {step["label"]: step for step in branch(env, inv)["steps"]}
    grouped = steps[label]
    assert grouped["meta"] == "2×"
    assert grouped["state"] == "done"
    assert grouped["investigation_id"] is None
    assert grouped["reopen"] is None


def test_branch_tools_sharing_a_label_merge_into_one_step(env: Env) -> None:
    inv = env.investigation()
    env.execution(inv, "search_records")
    env.execution(inv, "search_records")
    env.execution(inv, "read_source", status="running")
    steps = [step for step in branch(env, inv)["steps"] if step["label"] == "Searched your records"]
    assert len(steps) == 1
    assert steps[0]["meta"] == "3×"
    assert steps[0]["state"] == "now"


def test_branch_failed_child_is_a_dead_end(env: Env) -> None:
    parent = env.investigation()
    for status in ("failed", "cancelled"):
        child = env.investigation(question=f"{status.title()} child?", status=status, parent_id=parent)
        step = next(item for item in branch(env, parent)["steps"] if item["id"] == child)
        assert step["state"] == "dead_end"
        assert step["meta"].startswith(status.title())
        assert step["reopen"] is None


@pytest.mark.parametrize(
    ("status", "state"), [("running", "now"), ("waiting", "queued"), ("paused", "queued")]
)
def test_branch_live_child_step_states(env: Env, status: str, state: str) -> None:
    parent = env.investigation()
    env.investigation(question=f"{status.title()} child?", status=status, parent_id=parent)
    step = branch(env, parent)["steps"][0]
    assert step["state"] == state
    assert step["meta"].startswith(status.capitalize())


@pytest.mark.parametrize(("status", "state"), [("failed", "failed"), ("cancelled", "cancelled")])
def test_branch_investigation_state_maps_one_to_one(env: Env, status: str, state: str) -> None:
    assert branch(env, env.investigation(status=status))["state"] == state


@pytest.mark.parametrize(
    ("status", "mode", "kind"),
    [
        ("running", "directed", "exploring"),
        ("paused", "discovery", "hypothesis"),
        ("failed", "synthesis", "exploring"),
    ],
)
def test_branch_kind_ignores_unfinished_states(env: Env, status: str, mode: str, kind: str) -> None:
    assert branch(env, env.investigation(status=status, mode=mode))["kind"] == kind


def test_branch_appraisal_chip_order(env: Env) -> None:
    inv = env.investigation(mode="falsification")
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()))])[0]
    env.effect(inv, [claim_id])
    chips = [chip["label"] for chip in branch(env, inv)["appraisal"]]
    assert chips == ["Plausible", "Evidence", "Applies to you"]


def test_branch_tool_steps_follow_first_use_order(env: Env) -> None:
    inv = env.investigation()
    env.execution(inv, "run_python")
    env.execution(inv, "search_records")
    env.execution(inv, "run_python")
    assert [step["id"] for step in branch(env, inv)["steps"]] == ["tool:run_python", "tool:search_records"]


# --- would change / limits / gaps ----------------------------------------------------------------------


def test_branch_would_change_from_reopening_conditions(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()))])[0]
    view = env.finish(inv, [claim_id], reopening=["If a second device appears", "When the note lands"])
    assert view["would_change"] == ["If a second device appears", "When the note lands"]


def test_branch_would_change_includes_gap_text_and_caps_at_six(env: Env) -> None:
    inv = env.investigation()
    gaps = [env.gap(f"Fictional gap number {index}?") for index in range(8)]
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()), unresolved_gap_ids=gaps[:8])])[0]
    view = env.finish(inv, [claim_id], gaps=gaps, reopening=["If new records arrive"])
    assert view["would_change"][0] == "If new records arrive"
    assert len(view["would_change"]) == 6
    assert "Fictional gap number 0?" in view["would_change"]


def test_branch_limitations_come_from_the_outcome(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()))])[0]
    view = env.finish(inv, [claim_id], limitations=["Single clinic only"])
    assert view["limitations"] == ["Single clinic only"]


# --- resilience ----------------------------------------------------------------------------------------


def test_branch_unresolvable_claim_id_is_skipped(env: Env) -> None:
    inv = env.investigation()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, env.source()))])[0]
    view = env.finish(inv, [claim_id, "cv_gone"])
    assert [claim["version_id"] for claim in view["claims"]] == [claim_id]
    assert len(view["toward"]) == 1


def test_branch_unresolvable_source_is_skipped(env: Env) -> None:
    inv = env.investigation()
    version = env.source()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, version))])[0]
    env.forget_source(version)
    view = env.finish(inv, [claim_id])
    assert view["toward"] == []
    assert view["claims"][0]["version_id"] == claim_id


def test_branch_running_claim_from_tool_effects(env: Env) -> None:
    inv = env.investigation()
    version = env.source()
    claim_id = env.publish(inv, [claim_proposal(env.cite(inv, version))])[0]
    env.effect(inv, [claim_id])
    view = branch(env, inv)
    assert [claim["version_id"] for claim in view["claims"]] == [claim_id]
    assert [item["source_version_id"] for item in view["toward"]] == [version]
    assert view["kind"] == "exploring"


def test_branch_service_works_without_the_knowledge_service(db: Database, tmp_settings: Any) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind, patient_generation) VALUES (?, 'Testy McFixture',"
            " 'synthetic', 1)",
            (WS,),
        )
    inv = InvestigationRepo(db).create(
        workspace_id=WS,
        objective=ResearchObjective(
            question="Fictional question without a graph?",
            motivation="fixture",
            expected_contribution="fixture",
            mode="directed",
            context_policy="informed",
        ),
        origin="user",
        priority=PriorityClass.NORMAL,
        generation=1,
    )
    bare = Services(settings=tmp_settings, db=db, extras={})
    view = BranchService(bare).branch(inv.id)
    assert view.id == inv.id
    assert view.claims == []
    assert view.toward == []
