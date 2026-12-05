"""Application settings (spec §4.3). Validated at startup; no silent cloud fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    data_dir: Path = Field(default=Path("data"), description="Private persistent directory")
    model_mode: Literal["fake", "live"] = "fake"
    model_base_url: str | None = None
    model_name: str = "google/medgemma-2-26B-A4B-it"
    model_api_key: SecretStr | None = None
    model_context_limit: int = 32768
    model_output_reserve: int = 4096
    model_timeout_s: float = 600.0
    model_native_json_schema: bool = Field(
        default=False,
        description="Use native JSON-schema structured output (enable only if the S0-A probe passes it)",
    )
    inference_concurrency: int = Field(default=2, ge=1, le=64)
    research_workers: int = Field(default=4, ge=1, le=64)
    run_workers: bool = Field(default=True, description="Start the research worker pool with the app")
    io_concurrency: int = Field(default=4, ge=1, le=64)
    auto_discovery: bool = False
    external_literature_enabled: bool = False
    analysis_execution_enabled: bool = False
    trace_content: bool = False
    listen_host: str = "127.0.0.1"
    # Extra Host header values accepted besides loopback (DNS-rebinding allowlist), JSON list in env ALLOWED_HOSTS.
    allowed_hosts: list[str] = []
    listen_port: int = 8765
    fhir_client_id: str | None = None
    fhir_redirect_uri: str | None = None
    ncbi_api_key: SecretStr | None = None
    contact_email: str | None = Field(
        default=None, description="Optional polite-pool email for literature APIs"
    )

    @field_validator("model_base_url")
    @classmethod
    def _strip_url(cls, v: str | None) -> str | None:
        return v.rstrip("/") if v else v

    def validate_runtime(self) -> list[str]:
        """Return human-readable readiness blockers (never secrets)."""
        problems: list[str] = []
        if self.model_mode == "live" and not self.model_base_url:
            problems.append("MODEL_MODE=live but MODEL_BASE_URL is not set")
        if self.listen_host not in ("127.0.0.1", "localhost", "::1"):
            problems.append("LISTEN_HOST is not loopback; authentication is required for network exposure")
        return problems

    # Derived paths (spec §5.2 layout)
    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "operational.sqlite"

    @property
    def graph_path(self) -> Path:
        return self.data_dir / "knowledge.lbdb"

    @property
    def vault_dir(self) -> Path:
        return self.data_dir / "vault"

    @property
    def workspaces_dir(self) -> Path:
        return self.data_dir / "workspaces"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"


def load_settings(**overrides: object) -> Settings:
    return Settings(**overrides)  # type: ignore[arg-type]
