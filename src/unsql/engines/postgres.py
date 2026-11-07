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
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    VerificationResult,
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
        """Extract complete schema snapshot and compute canonical fingerprint (D-75, D-95)."""
        if self._conn is None:
            raise EngineError("Not connected", error_code=ErrorCode.ENGINE_CONNECT_FAILED)

        schema = self.context.schema_name or "public"
        capture_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        # 1. Query tables and RLS flags (D-95)
        table_sql = """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON c.relnamespace = n.oid
            WHERE n.nspname = %s AND c.relkind IN ('r', 'p')
            ORDER BY c.relname;
        """
        with self._conn.cursor() as cur:
            cur.execute(table_sql, (schema,))
            table_rows = cur.fetchall()

        # 2. Query columns
        col_sql = """
            SELECT 
                table_name, column_name, ordinal_position,
                is_nullable, data_type, column_default
            FROM information_schema.columns
            WHERE table_schema = %s
            ORDER BY table_name, ordinal_position;
        """
        with self._conn.cursor() as cur:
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

        # 3. Query primary keys
        pk_sql = """
            SELECT tc.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
              AND tc.table_schema = kcu.table_schema
            WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s;
        """
        with self._conn.cursor() as cur:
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

        # 4. Query indexes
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
        with self._conn.cursor() as cur:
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

        schema_dict = {
            "connection_id": self.context.connection_id,
            "schema_name": schema,
            "tables": [
                {"name": t.name, "object_fingerprint": t.object_fingerprint}
                for t in sorted(tables, key=lambda x: x.name)
            ],
            "views": [],
            "triggers": [],
            "routines": [],
        }
        schema_fp = compute_sha256(schema_dict)

        return SchemaSnapshot(
            schema_version="1.0",
            connection_id=self.context.connection_id,
            capture_time=capture_time,
            schema_fingerprint=schema_fp,
            tables=tables,
            views=[],
            triggers=[],
            routines=[],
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
            exec_sql = _NAMED_PARAM_PATTERN.sub(r"%(\1)s", sql)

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
