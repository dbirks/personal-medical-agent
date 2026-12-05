from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from test_research_harness import _make_services, _make_workspace_and_source, _run_until_idle

from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.domain.research import PriorityClass, ResearchObjective
from health_research.inference.fake import FakeTransport
from health_research.inference.scripted import final_output, tool_call, tool_calls
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.service import KnowledgeService
from health_research.literature.crossref import parse as crossref_parse
from health_research.literature.europepmc import parse as europe_parse
from health_research.literature.models import extract_trial_ids
from health_research.literature.pubmed import parse as pubmed_parse
from health_research.literature.service import FixtureProvider, LiteratureService
from health_research.operational.worker_pool import WorkerPool
from health_research.research.runner import ResearchRunner


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("nct99999901", ["NCT99999901"]),
        ("isrctn12345678", ["ISRCTN12345678"]),
        ("2020-123456-12", ["2020-123456-12"]),
        ("actrn12345678901234", ["ACTRN12345678901234"]),
        ("nct99999901 NCT99999901", ["NCT99999901"]),
        ("12345678 202012345612 12345678901234", []),
    ],
)
def test_a13_extract_trial_ids(text, expected):
    assert extract_trial_ids(text) == expected


def test_a13_provider_parsing():
    assert europe_parse({"abstractText": "nct99999901"}).ids.trial_registrations == ["NCT99999901"]
    assert pubmed_parse({"abstract": "isrctn12345678"}).ids.trial_registrations == ["ISRCTN12345678"]
    assert crossref_parse(
        {
            "clinical-trial-number": [{"clinical-trial-number": "nct99999901"}],
            "abstract": "ACTRN12345678901234",
        }
    ).ids.trial_registrations == ["ACTRN12345678901234", "NCT99999901"]


async def test_a13_acquisition_and_independent_roots(db, tmp_settings, tmp_path):
    async with asyncio.timeout(10):
        ws, _, _, _ = _make_workspace_and_source(db, tmp_settings)
        handles = ["fixture:trial1", "fixture:trial2", "fixture:paper1"]
        acquired = []

        def script(env):
            step = sum(m.get("role") == "assistant" for m in env.messages)
            if step:
                acquired.append(json.loads(env.messages[-1]["content"]))
            if step < len(handles):
                return tool_calls(tool_call("acquire_publication", {"handle": handles[step]}))
            return final_output(
                "complete_investigation",
                {
                    "summary": "Fictional papers acquired.",
                    "outcome": "answered",
                    "evidence_ids": [],
                    "termination_reason": "Done.",
                },
            )

        lit = LiteratureService(
            {"fixture": FixtureProvider(Path("fixtures/literature/fictional"))}, enabled=True
        )
        svc, broker = _make_services(db, tmp_settings, FakeTransport(script), literature=lit)
        objective = ResearchObjective(
            question="Find fictional papers",
            motivation="Test grouping",
            expected_contribution="Test",
            mode="directed",
            context_policy="informed",
        )
        inv = svc.investigations.create(
            ws, objective, origin="user", priority=PriorityClass.NORMAL, generation=0
        )
        job = svc.jobs.enqueue(
            "research.run", ws, {"investigation_id": inv.id, "patient_scoped": True}, investigation_id=inv.id
        )
        runner = ResearchRunner(svc, model_alias="fake-med", broker=broker)
        pool = WorkerPool(svc.jobs, {"research.run": runner.handle}, size=1, poll_s=0.01)
        await _run_until_idle(pool, svc.jobs, [job])
        assert len(acquired) == 3 and all(x["acquired"] for x in acquired)
        versions = [svc.catalog.get_version(x["source_version_id"], ws) for x in acquired]
        assert all(v.external_identifiers["study_group_id"] == "trial:NCT99999901" for v in versions[:2])
        assert "study_group_id" not in versions[2].external_identifiers
        execution = db.query_one(
            "SELECT id FROM executions WHERE investigation_id = ? AND name = 'acquire_publication' LIMIT 1",
            (inv.id,),
        )["id"]
        citations = [
            svc.citations.issue(
                workspace_id=ws,
                investigation_id=inv.id,
                execution_id=execution,
                source_version_id=v.id,
                locator=Locator(format="text_span", start=0, end=10),
            ).model_dump(mode="json")
            for v in versions[:2]
        ]
        graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
        graph.migrate()
        try:
            knowledge = KnowledgeService(graph, svc.citations, svc.catalog)
            change = KnowledgeChangeset(
                operation_id="op",
                investigation_id=inv.id,
                workspace_id=ws,
                expected_patient_generation=0,
                payload={
                    "rationale": "Fictional",
                    "create_assertions": [
                        {
                            "local_id": "local:a",
                            "statement": "Fictional observation",
                            "subject": "patient",
                            "experiencer": "patient",
                            "polarity": "affirmed",
                            "temporal_status": "current",
                            "citations": citations,
                            "attributed_to": "Testy McFixture",
                        }
                    ],
                    "create_claims": [
                        {
                            "local_id": "local:c",
                            "statement": "Fictional claim",
                            "kind": "documented_fact",
                            "subject": "patient",
                            "scope": "personal",
                            "polarity": "affirmed",
                            "experiencer": "patient",
                            "temporal_status": "current",
                            "assessment": "unexamined",
                            "assessment_reason": "fixture",
                            "supporting_assertion_refs": ["local:a"],
                        }
                    ],
                },
            )
            result = knowledge.commit(change, current_generation=0, author="fixture")
            assert result.status == "accepted", result
            roots = knowledge.independent_roots(knowledge.get_claim(result.id_map["local:c"]).current.id)
            assert roots["count"] == 1
            assert set(roots["groups"]["trial:NCT99999901"]) == {v.id for v in versions[:2]}
        finally:
            graph.close()


async def test_a13_pubmed_xml_registrations():
    import httpx

    from health_research.literature.pubmed import PubMedProvider

    def response(request):
        if request.url.path.endswith("esummary.fcgi"):
            return httpx.Response(200, json={"result": {"123": {"uid": "123", "title": "Fictional"}}})
        return httpx.Response(
            200,
            text="<PubmedArticleSet><PubmedArticle><Abstract><AbstractText>Trial nct99999901</AbstractText></Abstract><DataBankList><DataBank><AccessionNumberList><AccessionNumber>ISRCTN12345678</AccessionNumber></AccessionNumberList></DataBank></DataBankList></PubmedArticle></PubmedArticleSet>",
        )

    async with asyncio.timeout(10):
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            meta = await PubMedProvider(client, interval=0).metadata("pubmed:123")
    assert meta.abstract == "Trial nct99999901"
    assert meta.ids.trial_registrations == ["ISRCTN12345678", "NCT99999901"]
