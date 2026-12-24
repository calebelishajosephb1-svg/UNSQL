"""Local connection profiles and authenticated database discovery for the TUI."""

from __future__ import annotations

import importlib.util
import ipaddress
import re
import socket
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr



class ConnectionSetupError(ValueError):
    """A credential-free, operator-facing setup error."""


@dataclass(frozen=True)
class EngineOption:
    label: str
    driver: str
    port: int = 0
    catalog: str = ""
    initial_database: str = ""


ENGINES = {
    "sqlite": EngineOption("SQLite", "sqlite3"),
    "duckdb": EngineOption("DuckDB", "duckdb"),
    "postgres": EngineOption(
        "PostgreSQL", "psycopg", 5432,
        "SELECT datname AS database_name FROM pg_catalog.pg_database "
        "WHERE datallowconn AND NOT datistemplate "
        "AND pg_catalog.has_database_privilege(datname, 'CONNECT') ORDER BY datname",
        "postgres",
    ),
    "mysql": EngineOption(
        "MySQL", "pymysql", 3306,
        "SELECT SCHEMA_NAME AS database_name FROM information_schema.SCHEMATA ORDER BY SCHEMA_NAME",
    ),
    "mariadb": EngineOption(
        "MariaDB", "pymysql", 3306,
        "SELECT SCHEMA_NAME AS database_name FROM information_schema.SCHEMATA ORDER BY SCHEMA_NAME",
    ),
    "mssql": EngineOption(
        "SQL Server", "pyodbc", 1433,
        "SELECT name AS database_name FROM sys.databases "
        "WHERE state = 0 AND HAS_DBACCESS(name) = 1 ORDER BY name",
        "master",
    ),
    "clickhouse": EngineOption(
        "ClickHouse", "clickhouse_connect", 8123,
        "SELECT name AS database_name FROM system.databases ORDER BY name",
        "unsql_test_db",
    ),
    "oracle": EngineOption("Oracle", "oracledb", 1521, initial_database="FREEPDB1"),
    "db2": EngineOption("IBM Db2", "ibm_db", 50000),
    "access": EngineOption("Microsoft Access", "pyodbc"),
}
_PROBE_PORTS = (5432, 3306, 3307, 1433, 8123, 1521, 50000)
_ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}\Z")
_HOST = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]{0,251}[a-zA-Z0-9])?\Z")
_VAULT_SERVICE = "UNSQL database connections"


class ConnectionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    engine: str = Field(max_length=24)
    host: str = Field(default="", max_length=253)
    port: int = Field(default=0, ge=0, le=65535)
    user: str = Field(default="", max_length=128)
    database: str = Field(default="", max_length=1024)
    alias: str = Field(default="", max_length=40)
    password: SecretStr = Field(default=SecretStr(""), max_length=1024)

    def locator(self, *, for_catalog: bool = False) -> str:
        option = ENGINES.get(self.engine)
        if option is None:
            raise ConnectionSetupError("Choose a supported database engine.")
        _require_driver(self.engine, option)
        database = self.database.strip()
        if not option.port:
            if database == ":memory:" and self.engine in {"sqlite", "duckdb"}:
                return "duckdb://" + database if self.engine == "duckdb" else database
            path = Path(database).expanduser().resolve()
            if not database or not path.is_file():
                raise ConnectionSetupError("Enter an existing database file, or use :memory: for a scratch session.")
            if self.engine == "access":
                if path.suffix.lower() not in {".accdb", ".mdb"}:
                    raise ConnectionSetupError("Select an .accdb or .mdb file.")
                return f"access://{path.as_posix()}"
            if self.engine == "duckdb":
                return "duckdb://" + str(path)
            if path.suffix.lower() in {".accdb", ".mdb"}:
                raise ConnectionSetupError("Select Microsoft Access for that file.")
            return "sqlite://" + str(path)

        host = self.host.strip() or "127.0.0.1"
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not _HOST.fullmatch(host):
                raise ConnectionSetupError("Enter a host name or IP address without a scheme or port.") from None
            local = host.lower() == "localhost"
        else:
            local = address.is_loopback
            if address.version == 6:
                host = f"[{host}]"
        user = self.user.strip()
        if not user or not user.isprintable():
            raise ConnectionSetupError("Enter the database account name.")
        if for_catalog and not option.catalog:
            raise ConnectionSetupError("Enter the service or database name supplied by your administrator.")
        if for_catalog and not database:
            database = option.initial_database
        if not for_catalog and not database:
            raise ConnectionSetupError("Choose or enter a database name.")
        if database and not database.isprintable():
            raise ConnectionSetupError("The database name contains an unsupported character.")

        password = self.password.get_secret_value()
        if "\0" in password or password.startswith(("env:", "keyring:")):
            raise ConnectionSetupError("Enter a password. Use an environment-backed profile for credential references.")
        if self.engine == "db2" and any(";" in value for value in (user, password, database)):
            raise ConnectionSetupError("Use an environment-backed profile for this Db2 credential or database name.")
        port = self.port or option.port
        parameters = ""
        if self.engine == "postgres":
            parameters = "?connect_timeout=5"
            if not local:
                parameters += "&sslmode=verify-full&sslrootcert=system"
        elif self.engine == "mssql" and not local:
            parameters = "?trust_server_certificate=false"
        elif self.engine == "clickhouse" and not local:
            port = self.port or 8443
            parameters = "?secure=true"
        elif self.engine in {"mysql", "mariadb", "oracle", "db2"} and not local:
            raise ConnectionSetupError("Use an environment-backed profile for this engine's remote TLS settings.")
        return f"{self.engine}://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/{quote(database, safe='')}{parameters}"


def _require_driver(engine: str, option: EngineOption) -> None:
    if importlib.util.find_spec(option.driver) is not None:
        return
    extra = {"mariadb": "mysql", "access": "mssql"}.get(engine, engine)
    raise ConnectionSetupError(f"Install the {option.label} driver with: uv sync --locked --inexact --extra {extra}")


def discover_local() -> list[dict[str, Any]]:
    """Report candidate listeners on standard loopback ports without signing in."""
    listening = set()
    for port in _PROBE_PORTS:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.15):
                listening.add(port)
        except OSError:
            continue
    return [
        {
            "engine": engine,
            "label": option.label,
            "port": 3307 if engine == "mariadb" and 3307 in listening else option.port,
            "installed": importlib.util.find_spec(option.driver) is not None,
            "listener": option.port in listening or (engine == "mariadb" and 3307 in listening),
            "can_browse": bool(option.catalog),
            "initial_database": option.initial_database,
        }
        for engine, option in ENGINES.items()
        if engine != "access" or sys.platform == "win32"
    ]


def _native_vault() -> Any:
    try:
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring

            return WinVaultKeyring()
        if sys.platform == "darwin":
            from keyring.backends.macOS import Keyring

            return Keyring()
        from keyring.backends.SecretService import Keyring

        return Keyring()
    except ImportError as exc:
        raise ConnectionSetupError("Install keyring or connect once without saving.") from exc
