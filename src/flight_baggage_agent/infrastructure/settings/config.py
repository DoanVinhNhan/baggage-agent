"""Environment configuration.

Settings hold only non-secret values and *paths* to secret files. Secret file
contents are read by the adapters that need them (auth, registry), never here,
so Settings can be logged or printed safely.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Registry v1.7: 1-64 chars, starts with a letter or digit, ASCII letters,
# digits, "_" or "-" only. Same ID is used for Registry, Identity and Broker.
AGENT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    agent_id: str = Field(pattern=AGENT_ID_PATTERN)
    agent_version: str = "1.1"

    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8010, ge=1, le=65535)
    agent_health_url: HttpUrl = HttpUrl("http://127.0.0.1:8010/health")

    registry_url: HttpUrl = HttpUrl("https://103-180-134-53.sslip.io")
    identity_url: HttpUrl = HttpUrl("https://identity.truongson.dev")
    identity_resource: str = "urn:mi4304:staging:broker"
    identity_scope: str = "broker:send broker:receive broker:ack"
    broker_url: HttpUrl | None = None

    # Identity is behind Cloudflare, which rejects default library User-Agents.
    http_user_agent: str = "flight-baggage-agent/0.1"
    http_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    agent_secret_file: Path | None = None
    agent_credential_file: Path | None = None

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("broker_url", "agent_secret_file", "agent_credential_file", mode="before")
    @classmethod
    def _empty_as_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("registry_url", "identity_url")
    @classmethod
    def _require_https(cls, value: HttpUrl) -> HttpUrl:
        # Credentials are sent to these hosts: HTTPS only. The Broker may be plain
        # HTTP for now, but then HttpBrokerClient refuses to send a token to it.
        if value.scheme != "https":
            raise ValueError("must use https")
        return value


def load_settings(**overrides: object) -> Settings:
    return Settings(**overrides)
