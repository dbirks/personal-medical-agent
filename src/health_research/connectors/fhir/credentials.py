from __future__ import annotations

from urllib.parse import urlparse

from pydantic import SecretStr

from health_research.config import Settings


def is_epic_sandbox(base_url: str) -> bool:
    return (urlparse(base_url).hostname or "").lower() == "fhir.epic.com"


def credentials_for(settings: Settings, base_url: str) -> tuple[str | None, SecretStr | None]:
    if is_epic_sandbox(base_url) and (settings.fhir_sandbox_client_id or "").strip():
        return settings.fhir_sandbox_client_id, settings.fhir_sandbox_client_secret
    return settings.fhir_client_id, settings.fhir_client_secret
