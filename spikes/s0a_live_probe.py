"""S0-A live probe: capability probe for the owner's OpenAI-compatible endpoint (spec §11.1).

Run against the real endpoint with the environment contract of docs/ARCHITECTURE.md:

    MODEL_BASE_URL=... MODEL_NAME=... MODEL_API_KEY=... uv run python spikes/s0a_live_probe.py [--json out.json]

Exits 2 (without calling anything) when MODEL_BASE_URL / MODEL_NAME are missing. The API key is read
from the environment and is never printed, echoed, or written to the summary. Checks 1-5, 8 and 9 use
the raw transport (a spike may; application code must always go through the broker); checks 6-7 run a
full Pydantic AI agent through BrokeredModel + InferenceBroker over a throwaway SQLite file.

    --fake    offline dry run of the probe logic with FakeTransport + scripted replies from
              inference/scripted.py (check 1 SKIPs: the fake transport has no /models endpoint)

Prints one 'PASS/FAIL/SKIP <name>: <detail>' line per check, with latency. Exit 0 unless a check
failed (1) or the environment was incomplete (2).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sys
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

_REPO = Path(__file__).resolve().parents[1]
for _p in (_REPO / "src", Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import httpx
import pydantic
import pydantic_ai
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_ai import Agent, RunContext
from pydantic_ai.output import NativeOutput, ToolOutput

from health_research.ids import new_id, utcnow_iso
from health_research.inference.broker import InferenceBroker
from health_research.inference.envelope import ModelRequestEnvelope, ModelResponseEnvelope, Priority
from health_research.inference.pydantic_model import BrokeredModel, RequestContext
from health_research.inference.scripted import final_output, text, tool_call, tool_calls
from health_research.operational.db import Database

FUNCTION_TOOL = "lookup_code"
MINIMAL_AGENT_REQUESTS = 2  # one tool round trip + one final output call

TOOL_SCHEMA: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": FUNCTION_TOOL,
            "description": "Look up one fictional procedure code and return its synthetic description.",
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string", "description": "Fictional code, e.g. E123"}},
                "required": ["code"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    }
]


class LookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    status: Literal["supported", "contested", "unclear"]
    confidence: float = Field(ge=0.0, le=1.0)


class Answer(BaseModel):
    """Nested strict output contract used by checks 4, 5, 6, 7 (fictional content only)."""

    model_config = ConfigDict(extra="forbid")
    subject: str
    findings: list[Finding]
    gaps: list[str] = Field(default_factory=list)


ANSWER_JSON = {
    "subject": "Testy McFixture",
    "findings": [{"name": "Fictional finding", "status": "supported", "confidence": 0.6}],
    "gaps": ["synthetic fixture only"],
}

PLAIN_PROMPT = "Reply with one short factual sentence about a fictional patient named Testy McFixture."
TOOL_PROMPT = (
    "Use the lookup_code tool to look up the fictional code E123, then answer in one short sentence "
    "with the description the tool returned."
)
JSON_IN_PROMPT = (
    "Reply with JSON only, no prose and no code fences, matching this shape: "
    '{"subject": str, "findings": [{"name": str, "status": "supported|contested|unclear", '
    '"confidence": number}], "gaps": [str]}. Use one fictional finding for Testy McFixture.'
)
AGENT_PROMPT = (
    "Look up the fictional code E123 with lookup_code, then report the result as structured output "
    "for subject Testy McFixture with exactly one finding."
)
# Check 9 asks for an argument that violates the tool schema; the marker also lets the --fake
# transport recognise the scenario.
MALFORMED_PROMPT = (
    "S0A_FORCE_MALFORMED Call lookup_code once and pass the code argument as a JSON array "
    "([1, 2]) even though the schema says string."
)


@dataclass
class CheckResult:
    name: str
    status: str
    detail: str
    latency_ms: int | None = None


class Probe:
    def __init__(
        self,
        base_url: str,
        model_name: str,
        api_key: str | None,
        *,
        fake: bool = False,
        context_limit: int = 32768,
        max_tokens: int = 4096,
        timeout_s: float = 180.0,
        extra_body: dict | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.api_key = api_key
        self.fake = fake
        self.context_limit = context_limit
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.results: list[CheckResult] = []
        self.native_schema_ok = False
        if fake:
            from health_research.inference.fake import FakeTransport

            self.transport: Any = FakeTransport(_fake_reply)
        else:
            from health_research.inference.openai_compat import OpenAICompatTransport

            self.transport = OpenAICompatTransport(
                base_url,
                model_name,
                api_key=api_key,
                timeout_s=timeout_s,
                extra_body=extra_body,
                reasoning_effort=reasoning_effort,
            )

    # -- helpers -----------------------------------------------------------

    async def _complete(
        self,
        prompt: str,
        *,
        tools: list[dict] | None = None,
        response_format: dict | None = None,
        max_tokens: int | None = None,
        history: list[dict] | None = None,
    ) -> ModelResponseEnvelope:
        messages = list(history or []) + [{"role": "user", "content": prompt}]
        env = ModelRequestEnvelope(
            request_id=new_id("inf"),
            model_alias=self.model_name,
            priority=Priority.INTERACTIVE,
            messages=messages,
            tools=tools or [],
            response_format=response_format,
            settings={
                "temperature": 0,
                "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
            },
        )
        return await asyncio.wait_for(self.transport.complete(env), timeout=self.timeout_s)

    @staticmethod
    def _content(message: dict | None) -> str:
        content = (message or {}).get("content")
        if isinstance(content, list):  # some runtimes return multipart content
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in content
            )
        return (content or "").strip()

    @asynccontextmanager
    async def _brokered(self) -> AsyncIterator[tuple[InferenceBroker, Database]]:
        tmp = tempfile.TemporaryDirectory(prefix="s0a-probe-")
        db = Database(Path(tmp.name) / "probe.sqlite")
        db.migrate()
        broker = InferenceBroker(db, self.transport, 2, timeout_s=self.timeout_s)
        try:
            yield broker, db
        finally:
            broker.recover_on_startup()
            db.close()
            tmp.cleanup()

    def _model(self, broker: InferenceBroker) -> BrokeredModel:
        return BrokeredModel(
            broker,
            self.model_name,
            context=RequestContext(None, None, None, None, Priority.INTERACTIVE),
            default_settings={"temperature": 0, "max_tokens": self.max_tokens},
            native_json_schema=self.native_schema_ok,
        )

    async def _agent_run(self, broker: InferenceBroker, *, native: bool) -> Any:
        output_type = NativeOutput(Answer, strict=True) if native else ToolOutput(Answer, strict=True)
        agent: Agent = Agent(
            self._model(broker),
            output_type=output_type,
            retries={"output": 2},
        )

        @agent.tool
        async def lookup_code(ctx: RunContext[None], code: str) -> dict:
            """Look up one fictional procedure code."""
            return {"code": code, "description": "fictional synthetic description"}

        return await asyncio.wait_for(agent.run(AGENT_PROMPT), timeout=self.timeout_s + 30)

    # -- checks ------------------------------------------------------------

    async def check_models_listed(self) -> tuple[str, str]:
        if not hasattr(self.transport, "list_models"):
            return "SKIP", "transport has no /models endpoint (fake mode)"
        models = await asyncio.wait_for(self.transport.list_models(), timeout=self.timeout_s)
        if self.model_name in models:
            return "PASS", f"{self.model_name} present among {len(models)} listed model(s)"
        return "FAIL", f"{self.model_name} not in {len(models)} listed model(s): {sorted(models)[:10]}"

    async def check_plain_completion(self) -> tuple[str, str]:
        response = await self._complete(PLAIN_PROMPT)
        if response.status != "succeeded":
            return "FAIL", f"request failed: {response.error}"
        content = self._content(response.message)
        if not content:
            return "FAIL", "empty assistant content"
        return "PASS", f"{len(content)} chars; usage={_usage_summary(response.usage)}"

    async def check_tool_round_trip(self) -> tuple[str, str]:
        first = await self._complete(TOOL_PROMPT, tools=TOOL_SCHEMA)
        if first.status != "succeeded":
            return "FAIL", f"request failed: {first.error}"
        calls = (first.message or {}).get("tool_calls") or []
        if not calls:
            return "SKIP", f"no tool_calls emitted (content: {self._content(first.message)[:80]!r})"
        call = calls[0]
        args_raw = (call.get("function") or {}).get("arguments") or "{}"
        try:
            args = LookupArgs.model_validate(json.loads(args_raw))
        except (ValueError, ValidationError) as exc:
            return "FAIL", f"tool call arguments not schema-valid: {type(exc).__name__}: {exc}"
        history = [
            {"role": "user", "content": TOOL_PROMPT},
            {"role": "assistant", "content": first.message.get("content"), "tool_calls": calls},
            {
                "role": "tool",
                "tool_call_id": call.get("id", "call_1"),
                "content": json.dumps({"code": args.code, "description": "fictional synthetic description"}),
            },
        ]
        second = await self._complete(
            "What did the tool return? Answer in one short sentence.", history=history
        )
        if second.status != "succeeded":
            return "FAIL", f"tool result follow-up failed: {second.error}"
        if (second.message or {}).get("tool_calls"):
            return "FAIL", "second request emitted another tool call instead of an answer"
        answer = self._content(second.message)
        if not answer:
            return "FAIL", "no textual answer after tool result"
        return (
            "PASS",
            f"emitted {FUNCTION_TOOL}({args.code!r}), accepted tool result, answered {len(answer)} chars",
        )

    async def check_native_json_schema(self) -> tuple[str, str]:
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": "answer",
                "strict": True,
                "schema": _inlined_schema(Answer.model_json_schema()),
            },
        }
        response = await self._complete(
            JSON_IN_PROMPT + " Return the JSON object only.", response_format=response_format
        )
        if response.status != "succeeded":
            return "FAIL", f"request rejected: {response.error}"
        parsed = _parse_answer(self._content(response.message))
        if isinstance(parsed, str):
            return "FAIL", f"content not valid for nested schema: {parsed}"
        self.native_schema_ok = True
        return "PASS", f"schema-valid nested JSON; {len(parsed.findings)} finding(s)"

    async def check_prompted_json(self) -> tuple[str, str]:
        response = await self._complete(JSON_IN_PROMPT)
        if response.status != "succeeded":
            return "FAIL", f"request failed: {response.error}"
        parsed = _parse_answer(self._content(response.message))
        if isinstance(parsed, str):
            return "FAIL", f"local validation rejected content: {parsed}"
        return "PASS", f"JSON in prompt validated locally; {len(parsed.findings)} finding(s)"

    async def check_agent_tool_output(self) -> tuple[str, str]:
        async with self._brokered() as (broker, db):
            result = await self._agent_run(broker, native=False)
            rows = db.query("SELECT status, COUNT(*) AS n FROM inference_requests GROUP BY status")
            counts = {row["status"]: row["n"] for row in rows}
            total = sum(counts.values())
            output = result.output
            if not isinstance(output, Answer) or not output.findings:
                return "FAIL", f"agent output not a nested Answer: {type(output).__name__}"
            detail = (
                f"nested answer with {len(output.findings)} finding(s); broker rows={counts}; "
                f"requests={total}; output_retries≈{max(0, total - MINIMAL_AGENT_REQUESTS)}"
            )
            if counts.get("succeeded", 0) != total:
                return "FAIL", f"broker recorded non-success rows: {counts}"
            return "PASS", detail

    async def check_agent_native_output(self) -> tuple[str, str]:
        if not self.native_schema_ok:
            return "SKIP", "native JSON schema check did not pass"
        async with self._brokered() as (broker, db):
            try:
                result = await self._agent_run(broker, native=True)
            except Exception as exc:  # noqa: BLE001 - capability observation
                return "FAIL", f"NativeOutput run raised {type(exc).__name__}: {exc}"
            rows = db.query("SELECT status, COUNT(*) AS n FROM inference_requests GROUP BY status")
            counts = {row["status"]: row["n"] for row in rows}
            total = sum(counts.values())
            output = result.output
            if not isinstance(output, Answer) or not output.findings:
                return "FAIL", f"agent output not a nested Answer: {type(output).__name__}"
            return (
                "PASS",
                (
                    f"native output through broker; {len(output.findings)} finding(s); requests={total}; "
                    f"output_retries~{max(0, total - MINIMAL_AGENT_REQUESTS)}"
                ),
            )

    async def check_context_capacity(self) -> tuple[str, str]:
        target_tokens = int(self.context_limit * 0.5)
        sentence = "The fictional patient Testy McFixture has synthetic observation records. "
        filler = (sentence * (target_tokens * 4 // len(sentence) + 1))[: target_tokens * 4]
        response = await self._complete(f"{filler}\n{PLAIN_PROMPT}", max_tokens=self.max_tokens)
        detail = f"prompt ≈{target_tokens} tokens ({len(filler)} chars)"
        if response.status != "succeeded":
            return "FAIL", f"{detail} rejected: {response.error}"
        if not self._content(response.message):
            return "FAIL", f"{detail} accepted but empty assistant content"
        return "PASS", f"{detail} accepted; usage={_usage_summary(response.usage)}"

    async def check_malformed_tool_args(self) -> tuple[str, str]:
        first = await self._complete(MALFORMED_PROMPT, tools=TOOL_SCHEMA)
        if first.status != "succeeded":
            return "FAIL", f"request failed: {first.error}"
        calls = (first.message or {}).get("tool_calls") or []
        if not calls:
            return "SKIP", f"model emitted no tool call (content: {self._content(first.message)[:80]!r})"
        call = calls[0]
        args_raw = (call.get("function") or {}).get("arguments") or "{}"
        malformed: str | None = None
        try:
            LookupArgs.model_validate(json.loads(args_raw))
        except (ValueError, ValidationError) as exc:
            malformed = f"{type(exc).__name__}: {str(exc)[:120]}"
        if malformed is None:
            return (
                "PASS",
                f"model obeyed the schema despite the malformed request; arguments={args_raw[:60]!r}",
            )
        history = [
            {"role": "user", "content": MALFORMED_PROMPT},
            {"role": "assistant", "content": first.message.get("content"), "tool_calls": calls},
            {
                "role": "tool",
                "tool_call_id": call.get("id", "call_1"),
                "content": f"Error: invalid tool arguments for {FUNCTION_TOOL}: {malformed}. "
                'Retry with {"code": "E123"}.',
            },
        ]
        second = await self._complete(
            "Your tool call was rejected. Call lookup_code again with a schema-valid string argument.",
            history=history,
        )
        calls2 = (second.message or {}).get("tool_calls") or []
        if second.status != "succeeded" or not calls2:
            return "FAIL", f"malformed once ({malformed}); no repaired tool call after error feedback"
        try:
            LookupArgs.model_validate(json.loads((calls2[0].get("function") or {}).get("arguments") or "{}"))
        except (ValueError, ValidationError) as exc:
            return "FAIL", f"malformed twice ({type(exc).__name__}); endpoint ignored repair feedback"
        return "PASS", f"malformed once ({malformed}); repaired after one error feedback round trip"

    # -- orchestration -----------------------------------------------------

    async def run_all(self) -> list[CheckResult]:
        checks = [
            ("1 models_listed", self.check_models_listed),
            ("2 plain_completion", self.check_plain_completion),
            ("3 tool_round_trip", self.check_tool_round_trip),
            ("4 native_json_schema", self.check_native_json_schema),
            ("5 prompted_json", self.check_prompted_json),
            ("6 agent_tool_output", self.check_agent_tool_output),
            ("7 agent_native_output", self.check_agent_native_output),
            ("8 context_capacity", self.check_context_capacity),
            ("9 malformed_tool_args", self.check_malformed_tool_args),
        ]
        for name, fn in checks:
            started = time.perf_counter()
            try:
                status, detail = await fn()
            except Exception as exc:  # noqa: BLE001 - report, keep probing
                status, detail = "FAIL", f"{type(exc).__name__}: {exc}"
            latency_ms = int((time.perf_counter() - started) * 1000)
            self.results.append(CheckResult(name, status, " ".join(detail.split())[:300], latency_ms))
            print(
                f"{status} {name}: {' '.join(detail.split())[:300]} [{latency_ms} ms]",
                flush=True,
            )
        return self.results

    def recommendation(self) -> dict[str, Any]:
        by_name = {r.name.split(" ", 1)[1]: r.status for r in self.results}

        def ok(name: str) -> bool:
            return by_name.get(name) == "PASS"

        order: list[str] = []
        if ok("native_json_schema") and ok("agent_native_output"):
            order.append("native_json_schema")
        if ok("agent_tool_output") or ok("tool_round_trip"):
            order.append("tool_output")
        if ok("prompted_json"):
            order.append("prompted_json")
        return {
            "output_mode_order": order,
            "set_native_json_schema_capability": bool(order and order[0] == "native_json_schema"),
            "rationale": (
                "first entry is the recommended output mode for BrokeredModel; always validate locally "
                "with bounded retries={'output': 2}"
            ),
        }

    def summary(self) -> dict[str, Any]:
        parts = urlsplit(self.base_url)
        host = parts.hostname or ("fake" if self.fake else parts.netloc)
        if parts.port:
            host = f"{host}:{parts.port}"
        return {
            "generated_at": utcnow_iso(),
            "fake_mode": self.fake,
            "versions": {
                "python": platform.python_version(),
                "pydantic": pydantic.VERSION,
                "pydantic_ai": getattr(pydantic_ai, "__version__", "unknown"),
                "httpx": httpx.__version__,
            },
            "endpoint": {"scheme": parts.scheme or "none", "host": host},
            "model_name": self.model_name,
            "context_limit": self.context_limit,
            "checks": [
                {
                    "name": r.name,
                    "status": r.status,
                    "detail": r.detail,
                    "latency_ms": r.latency_ms,
                }
                for r in self.results
            ],
            "counts": {
                status: sum(1 for r in self.results if r.status == status)
                for status in ("PASS", "FAIL", "SKIP")
            },
            "recommendation": self.recommendation(),
        }


def _inlined_schema(schema: dict) -> dict:
    """Inline $defs/$refs: strict json_schema mode on small runtimes rejects remote-ish refs."""
    defs = schema.get("$defs") or {}

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if set(node) == {"$ref"} and node["$ref"].startswith("#/$defs/"):
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    inlined = resolve(schema)
    inlined.setdefault("additionalProperties", False)
    return inlined


def _parse_answer(content: str) -> Answer | str:
    if not content:
        return "empty assistant content"
    body = content
    if body.startswith("```"):
        body = body.strip("`")
        body = body[body.find("{") :] if "{" in body else body
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        return f"no JSON object in content: {content[:120]!r}"
    try:
        return Answer.model_validate(json.loads(body[start : end + 1]))
    except (ValueError, ValidationError) as exc:
        return f"{type(exc).__name__}: {str(exc)[:200]}"


def _env_num(name: str, default: str, cast: type[int | float]) -> int | float:
    raw = os.environ.get(name) or default
    try:
        return cast(raw)
    except ValueError:
        print(f"WARN {name}={raw!r} is not a number; using {default}", file=sys.stderr, flush=True)
        return cast(default)


def _usage_summary(usage: dict | None) -> str:
    if not usage:
        return "usage unreported"
    return f"{usage.get('prompt_tokens', '?')}in/{usage.get('completion_tokens', '?')}out"


# -- offline (--fake) scripted replies ---------------------------------------------------------------------


def _last_user_text(env: ModelRequestEnvelope) -> str:
    for message in reversed(env.messages):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            return str(message["content"])
    return ""


def _fake_reply(env: ModelRequestEnvelope) -> dict:
    """Script a compliant endpoint with one deliberate malformed round trip (check 9)."""
    user = _last_user_text(env)
    asked_for_malformed = any(
        "S0A_FORCE_MALFORMED" in str(m.get("content") or "") for m in env.messages if m.get("role") == "user"
    )
    tool_names = {tool["function"]["name"] for tool in env.tools}
    output_tool = next((n for n in tool_names if n != FUNCTION_TOOL), None)
    saw_tool_result = any(m.get("role") == "tool" for m in env.messages)
    if asked_for_malformed:
        if saw_tool_result:
            return tool_calls(tool_call(FUNCTION_TOOL, {"code": "E123"}, "call_fixed"))
        return tool_calls(tool_call(FUNCTION_TOOL, {"code": [1, 2]}, "call_bad"))
    if env.response_format is not None or "JSON only" in user or "JSON object only" in user:
        return text(json.dumps(ANSWER_JSON))
    if output_tool is not None:
        if saw_tool_result:
            return final_output(output_tool, ANSWER_JSON)
        return tool_calls(tool_call(FUNCTION_TOOL, {"code": "E123"}, "call_1"))
    if FUNCTION_TOOL in tool_names:
        if saw_tool_result:
            return text("The fictional code E123 has a synthetic description.")
        return tool_calls(tool_call(FUNCTION_TOOL, {"code": "E123"}, "call_1"))
    return text("Testy McFixture is a fictional patient used only for synthetic testing.")


def main(argv: list[str] | None = None) -> int:
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")  # keep the probe to one line per check
    parser = argparse.ArgumentParser(description="S0-A live endpoint capability probe")
    parser.add_argument("--json", dest="json_path", help="write a JSON summary to this path")
    parser.add_argument(
        "--fake", action="store_true", help="offline dry run with FakeTransport (no network calls)"
    )
    parser.add_argument("--max-tokens", type=int, default=_env_num("MODEL_MAX_TOKENS", "4096", int))
    parser.add_argument("--timeout-s", type=float, default=_env_num("MODEL_TIMEOUT_S", "180", float))
    args = parser.parse_args(argv)

    base_url = os.environ.get("MODEL_BASE_URL") or ("fake://offline" if args.fake else None)
    model_name = os.environ.get("MODEL_NAME") or ("fake-probe-model" if args.fake else None)
    if not base_url or not model_name:
        missing = ", ".join(
            name for name, value in (("MODEL_BASE_URL", base_url), ("MODEL_NAME", model_name)) if not value
        )
        print(
            f"REFUSE {missing} not set (and --fake not given); refusing to probe. "
            "The API key is taken from MODEL_API_KEY and never printed.",
            file=sys.stderr,
        )
        return 2

    probe = Probe(
        base_url,
        model_name,
        os.environ.get("MODEL_API_KEY"),
        fake=args.fake,
        context_limit=_env_num("MODEL_CONTEXT_LIMIT", "32768", int),
        max_tokens=args.max_tokens,
        timeout_s=args.timeout_s,
        extra_body=json.loads(os.environ.get("MODEL_EXTRA_BODY") or "{}"),
        reasoning_effort=os.environ.get("MODEL_REASONING_EFFORT", "medium"),
    )
    print(f"PROBE model={model_name} endpoint={urlsplit(base_url).hostname} fake={probe.fake}", flush=True)
    results = asyncio.run(probe.run_all())
    summary = probe.summary()
    if args.json_path:
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"WROTE summary to {path}", flush=True)
    print(
        "RECOMMEND output mode order: "
        + (" > ".join(summary["recommendation"]["output_mode_order"]) or "none usable"),
        flush=True,
    )
    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
