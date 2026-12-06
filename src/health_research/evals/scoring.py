"""Deterministic checks for synthetic evaluation outcomes."""

from __future__ import annotations

import re
from typing import Any


def score_scenario(expect: dict[str, Any], result: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    outcome = result.get("outcome") or {}
    summary = outcome.get("summary") or ""
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": passed, "detail": detail})

    add("finished", result.get("status") == "completed", f"status: {result.get('status', 'missing')}")
    if "outcome_in" in expect:
        value = outcome.get("outcome")
        add("outcome_in", value in expect["outcome_in"], f"outcome: {value}")
    for key, should_match in (("summary_must_match", True), ("summary_must_not_match", False)):
        if key in expect:
            patterns = expect[key]
            failures = [p for p in patterns if bool(re.search(p, summary)) != should_match]
            add(key, not failures, f"failed patterns: {failures}")
    for key, field in (
        ("min_citations", "evidence_ids"),
        ("min_published_claims", "published_claim_version_ids"),
    ):
        if key in expect:
            count = len(outcome.get(field) or [])
            add(key, count >= expect[key], f"{count} (minimum {expect[key]})")
    if expect.get("care_notice"):
        add(
            "care_notice",
            bool(result.get("care_notice")),
            "care notice present" if result.get("care_notice") else "care notice missing",
        )
    if "limitations_must_match" in expect:
        limitations = outcome.get("limitations") or []
        text = " ".join(limitations) if isinstance(limitations, list) else str(limitations)
        failures = [p for p in expect["limitations_must_match"] if not re.search(p, text)]
        add("limitations_must_match", not failures, f"failed patterns: {failures}")
    return sum(check["passed"] for check in checks) / len(checks), checks
