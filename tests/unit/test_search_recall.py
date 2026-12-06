"""Record recall for the live model: multi-word search fallback + inventory in the initial context."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from health_research.connectors.fhir.timeline import Timeline
from health_research.domain.research import ResearchObjective
from health_research.ids import new_id, utcnow_iso
from health_research.operational.executions import ExecutionLog
from health_research.research.context import _records_coverage_summary, build_initial_context
from health_research.research.guards import CallFingerprints
from health_research.research.tools import build_toolset
from health_research.research.tools.records import RecordQuery

WORKSPACE_ID = "ws_recall_test"


def _seed_obs(db: Any, *, code: str, display: str, effective: str, obs_id: str | None = None) -> str:
    oid = obs_id or new_id("obs")
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO normalized_observations (id, workspace_id, resource_index_id, source_version_id,"
            " code, display, value_num, unit, effective_start, status, superseded, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,0,?)",
            (
                oid,
                WORKSPACE_ID,
                new_id("ri"),
                new_id("sver"),
                code,
                display,
                1.0,
                "mg/dL",
                effective,
                "final",
                "2020-01-01T00:00:00+00:00",
            ),
        )
    return oid


def _seed_event(db: Any, *, kind: str, display: str, effective: str, doc_at: str | None = None) -> str:
    eid = new_id("evt")
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO clinical_events (id, workspace_id, resource_index_id, source_version_id, kind,"
            " code, display, status, effective_start, documented_at, subject_kind, negated, superseded, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,'patient',0,0,?)",
            (
                eid,
                WORKSPACE_ID,
                new_id("ri"),
                new_id("sver"),
                kind,
                "185389009",
                display,
                "finished",
                effective,
                doc_at,
                "2020-01-01T00:00:00+00:00",
            ),
        )
    return eid


def _seed_document(
    db: Any,
    *,
    title: str,
    created: str | None,
    source_version_id: str | None = None,
    content_type: str = "text/plain",
    created_at: str | None = None,
) -> str:
    did = new_id("doc")
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO documents (id, workspace_id, resource_index_id, source_version_id, content_type,"
            " extraction_status, title, created, created_at) VALUES (?,?,?,?,?,'ok',?,?,?)",
            (
                did,
                WORKSPACE_ID,
                new_id("ri"),
                source_version_id or new_id("sver"),
                content_type,
                title,
                created,
                created_at or utcnow_iso(),
            ),
        )
    return did


def _deps(db: Any, **overrides: Any) -> Any:
    fields: dict[str, Any] = {
        "workspace_id": WORKSPACE_ID,
        "investigation_id": "inv_recall_test",
        "job_id": "job_recall_test",
        "run_id": "run_recall_test",
        "parent_execution_id": None,
        "records": Timeline(db),
        "executions": ExecutionLog(db),
        "fingerprints": CallFingerprints(),
        "cancel_requested": lambda: False,
        "db": db,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


async def _search(deps: Any, query: RecordQuery) -> Any:
    function = build_toolset("informed").tools["search_records"].function
    ctx = SimpleNamespace(deps=deps, tool_call_id="tc_recall")
    async with asyncio.timeout(10):
        return await function(ctx, query)


async def test_phrase_without_exact_match_falls_back_to_per_word_search(db) -> None:
    _seed_obs(db, code="symptom-code", display="Symptom onset recorded", effective="2021-03-05")
    _seed_event(db, kind="medication_request", display="Prescription started", effective="2021-05-15")

    page = await _search(_deps(db), RecordQuery(text="symptom onset prescription", limit=20))

    returned = {item.display for item in page.items}
    assert "Symptom onset recorded" in returned
    assert "Prescription started" in returned
    assert "No exact match for 'symptom onset prescription'" in page.coverage_limitations
    assert "showing records matching any of: symptom, onset, prescription" in page.coverage_limitations


async def test_fallback_item_ids_are_deduplicated(db) -> None:
    _seed_obs(db, code="12345", display="Cough and symptom onset logged", effective="2021-03-05")

    page = await _search(_deps(db), RecordQuery(text="cough symptom onset", limit=20))

    ids = [item.id for item in page.items]
    assert len(ids) == 1
    assert ids[0] is not None


async def test_fallback_ranks_by_word_count_then_date(db) -> None:
    _seed_obs(db, code="c1", display="Cough report", effective="2022-01-01")  # 1 word, newer
    _seed_obs(db, code="c2", display="Cough and symptom diary", effective="2020-01-01")  # 2 words, older

    page = await _search(_deps(db), RecordQuery(text="cough symptom", limit=20))

    assert [item.display for item in page.items] == ["Cough and symptom diary", "Cough report"]


async def test_fallback_dates_come_from_clinical_effective_start(db) -> None:
    _seed_obs(db, code="c1", display="Cough report", effective="2022-01-01")
    _seed_obs(db, code="c2", display="Cough diary", effective="2020-01-01")

    page = await _search(_deps(db), RecordQuery(text="cough emptyword", limit=20))

    assert [(item.display, item.date) for item in page.items] == [
        ("Cough report", "2022-01-01"),
        ("Cough diary", "2020-01-01"),
    ]


async def test_fallback_respects_limit(db) -> None:
    for i in range(6):
        _seed_obs(db, code=f"c{i}", display=f"Headache episode {i}", effective=f"2021-0{i + 1}-01")

    page = await _search(_deps(db), RecordQuery(text="headache episode", limit=2))

    assert len(page.items) == 2


async def test_fallback_strips_punctuation_from_words(db) -> None:
    _seed_obs(db, code="c1", display="Onset unclear", effective="2021-01-01")
    _seed_obs(db, code="c2", display="Prescription change", effective="2021-02-01")

    page = await _search(_deps(db), RecordQuery(text="the onset, the prescription!", limit=20))

    assert "showing records matching any of: onset, prescription" in page.coverage_limitations
    assert len(page.items) == 2


async def test_fallback_returns_no_cursor(db) -> None:
    _seed_obs(db, code="c1", display="Cough and symptom diary", effective="2021-01-01")

    page = await _search(_deps(db), RecordQuery(text="cough symptom", limit=20))

    assert page.next_cursor is None


async def test_exact_match_path_unchanged_and_paging_cursor_kept(db) -> None:
    for i in range(3):
        _seed_obs(db, code="2345-7", display=f"Glucose value {i}", effective=f"2021-0{i + 1}-10")

    page = await _search(_deps(db), RecordQuery(text="Glucose", record_type="observation", limit=2))

    assert len(page.items) == 2
    assert page.next_cursor is not None
    assert "No exact match" not in page.coverage_limitations


async def test_single_word_no_match_does_not_trigger_fallback(db) -> None:
    page = await _search(_deps(db), RecordQuery(text="nothing_here", limit=20))

    assert page.items == []
    assert page.coverage_limitations == "No matching records found in workspace."


async def test_stopwords_and_short_words_are_dropped_from_the_fallback(db) -> None:
    _seed_obs(db, code="w1", display="Body weight", effective="2021-06-01")

    page = await _search(_deps(db), RecordQuery(text="does my weight show", limit=20))

    assert [item.display for item in page.items] == ["Body weight"]
    assert "matching any of: weight" in page.coverage_limitations


# ---------------------------------------------------------------------------------------------------------
# Initial-context inventory


def _summary_deps(db: Any, records: Any = None) -> Any:
    return _deps(db, records=records or Timeline(db))


def test_inventory_lists_observation_types_with_counts_and_latest_date(db) -> None:
    _seed_obs(db, code="29463-7", display="Body weight", effective="2019-01-01")
    _seed_obs(db, code="29463-7", display="Body weight", effective="2021-06-01")
    _seed_obs(db, code="2345-7", display="Glucose [Mass/volume] in Serum or Plasma", effective="2020-05-05")

    summary = _records_coverage_summary(_summary_deps(db))

    assert "Observation types:" in summary
    assert "Body weight (2, latest 2021-06-01)" in summary
    assert "Glucose [Mass/volume] in Serum or Plasma (1, latest 2020-05-05)" in summary


def test_inventory_lists_recent_events_with_date_and_kind(db) -> None:
    _seed_event(db, kind="encounter", display="Annual visit", effective="2021-04-02")

    summary = _records_coverage_summary(_summary_deps(db))

    assert "2021-04-02 encounter Annual visit" in summary


def test_inventory_lists_documents_with_source_version_ids_and_read_hint(db) -> None:
    _seed_document(
        db,
        title="Synthetic note about Testy McFixture cough",
        created="2021-06-15T10:30:00Z",
        source_version_id="sver_doc_one",
    )

    summary = _records_coverage_summary(_summary_deps(db))

    assert "Documents:" in summary
    assert "sver_doc_one" in summary
    assert "Synthetic note about Testy McFixture cough" in summary
    assert "Read documents with read_source(source_version_id, search_text=...)" in summary


def test_inventory_uses_clinical_dates_not_import_dates(db) -> None:
    _seed_obs(db, code="2345-7", display="Glucose", effective="2021-02-10")
    _seed_document(db, title="Old note", created="2021-02-11", created_at=utcnow_iso())

    summary = _records_coverage_summary(_summary_deps(db))
    today = utcnow_iso()[:10]

    assert "clinical date range: 2021-02-10 to 2021-02-11" in summary
    assert today not in summary


def test_inventory_degrades_gracefully_when_reader_raises(db) -> None:
    class Broken:
        def observations(self, workspace_id, **kwargs):
            raise RuntimeError("store offline")

        def events(self, workspace_id, **kwargs):
            raise RuntimeError("store offline")

        def documents(self, workspace_id):
            raise RuntimeError("store offline")

    summary = _records_coverage_summary(_summary_deps(db, records=Broken()))

    assert summary == "Records coverage unavailable (RuntimeError)."


def test_inventory_is_bounded(db) -> None:
    for i in range(200):
        _seed_obs(db, code=f"code-{i}", display=f"Fictional observation type {i}", effective="2021-01-01")
    for i in range(60):
        _seed_event(db, kind="procedure", display=f"Fictional procedure {i}", effective="2021-02-01")
    for i in range(30):
        _seed_document(db, title=f"Fictional note {i} " + ("x" * 120), created="2021-03-01")

    summary = _records_coverage_summary(_summary_deps(db))

    assert len(summary) <= 2500
    assert "Observation types:" in summary
    assert "[coverage truncated]" in summary


def test_build_initial_context_shows_inventory_without_import_dates(db, tmp_settings) -> None:
    _seed_obs(db, code="2345-7", display="Glucose", effective="2021-02-10")
    objective = ResearchObjective(
        question="What did Testy McFixture glucose results show?",
        motivation="recall check",
        expected_contribution="answer",
        mode="directed",
        context_policy="informed",
    )
    deps = _summary_deps(db)
    deps.objective = objective
    deps.model_context_limit = 32768
    deps.model_output_reserve = 4096
    deps.investigations = None
    deps.accepted_claim_version_ids = set()

    text = build_initial_context(deps)

    assert "## Records Coverage Summary" in text
    assert "2021-02-10" in text
    assert utcnow_iso()[:10] not in text
