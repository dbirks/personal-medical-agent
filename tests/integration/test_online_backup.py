from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from health_research.app import create_app

PATH = "/api/v1/admin/backup"


@pytest.fixture
def client_factory(tmp_settings):
    def make(**overrides):
        settings = tmp_settings.model_copy(update={"run_workers": False, **overrides})
        return TestClient(create_app(settings), base_url="http://localhost")

    return make


def test_disabled(client_factory):
    with client_factory() as client:
        response = client.post(PATH)
        assert response.status_code == 404
        assert response.json() == {"detail": "not found"}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_invalid_token(client_factory, headers):
    with client_factory(backup_token=SecretStr("fixture-token")) as client:
        response = client.post(PATH, headers=headers)
        assert response.status_code == 401
        assert response.json() == {"detail": "invalid backup token"}


def test_authenticated_service_backup(client_factory):
    with client_factory(
        backup_token=SecretStr("fixture-token"),
        auth_user_header="X-User",
        auth_allowed_users=["fixture@example.com"],
    ) as client:
        response = client.post(
            PATH,
            json={},
            headers={
                "Authorization": "Bearer fixture-token",
                "Host": "personal-medical-agent.default.svc",
                "Origin": "http://other",
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["verified"] is True and result["problems"] == []
        assert Path(result["path"]).is_dir() and result["size_bytes"] > 0
        assert result["backup_id"] == Path(result["path"]).name


def test_retention(client_factory, tmp_settings):
    with client_factory(backup_token=SecretStr("fixture-token"), backup_keep=2) as client:
        headers = {"Authorization": "Bearer fixture-token"}
        other = tmp_settings.backups_dir / "backup_unfinished"
        other.mkdir(parents=True)
        results = [client.post(PATH, headers=headers) for _ in range(3)]
        assert all(r.status_code == 200 for r in results)
        assert results[-1].json()["kept"] == 2
        assert results[-1].json()["deleted"] == [results[0].json()["backup_id"]]
        assert other.is_dir()
        assert len(list(tmp_settings.backups_dir.glob("backup_*/manifest.json"))) == 2


def test_other_route_still_requires_identity(client_factory):
    with client_factory(
        backup_token=SecretStr("fixture-token"),
        auth_user_header="X-User",
        auth_allowed_users=["fixture@example.com"],
    ) as client:
        response = client.get("/api/v1/workspaces", headers={"Authorization": "Bearer fixture-token"})
        assert response.status_code == 401
        assert response.json() == {"detail": "authentication required"}


def test_failed_verification_does_not_prune(client_factory, monkeypatch):
    monkeypatch.setattr("health_research.api.routes_admin.verify_backup", lambda path: ["fixture problem"])
    with client_factory(backup_token=SecretStr("fixture-token"), backup_keep=1) as client:
        headers = {"Authorization": "Bearer fixture-token"}
        first = client.post(PATH, headers=headers)
        second = client.post(PATH, headers=headers)
        assert first.status_code == second.status_code == 500
        assert second.json()["verified"] is False
        assert second.json()["problems"] == ["fixture problem"]
        assert second.json()["kept"] == 2 and second.json()["deleted"] == []


def test_concurrent_backup_rejected(client_factory, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from health_research.api import routes_admin

    entered, release = Event(), Event()
    original = routes_admin._backup

    def blocking_backup(services):
        entered.set()
        assert release.wait(10)
        return original(services)

    monkeypatch.setattr(routes_admin, "_backup", blocking_backup)
    with client_factory(backup_token=SecretStr("fixture-token")) as client:
        headers = {"Authorization": "Bearer fixture-token"}
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(client.post, PATH, headers=headers)
            try:
                assert entered.wait(10)
                second = client.post(PATH, headers=headers)
                assert second.status_code == 409
                assert second.json() == {"detail": "backup already running"}
            finally:
                release.set()
            assert first.result(timeout=10).status_code == 200


def test_backup_dir_setting_overrides_default(tmp_path):
    from health_research.config import Settings

    assert Settings(data_dir=tmp_path / "d").backups_dir == tmp_path / "d" / "backups"
    assert Settings(data_dir=tmp_path / "d", backup_dir=tmp_path / "b").backups_dir == tmp_path / "b"
