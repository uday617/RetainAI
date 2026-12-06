from app.core.config import resolve_migration_database_url


def test_explicit_migration_config_url_takes_precedence_over_environment_fallback():
    isolated_url = "sqlite+pysqlite:///isolated_migration_test.db"
    development_url = "postgresql+psycopg://retainai@localhost:5432/retainai"

    assert resolve_migration_database_url(isolated_url, development_url) == isolated_url


def test_migration_uses_settings_url_when_alembic_ini_url_is_blank():
    settings_url = "sqlite+pysqlite:///configured_settings.db"

    assert resolve_migration_database_url("", settings_url) == settings_url
