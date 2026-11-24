"""Application settings, read from the environment and from Docker secret files.

Secrets (``secret_key``, ``db_password``) are read from files in ``/run/secrets``
when that directory exists (Docker Compose secrets), otherwise from environment
variables of the same name. There are no defaults for secrets: the app refuses
to start without them.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

DEFAULT_SECRETS_DIR = Path("/run/secrets")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    # Security
    secret_key: SecretStr = Field(min_length=32)
    session_cookie_secure: bool = True
    session_lifetime_hours: int = Field(default=8, ge=1, le=72)
    rate_limit_enabled: bool = True

    # Database
    db_host: str = "db"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = Field(min_length=1)
    db_user: str = Field(min_length=1)
    db_password: SecretStr = Field(min_length=1)

    # Runtime
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @property
    def database_url(self) -> URL:
        # URL.create escapes special characters in the password, unlike string formatting.
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


def load_settings() -> Settings:
    secrets_dir = Path(os.environ.get("SECRETS_DIR", DEFAULT_SECRETS_DIR))
    if secrets_dir.is_dir():
        return Settings(_secrets_dir=secrets_dir)
    return Settings()
