from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from _s0_common import RecordingModel
from pydantic_ai import Agent, CallDeferred, DeferredToolRequests, RunContext
from pydantic_ai.conversation import ConversationTypeAdapter
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.usage import RequestUsage

RUN_ID = "fictional-run"
CALL_ID = "child-call-1"


def ensure_effect(path: Path, run_id: str, call_id: str, args: dict) -> str:
    digest = hashlib.sha256(json.dumps(args, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    rows = json.loads(path.read_text()) if path.exists() else []
    for row in rows:
        if (row["run_id"], row["tool_call_id"]) == (run_id, call_id):
            assert row["argument_hash"] == digest
            return row["child_id"]
    child_id = "fictional-child-1"
    rows.append({"run_id": run_id, "tool_call_id": call_id, "argument_hash": digest, "child_id": child_id})
    path.write_text(json.dumps(rows))
    return child_id


async def phase(path: Path, second: bool) -> None:
    async def broker(messages, settings, params):
        if not second:
            return ModelResponse(
                parts=[ToolCallPart("spawn_child", {"question": "fictional question"}, CALL_ID)],
                usage=RequestUsage(input_tokens=3, output_tokens=2),
            )
        assert any(
            isinstance(p, ToolReturnPart) and p.tool_call_id == CALL_ID and "completed" in str(p.content)
            for m in messages
            for p in m.parts
        )
        return ModelResponse(
            parts=[TextPart("child completed")], usage=RequestUsage(input_tokens=5, output_tokens=4)
        )

    model = RecordingModel(broker)
    agent = Agent(model, output_type=[str, DeferredToolRequests])

    @agent.tool
    async def spawn_child(ctx: RunContext[None], question: str) -> str:
        raise CallDeferred(metadata={"kind": "child"})

    ledger = path / "ledger.json"
    if not second:
        result = await agent.run("Delegate", run_id=RUN_ID)
        assert isinstance(result.output, DeferredToolRequests)
        call = result.output.calls[0]
        assert call.tool_call_id == CALL_ID
        args = result.output.validated_args[CALL_ID]
        ensure_effect(ledger, RUN_ID, CALL_ID, args)
        # Simulate a crash after the durable effect but before the conversation snapshot.
        assert ensure_effect(ledger, RUN_ID, CALL_ID, args) == "fictional-child-1"
        assert len(json.loads(ledger.read_text())) == 1
        (path / "conversation.json").write_bytes(ConversationTypeAdapter.dump_json(result.conversation))
        print("PASS phase 1 suspension, effect-before-snapshot reconciliation", flush=True)
    else:
        conversation = ConversationTypeAdapter.validate_json((path / "conversation.json").read_bytes())
        pending = conversation.deferred_tool_requests
        assert pending is not None and pending.calls[0].tool_call_id == CALL_ID
        ensure_effect(ledger, RUN_ID, CALL_ID, pending.validated_args[CALL_ID])
        resumed = await agent.run(
            conversation=conversation,
            deferred_tool_results=pending.build_results(calls={CALL_ID: {"status": "completed"}}),
        )
        assert resumed.output == "child completed"
        assert len(json.loads(ledger.read_text())) == 1
        assert (
            resumed.usage.requests == 2
            and resumed.usage.input_tokens == 8
            and resumed.usage.output_tokens == 6
        )
        assert len(model.requests) == 1
        print("PASS phase 2 new process resume, one effect, cumulative usage", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("--start", "--resume"):
        asyncio.run(phase(Path(sys.argv[2]), sys.argv[1] == "--resume"))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ("--start", "--resume"):
                subprocess.run([sys.executable, __file__, mode, tmp], check=True)
