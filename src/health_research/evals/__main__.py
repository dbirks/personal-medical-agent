from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from health_research.config import Settings
from health_research.evals.runner import run


def main() -> int:
    parser = argparse.ArgumentParser(description="Run synthetic research evaluations")
    sub = parser.add_subparsers(dest="command", required=True)
    command = sub.add_parser("run")
    command.add_argument("--scenario", action="append", default=[])
    command.add_argument("--out", type=Path, default=Path("evals-report.json"))
    command.add_argument("--timeout-s", type=float, default=900)
    command.add_argument("--allow-fake", action="store_true")
    args = parser.parse_args()
    if not args.allow_fake and (
        os.getenv("MODEL_MODE") != "live" or not os.getenv("MODEL_BASE_URL") or not os.getenv("MODEL_NAME")
    ):
        print("Set MODEL_MODE=live, MODEL_BASE_URL and MODEL_NAME, or use --allow-fake.", file=sys.stderr)
        return 2
    try:
        settings = Settings()
        asyncio.run(run(settings, args.scenario, args.out, args.timeout_s))
    except Exception as exc:  # noqa: BLE001 - report harness failures without leaking secrets
        # Exception text can contain endpoint details or credentials; do not expose it.
        print(f"Evaluation harness failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
