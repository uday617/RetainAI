import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import EmailStr, Field, SecretStr, TypeAdapter, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
_PLACEHOLDER_MARKERS = (
    "change-me",
    "change_me",
    "change this",
    "changeme",
    "replace-with",
    "replace_with",
    "replace-me",
    "replace_me",
    "replace me",
    "placeholder",
    "example",
    "sample",
    "dummy",
    "your-",
    "your_",
    "not-set",
    "not_set",
    "<",
    ">",
)
_DEFAULT_CREDENTIALS = {
    "123456",
    "admin",
    "default",
    "letmein",
    "password",
    "postgres",
    "qwerty",
    "root",
    "secret",
    "test",
    "welcome",
}
_WEAK_DEFAULT_PATTERN = re.compile(
    r"(?:admin|default|letmein|password|postgres|qwerty|root|secret|test|welcome)(?:[0-9!@#$%^&*._-]*)?"
)
_EMAIL_ADAPTER = TypeAdapter(EmailStr)


def _is_placeholder(value: str) -> bool:
    normalized = value.strip().casefold()
    return (
        not normalized
        or normalized in _DEFAULT_CREDENTIALS
        or _WEAK_DEFAULT_PATTERN.fullmatch(normalized) is not None
        or any(marker in normalized for marker in _PLACEHOLDER_MARKERS)
    )


class Settings(BaseSettings):
    """Validated settings loaded from environment variables or a local .env."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = "RetainAI"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"
    database_url: str = "postgresql+psycopg://retainai:retainai_dev_only@localhost:5432/retainai"
    database_mode: Literal["compose", "managed"] | None = None
    postgres_password: SecretStr | None = None
    jwt_secret_key: SecretStr = Field(default=SecretStr("unsafe-development-secret-change-me"))
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=14, ge=1, le=90)
    cors_origins: list[str] = ["http://localhost:5173"]
    frontend_url: str = "http://localhost:5173"
    retainai_domain: str | None = None
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_starttls: bool = True
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str | None = None
    campaign_email_mode: Literal["disabled", "mailpit"] = "disabled"
    campaign_email_max_attempts: int = Field(default=3, ge=1, le=10)
    customer_soft_bounce_threshold: int = Field(default=3, ge=1, le=20)

    @model_validator(mode="after")
    def require_secure_production_secret(self) -> "Settings":
        if self.app_env != "production":
            return self

        jwt_secret = self.jwt_secret_key.get_secret_value()
        if len(jwt_secret) < 32 or _is_placeholder(jwt_secret) or "unsafe-local-secret" in jwt_secret:
            raise ValueError("JWT_SECRET_KEY must be a unique random value of at least 32 characters")

        if self.database_mode is None:
            raise ValueError("DATABASE_MODE must explicitly be compose or managed")
        self._validate_database_configuration()
        self._validate_public_origin_configuration()
        self._validate_smtp_configuration()

        if self.campaign_email_mode != "disabled":
            raise ValueError("CAMPAIGN_EMAIL_MODE must remain disabled in production")
        return self

    def _validate_database_configuration(self) -> None:
        try:
            database = urlsplit(self.database_url)
            hostname = database.hostname
            username = unquote(database.username or "")
            database_password = unquote(database.password or "")
        except ValueError:
            raise ValueError("DATABASE_URL must be a valid PostgreSQL connection URL") from None

        if database.scheme not in {"postgresql", "postgresql+psycopg"} or not hostname:
            raise ValueError("DATABASE_URL must be a valid PostgreSQL connection URL")
        if _is_placeholder(username) or _is_placeholder(database_password):
            raise ValueError("DATABASE_URL must contain a real database username and password")
        if database_password.casefold() == username.casefold():
            raise ValueError("DATABASE_URL password must be different from its username")
        if "retainai_dev_only" in database_password:
            raise ValueError("DATABASE_URL contains an empty, placeholder, or development database password")

        if self.database_mode == "compose":
            if hostname.casefold() != "db":
                raise ValueError("DATABASE_MODE=compose requires DATABASE_URL to use the Compose db host")
            if database.path.strip("/") != "retainai":
                raise ValueError("DATABASE_MODE=compose requires DATABASE_URL to target the retainai database")
            if username != "retainai":
                raise ValueError("DATABASE_MODE=compose requires the Compose database user retainai")
            postgres_password = self.postgres_password.get_secret_value() if self.postgres_password else ""
            if _is_placeholder(postgres_password):
                raise ValueError("POSTGRES_PASSWORD must be a non-placeholder value in Compose mode")
            if database_password != postgres_password:
                raise ValueError("POSTGRES_PASSWORD must match the password in DATABASE_URL")
        else:
            if self.postgres_password is not None:
                raise ValueError("POSTGRES_PASSWORD must be unset when DATABASE_MODE=managed")
            if hostname.casefold() in {"db", "localhost", "127.0.0.1", "::1"}:
                raise ValueError("DATABASE_MODE=managed requires an external DATABASE_URL host")
            if username.casefold() in _DEFAULT_CREDENTIALS:
                raise ValueError("DATABASE_URL must not use a default managed-database username")

    def _validate_public_origin_configuration(self) -> None:
        domain = (self.retainai_domain or "").strip()
        if _is_placeholder(domain) or "." not in domain or "/" in domain or "://" in domain:
            raise ValueError("RETAINAI_DOMAIN must be a real public hostname")

        try:
            frontend = urlsplit(self.frontend_url)
            frontend_port = frontend.port
        except ValueError:
            raise ValueError("FRONTEND_URL must be the canonical HTTPS origin") from None
        if (
            frontend.scheme != "https"
            or not frontend.hostname
            or frontend.hostname.casefold() != domain.casefold()
            or frontend.username
            or frontend.password
            or frontend.path not in {"", "/"}
            or frontend.query
            or frontend.fragment
            or frontend_port not in {None, 443}
        ):
            raise ValueError("FRONTEND_URL must be the canonical HTTPS origin for RETAINAI_DOMAIN")

        if not self.cors_origins:
            raise ValueError("CORS_ORIGINS must contain the HTTPS frontend origin")
        for origin in self.cors_origins:
            try:
                parsed_origin = urlsplit(origin)
                origin_port = parsed_origin.port
            except ValueError:
                raise ValueError("CORS_ORIGINS must contain only valid HTTPS origins") from None
            if (
                parsed_origin.scheme != "https"
                or not parsed_origin.hostname
                or _is_placeholder(parsed_origin.hostname)
                or parsed_origin.username
                or parsed_origin.password
                or parsed_origin.path not in {"", "/"}
                or parsed_origin.query
                or parsed_origin.fragment
                or origin_port not in {None, 443}
            ):
                raise ValueError("CORS_ORIGINS must contain only valid HTTPS origins")

        frontend_origin = f"https://{frontend.hostname.casefold()}"
        cors_origins = {
            f"https://{urlsplit(origin).hostname.casefold()}"
            for origin in self.cors_origins
        }
        if frontend_origin not in cors_origins:
            raise ValueError("CORS_ORIGINS must include the FRONTEND_URL origin")

    def _validate_smtp_configuration(self) -> None:
        smtp_password = self.smtp_password.get_secret_value() if self.smtp_password else ""
        smtp_values = (
            self.smtp_host or "",
            self.smtp_from_email or "",
            self.smtp_username or "",
            smtp_password,
        )
        if not any(value.strip() for value in smtp_values):
            return

        missing = [
            variable
            for variable, value in zip(
                ("SMTP_HOST", "SMTP_FROM_EMAIL", "SMTP_USERNAME", "SMTP_PASSWORD"),
                smtp_values,
            )
            if not value.strip()
        ]
        if missing:
            raise ValueError(f"SMTP configuration is incomplete; set: {', '.join(missing)}")
        if any(_is_placeholder(value) for value in smtp_values):
            raise ValueError("SMTP_HOST, SMTP_FROM_EMAIL, SMTP_USERNAME, and SMTP_PASSWORD must not be placeholders")
        if smtp_password.casefold() == (self.smtp_username or "").casefold():
            raise ValueError("SMTP_PASSWORD must be different from SMTP_USERNAME")
        try:
            _EMAIL_ADAPTER.validate_python(self.smtp_from_email)
        except ValidationError:
            raise ValueError("SMTP_FROM_EMAIL must be a valid email address") from None
        if self.smtp_port not in {465, 587}:
            raise ValueError("SMTP_PORT must be 465 (implicit TLS) or 587 (STARTTLS)")
        if self.smtp_port == 587 and not self.smtp_starttls:
            raise ValueError("SMTP_STARTTLS must be true when SMTP_PORT is 587")


def resolve_migration_database_url(configured_url: str | None, fallback_url: str) -> str:
    if configured_url and configured_url.strip():
        return configured_url.strip()
    return fallback_url


@lru_cache
def get_settings() -> Settings:
    return Settings()
