"""Command-line entry point: ``uv run health-research <command>`` (spec §4.2)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import typer

from health_research.config import load_settings

app = typer.Typer(no_args_is_help=True, add_completion=False)
REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "frontend"


def build_frontend(force: bool = False) -> None:
    dist = FRONTEND / "dist" / "index.html"
    if dist.exists() and not force:
        return
    pnpm = shutil.which("pnpm")
    if not pnpm:
        typer.echo("pnpm not found; install Node 26 + pnpm to build the frontend", err=True)
        raise typer.Exit(1)
    subprocess.run([pnpm, "install", "--frozen-lockfile"], cwd=FRONTEND, check=True)
    subprocess.run([pnpm, "run", "build"], cwd=FRONTEND, check=True)


@app.command()
def serve(
    build: bool = typer.Option(False, "--build", help="Build the frontend first if it is missing"),
    rebuild: bool = typer.Option(False, "--rebuild", help="Force a frontend rebuild"),
    host: str | None = None,
    port: int | None = None,
) -> None:
    """Run the complete app (API + UI) in one process."""
    import uvicorn

    from health_research.app import create_app

    if build or rebuild:
        build_frontend(force=rebuild)
    settings = load_settings()
    uvicorn.run(
        create_app(settings),
        host=host or settings.listen_host,
        port=port or settings.listen_port,
        workers=1,  # single owning process (spec §3.2)
    )


@app.command()
def doctor() -> None:
    """Report readiness without printing secrets."""
    settings = load_settings()
    report = {
        "data_dir": str(settings.data_dir),
        "model_mode": settings.model_mode,
        "model_name": settings.model_name,
        "model_base_url_set": bool(settings.model_base_url),
        "model_api_key_set": settings.model_api_key is not None,
        "inference_concurrency": settings.inference_concurrency,
        "external_literature_enabled": settings.external_literature_enabled,
        "analysis_execution_enabled": settings.analysis_execution_enabled,
        "frontend_built": (FRONTEND / "dist" / "index.html").exists(),
        "blockers": settings.validate_runtime(),
    }
    typer.echo(json.dumps(report, indent=2))


def main() -> None:
    app()


if __name__ == "__main__":
    sys.exit(main())
