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
def doctor(
    network: bool = typer.Option(False, "--network", help="Also query the live model endpoint's model list"),
) -> None:
    """Report readiness (config, stores, model, analysis runner) without printing secrets."""
    from health_research.operational.doctor import run_checks

    checks = run_checks(load_settings(), network=network)
    typer.echo(json.dumps([c.model_dump() for c in checks], indent=2))
    if any(c.status == "fail" for c in checks):
        raise typer.Exit(1)


@app.command()
def verify() -> None:
    """Verify data-directory integrity read-only (SQLite, vault, graph, references). Stop the server first."""
    from health_research.operational.verify import verify_data_dir

    report = verify_data_dir(load_settings())
    typer.echo(report.model_dump_json(indent=2))
    if not report.ok:
        raise typer.Exit(1)


@app.command("import-fhir")
def import_fhir(
    path: Path,
    workspace: str | None = typer.Option(
        None, help="Workspace id (default: create/reuse one named after --namespace)"
    ),
    namespace: str | None = typer.Option(None, help="Origin namespace (keeps providers distinct, A03)"),
    synthetic: bool = typer.Option(True, help="Mark a newly created workspace as synthetic"),
) -> None:
    """Import a FHIR bundle / NDJSON file or directory (stop the server first: single-owner data dir)."""
    from health_research.operational.workspaces import WorkspaceRepo
    from health_research.services import build_services

    services = build_services(load_settings())
    try:
        workspace_id = workspace or _ensure_workspace(
            WorkspaceRepo(services.db), namespace or path.name, synthetic
        )
        report = services.extras["importer"].import_path(workspace_id, path, namespace=namespace)
    finally:
        services.close()
    typer.echo(
        json.dumps(
            {
                "workspace_id": workspace_id,
                "run_id": report.run_id,
                "status": report.status,
                "counts": report.counts,
                "new_versions": report.new_versions,
                "reused_versions": report.reused_versions,
                "anomalies": report.anomalies,
            },
            indent=2,
        )
    )
    if report.status == "failed":
        raise typer.Exit(1)


def _ensure_workspace(repo, name: str, synthetic: bool) -> str:
    for ws in repo.list():
        if ws.name == name:
            return ws.id
    return repo.create(name=name, kind="synthetic" if synthetic else "personal").id


@app.command()
def demo(
    reset: bool = typer.Option(True, "--reset/--no-reset", help="Clear and rebuild the 'Demo (synthetic)' workspace"),
) -> None:
    """Run the §19.4 synthetic demonstration end to end (offline, demo model). Stop the server first."""
    from health_research.demo import run_demo

    report = run_demo(load_settings(), reset=reset)
    typer.echo(report.model_dump_json(indent=2))
    typer.echo("Open the UI with: uv run health-research serve --build")


@app.command()
def backup(dest: Path | None = typer.Option(None, help="Backup root (default: <DATA_DIR>/backups)")) -> None:
    """Consistent offline backup (stop the server first: the data directory is single-owner)."""
    from health_research.backup import create_backup, verify_backup
    from health_research.services import build_services

    services = build_services(load_settings())
    try:
        graph = services.extras["graph"]
        guard = services.extras.get("commit_guard")
        path = create_backup(
            services.settings,
            sqlite=services.db,
            graph=graph,
            pause_writes=(lambda: guard) if guard else None,
            dest_root=dest,
        )
    finally:
        services.close()
    problems = verify_backup(path)
    typer.echo(json.dumps({"backup": str(path), "verified": not problems, "problems": problems}, indent=2))
    if problems:
        raise typer.Exit(1)


@app.command()
def restore(backup_dir: Path, target_data_dir: Path) -> None:
    """Restore a backup into a NEW, empty directory and verify it (never touches the live data dir)."""
    from health_research.backup import restore_backup

    report = restore_backup(backup_dir, target_data_dir)
    typer.echo(report.model_dump_json(indent=2))
    if not report.ok:
        raise typer.Exit(1)
    typer.echo(f"Verified. To switch, stop the server and set DATA_DIR={target_data_dir}")


def main() -> None:
    app()


if __name__ == "__main__":
    sys.exit(main())
