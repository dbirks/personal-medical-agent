"""Application settings (spec §4.3). Validated at startup; no silent cloud fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ReasoningEffort = Literal["omit", "none", "low", "medium", "high", "xhigh"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    data_dir: Path = Field(default=Path("data"), description="Private persistent directory")
    backup_token: SecretStr | None = Field(
        default=None, description="Bearer token for online backups (BACKUP_TOKEN)"
    )
    backup_keep: int = Field(default=14, ge=1, le=365)
    backup_dir: Path | None = Field(
        default=None,
        description="Backup root (BACKUP_DIR); default <DATA_DIR>/backups. Use a separate volume.",
    )
    model_mode: Literal["fake", "live"] = "fake"
    model_base_url: str | None = None
    model_name: str = "google/medgemma-2-26B-A4B-it"
    model_api_key: SecretStr | None = None
    model_context_limit: int = 32768
    model_output_reserve: int = 4096
    model_timeout_s: float = 600.0
    model_output_retries: int = Field(
        default=3,
        ge=0,
        le=10,
        description="Bounded retries for an invalid final answer (MODEL_OUTPUT_RETRIES)",
    )
    model_native_json_schema: bool = Field(
        default=False,
        description="Use native JSON-schema structured output (enable only if the S0-A probe passes it)",
    )
    model_reasoning_effort: ReasoningEffort = Field(
        default="medium",
        description="reasoning_effort sent to thinking models (none|low|medium|high|xhigh), or omit to send "
        "nothing; adjustable at runtime in Settings (ADR-0010)",
    )
    model_extra_body: dict[str, Any] = Field(
        default_factory=dict,
        description="JSON object merged into every chat/completions body for endpoint-specific fields "
        "(MODEL_EXTRA_BODY); it overrides model_reasoning_effort if it sets reasoning_effort",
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
    public_base_url: str | None = Field(
        default=None,
        description=(
            "External origin when served behind a TLS proxy, e.g. https://medical.example.ts.net; its host is "
            "allowed, write requests must carry this Origin, and the default FHIR redirect URI derives from it"
        ),
    )
    auth_user_header: str | None = Field(
        default=None,
        description=(
            "Header set by a trusted identity proxy (e.g. Tailscale-User-Login); when set, every request except "
            "health/readiness must carry a value listed in AUTH_ALLOWED_USERS"
        ),
    )
    auth_allowed_users: list[str] = Field(
        default=[], description="Identities accepted from AUTH_USER_HEADER (JSON list, case-insensitive)"
    )
    fhir_client_id: str | None = Field(
        default=None, description="SMART on FHIR client ID from your app registration (e.g. fhir.epic.com)"
    )
    fhir_client_secret: SecretStr | None = Field(
        default=None,
        description=(
            "Optional confidential-client secret; Epic issues refresh tokens (offline_access) only to "
            "confidential clients. Never logged."
        ),
    )
    fhir_sandbox_client_id: str | None = Field(
        default=None, description="Epic non-production SMART on FHIR client ID for the sandbox"
    )
    fhir_sandbox_client_secret: SecretStr | None = Field(
        default=None, description="Optional Epic sandbox confidential-client secret; never logged"
    )
    fhir_redirect_uri: str | None = Field(
        default=None,
        description=(
            "OAuth redirect URI registered with the provider; defaults to "
            "PUBLIC_BASE_URL + /api/v1/connections/fhir/callback when unset"
        ),
    )
    ncbi_api_key: SecretStr | None = None
    contact_email: str | None = Field(
        default=None, description="Optional polite-pool email for literature APIs"
    )

    @field_validator("model_base_url", "public_base_url")
    @classmethod
    def _strip_url(cls, v: str | None) -> str | None:
        return v.rstrip("/") if v else v

    @property
    def auth_enabled(self) -> bool:
        return bool(self.auth_user_header and self.auth_allowed_users)

    @property
    def effective_fhir_redirect_uri(self) -> str | None:
        if self.fhir_redirect_uri:
            return self.fhir_redirect_uri
        if self.public_base_url:
            return f"{self.public_base_url}/api/v1/connections/fhir/callback"
        return None

    def validate_runtime(self) -> list[str]:
        """Return human-readable readiness blockers (never secrets)."""
        problems: list[str] = []
        if self.model_mode == "live" and not self.model_base_url:
            problems.append("MODEL_MODE=live but MODEL_BASE_URL is not set")
        if self.listen_host not in ("127.0.0.1", "localhost", "::1") and not self.auth_enabled:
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
        return self.backup_dir or self.data_dir / "backups"


def load_settings(**overrides: object) -> Settings:
    return Settings(**overrides)  # type: ignore[arg-type]
