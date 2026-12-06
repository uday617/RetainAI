from urllib.parse import quote

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def production_settings(**overrides) -> Settings:
    database_password = overrides.pop("database_password", "Db!Password@With:/Reserved%Chars")
    values = {
        "app_env": "production",
        "database_mode": "compose",
        "database_url": (
            "postgresql+psycopg://retainai:"
            f"{quote(database_password, safe='')}@db:5432/retainai"
        ),
        "postgres_password": database_password,
        "jwt_secret_key": "test-only-valid-secret-value-which-is-long-enough-123456",
        "retainai_domain": "retainai-corp.net",
        "frontend_url": "https://retainai-corp.net",
        "cors_origins": ["https://retainai-corp.net"],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    "placeholder",
    [
        "replace-with-at-least-32-random-characters-to-look-valid",
        "__REPLACE_ME_WITH_A_UNIQUE_RANDOM_SECRET_AT_LEAST_32_CHARACTERS__",
        "unsafe-development-secret-change-me",
    ],
)
def test_production_rejects_jwt_placeholders_without_echoing_secret(placeholder):
    with pytest.raises(ValidationError) as caught:
        production_settings(jwt_secret_key=placeholder)

    message = str(caught.value)
    assert "JWT_SECRET_KEY" in message
    assert placeholder not in message


@pytest.mark.parametrize(
    "placeholder",
    ["__REPLACE_ME_WITH_RANDOM_DATABASE_PASSWORD__", "password123!"],
)
def test_production_rejects_database_password_placeholder_without_echoing_secret(placeholder):
    with pytest.raises(ValidationError) as caught:
        production_settings(database_password=placeholder, postgres_password=placeholder)

    message = str(caught.value)
    assert "DATABASE_URL" in message
    assert placeholder not in message


def test_compose_database_password_must_match_url_decoded_password():
    database_password = "Db!Password@With:/Reserved%Chars"
    postgres_password = "different-password"
    with pytest.raises(ValidationError) as caught:
        production_settings(postgres_password=postgres_password)

    message = str(caught.value)
    assert "POSTGRES_PASSWORD must match" in message
    assert database_password not in message
    assert postgres_password not in message


def test_compose_database_url_decodes_reserved_characters_for_password_match():
    settings = production_settings()

    assert settings.database_mode == "compose"


def test_production_database_password_cannot_equal_database_username():
    with pytest.raises(ValidationError, match="DATABASE_URL password must be different"):
        production_settings(database_password="retainai")


def test_managed_database_mode_requires_external_host_and_no_compose_password():
    settings = production_settings(
        database_mode="managed",
        database_url="postgresql+psycopg://service_role:managed-pass@db.provider.internal:5432/retainai",
        postgres_password=None,
    )

    assert settings.database_mode == "managed"


def test_managed_database_mode_rejects_compose_host():
    with pytest.raises(ValidationError, match="DATABASE_MODE=managed"):
        production_settings(
            database_mode="managed",
            database_url="postgresql+psycopg://service_role:managed-pass@db:5432/retainai",
            postgres_password=None,
        )


def test_production_rejects_ambiguous_database_mode():
    with pytest.raises(ValidationError, match="DATABASE_MODE"):
        production_settings(database_mode=None)


def test_production_requires_smtp_credentials_when_delivery_is_configured():
    with pytest.raises(ValidationError) as caught:
        production_settings(smtp_host="smtp.provider.net")

    message = str(caught.value)
    assert "SMTP_FROM_EMAIL" in message
    assert "SMTP_USERNAME" in message
    assert "SMTP_PASSWORD" in message


def test_production_rejects_invalid_smtp_sender_address():
    with pytest.raises(ValidationError, match="SMTP_FROM_EMAIL must be a valid email address"):
        production_settings(
            smtp_host="smtp.provider.net",
            smtp_username="retainai-sender",
            smtp_password="Smtp!Credential-Unique-2026",
            smtp_from_email="not-an-email",
        )


def test_production_rejects_smtp_placeholder_credentials():
    placeholder = "__REPLACE_ME_WITH_SMTP_PASSWORD__"
    with pytest.raises(ValidationError) as caught:
        production_settings(
            smtp_host="smtp.provider.net",
            smtp_username="retainai-sender",
            smtp_password=placeholder,
            smtp_from_email="retention@retainai-corp.net",
        )

    message = str(caught.value)
    assert "SMTP_" in message
    assert placeholder not in message


def test_production_smtp_password_cannot_equal_username():
    with pytest.raises(ValidationError, match="SMTP_PASSWORD must be different"):
        production_settings(
            smtp_host="smtp.provider.net",
            smtp_username="retainai-sender",
            smtp_password="retainai-sender",
            smtp_from_email="retention@retainai-corp.net",
        )


def test_production_rejects_example_domain():
    with pytest.raises(ValidationError, match="RETAINAI_DOMAIN"):
        production_settings(
            retainai_domain="app.example.com",
            frontend_url="https://app.example.com",
            cors_origins=["https://app.example.com"],
        )


@pytest.mark.parametrize(
    ("smtp_port", "smtp_starttls"),
    [(587, True), (465, False)],
)
def test_production_accepts_authenticated_secure_smtp_modes(smtp_port, smtp_starttls):
    settings = production_settings(
        smtp_host="smtp.provider.net",
        smtp_port=smtp_port,
        smtp_starttls=smtp_starttls,
        smtp_username="retainai-sender",
        smtp_password="Smtp!Credential-Unique-2026",
        smtp_from_email="retention@retainai-corp.net",
    )

    assert settings.smtp_port == smtp_port


@pytest.mark.parametrize(
    ("smtp_port", "smtp_starttls"),
    [(587, False), (2525, True)],
)
def test_production_rejects_insecure_or_unsupported_smtp_modes(smtp_port, smtp_starttls):
    with pytest.raises(ValidationError, match="SMTP_"):
        production_settings(
            smtp_host="smtp.provider.net",
            smtp_port=smtp_port,
            smtp_starttls=smtp_starttls,
            smtp_username="retainai-sender",
            smtp_password="Smtp!Credential-Unique-2026",
            smtp_from_email="retention@retainai-corp.net",
        )


def test_valid_test_credentials_pass_production_configuration():
    settings = production_settings(
        smtp_host="smtp.provider.net",
        smtp_username="retainai-sender",
        smtp_password="Smtp!Credential-Unique-2026",
        smtp_from_email="retention@retainai-corp.net",
    )

    assert settings.app_env == "production"
    assert settings.campaign_email_mode == "disabled"
