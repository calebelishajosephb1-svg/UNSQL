"""Connection setup for a future live Snowflake adapter.

This module does not replace the isolated Snowflake simulator. Callers must
still implement and verify the engine execution and introspection contract.
"""

from __future__ import annotations

import importlib
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import SecretStr

from unsql.domain.errors import ConfigurationError, EngineError, ErrorCode

_ACCOUNT = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?)*\Z"
)
_MAX_FIELD_LENGTH = 255
_MAX_PASSWORD_LENGTH = 4096


@dataclass(frozen=True, repr=False)
class SnowflakeConnectionSettings:
    """Explicit connection fields; passwords never appear in the repr."""

    account: str
    user: str
    password: SecretStr = field(repr=False)
    database: str = ""
    schema: str = ""
    warehouse: str = ""
    role: str = ""

    def validate(self) -> None:
        if (
            not isinstance(self.account, str)
            or len(self.account) > _MAX_FIELD_LENGTH
            or not _ACCOUNT.fullmatch(self.account)
        ):
            raise ConfigurationError("Enter a valid Snowflake account identifier.")
        for name in ("user", "database", "schema", "warehouse", "role"):
            value = getattr(self, name)
            if (
                not isinstance(value, str)
                or len(value) > _MAX_FIELD_LENGTH
                or (value and not value.isprintable())
            ):
                raise ConfigurationError("A Snowflake connection field is invalid.")
        if not self.user.strip() or not isinstance(self.password, SecretStr):
            raise ConfigurationError("A Snowflake user and password are required.")
        password = self.password.get_secret_value()
        if not password or len(password) > _MAX_PASSWORD_LENGTH or "\0" in password:
            raise ConfigurationError("A Snowflake user and password are required.")


def open_snowflake_connection(settings: SnowflakeConnectionSettings) -> Any:
    """Open a driver session without exposing driver errors or credentials.

    Only the connector's account identifier is accepted, never an arbitrary
    URL or TLS-disabling option. A caller owns the returned connection and must
    close it when the session ends.
    """
    settings.validate()
    try:
        connector = importlib.import_module("snowflake.connector")
    except (ImportError, OSError):
        raise ConfigurationError("The Snowflake Python connector is not installed.") from None

    options: dict[str, Any] = {
        "account": settings.account,
        "user": settings.user,
        "password": settings.password.get_secret_value(),
        "authenticator": "snowflake",
        "application": "UNSQL",
        "login_timeout": 30,
        "connect_timeout": 10,
        "query_timeout": 30,
        "request_timeout": 30,
        "retry_max_attempts": 1,
        "client_session_keep_alive": False,
    }
    for name in ("database", "schema", "warehouse", "role"):
        if value := getattr(settings, name):
            options[name] = value
    try:
        return connector.connect(**options)
    except Exception:
        raise EngineError(
            "Could not connect to Snowflake. Check the account, credentials and network.",
            error_code=ErrorCode.ENGINE_CONNECT_FAILED,
        ) from None
