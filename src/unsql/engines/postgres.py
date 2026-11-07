"""PostgreSQL engine adapter implementation using psycopg.

Implements EngineAdapter contract for PostgreSQL:
(INV-02, INV-08, INV-09, D-77, D-95, D-130).
- Session tagging with application_name='unsql' (D-130).
- Bootstrap statements enforcing timeouts, explicit search_path, and read-only mode (D-77, D-95).
- Transaction management, savepoints, and transactional DDL rollback (D-91).
- Schema introspection restricted to configured schema with trigger detection and RLS flagging.
- Deterministic error mapping from psycopg exceptions to ErrorCode.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
import time
from typing import Any, Literal

import psycopg
from psycopg import errors
from psycopg.rows import dict_row

from unsql.domain.contracts import (
    ConnectionContext,
    ExecutionResult,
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
    VerificationResult,
    ViewMetadata,
)
from unsql.domain.errors import EngineError, ErrorCode
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import POSTGRES_CAPABILITIES
from unsql.engines.execution import ExecutionLimits
from unsql.engines.introspection import compute_sha256

logger = logging.getLogger(__name__)

POSTGRES_BOOTSTRAP_STATEMENTS: tuple[str, ...] = (
    "SET search_path = public;",
    "SET statement_timeout = 30000;",
    "SET lock_timeout = 5000;",
    "SET idle_in_transaction_session_timeout = 300000;",
)

POSTGRES_BOOTSTRAP_READONLY_STATEMENTS: tuple[str, ...] = (
    *POSTGRES_BOOTSTRAP_STATEMENTS,
    "SET default_transaction_read_only = on;",
    "SET TRANSACTION READ ONLY;",
)

_NAMED_PARAM_PATTERN = re.compile(r":([a-zA-Z0-9_]+)")


class PostgresEngineAdapter(EngineAdapter):
    """PostgreSQL database engine adapter powered by psycopg 3 (D-95)."""

    def __init__(
        self,
        context: ConnectionContext,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        super().__init__(context, POSTGRES_CAPABILITIES, enforce_tickets=enforce_tickets)
        self._conn: psycopg.Connection[dict[str, Any]] | None = None
        self._in_transaction: bool = False
        self._savepoint_stack: list[str] = []

    @property
    def raw_connection(self) -> psycopg.Connection[dict[str, Any]] | None:
        """Return the underlying psycopg connection."""
        return self._conn

    def connect(self) -> None:
        """Establish native PostgreSQL connection and execute bootstrap statements (D-77, D-130)."""
        if self._conn is not None and not self._conn.closed:
            return

        dsn = self.context.database_name
        # D-130: Session tagging application_name='unsql'
        try:
            self._conn = psycopg.connect(
                conninfo=dsn,
                autocommit=True,
                application_name="unsql",
                row_factory=dict_row,
            )

            # Execute bootstrap statements
            stmts = (
                POSTGRES_BOOTSTRAP_READONLY_STATEMENTS
                if self.context.read_only
                else POSTGRES_BOOTSTRAP_STATEMENTS
            )
            with self._conn.cursor() as cur:
                for stmt in stmts:
                    # Adjust search_path to configured schema
                    if "search_path" in stmt and self.context.schema_name:
                        cur.execute(f"SET search_path = {self.context.schema_name};")
                    else:
                        cur.execute(stmt)

        except Exception as exc:
            self._conn = None
            raise EngineError(
                message=f"PostgreSQL connection failed: {exc}",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
                details={"dsn_scheme": dsn.split("://")[0] if "://" in dsn else "unknown"},
            ) from exc

    def disconnect(self) -> None:
        """Close native PostgreSQL connection and reset transaction state."""
        if self._conn is not None:
            try:
                if not self._conn.closed:
                    self._conn.close()
            except Exception as exc:
                logger.warning("Error during PostgreSQL disconnect: %s", exc)
            finally:
                self._conn = None
                self._in_transaction = False
                self._savepoint_stack.clear()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self.disconnect()

    def is_connected(self) -> bool:
        """Return True if active connection is open and responsive."""
        return self._conn is not None and not self._conn.closed

    def health_check(self) -> EngineHealth:
        """Issue ping query and return connection responsiveness."""
        if self._conn is None or self._conn.closed:
            return EngineHealth(
                ok=False,
                latency_ms=0.0,
                message="Not connected",
            )
        start = time.perf_counter()
        try:
            with self._conn.cursor() as cur:
                cur.execute("SELECT version();")
                row = cur.fetchone()
                version_str = row["version"] if row else None
            latency = (time.perf_counter() - start) * 1000.0
            return EngineHealth(
                ok=True,
                latency_ms=round(latency, 2),
                server_version=version_str,
                message="ok",
            )
        except Exception as exc:
            return EngineHealth(
                ok=False,
                latency_ms=0.0,
                message=str(exc),
            )

    def cancel(self) -> None:
        """Signal asynchronous driver cancellation (INV-13, D-23)."""
        if self._conn is not None and not self._conn.closed:
            try:
                self._conn.cancel_safe()
            except Exception as exc:
                logger.warning("Error during PostgreSQL cancellation: %s", exc)

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Begin an explicit database transaction."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        if read_only or self.context.read_only:
            self._conn.execute("BEGIN READ ONLY;")
        else:
            self._conn.execute("BEGIN;")
        self._in_transaction = True

    @property
    def in_transaction(self) -> bool:
        """Return True if a transaction is currently in flight."""
        return self._in_transaction

    @property
    def is_in_transaction(self) -> bool:
        """Return True if a transaction is currently in flight."""
        return self._in_transaction

    def commit(self) -> None:
        """Commit the active database transaction."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.execute("COMMIT;")
        self._in_transaction = False
        self._savepoint_stack.clear()

    def rollback(self) -> None:
        """Rollback the active database transaction."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.execute("ROLLBACK;")
        self._in_transaction = False
        self._savepoint_stack.clear()

    begin_transaction = begin
    commit_transaction = commit
    rollback_transaction = rollback

    def create_savepoint(self, savepoint_name: str) -> None:
        """Create a savepoint inside the current transaction."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.execute(f"SAVEPOINT {savepoint_name};")
        self._savepoint_stack.append(savepoint_name)

    def rollback_savepoint(self, savepoint_name: str) -> None:
        """Rollback to a previously established savepoint."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name};")
        if savepoint_name in self._savepoint_stack:
            idx = self._savepoint_stack.index(savepoint_name)
            self._savepoint_stack = self._savepoint_stack[: idx + 1]

    def release_savepoint(self, savepoint_name: str) -> None:
        """Release a savepoint."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)
        self._conn.execute(f"RELEASE SAVEPOINT {savepoint_name};")
        if savepoint_name in self._savepoint_stack:
            self._savepoint_stack.remove(savepoint_name)

    def introspect_triggers(self, table_name: str | None = None) -> list[dict[str, Any]]:
        """Introspect triggers to identify implicit side effects (D-95)."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)

        schema = self.context.schema_name or "public"
        sql = """
            SELECT 
                t.tgname AS trigger_name,
                c.relname AS table_name,
                n.nspname AS schema_name,
                CASE WHEN (t.tgtype::int & 2) = 2 THEN 'BEFORE' ELSE 'AFTER' END AS timing,
                CASE 
                    WHEN (t.tgtype::int & 4) = 4 THEN 'INSERT'
                    WHEN (t.tgtype::int & 8) = 8 THEN 'DELETE'
                    WHEN (t.tgtype::int & 16) = 16 THEN 'UPDATE'
                    WHEN (t.tgtype::int & 32) = 32 THEN 'TRUNCATE'
                    ELSE 'UNKNOWN'
                END AS event,
                p.proname AS function_name
            FROM pg_trigger t
            JOIN pg_class c ON t.tgrelid = c.oid
            JOIN pg_namespace n ON c.relnamespace = n.oid
            JOIN pg_proc p ON t.tgfoid = p.oid
            WHERE NOT t.tgisinternal
              AND n.nspname = %s
        """
        params: list[Any] = [schema]
        if table_name:
            sql += " AND c.relname = %s"
            params.append(table_name)
        sql += " ORDER BY c.relname, t.tgname;"

        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
            return [
                {
                    "name": r["trigger_name"],
                    "table": r["table_name"],
                    "schema": r["schema_name"],
                    "timing": r["timing"],
                    "event": r["event"],
                    "function": r["function_name"],
                }
                for r in rows
            ]

    def introspect(self) -> SchemaSnapshot:
        """Extract schema snapshot and compute canonical fingerprint (D-75, D-95, D-121)."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)

        schema = self.context.schema_name or "public"
        capture_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        tables, cols_by_table = _query_pg_tables(self._conn, schema)
        views = _query_pg_views(self._conn, schema, cols_by_table)
        triggers = _query_pg_triggers(self._conn, schema)
        routines = _query_pg_routines(self._conn, schema)
        sequences = _query_pg_sequences(self._conn, schema)
        types = _query_pg_types(self._conn, schema)
        materialized_views = _query_pg_materialized_views(self._conn, schema, cols_by_table)

        schema_dict = {
            "connection_id": self.context.connection_id,
            "schema_name": schema,
            "tables": [
                {"name": t.name, "object_fingerprint": t.object_fingerprint}
                for t in sorted(tables, key=lambda x: x.name)
            ],
            "views": [
                {"name": v.name, "object_fingerprint": v.object_fingerprint}
                for v in sorted(views, key=lambda x: x.name)
            ],
            "triggers": [
                {"name": tr.name, "object_fingerprint": tr.object_fingerprint}
                for tr in sorted(triggers, key=lambda x: x.name)
            ],
            "routines": [
                {"name": r.name, "object_fingerprint": r.object_fingerprint}
                for r in sorted(routines, key=lambda x: x.name)
            ],
            "sequences": [
                {"name": s.name, "object_fingerprint": s.object_fingerprint}
                for s in sorted(sequences, key=lambda x: x.name)
            ],
            "types": [
                {"name": tp.name, "object_fingerprint": tp.object_fingerprint}
                for tp in sorted(types, key=lambda x: x.name)
            ],
            "materialized_views": [
                {"name": mv.name, "object_fingerprint": mv.object_fingerprint}
                for mv in sorted(materialized_views, key=lambda x: x.name)
            ],
        }
        schema_fp = compute_sha256(schema_dict)

        return SchemaSnapshot(
            schema_version="1.0",
            connection_id=self.context.connection_id,
            capture_time=capture_time,
            schema_fingerprint=schema_fp,
            tables=tables,
            views=views,
            triggers=triggers,
            routines=routines,
            sequences=sequences,
            types=types,
            materialized_views=materialized_views,
        )

    def explain(
        self,
        sql: str,
        params: Any = None,
        *,
        format_json: bool = True,
        analyze: bool = False,
    ) -> list[dict[str, Any]] | list[str]:
        """Execute PostgreSQL EXPLAIN preflight query without executing mutations (D-95)."""
        if analyze or "ANALYZE" in sql.upper():
            raise EngineError(
                "EXPLAIN ANALYZE is forbidden for preflight: it executes mutations (D-95)",
                error_code=ErrorCode.POLICY_DENIED,
            )
        if self._conn is None:
            self.connect()
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)

        fmt = "(FORMAT JSON)" if format_json else ""
        explain_sql = f"EXPLAIN {fmt} {sql}".strip()

        with self._conn.cursor() as cur:
            cur.execute(explain_sql, params)
            rows = cur.fetchall()
            if format_json:
                result: list[dict[str, Any]] = []
                for r in rows:
                    plan_data = r.get("QUERY PLAN")
                    if isinstance(plan_data, list):
                        result.extend(plan_data)
                    elif isinstance(plan_data, dict):
                        result.append(plan_data)
                return result
            return [str(next(iter(r.values()))) for r in rows]

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map native PostgreSQL exceptions to structured EngineError codes (D-13)."""
        msg = str(exc)
        sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
        code = self._map_postgres_error(exc)
        return EngineError(
            message=msg,
            error_code=code,
            native_code=sqlstate,
            native_message=msg,
        )

    def _map_postgres_error(self, exc: Exception) -> ErrorCode:  # noqa: PLR0911, PLR0912
        """Map psycopg error class or SQLSTATE to canonical ErrorCode."""
        sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
        if sqlstate:
            state = str(sqlstate).strip().upper()
            if state == "42601":
                return ErrorCode.ANALYSIS_UNPARSEABLE
            if state in ("42P01", "42703"):
                return ErrorCode.ANALYSIS_AMBIGUOUS_TARGET
            if state in ("23505", "23503", "23502", "23514"):
                return ErrorCode.ENGINE_CONSTRAINT_VIOLATION
            if state in ("42501", "25006"):
                return ErrorCode.POLICY_DENIED
            if state == "57014":
                if "statement timeout" in str(exc).lower():
                    return ErrorCode.ENGINE_TIMEOUT
                return ErrorCode.ENGINE_CANCELLED
            if state == "55P03":
                return ErrorCode.ENGINE_LOCK_TIMEOUT
            if state in ("57P01", "57P02", "57P03"):
                return ErrorCode.ENGINE_CONNECT_FAILED

        if isinstance(exc, errors.SyntaxError):
            return ErrorCode.ANALYSIS_UNPARSEABLE
        if isinstance(exc, (errors.UndefinedTable, errors.UndefinedColumn)):
            return ErrorCode.ANALYSIS_AMBIGUOUS_TARGET
        if isinstance(
            exc,
            (
                errors.UniqueViolation,
                errors.CheckViolation,
                errors.NotNullViolation,
                errors.IntegrityError,
            ),
        ):
            return ErrorCode.ENGINE_CONSTRAINT_VIOLATION
        if isinstance(exc, (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)):
            return ErrorCode.POLICY_DENIED
        if isinstance(exc, errors.QueryCanceled):
            if "statement timeout" in str(exc).lower():
                return ErrorCode.ENGINE_TIMEOUT
            return ErrorCode.ENGINE_CANCELLED
        if isinstance(exc, errors.LockNotAvailable):
            return ErrorCode.ENGINE_LOCK_TIMEOUT
        if isinstance(exc, errors.OperationalError):
            return ErrorCode.ENGINE_CONNECT_FAILED
        return ErrorCode.INTERNAL_UNEXPECTED

    def execute_unit(  # noqa: PLR0912, PLR0913, PLR0915
        self,
        sql: str,
        params: Any = None,
        *,
        step_id: str | None = None,
        read_only: bool = False,
        timeout_ms: int | None = None,
        raise_on_error: bool = False,
        limits: ExecutionLimits | None = None,
        ticket: ExecutionTicket | None = None,
        statement_fingerprint: str | None = None,
        parameter_digest: str | None = None,
        _ticket_verified: bool = False,
    ) -> ExecutionResult:
        """Execute a single statement on PostgreSQL (D-70, D-95)."""
        sid = step_id or "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV"
        start_time = time.perf_counter()

        if self._conn is None:
            self.connect()

        if self._conn is None:
            raise EngineError(
                "PostgreSQL connection is not open",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )

        # Verify ticket if enforced and not pre-verified
        if (
            self.enforce_tickets
            and not _ticket_verified
            and not self.verify_ticket(
                ticket,
                statement_fingerprint=statement_fingerprint or "",
                parameter_digest=parameter_digest or "",
            )
        ):
            raise EngineError(
                "Missing or invalid ExecutionTicket (D-70, INV-02)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        # Parameter translation: convert :name to %(name)s if dict
        exec_sql = sql
        exec_params = params
        if isinstance(params, dict):
            sql_params = {k: v for k, v in params.items() if not k.startswith("_source_")}
            if sql_params and _NAMED_PARAM_PATTERN.search(sql):
                exec_sql = _NAMED_PARAM_PATTERN.sub(r"%(\1)s", sql)
                exec_params = sql_params
            else:
                exec_params = None

        try:
            with self._conn.cursor() as cur:
                if timeout_ms is not None:
                    if self._in_transaction:
                        cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)};")
                    else:
                        cur.execute(f"SET statement_timeout = {int(timeout_ms)};")

                try:
                    cur.execute(exec_sql, exec_params)

                    rows: list[dict[str, Any]] = []
                    columns: list[str] = []
                    truncated = False

                    if cur.description is not None:
                        columns = [d.name for d in cur.description]
                        max_rows = limits.max_rows if limits else None
                        if max_rows is not None:
                            rows = cur.fetchmany(max_rows + 1)
                            if len(rows) > max_rows:
                                rows = rows[:max_rows]
                                truncated = True
                        else:
                            rows = cur.fetchall()
                finally:
                    if timeout_ms is not None and not self._in_transaction:
                        with contextlib.suppress(Exception):
                            cur.execute("SET statement_timeout = 30000;")

                dur = (time.perf_counter() - start_time) * 1000.0
                outcome: Literal[
                    "committed", "rolled_back", "non_transactional", "outcome_unknown"
                ] = "committed" if not self._in_transaction else "non_transactional"
                return ExecutionResult(
                    schema_version="1.0",
                    step_id=sid,
                    status="ok",
                    rows_affected=cur.rowcount if cur.rowcount >= 0 else 0,
                    columns=columns,
                    rows=rows,
                    truncated=truncated,
                    execution_time_ms=round(dur, 2),
                    transaction_outcome=outcome,
                    cancellation_state="not_cancelled",
                    verification_result=VerificationResult(passed=True, details="Execution ok"),
                )
        except Exception as exc:
            dur = (time.perf_counter() - start_time) * 1000.0
            norm_err = self.normalize_error(exc)
            if raise_on_error:
                raise norm_err from exc

            return ExecutionResult(
                schema_version="1.0",
                step_id=sid,
                status="error",
                rows_affected=0,
                columns=[],
                rows=[],
                truncated=False,
                execution_time_ms=round(dur, 2),
                transaction_outcome="rolled_back" if self._in_transaction else "non_transactional",
                cancellation_state="not_cancelled",
                verification_result=VerificationResult(passed=False, details=str(exc)),
                error_code=norm_err.error_code.value,
                error_message=str(exc),
            )
        finally:
            if (
                timeout_ms is not None
                and not self._in_transaction
                and self._conn is not None
                and not self._conn.closed
            ):
                with contextlib.suppress(Exception), self._conn.cursor() as cur_rst:
                    cur_rst.execute("SET statement_timeout = 30000;")


def _query_pg_tables(
    conn: psycopg.Connection[dict[str, Any]], schema: str
) -> tuple[list[TableMetadata], dict[str, list[TableColumn]]]:
    table_sql = """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
        FROM pg_class c
        JOIN pg_namespace n ON c.relnamespace = n.oid
        WHERE n.nspname = %s AND c.relkind IN ('r', 'p')
        ORDER BY c.relname;
    """
    with conn.cursor() as cur:
        cur.execute(table_sql, (schema,))
        table_rows = cur.fetchall()

    col_sql = """
        SELECT 
            table_name, column_name, ordinal_position,
            is_nullable, data_type, column_default
        FROM information_schema.columns
        WHERE table_schema = %s
        ORDER BY table_name, ordinal_position;
    """
    with conn.cursor() as cur:
        cur.execute(col_sql, (schema,))
        col_rows = cur.fetchall()

    cols_by_table: dict[str, list[TableColumn]] = {}
    for r in col_rows:
        tname = r["table_name"]
        c = TableColumn(
            name=r["column_name"],
            data_type=r["data_type"].upper(),
            nullable=r["is_nullable"].upper() == "YES",
            default_value=r["column_default"],
            sensitive=False,
        )
        cols_by_table.setdefault(tname, []).append(c)

    pk_sql = """
        SELECT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
          AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s;
    """
    with conn.cursor() as cur:
        cur.execute(pk_sql, (schema,))
        pk_rows = cur.fetchall()

    constraints_by_table: dict[str, list[TableConstraint]] = {}
    pks_by_table: dict[str, list[str]] = {}
    for r in pk_rows:
        pks_by_table.setdefault(r["table_name"], []).append(r["column_name"])

    for tname, pcols in pks_by_table.items():
        constraints_by_table.setdefault(tname, []).append(
            TableConstraint(
                name=f"pk_{tname}",
                type="primary_key",
                columns=sorted(pcols),
            )
        )

    idx_sql = """
        SELECT
            t.relname AS table_name,
            i.relname AS index_name,
            ix.indisunique AS is_unique,
            ARRAY(
                SELECT pg_get_indexdef(ix.indexrelid, k + 1, true)
                FROM generate_subscripts(ix.indkey, 1) as k
                ORDER BY k
            ) AS column_names
        FROM pg_index ix
        JOIN pg_class t ON t.oid = ix.indrelid
        JOIN pg_class i ON i.oid = ix.indexrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = %s AND NOT ix.indisprimary
        ORDER BY t.relname, i.relname;
    """
    with conn.cursor() as cur:
        cur.execute(idx_sql, (schema,))
        idx_rows = cur.fetchall()

    indexes_by_table: dict[str, list[TableIndex]] = {}
    for r in idx_rows:
        tname = r["table_name"]
        idx_obj = TableIndex(
            name=r["index_name"],
            columns=list(r["column_names"]),
            unique=r["is_unique"],
            partial=False,
        )
        indexes_by_table.setdefault(tname, []).append(idx_obj)

    tables: list[TableMetadata] = []
    for tr in table_rows:
        tname = tr["relname"]
        rls_enabled = bool(tr.get("relrowsecurity", False))
        t_cols = cols_by_table.get(tname, [])
        t_constraints = constraints_by_table.get(tname, [])
        t_indexes = indexes_by_table.get(tname, [])
        tbl_dict = {
            "name": tname,
            "columns": [c.model_dump() for c in t_cols],
            "constraints": [k.model_dump() for k in t_constraints],
            "indexes": [i.model_dump() for i in t_indexes],
        }
        obj_fp = compute_sha256(tbl_dict)
        tables.append(
            TableMetadata(
                name=tname,
                row_level_security=rls_enabled,
                columns=t_cols,
                constraints=t_constraints,
                indexes=t_indexes,
                object_fingerprint=obj_fp,
            )
        )
    return tables, cols_by_table


def _query_pg_views(
    conn: psycopg.Connection[dict[str, Any]],
    schema: str,
    cols_by_table: dict[str, list[TableColumn]],
) -> list[ViewMetadata]:
    view_sql = """
        SELECT c.relname AS view_name, pg_get_viewdef(c.oid) AS definition
        FROM pg_class c
        JOIN pg_namespace n ON c.relnamespace = n.oid
        WHERE n.nspname = %s AND c.relkind = 'v'
        ORDER BY c.relname;
    """
    views: list[ViewMetadata] = []
    with conn.cursor() as cur:
        cur.execute(view_sql, (schema,))
        for vr in cur.fetchall():
            v_name = vr["view_name"]
            v_cols = cols_by_table.get(v_name, [])
            v_def = vr["definition"] or ""
            v_hash = hashlib.sha256(v_def.encode("utf-8")).hexdigest()
            v_dict = {
                "name": v_name,
                "columns": [c.model_dump() for c in v_cols],
                "source_hash": v_hash,
            }
            v_fp = compute_sha256(v_dict)
            views.append(ViewMetadata(name=v_name, columns=v_cols, object_fingerprint=v_fp))
    return views


def _query_pg_triggers(
    conn: psycopg.Connection[dict[str, Any]], schema: str
) -> list[TriggerMetadata]:
    trig_sql = """
        SELECT 
            t.tgname AS trigger_name,
            c.relname AS table_name,
            CASE 
                WHEN (t.tgtype::int & 2) = 2 THEN 'before'
                WHEN (t.tgtype::int & 64) = 64 THEN 'instead_of'
                ELSE 'after'
            END AS timing,
            ARRAY[
                CASE WHEN (t.tgtype::int & 4) = 4 THEN 'insert' ELSE NULL END,
                CASE WHEN (t.tgtype::int & 8) = 8 THEN 'delete' ELSE NULL END,
                CASE WHEN (t.tgtype::int & 16) = 16 THEN 'update' ELSE NULL END
            ] AS raw_events,
            pg_get_expr(t.tgqual, t.tgrelid) AS when_clause,
            pg_get_triggerdef(t.oid, true) AS trigger_def
        FROM pg_trigger t
        JOIN pg_class c ON t.tgrelid = c.oid
        JOIN pg_namespace n ON c.relnamespace = n.oid
        WHERE NOT t.tgisinternal
          AND n.nspname = %s
        ORDER BY c.relname, t.tgname;
    """
    triggers: list[TriggerMetadata] = []
    with conn.cursor() as cur:
        cur.execute(trig_sql, (schema,))
        for tr in cur.fetchall():
            tr_name = tr["trigger_name"]
            tbl_name = tr["table_name"]
            timing_val = tr["timing"]
            raw_ev = tr["raw_events"] or []
            ev_list: list[Literal["insert", "update", "delete"]] = [
                e for e in raw_ev if e in ("insert", "update", "delete")
            ]
            if not ev_list:
                ev_list = ["insert"]
            when_txt = tr["when_clause"]
            tr_def = tr["trigger_def"] or ""
            tr_hash = hashlib.sha256(tr_def.encode("utf-8")).hexdigest()
            tr_dict = {
                "name": tr_name,
                "table_name": tbl_name,
                "timing": timing_val,
                "events": ev_list,
                "when_clause": when_txt,
                "source_hash": tr_hash,
            }
            tr_fp = compute_sha256(tr_dict)
            triggers.append(
                TriggerMetadata(
                    name=tr_name,
                    table_name=tbl_name,
                    timing=timing_val,
                    events=ev_list,
                    when_clause=when_txt,
                    source_hash=tr_hash,
                    object_fingerprint=tr_fp,
                )
            )
    return triggers


def _query_pg_routines(
    conn: psycopg.Connection[dict[str, Any]], schema: str
) -> list[RoutineMetadata]:
    routine_sql = """
        SELECT 
            p.proname AS routine_name,
            CASE WHEN p.prokind = 'p' THEN 'procedure' ELSE 'function' END AS kind,
            l.lanname AS language,
            CASE 
                WHEN p.provolatile = 'i' THEN 'immutable'
                WHEN p.provolatile = 's' THEN 'stable'
                ELSE 'volatile'
            END AS volatility,
            p.prosecdef AS security_definer,
            pg_get_functiondef(p.oid) AS routine_def
        FROM pg_proc p
        JOIN pg_namespace n ON p.pronamespace = n.oid
        JOIN pg_language l ON p.prolang = l.oid
        WHERE n.nspname = %s
          AND p.prokind IN ('f', 'p')
        ORDER BY p.proname;
    """
    routines: list[RoutineMetadata] = []
    with conn.cursor() as cur:
        cur.execute(routine_sql, (schema,))
        for rr in cur.fetchall():
            r_name = rr["routine_name"]
            r_kind = rr["kind"]
            r_lang = rr["language"]
            r_vol = rr["volatility"]
            r_secdef = bool(rr["security_definer"])
            r_def = rr["routine_def"] or ""
            r_hash = hashlib.sha256(r_def.encode("utf-8")).hexdigest()
            r_dict = {
                "name": r_name,
                "kind": r_kind,
                "language": r_lang,
                "compile_status": "valid",
                "volatility": r_vol,
                "security_definer": r_secdef,
                "source_hash": r_hash,
            }
            r_fp = compute_sha256(r_dict)
            routines.append(
                RoutineMetadata(
                    name=r_name,
                    kind=r_kind,
                    language=r_lang,
                    compile_status="valid",
                    volatility=r_vol,
                    security_definer=r_secdef,
                    source_hash=r_hash,
                    object_fingerprint=r_fp,
                )
            )
    return routines


def _query_pg_sequences(
    conn: psycopg.Connection[dict[str, Any]], schema: str
) -> list[SequenceMetadata]:
    seq_sql = """
        SELECT 
            sequencename,
            data_type,
            start_value,
            min_value,
            max_value,
            increment_by
        FROM pg_sequences
        WHERE schemaname = %s
        ORDER BY sequencename;
    """
    sequences: list[SequenceMetadata] = []
    with conn.cursor() as cur:
        cur.execute(seq_sql, (schema,))
        for sr in cur.fetchall():
            s_name = sr["sequencename"]
            s_dtype = sr["data_type"] or "bigint"
            s_start = int(sr["start_value"]) if sr["start_value"] is not None else 1
            s_inc = int(sr["increment_by"]) if sr["increment_by"] is not None else 1
            s_min = int(sr["min_value"]) if sr["min_value"] is not None else None
            s_max = int(sr["max_value"]) if sr["max_value"] is not None else None
            s_dict = {
                "name": s_name,
                "schema_name": schema,
                "data_type": s_dtype,
                "start_value": s_start,
                "increment_by": s_inc,
                "min_value": s_min,
                "max_value": s_max,
            }
            s_fp = compute_sha256(s_dict)
            sequences.append(
                SequenceMetadata(
                    name=s_name,
                    schema_name=schema,
                    data_type=s_dtype,
                    start_value=s_start,
                    increment_by=s_inc,
                    min_value=s_min,
                    max_value=s_max,
                    object_fingerprint=s_fp,
                )
            )
    return sequences


def _query_pg_types(conn: psycopg.Connection[dict[str, Any]], schema: str) -> list[TypeMetadata]:
    type_sql = """
        SELECT 
            t.typname AS type_name,
            CASE 
                WHEN t.typtype = 'e' THEN 'enum'
                WHEN t.typtype = 'd' THEN 'domain'
                WHEN t.typtype = 'c' THEN 'composite'
                ELSE 'base'
            END AS kind,
            format_type(t.typbasetype, t.typtypmod) AS base_type,
            ARRAY(
                SELECT e.enumlabel
                FROM pg_enum e
                WHERE e.enumtypid = t.oid
                ORDER BY e.enumsortorder
            ) AS enum_values
        FROM pg_type t
        JOIN pg_namespace n ON t.typnamespace = n.oid
        LEFT JOIN pg_class c ON t.typrelid = c.oid
        WHERE n.nspname = %s
          AND (t.typtype IN ('e', 'd') OR (t.typtype = 'c' AND c.relkind = 'c'))
        ORDER BY t.typname;
    """
    types: list[TypeMetadata] = []
    with conn.cursor() as cur:
        cur.execute(type_sql, (schema,))
        for tr in cur.fetchall():
            t_name = tr["type_name"]
            t_kind = tr["kind"]
            t_base = tr["base_type"] if tr["base_type"] != "-" else None
            t_vals = [str(x) for x in (tr["enum_values"] or [])]
            t_dict = {
                "name": t_name,
                "schema_name": schema,
                "kind": t_kind,
                "base_type": t_base,
                "values": t_vals,
            }
            t_fp = compute_sha256(t_dict)
            types.append(
                TypeMetadata(
                    name=t_name,
                    schema_name=schema,
                    kind=t_kind,
                    base_type=t_base,
                    values=t_vals,
                    object_fingerprint=t_fp,
                )
            )
    return types


def _query_pg_materialized_views(
    conn: psycopg.Connection[dict[str, Any]],
    schema: str,
    cols_by_table: dict[str, list[TableColumn]],
) -> list[MaterializedViewMetadata]:
    mv_sql = """
        SELECT 
            c.relname AS mv_name,
            c.relispopulated AS populated,
            pg_get_viewdef(c.oid) AS definition
        FROM pg_class c
        JOIN pg_namespace n ON c.relnamespace = n.oid
        WHERE n.nspname = %s AND c.relkind = 'm'
        ORDER BY c.relname;
    """
    materialized_views: list[MaterializedViewMetadata] = []
    with conn.cursor() as cur:
        cur.execute(mv_sql, (schema,))
        for mr in cur.fetchall():
            mv_name = mr["mv_name"]
            mv_pop = bool(mr["populated"])
            mv_def = mr["definition"] or ""
            mv_hash = hashlib.sha256(mv_def.encode("utf-8")).hexdigest()
            mv_cols = cols_by_table.get(mv_name, [])
            mv_dict = {
                "name": mv_name,
                "schema_name": schema,
                "columns": [c.model_dump() for c in mv_cols],
                "populated": mv_pop,
                "source_hash": mv_hash,
            }
            mv_fp = compute_sha256(mv_dict)
            materialized_views.append(
                MaterializedViewMetadata(
                    name=mv_name,
                    schema_name=schema,
                    columns=mv_cols,
                    populated=mv_pop,
                    source_hash=mv_hash,
                    object_fingerprint=mv_fp,
                )
            )
    return materialized_views
