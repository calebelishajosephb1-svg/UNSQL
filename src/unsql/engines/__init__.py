"""Database engine capability models, adapters, and execution primitives (Rank 2)."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import (
    MANAGED_POSTGRES_CAPABILITIES,
    MYSQL_CAPABILITIES,
    ORACLE_CAPABILITIES,
    POSTGRES_CAPABILITIES,
    SQLITE_CAPABILITIES,
    EngineCapabilities,
    ParameterStyle,
)
from unsql.engines.drift import (
    ResourceDrift,
    SchemaDriftReport,
    detect_schema_drift,
)
from unsql.engines.execution import (
    DEFAULT_LIMITS,
    DEFAULT_MAX_CELL_BYTES,
    DEFAULT_MAX_ROWS,
    HARD_MAX_CELL_BYTES,
    HARD_MAX_ROWS,
    ExecutionLimits,
    format_cell_value,
    format_execution_rows,
)
from unsql.engines.guidance import (
    ConnectionGuidance,
    generate_connection_guidance,
    generate_pg_dump_guidance,
    generate_pg_restore_guidance,
    generate_pgpass_entry,
)
from unsql.engines.introspection import introspect_sqlite
from unsql.engines.sqlite import SqliteEngineAdapter

__all__ = [
    "DEFAULT_LIMITS",
    "DEFAULT_MAX_CELL_BYTES",
    "DEFAULT_MAX_ROWS",
    "HARD_MAX_CELL_BYTES",
    "HARD_MAX_ROWS",
    "MANAGED_POSTGRES_CAPABILITIES",
    "MYSQL_CAPABILITIES",
    "ORACLE_CAPABILITIES",
    "POSTGRES_BOOTSTRAP_READONLY_STATEMENTS",
    "POSTGRES_BOOTSTRAP_STATEMENTS",
    "POSTGRES_CAPABILITIES",
    "SQLITE_CAPABILITIES",
    "ConnectionGuidance",
    "EngineAdapter",
    "EngineCapabilities",
    "EngineHealth",
    "ExecutionLimits",
    "ManagedPostgresConnectionConfig",
    "ManagedPostgresEngineAdapter",
    "OracleEngineAdapter",
    "ParameterStyle",
    "PostgresEngineAdapter",
    "ResourceDrift",
    "SchemaDriftReport",
    "SqliteEngineAdapter",
    "detect_schema_drift",
    "format_cell_value",
    "format_execution_rows",
    "generate_connection_guidance",
    "generate_pg_dump_guidance",
    "generate_pg_restore_guidance",
    "generate_pgpass_entry",
    "introspect_sqlite",
    "parse_managed_pg_dsn",
    "parse_oracle_dsn",
]


# Importing the common engine contract must not initialize every optional
# client library. Keep the public package-level imports for existing callers.
if TYPE_CHECKING:
    from unsql.engines.oracle import OracleEngineAdapter, parse_oracle_dsn
    from unsql.engines.postgres import (
        POSTGRES_BOOTSTRAP_READONLY_STATEMENTS,
        POSTGRES_BOOTSTRAP_STATEMENTS,
        ManagedPostgresConnectionConfig,
        ManagedPostgresEngineAdapter,
        PostgresEngineAdapter,
        parse_managed_pg_dsn,
    )

_OPTIONAL_ENGINES = {
    "OracleEngineAdapter": "oracle",
    "parse_oracle_dsn": "oracle",
    "POSTGRES_BOOTSTRAP_READONLY_STATEMENTS": "postgres",
    "POSTGRES_BOOTSTRAP_STATEMENTS": "postgres",
    "ManagedPostgresConnectionConfig": "postgres",
    "ManagedPostgresEngineAdapter": "postgres",
    "PostgresEngineAdapter": "postgres",
    "parse_managed_pg_dsn": "postgres",
}


def __getattr__(name: str) -> Any:
    module = _OPTIONAL_ENGINES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value
