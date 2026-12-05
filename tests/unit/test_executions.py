from __future__ import annotations

from pathlib import Path

import pytest

from health_research.operational.db import Database
from health_research.operational.executions import ExecutionLog
from health_research.operational.redaction import redact


def test_span_success_and_failure(db: Database) -> None:
    log = ExecutionLog(db)

    with log.span(
        "tool_call",
        "search_pubmed",
        workspace_id="ws_1",
        investigation_id="inv_1",
        run_id="run_1",
        input_refs=["src_1"],
        metadata={"query_len": 12},
        tool_schema_version="v1",
    ) as exec_id:
        rec_running = log.get(exec_id)
        assert rec_running is not None
        assert rec_running.status == "running"

    rec_ok = log.get(exec_id)
    assert rec_ok is not None
    assert rec_ok.status == "succeeded"
    assert rec_ok.ended_at is not None
    assert rec_ok.duration_ms is not None and rec_ok.duration_ms >= 0
    assert rec_ok.tool_schema_version == "v1"

    class CustomBoomError(RuntimeError):
        pass

    failed_id: str | None = None
    with (
        pytest.raises(CustomBoomError, match="boom"),
        log.span("model_request", "broker_call", run_id="run_1", model_alias="default") as eid,
    ):
        failed_id = eid
        raise CustomBoomError("boom")

    assert failed_id is not None
    rec_fail = log.get(failed_id)
    assert rec_fail is not None
    assert rec_fail.status == "failed"
    assert rec_fail.error_class == "CustomBoomError"
    assert rec_fail.error == "boom"
    assert rec_fail.duration_ms is not None and rec_fail.duration_ms >= 0


def test_redact_nested_keys_and_token_strings() -> None:
    payload = {
        "api_key": "raw-api-key-123",
        "nested": {
            "Authorization": "Bearer super-secret-jwt",
            "refresh-token": "ref-xyz",
            "access_token": "acc-xyz",
            "id_token": "id-xyz",
            "client_secret": "shhh",
            "db_password": "pw",
            "bearerHeader": "ignored",
            "note": "called with Bearer inline-tok-999 and sk-AbCdEfGh1234567890",
            "url": "https://example.invalid/search?api_key=leak_me&q=ferritin",
        },
        "items": [
            {"secret": {"inner": 42}},
            "Bearer list-token-abc",
            "sk-1234567890ABCDEF",
        ],
        "safe": "normal value",
    }
    redacted = redact(payload)

    assert payload["api_key"] == "raw-api-key-123"
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["nested"]["Authorization"] == "[REDACTED]"
    assert redacted["nested"]["refresh-token"] == "[REDACTED]"
    assert redacted["nested"]["access_token"] == "[REDACTED]"
    assert redacted["nested"]["id_token"] == "[REDACTED]"
    assert redacted["nested"]["client_secret"] == "[REDACTED]"
    assert redacted["nested"]["db_password"] == "[REDACTED]"
    assert redacted["nested"]["bearerHeader"] == "[REDACTED]"
    assert redacted["nested"]["note"] == "called with Bearer [REDACTED] and [REDACTED]"
    assert redacted["nested"]["url"] == "https://example.invalid/search?api_key=[REDACTED]&q=ferritin"
    assert redacted["items"][0]["secret"] == "[REDACTED]"
    assert redacted["items"][1] == "Bearer [REDACTED]"
    assert redacted["items"][2] == "[REDACTED]"
    assert redacted["safe"] == "normal value"


def test_a29_secret_absent_from_sqlite_file_bytes(tmp_path: Path) -> None:
    db_path = tmp_path / "trace.sqlite"
    db = Database(db_path)
    db.migrate()

    secret_api_key = "TOP_SECRET_API_KEY_VALUE_987654"
    secret_bearer = "bearer_secret_token_abcdef123456"
    secret_sk = "sk-SecretOpenAIKey9876543210"

    log = ExecutionLog(db, store_content=True)
    exec_id = log.start(
        "model_request",
        "chat_completion",
        workspace_id="ws_a29",
        investigation_id="inv_a29",
        run_id="run_a29",
        input_refs=[{"api_key": secret_api_key}],
        metadata={
            "headers": {"Authorization": f"Bearer {secret_bearer}"},
            "raw_note": f"used {secret_sk} and Bearer {secret_bearer}",
        },
        content={"prompt": f"hello with {secret_sk}"},
    )
    log.finish(
        exec_id,
        "failed",
        output_refs={"access_token": secret_bearer},
        error=RuntimeError(f"auth failed for Bearer {secret_bearer} / {secret_sk}"),
        metadata={"password": "hunter2_secret_password"},
    )
    db.close()

    raw_bytes = db_path.read_bytes()
    wal_path = tmp_path / "trace.sqlite-wal"
    if wal_path.exists():
        raw_bytes += wal_path.read_bytes()

    for secret in (secret_api_key, secret_bearer, secret_sk, "hunter2_secret_password"):
        assert secret.encode("utf-8") not in raw_bytes


def test_store_content_flag_controls_raw_prompt_storage(db: Database) -> None:
    no_content = ExecutionLog(db, store_content=False)
    eid1 = no_content.start(
        "model_request",
        "req1",
        metadata={"prompt": "sensitive prompt text", "step": 1},
        content="raw prompt content",
    )
    rec1 = no_content.get(eid1)
    assert rec1 is not None
    assert rec1.metadata == {"step": 1}

    with_content = ExecutionLog(db, store_content=True)
    eid2 = with_content.start(
        "model_request",
        "req2",
        metadata={"step": 2},
        content={"text": "prompt with Bearer secret_tok_123"},
    )
    rec2 = with_content.get(eid2)
    assert rec2 is not None
    assert rec2.metadata["step"] == 2
    assert rec2.metadata["content"] == {"text": "prompt with Bearer [REDACTED]"}


def test_tree_nesting_pagination_and_abandoned_recovery(db: Database) -> None:
    log = ExecutionLog(db)

    root_id = log.start(
        "agent_run", "investigate", workspace_id="ws_1", investigation_id="inv_1", run_id="run_tree"
    )
    req_id = log.start(
        "model_request",
        "plan",
        workspace_id="ws_1",
        investigation_id="inv_1",
        run_id="run_tree",
        parent_execution_id=root_id,
    )
    tool_id = log.start(
        "tool_call",
        "lit_search",
        workspace_id="ws_1",
        investigation_id="inv_1",
        run_id="run_tree",
        parent_execution_id=root_id,
    )
    lit_id = log.start(
        "literature",
        "epmc_query",
        workspace_id="ws_1",
        investigation_id="inv_1",
        run_id="run_tree",
        parent_execution_id=tool_id,
    )
    log.finish(lit_id, "succeeded")
    log.finish(tool_id, "succeeded")
    log.finish(req_id, "succeeded", usage={"input_tokens": 10, "output_tokens": 5})

    roots = log.tree("run_tree")
    assert len(roots) == 1
    assert roots[0].execution.id == root_id
    children_by_id = {c.execution.id: c for c in roots[0].children}
    assert set(children_by_id) == {req_id, tool_id}
    assert [c.execution.id for c in children_by_id[tool_id].children] == [lit_id]

    page1 = log.list_for_investigation("inv_1", limit=2)
    assert len(page1.items) == 2
    assert page1.next_cursor is not None
    page2 = log.list_for_investigation("inv_1", cursor=page1.next_cursor, limit=2)
    assert len(page2.items) == 2
    assert page2.next_cursor is None
    all_ids = [r.id for r in page1.items + page2.items]
    assert len(all_ids) == 4
    assert set(all_ids) == {root_id, req_id, tool_id, lit_id}

    abandoned_count = log.mark_running_abandoned()
    assert abandoned_count == 1
    root_after = log.get(root_id)
    assert root_after is not None
    assert root_after.status == "abandoned"
    assert root_after.ended_at is not None


def test_metrics_counts_by_type_status_tool_and_failures(db: Database) -> None:
    log = ExecutionLog(db)

    e1 = log.start("tool_call", "read_record", workspace_id="ws_a")
    log.finish(e1, "succeeded")
    e2 = log.start("tool_call", "read_record", workspace_id="ws_a")
    log.finish(e2, "failed", error=ValueError("bad pointer"))
    e3 = log.start("literature", "pubmed_search", workspace_id="ws_a")
    log.finish(e3, "succeeded")
    e4 = log.start("analysis", "other_ws", workspace_id="ws_b")
    log.finish(e4, "succeeded")

    m = log.metrics("ws_a")
    assert m["workspace_id"] == "ws_a"
    assert m["total"] == 3
    assert m["by_type"]["tool_call"] == 2
    assert m["by_type"]["literature"] == 1
    assert m["by_status"]["succeeded"] == 2
    assert m["by_status"]["failed"] == 1
    assert m["tool_calls_by_name"] == {"read_record": 2}
    assert m["literature_searches"] == 1
    assert m["failures"] == 1
    assert m["failures_by_error_class"] == {"ValueError": 1}
