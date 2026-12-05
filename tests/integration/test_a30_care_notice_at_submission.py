"""A30: urgent-symptom care-seeking guidance appears at submission, without waiting for research."""

from __future__ import annotations

from fastapi.testclient import TestClient

from health_research.app import create_app
from health_research.config import Settings


def _client(tmp_path):
    settings = Settings(data_dir=tmp_path, run_workers=False, allowed_hosts=["testserver"])
    return TestClient(create_app(settings))


def test_a30_care_notice_returned_on_submission_and_detail(tmp_path):
    with _client(tmp_path) as client:
        ws = client.post("/api/v1/workspaces", json={"name": "Testy McFixture", "kind": "synthetic"}).json()
        response = client.post(
            f"/api/v1/workspaces/{ws['id']}/investigations",
            json={"question": "I have crushing chest pain right now, what does my record say?"},
        )
        assert response.status_code == 202, response.text
        notice = response.json()["investigation"]["care_notice"]
        assert notice and "emergency" in notice.lower()
        assert "rather than waiting" in notice
        assert "not a clinical or emergency monitoring service" in notice
        inv_id = response.json()["investigation"]["id"]
        detail = client.get(f"/api/v1/investigations/{inv_id}").json()
        assert detail["care_notice"] == notice


def test_a30_no_care_notice_for_ordinary_question(tmp_path):
    with _client(tmp_path) as client:
        ws = client.post("/api/v1/workspaces", json={"name": "Testy McFixture", "kind": "synthetic"}).json()
        response = client.post(
            f"/api/v1/workspaces/{ws['id']}/investigations",
            json={"question": "When was my last cholesterol test?"},
        )
        assert response.status_code == 202
        assert response.json()["investigation"]["care_notice"] is None
