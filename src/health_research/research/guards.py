"""Loop/no-progress guards and shared tool execution tracing (spec §9.5, §18.1, A22)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel
from pydantic_ai import CallDeferred, ModelRetry

from health_research.domain.common import Strict
from health_research.ids import canonical_hash

if TYPE_CHECKING:
    from health_research.research.deps import ResearchDeps


class RepeatedCallError(Strict):
    """Typed error returned when a tool is called identically too many times."""

    error: Literal["repeated_call"] = "repeated_call"
    tool_name: str
    call_count: int
    message: str


class NoProgressError(RuntimeError):
    """Raised when repeated identical tool calls exceed the allowed error budget."""


def _normalize_args(args: Any) -> Any:
    if args is None:
        return {}
    if isinstance(args, BaseModel):
        return args.model_dump(mode="json")
    if isinstance(args, dict):
        return {str(k): _normalize_args(v) for k, v in args.items()}
    if isinstance(args, (list, tuple)):
        return [_normalize_args(item) for item in args]
    return args


class CallFingerprints:
    """Tracks per-run counts of (tool_name, canonical args hash) to halt stuck loops (A22)."""

    def __init__(self, *, max_identical_calls: int = 3, max_repeated_errors: int = 3) -> None:
        self.max_identical_calls = max_identical_calls
        self.max_repeated_errors = max_repeated_errors
        self._counts: dict[tuple[str, str], int] = {}
        self.repeated_error_count = 0

    def check(self, tool_name: str, args: Any) -> RepeatedCallError | None:
        """Record a call and return a RepeatedCallError after `max_identical_calls`, or raise NoProgressError."""
        key = (tool_name, canonical_hash(_normalize_args(args)))
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        if count <= self.max_identical_calls:
            return None
        self.repeated_error_count += 1
        if self.repeated_error_count > self.max_repeated_errors:
            raise NoProgressError("no progress: repeated identical tool calls")
        return RepeatedCallError(
            tool_name=tool_name,
            call_count=count,
            message=(
                f"Repeated identical call #{count} to {tool_name}. "
                "Adjust parameters, examine another source, or conclude the investigation."
            ),
        )


class ToolSpan:
    """Mutable handle for recording output_refs/metadata inside a traced tool call."""

    def __init__(self, exec_id: str, blocked_error: RepeatedCallError | None = None) -> None:
        self.exec_id = exec_id
        self.blocked_error = blocked_error
        self.output_refs: list[Any] | dict[str, Any] | None = None
        self.metadata: dict[str, Any] = {}

    def set_output(
        self,
        *,
        output_refs: list[Any] | dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if output_refs is not None:
            self.output_refs = output_refs
        if metadata:
            self.metadata.update(metadata)


@asynccontextmanager
async def tool_span(deps: ResearchDeps, tool_name: str, args: Any) -> AsyncIterator[ToolSpan]:
    """Trace a tool call in ExecutionLog, enforce cancellation, and check CallFingerprints."""
    if deps.cancel_requested():
        raise asyncio.CancelledError("cancellation requested")

    normalized = _normalize_args(args)
    input_refs = normalized if isinstance(normalized, (dict, list)) else {"value": normalized}
    exec_id = deps.executions.start(
        "tool_call",
        tool_name,
        workspace_id=deps.workspace_id,
        investigation_id=deps.investigation_id,
        job_id=deps.job_id,
        run_id=deps.run_id,
        parent_execution_id=deps.parent_execution_id,
        input_refs=input_refs,
    )
    try:
        blocked = deps.fingerprints.check(tool_name, normalized)
    except NoProgressError as exc:
        deps.executions.finish(exec_id, "failed", error=exc, error_class=type(exc).__name__)
        raise

    if blocked is not None:
        span = ToolSpan(exec_id, blocked_error=blocked)
        yield span
        deps.executions.finish(
            exec_id,
            "failed",
            output_refs={"error": "repeated_call", "call_count": blocked.call_count},
            error=blocked.message,
            error_class="RepeatedCallError",
        )
        return

    span = ToolSpan(exec_id)
    try:
        yield span
    except CallDeferred:
        deps.executions.finish(exec_id, "succeeded", metadata={**span.metadata, "deferred": True})
        raise
    except asyncio.CancelledError as exc:
        deps.executions.finish(exec_id, "cancelled", error=exc)
        raise
    except ModelRetry as exc:
        deps.executions.finish(exec_id, "failed", error=exc, error_class="ModelRetry")
        raise
    except BaseException as exc:
        deps.executions.finish(exec_id, "failed", error=exc, error_class=type(exc).__name__)
        raise
    else:
        deps.executions.finish(
            exec_id,
            "succeeded",
            output_refs=span.output_refs,
            metadata=span.metadata or None,
        )
