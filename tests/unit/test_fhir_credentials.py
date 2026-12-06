from __future__ import annotations

import pytest
from pydantic import SecretStr

from health_research.connectors.fhir.credentials import credentials_for, is_epic_sandbox


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://FHIR.EPIC.COM:443/r4", True),
        ("https://fhir.epic.com.evil.invalid/r4", False),
        ("https://example.invalid/fhir.epic.com", False),
        ("not-a-url", False),
    ],
)
def test_sandbox_host_matching(url, expected):
    assert is_epic_sandbox(url) is expected


def test_sandbox_credentials_selected(tmp_settings):
    tmp_settings.fhir_client_id = "production"
    tmp_settings.fhir_client_secret = SecretStr("production-secret")
    tmp_settings.fhir_sandbox_client_id = "sandbox"
    tmp_settings.fhir_sandbox_client_secret = SecretStr("sandbox-secret")
    client_id, secret = credentials_for(tmp_settings, "https://fhir.epic.com/r4")
    assert client_id == "sandbox"
    assert secret.get_secret_value() == "sandbox-secret"


def test_production_credentials_selected_for_other_hosts(tmp_settings):
    tmp_settings.fhir_client_id = "production"
    tmp_settings.fhir_client_secret = SecretStr("production-secret")
    tmp_settings.fhir_sandbox_client_id = "sandbox"
    client_id, secret = credentials_for(tmp_settings, "https://hospital.example/r4")
    assert client_id == "production"
    assert secret.get_secret_value() == "production-secret"


@pytest.mark.parametrize("sandbox_id", [None, "", "  "])
def test_sandbox_falls_back_as_a_pair(tmp_settings, sandbox_id):
    tmp_settings.fhir_client_id = "production"
    tmp_settings.fhir_client_secret = SecretStr("production-secret")
    tmp_settings.fhir_sandbox_client_id = sandbox_id
    tmp_settings.fhir_sandbox_client_secret = SecretStr("sandbox-secret")
    client_id, secret = credentials_for(tmp_settings, "https://fhir.epic.com/r4")
    assert client_id == "production"
    assert secret.get_secret_value() == "production-secret"
