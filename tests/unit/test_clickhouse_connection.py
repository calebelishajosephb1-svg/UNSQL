"""Unit tests for ClickHouse connection handling and security rules (Packet 22.2).

Verifies:
- URI parsing for clickhouse:// and clickhousedb://.
- Secret indirection resolution for env: tokens.
- Credential redaction in __repr__.
- Fail-closed refusal of privileged 'default' user without explicit override (D-165).
- Fail-closed refusal of non-test databases without explicit override (D-165).
- Diagnostics reporting operational driver status.
"""

from __future__ import annotations

import pytest

from tests.samples import sample, scheme
from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ConfigurationError, ErrorCode, PolicyError
from unsql.domain.ids import ConnectionID
from unsql.engines import clickhouse
from unsql.engines.clickhouse import (
    ClickHouseConnectionConfig,
    ClickHouseEngineAdapter,
    diagnose_clickhouse_driver,
    parse_clickhouse_dsn,
)


def test_clickhouse_driver_diagnostics() -> None:
    """Driver diagnostics reports clickhouse-connect installed and healthy."""
    diag = diagnose_clickhouse_driver()
    assert diag.driver_available is True
    assert diag.healthy is True
    assert "clickhouse" in diag.driver_name


def test_missing_clickhouse_driver_returns_structured_error(monkeypatch) -> None:
    monkeypatch.setattr(clickhouse, "CLICKHOUSE_CONNECT_AVAILABLE", False)
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value, engine="clickhouse", server_version="",
        database_name="unsql_test_db", schema_name="unsql_test_db", role_name="unsql_admin",
        read_only=False, policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False, savepoints=False, cancellation=True,
            preview_rollback_safe=False, write_observation=True,
        ),
        secret_references={},
    )
    adapter = ClickHouseEngineAdapter(context, ClickHouseConnectionConfig())
    with pytest.raises(ConfigurationError) as exc:
        adapter.connect()
    assert exc.value.error_code == ErrorCode.ENGINE_CONNECT_FAILED
    assert "reinstall" in str(exc.value).lower()
    assert any("reinstall" in note.lower() for note in diagnose_clickhouse_driver().notes)


def test_parse_valid_clickhouse_dsn() -> None:
    """Standard clickhouse:// DSN parses with expected parameters."""
    dsn = f'clickhouse://unsql_admin:{sample("punctuation", 0)}@127.0.0.1:8123/unsql_test_db'
    config = parse_clickhouse_dsn(dsn)

    assert config.host == "127.0.0.1"
    assert config.port == 8123
    assert config.user == "unsql_admin"
    assert config.password == sample("punctuation", 0)  # noqa: S105
    assert config.database == "unsql_test_db"
    assert config.secure is False


def test_parse_clickhousedb_scheme() -> None:
    """clickhousedb:// alternative URI scheme parses properly."""
    dsn = f'clickhousedb://unsql_admin:{sample("punctuation", 0)}@localhost:8123/unsql_test_db?secure=true'
    config = parse_clickhouse_dsn(dsn)

    assert config.host == "localhost"
    assert config.port == 8123
    assert config.secure is True


def test_password_redaction_in_repr() -> None:
    """Connection config masks password in __repr__ output."""
    config = ClickHouseConnectionConfig(
        host="127.0.0.1",
        port=8123,
        user="unsql_admin",
        password=sample("password", 31),  # noqa: S106
        database="unsql_test_db",
    )
    repr_str = repr(config)
    assert sample("password", 31) not in repr_str
    assert "******" in repr_str


def test_resolve_secret_reference_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Secret references in password token (env:) resolve dynamically."""
    monkeypatch.setenv("TEST_CH_SECRET", sample("password", 30))
    dsn = f"{scheme('clickhouse')}unsql_admin:env:TEST_CH_SECRET@127.0.0.1:8123/unsql_test_db"

    config = parse_clickhouse_dsn(dsn)
    assert config.password == sample("password", 30)  # noqa: S105


def test_refuse_default_user_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as privileged 'default' user fails closed with PolicyError (D-165)."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_DEFAULT_USER", raising=False)
    dsn = f'clickhouse://default:{sample("punctuation", 1)}@127.0.0.1:8123/unsql_test_db'

    with pytest.raises(PolicyError) as exc_info:
        parse_clickhouse_dsn(dsn)
    assert "default" in str(exc_info.value).lower()
    assert "d-165" in str(exc_info.value).lower()


def test_allow_default_user_with_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting as 'default' user is permitted when explicit test override is active."""
    monkeypatch.setenv("UNSQL_TEST_ALLOW_DEFAULT_USER", "1")
    dsn = f'clickhouse://default:{sample("punctuation", 1)}@127.0.0.1:8123/unsql_test_db'

    config = parse_clickhouse_dsn(dsn)
    assert config.user == "default"


def test_refuse_non_test_database_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connecting to a non-test database fails closed with PolicyError (D-165)."""
    monkeypatch.delenv("UNSQL_TEST_ALLOW_NON_TEST_DB", raising=False)
    dsn = f'clickhouse://unsql_admin:{sample("punctuation", 1)}@127.0.0.1:8123/production_analytics'

    with pytest.raises(PolicyError) as exc_info:
        parse_clickhouse_dsn(dsn)
    assert "test database" in str(exc_info.value).lower()
    assert "d-165" in str(exc_info.value).lower()


def test_refuse_invalid_scheme() -> None:
    """Non-ClickHouse URI schemes are rejected with ConfigurationError."""
    dsn = f"{scheme('postgresql')}unsql_admin:pass@127.0.0.1:8123/unsql_test_db"
    with pytest.raises(ConfigurationError) as exc_info:
        parse_clickhouse_dsn(dsn)
    assert exc_info.value.error_code == ErrorCode.CONFIG_INVALID
