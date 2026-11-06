"""Database engine capability models, adapters, and execution primitives (Rank 2)."""

from __future__ import annotations

from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import (
    MYSQL_CAPABILITIES,
    ORACLE_CAPABILITIES,
    POSTGRES_CAPABILITIES,
    SQLITE_CAPABILITIES,
    EngineCapabilities,
    ParameterStyle,
)
from unsql.engines.introspection import introspect_sqlite
from unsql.engines.sqlite import SqliteEngineAdapter

__all__ = [
    "MYSQL_CAPABILITIES",
    "ORACLE_CAPABILITIES",
    "POSTGRES_CAPABILITIES",
    "SQLITE_CAPABILITIES",
    "EngineAdapter",
    "EngineCapabilities",
    "EngineHealth",
    "ParameterStyle",
    "SqliteEngineAdapter",
    "introspect_sqlite",
]
