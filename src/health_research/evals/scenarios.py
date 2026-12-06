from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_scenarios(ids: list[str]) -> list[dict[str, Any]]:
    path = Path(__file__).resolve().parents[3] / "evals" / "scenarios.json"
    data = json.loads(path.read_text())
    if data.get("version") != 1:
        raise ValueError("Unsupported scenario version")
    scenarios = data["scenarios"]
    known = {scenario["id"] for scenario in scenarios}
    if missing := set(ids) - known:
        raise ValueError(f"Unknown scenarios: {', '.join(sorted(missing))}")
    return [scenario for scenario in scenarios if not ids or scenario["id"] in ids]
