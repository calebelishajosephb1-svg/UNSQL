"""Normalized database introspection and stable cryptographic schema fingerprinting.

Enforces D-75, D-121, and INV-05.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

import sqlglot
from sqlglot.tokens import TokenType

from unsql.domain.contracts import (
    MaterializedViewMetadata,
    RoutineMetadata,
    SchemaSnapshot,
    SequenceMetadata,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    TriggerMetadata,
    TypeMetadata,
    ViewMetadata,
)
from unsql.domain.errors import ErrorCode, ValidationError

if TYPE_CHECKING:
    from unsql.engines.sqlite import SqliteEngineAdapter

_MIN_PARTIAL_INDEX_FIELDS = 4
_HIDDEN_COLUMN_INDEX = 6

_CATALOG_QUERIES = {
    "table": {
        "main": "SELECT name, sql FROM main.sqlite_master WHERE type='table' "
                "AND substr(lower(name), 1, 7) != 'sqlite_' ORDER BY name;",
        "temp": "SELECT name, sql FROM temp.sqlite_master WHERE type='table' "
                "AND substr(lower(name), 1, 7) != 'sqlite_' ORDER BY name;",
    },
    "view": {
        "main": "SELECT name, sql FROM main.sqlite_master WHERE type='view' "
                "AND substr(lower(name), 1, 7) != 'sqlite_' ORDER BY name;",
        "temp": "SELECT name, sql FROM temp.sqlite_master WHERE type='view' "
                "AND substr(lower(name), 1, 7) != 'sqlite_' ORDER BY name;",
    },
    "trigger": {
        "main": "SELECT name, tbl_name, sql FROM main.sqlite_master WHERE type='trigger' "
                "AND substr(lower(name), 1, 7) != 'sqlite_' ORDER BY name;",
        "temp": "SELECT name, tbl_name, sql FROM temp.sqlite_master WHERE type='trigger' "
                "AND substr(lower(name), 1, 7) != 'sqlite_' ORDER BY name;",
    },
}

_TRIGGER_PARSE_RE = re.compile(
    r"\A\s*CREATE\s+TRIGGER\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:\S+\.)?(\w+)\s+"
    r"(BEFORE|AFTER|INSTEAD\s+OF)\s+"
    r"(INSERT|UPDATE|DELETE)(?:\s+OF\s+[^Ww\s]+)?\s+"
    r"ON\s+(\w+)"
    r"(?:\s+WHEN\s*\((.*?)\))?",
    re.IGNORECASE | re.DOTALL,
)


def compute_sha256(data: Any) -> str:
    """Compute deterministic SHA-256 hex digest of JSON-serializable structure."""
    canonical_json = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def _parse_trigger_sql(
    sql: str,
) -> tuple[
    Literal["before", "after", "instead_of"],
    list[Literal["insert", "update", "delete"]],
    str | None,
]:
    """Extract timing, events, and when_clause from trigger SQL definition."""
    match = _TRIGGER_PARSE_RE.search(sql or "")
    if not match:
        # An unrecognized trigger may fire on any write. Never infer INSERT
        # only from a parse failure: that could hide UPDATE/DELETE effects.
        return "after", ["insert", "update", "delete"], None

    _, timing_str, event_str, _, when_clause = match.groups()
    timing_norm = timing_str.lower().replace(" ", "_")
    timing: Literal["before", "after", "instead_of"] = (
        timing_norm if timing_norm in ("before", "after", "instead_of") else "after"  # type: ignore[assignment]
    )

    event_norm = event_str.lower()
    events: list[Literal["insert", "update", "delete"]] = (
        [event_norm] if event_norm in ("insert", "update", "delete") else ["insert"]  # type: ignore[list-item]
    )

    when = when_clause.strip() if when_clause else None
    return timing, events, when


def quote_sqlite_identifier(name: str) -> str:
    """Quote one SQLite identifier, including any embedded quote or dot."""
    return '"' + name.replace('"', '""') + '"'


def _introspect_table_columns(
    cursor: sqlite3.Cursor, t_name: str, schema: Literal["main", "temp"] = "main"
) -> tuple[list[TableColumn], list[str]]:
    cursor.execute(f"PRAGMA {schema}.table_xinfo({quote_sqlite_identifier(t_name)});")
    col_rows = cursor.fetchall()
    columns: list[TableColumn] = []
    pk_cols: list[str] = []

    for c in col_rows:
        # table_xinfo includes generated columns (2/3) and virtual-table
        # implementation columns (1). Only the latter are hidden from users.
        if len(c) > _HIDDEN_COLUMN_INDEX and int(c[_HIDDEN_COLUMN_INDEX]) == 1:
            continue
        c_name = str(c[1])
        c_type = str(c[2]).upper() if c[2] else "TEXT"
        c_notnull = bool(c[3])
        c_dflt = str(c[4]) if c[4] is not None else None
        c_pk = int(c[5])
        if c_pk > 0:
            pk_cols.append(c_name)

        columns.append(
            TableColumn(
                name=c_name,
                data_type=c_type,
                nullable=not c_notnull,
                default_value=c_dflt,
                sensitive=False,
            )
        )
    return columns, pk_cols


def _introspect_table_fks(
    cursor: sqlite3.Cursor, t_name: str, schema: Literal["main", "temp"] = "main"
) -> list[TableConstraint]:
    cursor.execute(f"PRAGMA {schema}.foreign_key_list({quote_sqlite_identifier(t_name)});")
    fk_rows = cursor.fetchall()
    fks_by_id: dict[int, dict[str, Any]] = {}
    for fk in fk_rows:
        fk_id = int(fk[0])
        from_col = str(fk[3])
        to_table = str(fk[2])
        to_col = str(fk[4]) if fk[4] is not None else "id"
        on_update = str(fk[5]).upper() if fk[5] is not None else "NO ACTION"
        on_delete = str(fk[6]).upper() if fk[6] is not None else "NO ACTION"

        if fk_id not in fks_by_id:
            fks_by_id[fk_id] = {
                "table": to_table,
                "from_cols": [],
                "to_cols": [],
                "on_update": on_update,
                "on_delete": on_delete,
            }
        fks_by_id[fk_id]["from_cols"].append(from_col)
        fks_by_id[fk_id]["to_cols"].append(to_col)

    constraints: list[TableConstraint] = []
    for fid, fk_data in sorted(fks_by_id.items(), key=lambda x: x[0]):
        constraints.append(
            TableConstraint(
                name=f"fk_{t_name}_{fid}",
                type="foreign_key",
                columns=fk_data["from_cols"],
                referenced_table=fk_data["table"],
                referenced_columns=fk_data["to_cols"],
                on_delete=fk_data["on_delete"],
                on_update=fk_data["on_update"],
            )
        )
    return constraints


def _introspect_table_indexes(
    cursor: sqlite3.Cursor, t_name: str, schema: Literal["main", "temp"] = "main",
    *, default_collation_proven: bool,
) -> tuple[list[TableIndex], bool | None, bool]:
    cursor.execute(f"PRAGMA {schema}.index_list({quote_sqlite_identifier(t_name)});")
    idx_rows = cursor.fetchall()
    indexes: list[TableIndex] = []
    pk_compatible: bool | None = None
    has_pk_index = False
    for idx in idx_rows:
        idx_name = str(idx[1])
        is_unique = bool(idx[2])
        is_partial = bool(idx[4]) if len(idx) > _MIN_PARTIAL_INDEX_FIELDS else False

        cursor.execute(f"PRAGMA {schema}.index_xinfo({quote_sqlite_identifier(idx_name)});")
        key_rows = [row for row in cursor.fetchall() if len(row) >= 6 and bool(row[5])]  # noqa: PLR2004
        valid_columns = bool(key_rows) and all(
            int(row[1]) >= 0 and row[2] is not None for row in key_rows
        )
        idx_cols = [str(row[2]) for row in key_rows if row[2] is not None]
        compatible = bool(
            default_collation_proven
            and valid_columns
            and all(str(row[4]).casefold() == "binary" for row in key_rows)
        )
        if len(idx) > 3 and str(idx[3]) == "pk":  # noqa: PLR2004
            has_pk_index = True
            pk_compatible = compatible

        indexes.append(
            TableIndex(
                name=idx_name,
                columns=idx_cols,
                unique=is_unique,
                partial=is_partial,
                comparison_compatible=compatible,
            )
        )
    indexes.sort(key=lambda x: x.name)
    return indexes, pk_compatible, has_pk_index


def _sqlite_table_collation_facts(sql: str | None) -> tuple[bool, bool]:
    """Prove a regular table and its BINARY default; unknown cases fail closed."""
    if not sql:
        return False, False
    try:
        tokens = sqlglot.tokenize(sql, read="sqlite")
    except sqlglot.errors.SqlglotError:
        return False, False
    index = 1
    if len(tokens) > index and tokens[index].token_type == TokenType.TEMPORARY:
        index += 1
    regular = bool(
        len(tokens) > index
        and tokens[0].token_type == TokenType.CREATE
        and tokens[index].token_type == TokenType.TABLE
    )
    return regular, regular and all(token.token_type != TokenType.COLLATE for token in tokens)


def _introspect_tables(
    cursor: sqlite3.Cursor, schema: Literal["main", "temp"] = "main"
) -> list[TableMetadata]:
    cursor.execute(_CATALOG_QUERIES["table"][schema])
    table_rows = cursor.fetchall()
    tables: list[TableMetadata] = []

    for t_row in table_rows:
        t_name = str(t_row[0])
        ddl = str(t_row[1]) if t_row[1] is not None else None
        columns, pk_cols = _introspect_table_columns(cursor, t_name, schema)
        regular_table, binary_default = _sqlite_table_collation_facts(ddl)
        indexes, pk_compatible, has_pk_index = _introspect_table_indexes(
            cursor, t_name, schema, default_collation_proven=binary_default
        )

        constraints: list[TableConstraint] = []
        if pk_cols:
            constraints.append(
                TableConstraint(
                    name=f"pk_{t_name}",
                    type="primary_key",
                    columns=sorted(pk_cols),
                    comparison_compatible=(
                        pk_compatible if has_pk_index else (
                            len(pk_cols) == 1
                            and any(
                                c.name == pk_cols[0] and c.data_type == "INTEGER" for c in columns
                            )
                            and regular_table
                        )
                    ),
                )
            )
        constraints.extend(_introspect_table_fks(cursor, t_name, schema))

        tbl_dict = {
            "name": t_name,
            "columns": [c.model_dump() for c in columns],
            "constraints": [k.model_dump() for k in constraints],
            "indexes": [i.model_dump() for i in indexes],
        }
        if schema == "temp":
            tbl_dict["schema"] = "temp"
        tbl_fp = compute_sha256(tbl_dict)

        tables.append(
            TableMetadata(
                name=t_name,
                row_level_security=False,
                columns=columns,
                constraints=constraints,
                indexes=indexes,
                object_fingerprint=tbl_fp,
            )
        )
    return tables


def _introspect_views(
    cursor: sqlite3.Cursor, schema: Literal["main", "temp"] = "main"
) -> list[ViewMetadata]:
    cursor.execute(_CATALOG_QUERIES["view"][schema])
    view_rows = cursor.fetchall()
    views: list[ViewMetadata] = []

    for v_row in view_rows:
        v_name = str(v_row[0])
        cursor.execute(f"PRAGMA {schema}.table_info({quote_sqlite_identifier(v_name)});")
        v_cols = [
            TableColumn(
                name=str(c[1]),
                data_type=str(c[2]).upper() if c[2] else "TEXT",
                nullable=True,
                default_value=None,
                sensitive=False,
            )
            for c in cursor.fetchall()
        ]
        v_dict = {
            "name": v_name,
            "columns": [c.model_dump() for c in v_cols],
            "sql": str(v_row[1]),
        }
        if schema == "temp":
            v_dict["schema"] = "temp"
        v_fp = compute_sha256(v_dict)
        views.append(ViewMetadata(name=v_name, columns=v_cols, object_fingerprint=v_fp))
    return views


def _introspect_triggers(
    cursor: sqlite3.Cursor, schema: Literal["main", "temp"] = "main"
) -> list[TriggerMetadata]:
    cursor.execute(_CATALOG_QUERIES["trigger"][schema])
    trigger_rows = cursor.fetchall()
    triggers: list[TriggerMetadata] = []

    for tr_row in trigger_rows:
        tr_name = str(tr_row[0])
        tr_tbl = str(tr_row[1])
        tr_sql = str(tr_row[2]) if tr_row[2] else ""
        timing, events, when_clause = _parse_trigger_sql(tr_sql)
        source_hash = hashlib.sha256(tr_sql.encode("utf-8")).hexdigest()
        tr_dict = {
            "name": tr_name,
            "table_name": tr_tbl,
            "timing": timing,
            "events": events,
            "when_clause": when_clause,
            "source_hash": source_hash,
        }
        if schema == "temp":
            tr_dict["schema"] = "temp"
        tr_fp = compute_sha256(tr_dict)
        triggers.append(
            TriggerMetadata(
                name=tr_name,
                table_name=tr_tbl,
                timing=timing,
                events=events,
                when_clause=when_clause,
                source_hash=source_hash,
                object_fingerprint=tr_fp,
            )
        )
    return triggers


def _introspect_sqlite_sequences(cursor: sqlite3.Cursor) -> list[SequenceMetadata]:
    """Introspect sqlite_sequence table if present (auto-increment counters)."""
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='sqlite_sequence';")
    if not cursor.fetchone():
        return []

    cursor.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name;")
    sequences: list[SequenceMetadata] = []
    for row in cursor.fetchall():
        s_name = str(row[0])
        seq_val = int(row[1]) if row[1] is not None else 0
        s_dict = {
            "name": s_name,
            "schema_name": "main",
            "data_type": "integer",
            "start_value": 1,
            "increment_by": 1,
            "last_value": seq_val,
        }
        s_fp = compute_sha256(s_dict)
        sequences.append(
            SequenceMetadata(
                name=s_name,
                schema_name="main",
                data_type="integer",
                start_value=1,
                increment_by=1,
                object_fingerprint=s_fp,
            )
        )
    return sequences


def introspect_sqlite(adapter: SqliteEngineAdapter) -> SchemaSnapshot:
    """Extract complete normalized schema snapshot from connected SQLite database."""
    conn = adapter.raw_connection
    if conn is None:
        raise ValueError("Adapter is not connected to SQLite")

    cursor = conn.cursor()
    try:
        main_tables, temp_tables = _introspect_tables(cursor), _introspect_tables(cursor, "temp")
        main_views, temp_views = _introspect_views(cursor), _introspect_views(cursor, "temp")
        main_names = {item.name.casefold() for item in [*main_tables, *main_views]}
        temp_names = {item.name.casefold() for item in [*temp_tables, *temp_views]}
        if main_names & temp_names:
            raise ValidationError(
                "A temporary table or view shadows a persistent object. "
                "Disconnect to clear the temporary object before continuing.",
                error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            )
        tables = sorted([*main_tables, *temp_tables], key=lambda item: item.name.casefold())
        views = sorted([*main_views, *temp_views], key=lambda item: item.name.casefold())
        triggers = sorted(
            [*_introspect_triggers(cursor), *_introspect_triggers(cursor, "temp")],
            key=lambda item: (item.name.casefold(), item.object_fingerprint),
        )
        sequences = _introspect_sqlite_sequences(cursor)
        cursor.execute("PRAGMA database_list")
        attached_schemas = sorted(
            str(row[1]) for row in cursor.fetchall() if str(row[1]) not in {"main", "temp"}
        )
    finally:
        cursor.close()

    routines: list[RoutineMetadata] = []
    types: list[TypeMetadata] = []
    materialized_views: list[MaterializedViewMetadata] = []

    schema_dict = {
        "tables": [t.object_fingerprint for t in tables],
        "views": [v.object_fingerprint for v in views],
        "triggers": [tr.object_fingerprint for tr in triggers],
        "routines": [r.object_fingerprint for r in routines],
        "sequences": [s.object_fingerprint for s in sequences],
        "types": [tp.object_fingerprint for tp in types],
        "materialized_views": [mv.object_fingerprint for mv in materialized_views],
        "attached_schemas": attached_schemas,
    }
    schema_fp = compute_sha256(schema_dict)
    capture_time = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    return SchemaSnapshot(
        connection_id=adapter.context.connection_id,
        capture_time=capture_time,
        schema_fingerprint=schema_fp,
        tables=tables,
        views=views,
        triggers=triggers,
        routines=routines,
        sequences=sequences,
        types=types,
        materialized_views=materialized_views,
        dependency_coverage_complete=not attached_schemas,
    )
