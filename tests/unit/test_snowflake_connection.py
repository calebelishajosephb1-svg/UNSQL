"""Snowflake connection boundary tests without network or account credentials."""

from __future__ import annotations

import traceback
from dataclasses import replace
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from unsql.domain.errors import ConfigurationError, EngineError, ErrorCode
from unsql.engines.snowflake_connection import (
    SnowflakeConnectionSettings,
    open_snowflake_connection,
)


@pytest.fixture
def settings() -> SnowflakeConnectionSettings:
    return SnowflakeConnectionSettings(
        account="sample-org-account",
        user="sample_user",
        password=SecretStr("example-password"),
        database="SAMPLE_DB",
        schema="PUBLIC",
        warehouse="SAMPLE_WH",
        role="SAMPLE_ROLE",
    )


def test_opens_explicit_driver_session_with_bounded_timeouts(monkeypatch, settings) -> None:
    received = {}
    session = object()

    def connect(**kwargs):
        received.update(kwargs)
        return session

    monkeypatch.setattr(
        "unsql.engines.snowflake_connection.importlib.import_module",
        lambda name: SimpleNamespace(connect=connect),
    )
    assert open_snowflake_connection(settings) is session
    assert received["account"] == settings.account
    assert received["database"] == "SAMPLE_DB"
    assert received["password"] == settings.password.get_secret_value()
    assert received["login_timeout"] == 30
    assert received["connect_timeout"] == 10
    assert received["query_timeout"] == 30
    assert received["request_timeout"] == 30
    assert received["retry_max_attempts"] == 1
    assert received["client_session_keep_alive"] is False
    assert "host" not in received
    assert "insecure_mode" not in received
    assert settings.password.get_secret_value() not in repr(settings)


@pytest.mark.parametrize("account", ["", "https://example.com", "a/b", "a..b", "a@b", "a\nb"])
def test_rejects_invalid_account_before_importing_driver(monkeypatch, settings, account) -> None:
    def unexpected_import(name):
        pytest.fail("Driver must not be imported for invalid input")

    monkeypatch.setattr(
        "unsql.engines.snowflake_connection.importlib.import_module", unexpected_import
    )
    with pytest.raises(ConfigurationError):
        open_snowflake_connection(replace(settings, account=account))


def test_driver_failure_does_not_leak_credentials(monkeypatch, settings) -> None:
    secret = settings.password.get_secret_value()

    def fail(**kwargs):
        raise RuntimeError(secret)

    monkeypatch.setattr(
        "unsql.engines.snowflake_connection.importlib.import_module",
        lambda name: SimpleNamespace(connect=fail),
    )
    with pytest.raises(EngineError) as exc:
        open_snowflake_connection(settings)
    assert exc.value.error_code == ErrorCode.ENGINE_CONNECT_FAILED
    assert secret not in str(exc.value)
    assert secret not in "".join(traceback.format_exception(exc.type, exc.value, exc.tb))


def test_missing_driver_is_reported_without_internal_details(monkeypatch, settings) -> None:
    def fail(name):
        raise ImportError("internal driver detail")

    monkeypatch.setattr("unsql.engines.snowflake_connection.importlib.import_module", fail)
    with pytest.raises(ConfigurationError, match="not installed") as exc:
        open_snowflake_connection(settings)
    assert "internal driver detail" not in str(exc.value)
