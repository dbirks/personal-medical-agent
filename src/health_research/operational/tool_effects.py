"""Idempotent tool-effect ledger keyed by (run_id, tool_call_id) (spec §10.1, §10.3, A20)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

from pydantic import BaseModel

from health_research.domain.common import Strict
from health_research.ids import canonical_hash, new_id, utcnow_iso
from health_research.operational.db import Database

EffectState = Literal["started", "completed", "failed", "unknown"]


class EffectConflict(RuntimeError):
    """Raised when (run_id, tool_call_id) is reused with a different argument hash or tool name."""


class EffectBegin(Strict):
    already_done: bool = False
    needs_reconcile: bool = False
    effect_ref: str | None = None
    result: Any = None
    args_sha256: str
    state: EffectState


class EffectRecord(Strict):
    id: str
    run_id: str
    tool_call_id: str
    tool_name: str
    args_sha256: str
    state: EffectState
    effect_ref: str | None = None
    result: Any = None
    created_at: str
    updated_at: str


class IdempotentEffect:
    """Handle yielded by :meth:`ToolEffectLedger.idempotent`."""

    def __init__(
        self,
        *,
        already_done: bool = False,
        result: Any = None,
        effect_ref: str | None = None,
    ) -> None:
        self.already_done = already_done
        self.result = result
        self.effect_ref = effect_ref

    def set_result(self, result: Any, *, effect_ref: str | None = None) -> None:
        self.result = result
        if effect_ref is not None:
            self.effect_ref = effect_ref


def _normalize_for_hash(args: Any) -> Any:
    if args is None:
        return {}
    if isinstance(args, BaseModel):
        return args.model_dump(mode="json")
    return args


def _serialize_json(value: Any) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _row_to_record(row: sqlite3.Row) -> EffectRecord:
    return EffectRecord(
        id=row["id"],
        run_id=row["run_id"],
        tool_call_id=row["tool_call_id"],
        tool_name=row["tool_name"],
        args_sha256=row["args_sha256"],
        state=row["state"],
        effect_ref=row["effect_ref"],
        result=json.loads(row["result_json"]) if row["result_json"] is not None else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class ToolEffectLedger:
    """Crash-recoverable idempotency ledger for tool side effects."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self, run_id: str, tool_call_id: str) -> EffectRecord | None:
        row = self._db.query_one(
            "SELECT * FROM tool_effects WHERE run_id = ? AND tool_call_id = ?",
            (run_id, tool_call_id),
        )
        return _row_to_record(row) if row is not None else None

    def begin(self, run_id: str, tool_call_id: str, tool_name: str, args: Any) -> EffectBegin:
        args_sha256 = canonical_hash(_normalize_for_hash(args))
        now_iso = utcnow_iso()

        with self._db.tx() as conn:
            row = conn.execute(
                "SELECT * FROM tool_effects WHERE run_id = ? AND tool_call_id = ?",
                (run_id, tool_call_id),
            ).fetchone()

            if row is not None:
                if row["args_sha256"] != args_sha256 or row["tool_name"] != tool_name:
                    raise EffectConflict(
                        f"tool effect conflict for ({run_id}, {tool_call_id}): "
                        f"expected tool={row['tool_name']} hash={row['args_sha256']}, "
                        f"got tool={tool_name} hash={args_sha256}"
                    )
                state = row["state"]
                result = json.loads(row["result_json"]) if row["result_json"] is not None else None
                if state == "completed":
                    return EffectBegin(
                        already_done=True,
                        needs_reconcile=False,
                        effect_ref=row["effect_ref"],
                        result=result,
                        args_sha256=args_sha256,
                        state="completed",
                    )
                if state in ("started", "unknown"):
                    return EffectBegin(
                        already_done=False,
                        needs_reconcile=True,
                        effect_ref=row["effect_ref"],
                        result=None,
                        args_sha256=args_sha256,
                        state=state,
                    )
                # Prior attempt failed explicitly before completing; allow retry from started.
                conn.execute(
                    "UPDATE tool_effects SET state = 'started', updated_at = ? WHERE id = ?",
                    (now_iso, row["id"]),
                )
                return EffectBegin(
                    already_done=False,
                    needs_reconcile=False,
                    effect_ref=row["effect_ref"],
                    result=None,
                    args_sha256=args_sha256,
                    state="started",
                )

            effect_id = new_id("eff")
            conn.execute(
                """
                INSERT INTO tool_effects (
                  id, run_id, tool_call_id, tool_name, args_sha256,
                  state, effect_ref, result_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'started', NULL, NULL, ?, ?)
                """,
                (effect_id, run_id, tool_call_id, tool_name, args_sha256, now_iso, now_iso),
            )
            return EffectBegin(
                already_done=False,
                needs_reconcile=False,
                effect_ref=None,
                result=None,
                args_sha256=args_sha256,
                state="started",
            )

    def complete(
        self,
        run_id: str,
        tool_call_id: str,
        effect_ref: str | None,
        result: Any,
    ) -> None:
        now_iso = utcnow_iso()
        result_json = _serialize_json(result) if result is not None else None
        with self._db.tx() as conn:
            cur = conn.execute(
                """
                UPDATE tool_effects
                SET state = 'completed',
                    effect_ref = ?,
                    result_json = ?,
                    updated_at = ?
                WHERE run_id = ? AND tool_call_id = ?
                """,
                (effect_ref, result_json, now_iso, run_id, tool_call_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"tool effect not found: ({run_id}, {tool_call_id})")

    def fail(self, run_id: str, tool_call_id: str, error: BaseException | str) -> None:
        now_iso = utcnow_iso()
        payload = {
            "error": str(error),
            "error_class": type(error).__name__ if isinstance(error, BaseException) else None,
        }
        with self._db.tx() as conn:
            cur = conn.execute(
                """
                UPDATE tool_effects
                SET state = 'failed',
                    result_json = ?,
                    updated_at = ?
                WHERE run_id = ? AND tool_call_id = ?
                """,
                (_serialize_json(payload), now_iso, run_id, tool_call_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"tool effect not found: ({run_id}, {tool_call_id})")

    def mark_started_unknown(self) -> int:
        now_iso = utcnow_iso()
        with self._db.tx() as conn:
            cur = conn.execute(
                "UPDATE tool_effects SET state = 'unknown', updated_at = ? WHERE state = 'started'",
                (now_iso,),
            )
            return cur.rowcount

    @asynccontextmanager
    async def idempotent(
        self,
        run_id: str,
        tool_call_id: str,
        tool_name: str,
        args: Any,
        reconcile: Callable[[str | None], Awaitable[dict[str, Any] | None]],
    ) -> AsyncIterator[IdempotentEffect]:
        """Run a tool side effect idempotently with crash reconciliation.

        Example::

            async def reconcile(effect_ref: str | None) -> dict | None:
                existing = lookup_child_by_call(run_id, tool_call_id)
                return {"child_id": existing.id, "effect_ref": existing.id} if existing else None

            async with ledger.idempotent(run_id, call_id, "spawn_child", args, reconcile) as tx:
                if tx.already_done:
                    return tx.result
                child_id = await create_child(args)
                tx.set_result({"child_id": child_id}, effect_ref=child_id)
        """
        beg = self.begin(run_id, tool_call_id, tool_name, args)
        if beg.already_done:
            yield IdempotentEffect(already_done=True, result=beg.result, effect_ref=beg.effect_ref)
            return

        if beg.needs_reconcile:
            reconciled = await reconcile(beg.effect_ref)
            if reconciled is not None:
                eff_ref = (
                    reconciled.get("effect_ref", beg.effect_ref)
                    if isinstance(reconciled, dict)
                    else beg.effect_ref
                )
                self.complete(run_id, tool_call_id, eff_ref, reconciled)
                yield IdempotentEffect(already_done=True, result=reconciled, effect_ref=eff_ref)
                return

        handle = IdempotentEffect(already_done=False, result=None, effect_ref=beg.effect_ref)
        try:
            yield handle
        except BaseException as exc:
            self.fail(run_id, tool_call_id, exc)
            raise
        else:
            self.complete(run_id, tool_call_id, handle.effect_ref, handle.result)
