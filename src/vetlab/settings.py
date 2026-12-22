"""Settings from the environment (VETLAB_*), validated at startup, and the policy and
monitoring files."""

from collections.abc import Mapping
from functools import cached_property
from importlib.resources import files
from pathlib import Path
from typing import Any, Self

import yaml
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from vetlab.core.claims import CHECK_CATEGORY
from vetlab.core.risk import Policy, build_policy
from vetlab.errors import ConfigError
from vetlab.services.images import SOURCE as IMAGES
from vetlab.services.monitoring import MONITOR_SOURCES, MonitoringConfig, build_monitoring
from vetlab.services.presence import PRESENCE_SOURCES
from vetlab.services.screening import COMPANIES_HOUSE, COURTLISTENER, EDR, HIBP, OPENSANCTIONS
from vetlab.sources import accounts, capture, crtsh, gdelt, hibp, rdap, telegram, wayback
from vetlab.sources.companies_house import BASE_URL as COMPANIES_HOUSE_URL
from vetlab.sources.courtlistener import BASE_URL as COURTLISTENER_URL

# What the code consults and drafts into; a policy file must define all of them, so that a
# copy made for an older version fails at startup instead of halfway through a screening.
REQUIRED_SOURCES = frozenset(
    {
        OPENSANCTIONS,
        EDR,
        COMPANIES_HOUSE,
        COURTLISTENER,
        HIBP,
        capture.SOURCE,
        IMAGES,
        *MONITOR_SOURCES,
        *PRESENCE_SOURCES,
    }
)
REQUIRED_CATEGORIES = frozenset(
    {"sanctions", "pep", "adverse_court", "security_hygiene", "adverse_media"}
    | set(CHECK_CATEGORY.values())
)


_DERIVED = ("policy", "monitoring")


class Settings(BaseSettings):
    # Compose passes an unset key as an empty string; that means "not set", not an empty key.
    model_config = SettingsConfigDict(
        env_prefix="VETLAB_", extra="ignore", frozen=True, env_ignore_empty=True
    )

    database_url: str = Field(description="postgresql+psycopg:// URL of the application role")
    migrations_database_url: str | None = Field(
        default=None, description="URL of the owner role for migrations; defaults to database_url"
    )
    evidence_dir: Path = Path("var/evidence")
    policy_file: Path | None = None
    companies_house_api_key: SecretStr | None = None
    companies_house_url: str = COMPANIES_HOUSE_URL
    courtlistener_token: SecretStr | None = None
    courtlistener_url: str = COURTLISTENER_URL
    hibp_api_key: SecretStr | None = None
    hibp_url: str = hibp.BASE_URL
    monitoring_file: Path | None = None
    gdelt_url: str = gdelt.BASE_URL
    telegram_url: str = telegram.BASE_URL
    wayback_enabled: bool = True
    wayback_access_key: SecretStr | None = None
    wayback_secret_key: SecretStr | None = None
    wayback_archive_url: str = wayback.ARCHIVE_URL
    wayback_web_url: str = wayback.WEB_URL
    rdap_bootstrap_url: str = rdap.BOOTSTRAP_URL
    crtsh_url: str = crtsh.BASE_URL
    github_url: str = accounts.GITHUB_URL
    github_token: SecretStr | None = None  # raises GitHub's limit from 60 lookups an hour
    gitlab_url: str = accounts.GITLAB_URL
    codeberg_url: str = accounts.CODEBERG_URL
    bluesky_url: str = accounts.BLUESKY_URL
    mastodon_url: str = accounts.MASTODON_URL
    hackernews_url: str = accounts.HACKERNEWS_URL
    capture_enabled: bool = True
    capture_service_url: str | None = None
    capture_token: SecretStr | None = None
    browser_path: str | None = None
    browser_sandbox: bool = True
    capture_timeout_s: float = Field(default=30.0, gt=0, le=120)
    http_timeout_s: float = Field(default=20.0, gt=0, le=120)
    # Multiplies every source's minimum interval between requests. Leave it at 1 for real
    # sources; the demo sets 0 because it talks only to its own server on loopback.
    http_pace: float = Field(default=1.0, ge=0, le=10)
    screening_per_minute: int = Field(default=6, ge=1, le=600)
    log_level: str = "INFO"

    @field_validator("database_url", "migrations_database_url")
    @classmethod
    def _postgres(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith("postgresql+psycopg://"):
            raise ValueError("must be a postgresql+psycopg:// URL")
        return value

    @field_validator(
        "companies_house_url",
        "courtlistener_url",
        "hibp_url",
        "gdelt_url",
        "telegram_url",
        "wayback_archive_url",
        "wayback_web_url",
        "rdap_bootstrap_url",
        "crtsh_url",
        "github_url",
        "gitlab_url",
        "codeberg_url",
        "bluesky_url",
        "mastodon_url",
        "hackernews_url",
    )
    @classmethod
    def _https(cls, value: str) -> str:
        local = value.startswith(("http://127.0.0.1", "http://localhost"))
        if not (value.startswith("https://") or local):
            raise ValueError("must be https:// (plain http is accepted on localhost only)")
        return value.rstrip("/")

    @field_validator("capture_service_url")
    @classmethod
    def _service(cls, value: str | None) -> str | None:
        # The capture service lives on the compose network, so plain http is expected.
        if value is not None and not value.startswith(("http://", "https://")):
            raise ValueError("must be an http:// or https:// URL")
        return value.rstrip("/") if value else value

    @property
    def owner_url(self) -> str:
        return self.migrations_database_url or self.database_url

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        """A copy whose files are read again: the cached policy and monitoring list belong
        to the original's files, and the update may name others."""
        copied = super().model_copy(update=update, deep=deep)
        for name in _DERIVED:
            copied.__dict__.pop(name, None)
        return copied

    @cached_property
    def policy(self) -> Policy:
        return load_policy(self.policy_file)

    @cached_property
    def monitoring(self) -> MonitoringConfig:
        return load_monitoring(self.monitoring_file)

    def check(self) -> None:
        """Everything that can be checked before the first request."""
        _ = self.policy, self.monitoring
        if self.capture_service_url and self.capture_token is None:
            raise ConfigError("VETLAB_CAPTURE_TOKEN is needed with VETLAB_CAPTURE_SERVICE_URL")
        if (self.wayback_access_key is None) != (self.wayback_secret_key is None):
            raise ConfigError("set both VETLAB_WAYBACK_ACCESS_KEY and VETLAB_WAYBACK_SECRET_KEY")


def load_policy(path: Path | None) -> Policy:
    """The policy file, or the default shipped with the package."""
    try:
        text = (
            path.read_text(encoding="utf-8")
            if path is not None
            else files("vetlab").joinpath("policy.yaml").read_text(encoding="utf-8")
        )
        document = yaml.safe_load(text)
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"cannot read the policy file {path}: {error}") from error
    if not isinstance(document, dict):
        raise ConfigError("the policy file must hold a mapping")
    policy = build_policy(document)
    missing = sorted(REQUIRED_SOURCES - set(policy.sources)) + sorted(
        REQUIRED_CATEGORIES - set(policy.categories)
    )
    if missing:
        raise ConfigError(f"the policy file does not define {', '.join(missing)}")
    return policy


def load_monitoring(path: Path | None) -> MonitoringConfig:
    """The operator's list of feeds and public channels; none when there is no file."""
    if path is None:
        return MonitoringConfig()
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"cannot read the monitoring file {path}: {error}") from error
    if not isinstance(document, dict):
        raise ConfigError("the monitoring file must hold a mapping")
    return build_monitoring(document)
