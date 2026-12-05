from __future__ import annotations

import sqlite3

import pytest

from health_research.operational.db import Database
from health_research.operational.tool_effects import EffectConflict, ToolEffectLedger


def test_begin_complete_already_done_and_conflict(db: Database) -> None:
    ledger = ToolEffectLedger(db)
    args = {"question": "What caused ferritin elevation?", "limit": 5}

    b1 = ledger.begin("run_1", "call_1", "spawn_child", args)
    assert b1.already_done is False
    assert b1.needs_reconcile is False
    assert b1.state == "started"

    ledger.complete("run_1", "call_1", "inv_child_1", {"child_id": "inv_child_1"})

    # Different key order produces identical canonical hash -> already_done.
    b2 = ledger.begin(
        "run_1", "call_1", "spawn_child", {"limit": 5, "question": "What caused ferritin elevation?"}
    )
    assert b2.already_done is True
    assert b2.needs_reconcile is False
    assert b2.effect_ref == "inv_child_1"
    assert b2.result == {"child_id": "inv_child_1"}

    # Same (run_id, tool_call_id) with different args -> EffectConflict.
    with pytest.raises(EffectConflict):
        ledger.begin("run_1", "call_1", "spawn_child", {"question": "different question", "limit": 5})

    # Same (run_id, tool_call_id) with different tool name -> EffectConflict.
    with pytest.raises(EffectConflict):
        ledger.begin("run_1", "call_1", "other_tool", args)


def test_unique_constraint_enforced_by_sqlite(db: Database) -> None:
    ledger = ToolEffectLedger(db)
    ledger.begin("run_u", "call_u", "tool_a", {"x": 1})

    with pytest.raises(sqlite3.IntegrityError), db.tx() as conn:
        conn.execute(
            """
            INSERT INTO tool_effects (
              id, run_id, tool_call_id, tool_name, args_sha256, state, created_at, updated_at
            ) VALUES ('eff_dup', 'run_u', 'call_u', 'tool_a', 'abc', 'started', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """
        )


def test_a20_crash_before_complete_and_reconcile_produces_one_effect(db: Database) -> None:
    ledger = ToolEffectLedger(db)
    created_children: list[dict[str, str]] = []
    args = {"question": "Fictional follow-up for Testy McFixture"}

    # Phase 1: begin -> side effect happens -> process crashes before complete().
    beg1 = ledger.begin("run_a20", "call_a20", "spawn_child", args)
    assert not beg1.already_done and not beg1.needs_reconcile
    created_children.append({"id": "inv_child_99", "run_id": "run_a20", "call_id": "call_a20"})

    # Startup recovery marks unfinished 'started' effects as 'unknown'.
    unknown_count = ledger.mark_started_unknown()
    assert unknown_count == 1
    assert ledger.mark_started_unknown() == 0

    # Phase 2: retry calls begin() -> needs_reconcile -> reconcile finds existing effect -> complete().
    beg2 = ledger.begin("run_a20", "call_a20", "spawn_child", args)
    assert beg2.already_done is False
    assert beg2.needs_reconcile is True
    assert beg2.state == "unknown"

    existing = next(
        (c for c in created_children if c["run_id"] == "run_a20" and c["call_id"] == "call_a20"),
        None,
    )
    assert existing is not None
    ledger.complete("run_a20", "call_a20", existing["id"], {"child_id": existing["id"]})

    # Phase 3: subsequent replay hits already_done and never creates a second child.
    beg3 = ledger.begin("run_a20", "call_a20", "spawn_child", args)
    assert beg3.already_done is True
    assert beg3.result == {"child_id": "inv_child_99"}
    assert len(created_children) == 1


async def test_idempotent_context_manager_reconcile_and_retry(db: Database) -> None:
    ledger = ToolEffectLedger(db)
    side_effects: list[str] = []

    async def no_existing(_ref: str | None) -> dict | None:
        return None

    # 1. Normal execution -> records completion; replay skips side effect.
    async with ledger.idempotent("run_ctx", "c1", "publish_claim", {"claim": "c"}, no_existing) as tx:
        if not tx.already_done:
            side_effects.append("published_1")
            tx.set_result({"claim_id": "clm_1"}, effect_ref="clm_1")

    async with ledger.idempotent("run_ctx", "c1", "publish_claim", {"claim": "c"}, no_existing) as tx:
        assert tx.already_done is True
        assert tx.result == {"claim_id": "clm_1"}
        if not tx.already_done:
            side_effects.append("should_not_run")

    assert side_effects == ["published_1"]

    # 2. Simulate crash on c2 -> unknown -> reconcile finds it -> skips execution.
    ledger.begin("run_ctx", "c2", "publish_claim", {"claim": "c2"})
    side_effects.append("published_2_before_crash")
    ledger.mark_started_unknown()

    async def found_existing(_ref: str | None) -> dict | None:
        return {"claim_id": "clm_2", "effect_ref": "clm_2"}

    async with ledger.idempotent("run_ctx", "c2", "publish_claim", {"claim": "c2"}, found_existing) as tx:
        assert tx.already_done is True
        assert tx.result == {"claim_id": "clm_2", "effect_ref": "clm_2"}
        if not tx.already_done:
            side_effects.append("should_not_run_either")

    assert side_effects == ["published_1", "published_2_before_crash"]

    # 3. Failure inside block -> marked failed -> retry re-executes cleanly.
    with pytest.raises(RuntimeError, match="transient"):
        async with ledger.idempotent("run_ctx", "c3", "publish_claim", {"claim": "c3"}, no_existing) as tx:
            raise RuntimeError("transient")

    rec_failed = ledger.get("run_ctx", "c3")
    assert rec_failed is not None and rec_failed.state == "failed"

    async with ledger.idempotent("run_ctx", "c3", "publish_claim", {"claim": "c3"}, no_existing) as tx:
        assert tx.already_done is False
        side_effects.append("published_3_on_retry")
        tx.set_result({"claim_id": "clm_3"}, effect_ref="clm_3")

    assert side_effects[-1] == "published_3_on_retry"
    rec_ok = ledger.get("run_ctx", "c3")
    assert rec_ok is not None and rec_ok.state == "completed"
