"""Snowflake dialect sandbox (STATIC mode, not a live database adapter).

Provides dialect linting and a local SQLite-backed sandbox. Results from this
sandbox do not establish live Snowflake behavior.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Literal

import sqlglot
from sqlglot import exp

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    ExecutionResult,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableIndex,
    TableMetadata,
    VerificationResult,
    ViewMetadata,
)
from unsql.domain.errors import (
    EngineError,
    ErrorCode,
    PolicyError,
    ValidationError,
)
from unsql.domain.ids import ConnectionID, StepID
from unsql.domain.tickets import ExecutionTicket
from unsql.engines.base import EngineAdapter, EngineHealth
from unsql.engines.capabilities import SNOWFLAKE_CAPABILITIES
from unsql.engines.execution import ExecutionLimits
from unsql.engines.introspection import compute_sha256

logger = logging.getLogger(__name__)

_SANDBOX_CAPABILITIES = SNOWFLAKE_CAPABILITIES.model_copy(update={
    "supported_languages": ["sql"],
    "explain_supported": False,
    "explain_formats": [],
    "is_managed_service": False,
})

# Dialect Leak Linter Rules for Snowflake (Prompt Section 7)
DIALECT_LEAK_PATTERNS = [
    (re.compile(r"\bROWNUM\b", re.I), "ROWNUM (Oracle syntax; Snowflake uses ROW_NUMBER() or LIMIT)"),
    (re.compile(r"\bAUTO_INCREMENT\b", re.I), "AUTO_INCREMENT (MySQL syntax; Snowflake uses AUTOINCREMENT or IDENTITY)"),
    (re.compile(r"\bSERIAL\b", re.I), "SERIAL pseudo-type (PostgreSQL syntax)"),
    (re.compile(r"`[^`]+`"), "Backtick identifiers (MySQL syntax; Snowflake uses double quotes)"),
    (re.compile(r"\[[^\]]+\]"), "Bracket identifiers (T-SQL syntax; Snowflake uses double quotes)"),
    (re.compile(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?TRIGGER\b", re.I), "CREATE TRIGGER (Snowflake does not support triggers; use Streams and Tasks)"),
    (re.compile(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b", re.I), "CREATE INDEX (Snowflake does not have indexes; uses micro-partitions and clustering keys)"),
    (re.compile(r"\bLANGUAGE\s+(?:plpgsql|tsql|plsql)\b", re.I), "Foreign procedural language (Snowflake uses SQL, JavaScript, Python, Java, Scala)"),
    (re.compile(r"\bGO\b", re.I), "GO batch separator (T-SQL syntax)"),
    (re.compile(r"\bDELIMITER\b", re.I), "DELIMITER keyword (MySQL client syntax)"),
    (re.compile(r"\bRETURNING\b", re.I), "RETURNING clause (PostgreSQL/Oracle syntax)"),
    (re.compile(r"\bON\s+CONFLICT\b", re.I), "ON CONFLICT (PostgreSQL syntax; Snowflake uses MERGE)"),
    (re.compile(r"\bON\s+DUPLICATE\s+KEY\b", re.I), "ON DUPLICATE KEY (MySQL syntax; Snowflake uses MERGE)"),
    (re.compile(r"\bWITH\s+RECURSIVE\b[^\n;]+\bCYCLE\b", re.I | re.DOTALL), "WITH RECURSIVE CYCLE clause (not supported in Snowflake)"),
    (re.compile(r"\bISNULL\s*\(", re.I), "ISNULL function (T-SQL syntax; Snowflake uses NVL, COALESCE, or IFNULL)"),
    (re.compile(r"\bIIf\s*\(", re.I), "IIf function (Access/T-SQL syntax; Snowflake uses IFF or CASE WHEN)"),
    (re.compile(r"\bGETDATE\s*\(\)", re.I), "GETDATE() (T-SQL syntax; Snowflake uses CURRENT_TIMESTAMP or SYSDATE)"),
    (re.compile(r"\bFOR\s+UPDATE\b", re.I), "FOR UPDATE row locks (not supported in Snowflake)"),
    (re.compile(r"\bLOCK\s+TABLE\b", re.I), "LOCK TABLE (not supported in Snowflake)"),
    (re.compile(r"\bPRAGMA\b", re.I), "PRAGMA directive (SQLite syntax)"),
]


def lint_sql_for_dialect_leaks(sql: str) -> list[str]:
    """Run dialect-leak linter on SQL to detect forbidden cross-engine constructs."""
    hits = []
    for pattern, desc in DIALECT_LEAK_PATTERNS:
        if pattern.search(sql):
            hits.append(desc)
    return hits


def _make_result(
    step_id: str | None,
    status: str,
    rows: list[dict[str, Any]] | None = None,
    columns: list[str] | None = None,
    rows_affected: int = 0,
    execution_time_ms: float = 0.0,
    error_code: str | None = None,
    error_message: str | None = None,
    transaction_outcome: Literal[
        "committed", "rolled_back", "non_transactional", "outcome_unknown"
    ] | None = None,
) -> ExecutionResult:
    sid = step_id if step_id and step_id.startswith("stp_") else str(StepID.generate())
    r = rows or []
    c = columns or ([] if not r else list(r[0].keys()))
    ok = status == "ok"
    return ExecutionResult(
        step_id=sid,
        status="ok" if ok else "error",
        rows_affected=rows_affected if rows_affected >= 0 else len(r),
        columns=c,
        rows=r,
        truncated=False,
        execution_time_ms=max(0.0, execution_time_ms),
        transaction_outcome=transaction_outcome or ("committed" if ok else "rolled_back"),
        cancellation_state="not_cancelled",
        verification_result=VerificationResult(passed=ok, details="ok" if ok else (error_message or "error")),
        error_code=error_code,
        error_message=error_message,
    )


class SnowflakeEngineAdapter(EngineAdapter):
    """Snowflake Engine Adapter operating in STATIC mode with local SQLite surrogate."""

    def __init__(
        self,
        context: ConnectionContext,
        *,
        enforce_tickets: bool = False,
    ) -> None:
        super().__init__(context, _SANDBOX_CAPABILITIES, enforce_tickets=enforce_tickets)
        self._surrogate_conn: sqlite3.Connection | None = None
        self._in_transaction: bool = False
        self._read_only_transaction: bool = False
        self._baseline_schema_ddl: dict[str, str] = {}

    @property
    def raw_connection(self) -> sqlite3.Connection | None:
        """Access underlying surrogate connection handle for tests."""
        return self._surrogate_conn

    def connect(self) -> None:
        """Initialize in-memory surrogate SQLite database seeded with Snowflake schema."""
        if self._surrogate_conn is not None:
            return

        self._surrogate_conn = sqlite3.connect(":memory:")
        self._surrogate_conn.row_factory = sqlite3.Row
        self._init_surrogate_schema()

    def disconnect(self) -> None:
        """Close surrogate connection."""
        if self._surrogate_conn is not None:
            try:
                self._surrogate_conn.close()
            except Exception:
                pass
            finally:
                self._surrogate_conn = None
        self._in_transaction = False
        self._read_only_transaction = False
        self._baseline_schema_ddl.clear()

    def is_connected(self) -> bool:
        """Check connection responsiveness."""
        if self._surrogate_conn is None:
            return False
        try:
            cur = self._surrogate_conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.close()
            return True
        except Exception:
            return False

    def _require_sandbox(self) -> sqlite3.Connection:
        if self._surrogate_conn is None:
            self.connect()
        if self._surrogate_conn is None or not self.is_connected():
            raise EngineError(
                "Snowflake sandbox connection is unavailable.",
                error_code=ErrorCode.ENGINE_CONNECT_FAILED,
            )
        return self._surrogate_conn

    def health_check(self) -> EngineHealth:
        """Return engine health."""
        t0 = time.perf_counter()
        try:
            self._require_sandbox()
            ok = True
        except (EngineError, sqlite3.Error):
            ok = False

        latency = (time.perf_counter() - t0) * 1000.0
        return EngineHealth(
            ok=ok,
            latency_ms=round(latency, 2),
            message="ok (STATIC mode surrogate)" if ok else "unavailable (STATIC mode surrogate)",
            server_version="simulated",
        )

    def _init_surrogate_schema(self) -> None:
        """Seed surrogate SQLite database with shared stress schema + products.tags extension."""
        if self._surrogate_conn is None:
            return

        cur = self._surrogate_conn.cursor()
        cur.executescript("""
            DROP TABLE IF EXISTS order_items;
            DROP TABLE IF EXISTS orders_clone;
            DROP TABLE IF EXISTS orders;
            DROP TABLE IF EXISTS products;
            DROP TABLE IF EXISTS customers;
            DROP TABLE IF EXISTS employees;
            DROP TABLE IF EXISTS departments;
            DROP TABLE IF EXISTS audit_log;

            CREATE TABLE departments (
                dept_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT NOT NULL,
                budget REAL,
                parent_dept_id INTEGER
            );
            CREATE TABLE employees (
                emp_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT NOT NULL,
                dept_id INTEGER,
                manager_id INTEGER,
                salary REAL,
                hire_date TEXT,
                status TEXT
            );
            CREATE TABLE customers (
                cust_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT,
                email TEXT,
                country TEXT,
                created_at TEXT
            );
            CREATE TABLE products (
                prod_id INTEGER NOT NULL PRIMARY KEY,
                name TEXT,
                category TEXT,
                price REAL,
                stock INTEGER,
                tags TEXT
            );
            CREATE TABLE orders (
                order_id INTEGER NOT NULL PRIMARY KEY,
                cust_id INTEGER,
                order_date TEXT,
                status TEXT,
                total REAL
            );
            CREATE TABLE order_items (
                item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                prod_id INTEGER,
                qty INTEGER,
                unit_price REAL
            );
            CREATE TABLE audit_log (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                table_name TEXT,
                action TEXT,
                old_value TEXT,
                new_value TEXT,
                changed_at TEXT
            );
        """)
        self._seed_surrogate_data(cur)
        self._surrogate_conn.commit()
        cur.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
        self._baseline_schema_ddl = {name.upper(): ddl for name, ddl in cur.fetchall() if ddl}
        cur.close()

    def _seed_surrogate_data(self, cur: sqlite3.Cursor) -> None:
        """Populate surrogate with deterministic stress dataset."""
        # Departments
        depts = [
            (1, "Executive", 500000.0, None),
            (2, "Engineering", 1200000.0, 1),
            (3, "Platform", 450000.0, 2),
            (4, "Product", 300000.0, 2),
            (5, "Sales", 800000.0, 1),
            (6, "Enterprise Sales", 400000.0, 5),
            (7, "Inside Sales", 250000.0, 5),
            (8, "Marketing", 350000.0, 1),
            (9, "Finance", 200000.0, 1),
            (10, "HR", 180000.0, 1),
            (11, "Support", 220000.0, 1),
            (12, "Empty Dept", 50000.0, 1),  # No employees
        ]
        cur.executemany("INSERT INTO departments VALUES (?, ?, ?, ?)", depts)

        # Employees
        emps = [
            (1, "Alice CEO", 1, 1, 250000.0, "2018-01-15", "active"),  # Self-managed cycle
            (2, "Bob VP Eng", 2, 1, 180000.0, "2018-06-01", "active"),
            (3, "Charlie Platform Lead", 3, 2, 150000.0, "2019-03-10", "active"),
            (4, "Diana Dev", 3, 3, 140000.0, "2020-02-01", "active"),
            (5, "Ethan Dev", 3, 3, 140000.0, "2021-05-18", "active"),  # Tied salary
            (6, "George Sales Dir", 5, 1, 190000.0, "2019-07-01", "active"),
            (7, "Hannah AE", 6, 6, 110000.0, "2021-08-01", "active"),
            (8, "Ian AE", 6, 6, 110000.0, "2021-09-15", "active"),
            (9, "Julia SDR", 7, 6, 65000.0, "2023-01-10", "active"),
            (10, "Kevin CFO", 9, 1, 240000.0, "2018-04-01", "active"),
        ]
        cur.executemany("INSERT INTO employees VALUES (?, ?, ?, ?, ?, ?, ?)", emps)

        # Customers
        custs = [
            (1, "Acme Corp", "orders@acme.com", "USA", "2023-01-10 10:00:00"),
            (2, "Beta LLC", "info@beta.com", "USA", "2023-02-15 11:00:00"),
            (3, "Gamma Inc", "contact@gamma.com", "UK", "2023-03-20 09:30:00"),
            (4, "Delta Ltd", "hello@delta.co.uk", "UK", "2023-04-05 14:15:00"),
            (5, "Epsilon GmbH", "e@epsilon.de", "Germany", "2023-05-12 16:45:00"),
            (6, "Zeta Co", "ops@zeta.jp", "Japan", "2023-06-18 08:20:00"),
        ]
        cur.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?)", custs)

        # Products with comma-separated tags (SN-4 fixture extension)
        prods = [
            (1, "ThinkPad Pro", "Electronics", 1299.99, 45, "laptop, computer, portable, tech"),
            (2, "UltraBook Air", "Electronics", 999.99, 12, "laptop, ultra, portable"),
            (3, "4K Monitor 27in", "Electronics", 349.50, 30, "display, screen, monitor, 4k"),
            (4, "Wireless Mouse", "Electronics", 29.99, 150, "accessory, wireless, mouse, tech"),
            (5, "Mechanical Keyboard", "Electronics", 89.99, 20, "keyboard, accessory, gaming, tech"),
            (6, "Python Guide", "Books", 49.99, 80, "book, educational, programming, python"),
            (7, "SQL Architecture", "Books", 59.99, 50, "book, educational, database, sql"),
            (8, "Ergonomic Chair", "Furniture", 299.00, 15, "furniture, chair, ergonomic, office"),
            (9, "Desk Bamboo", "Furniture", 499.00, 8, "furniture, desk, office"),
            (10, "Untagged Product", "Electronics", 19.99, 100, None),
        ]
        cur.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", prods)

        # Orders with deliberate cancelled status and case variants (cancelled, CANCELLED)
        # Cust 1: latest order is completed
        # Cust 2: latest order is CANCELLED (tied date, higher order_id)
        # Cust 3: only order is cancelled
        # Cust 4: latest order is completed, earlier was cancelled
        # Cust 5: latest order is CANCELLED
        orders = [
            (1, 1, "2024-01-10", "completed", 1649.49),
            (2, 1, "2024-02-14", "completed", 349.50),
            (3, 2, "2024-01-20", "completed", 1000.00),
            (4, 2, "2024-02-28", "CANCELLED", 1349.98),  # Latest for cust 2: CANCELLED
            (5, 3, "2024-02-01", "cancelled", 499.00),   # Latest for cust 3: cancelled
            (6, 4, "2023-11-15", "cancelled", 200.00),
            (7, 4, "2024-01-05", "completed", 500.00),   # Latest for cust 4: completed!
            (8, 5, "2024-02-20", "CANCELLED", 850.00),  # Latest for cust 5: CANCELLED
            (9, 6, "2024-01-15", "completed", 300.00),
        ]
        cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders)

        # Order Items
        items = [
            (1, 1, 1, 1, 1299.99),
            (2, 1, 3, 1, 349.50),
            (3, 2, 3, 1, 349.50),
            (4, 3, 2, 1, 999.99),
            (5, 4, 1, 1, 1299.99),
            (6, 5, 8, 1, 299.00),
        ]
        cur.executemany("INSERT INTO order_items (item_id, order_id, prod_id, qty, unit_price) VALUES (?, ?, ?, ?, ?)", items)

    def introspect(self) -> SchemaSnapshot:
        """Return SchemaSnapshot representing Snowflake canonical uppercase schema."""
        table_defs = [
            ("DEPARTMENTS", [
                ("DEPT_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", False),
                ("BUDGET", "NUMBER(14,2)", True),
                ("PARENT_DEPT_ID", "NUMBER(38,0)", True),
            ]),
            ("EMPLOYEES", [
                ("EMP_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", False),
                ("DEPT_ID", "NUMBER(38,0)", True),
                ("MANAGER_ID", "NUMBER(38,0)", True),
                ("SALARY", "NUMBER(14,2)", True),
                ("HIRE_DATE", "DATE", True),
                ("STATUS", "VARCHAR(255)", True),
            ]),
            ("CUSTOMERS", [
                ("CUST_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", True),
                ("EMAIL", "VARCHAR(255)", True),
                ("COUNTRY", "VARCHAR(255)", True),
                ("CREATED_AT", "TIMESTAMP_NTZ", True),
            ]),
            ("PRODUCTS", [
                ("PROD_ID", "NUMBER(38,0)", False),
                ("NAME", "VARCHAR(255)", True),
                ("CATEGORY", "VARCHAR(255)", True),
                ("PRICE", "NUMBER(14,2)", True),
                ("STOCK", "NUMBER(38,0)", True),
                ("TAGS", "VARCHAR(255)", True),
            ]),
            ("ORDERS", [
                ("ORDER_ID", "NUMBER(38,0)", False),
                ("CUST_ID", "NUMBER(38,0)", True),
                ("ORDER_DATE", "DATE", True),
                ("STATUS", "VARCHAR(255)", True),
                ("TOTAL", "NUMBER(14,2)", True),
            ]),
            ("ORDER_ITEMS", [
                ("ITEM_ID", "NUMBER(38,0)", False),
                ("ORDER_ID", "NUMBER(38,0)", True),
                ("PROD_ID", "NUMBER(38,0)", True),
                ("QTY", "NUMBER(38,0)", True),
                ("UNIT_PRICE", "NUMBER(14,2)", True),
            ]),
            ("AUDIT_LOG", [
                ("LOG_ID", "NUMBER(38,0)", False),
                ("TABLE_NAME", "VARCHAR(255)", True),
                ("ACTION", "VARCHAR(255)", True),
                ("OLD_VALUE", "VARCHAR(255)", True),
                ("NEW_VALUE", "VARCHAR(255)", True),
                ("CHANGED_AT", "TIMESTAMP_NTZ", True),
            ]),
        ]

        conn = self._require_sandbox()
        known_types = {
            tname: {cname: ctype for cname, ctype, _nullable in cols}
            for tname, cols in table_defs
        }
        cur = conn.cursor()
        try:
            cur.execute(
                "SELECT name, type, sql FROM sqlite_master "
                "WHERE type IN ('table', 'view') AND substr(lower(name), 1, 7) != 'sqlite_' "
                "ORDER BY name"
            )
            objects = cur.fetchall()
            if len({name.upper() for name, _kind, _sql in objects}) != len(objects):
                raise EngineError(
                    "Snowflake sandbox schema contains ambiguous object names.",
                    error_code=ErrorCode.ANALYSIS_SCHEMA_DRIFT,
                )
            tables = []
            views = []
            for name, kind, source_ddl in objects:
                tname = name.upper()
                original_types = (
                    known_types.get(tname, {})
                    if source_ddl == self._baseline_schema_ddl.get(tname)
                    else {}
                )
                cur.execute(
                    'SELECT name, type, "notnull", pk, hidden FROM pragma_table_xinfo(?) ORDER BY cid',
                    (name,),
                )
                col_objs = [
                    TableColumn(
                        name=cname.upper(),
                        data_type=original_types.get(cname.upper(), ctype or "UNKNOWN"),
                        nullable=not bool(not_null or primary_key),
                        sensitive=False,
                    )
                    for cname, ctype, not_null, primary_key, hidden in cur.fetchall()
                    if hidden != 1
                ]
                obj_dict = {
                    "name": tname,
                    "columns": [c.model_dump() for c in col_objs],
                    "source_ddl": source_ddl,
                }
                obj_fp = compute_sha256(obj_dict)
                if kind == "view":
                    views.append(ViewMetadata(name=tname, columns=col_objs, object_fingerprint=obj_fp))
                    continue
                tables.append(
                    TableMetadata(
                        name=tname,
                        row_level_security=False,
                        columns=col_objs,
                        constraints=[],
                        indexes=[],
                        object_fingerprint=obj_fp,
                    )
                )
        except sqlite3.Error:
            raise EngineError(
                "Could not inspect the Snowflake sandbox schema. Check for invalid views.",
                error_code=ErrorCode.ANALYSIS_SCHEMA_DRIFT,
            ) from None
        finally:
            cur.close()
        conn_id = self.context.connection_id
        if not conn_id or not conn_id.startswith("con_"):
            conn_id = ConnectionID.generate().value

        routines = []

        schema_fp = compute_sha256({
            "database": self.context.database_name,
            "schema": self.context.schema_name or "PUBLIC",
            "tables": [t.model_dump() for t in tables],
            "views": [v.model_dump() for v in views],
            "routines": [r.model_dump() for r in routines],
        })

        return SchemaSnapshot(
            connection_id=conn_id,
            capture_time=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            schema_fingerprint=schema_fp,
            tables=tables,
            views=views,
            triggers=[],
            routines=routines,
        )

    def execute_unit(  # noqa: PLR0913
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
        """Execute single Snowflake statement in STATIC mode with surrogate validation."""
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
        effective_read_only = read_only or self.context.read_only or self._read_only_transaction
        if effective_read_only:
            try:
                statements = [
                    statement
                    for statement in sqlglot.parse(sql, read="snowflake")
                    if statement and not isinstance(statement, (exp.Comment, exp.Semicolon))
                ]
            except (sqlglot.errors.SqlglotError, ValueError):
                raise PolicyError(
                    "Only verified read statements are allowed in a read-only session.",
                    error_code=ErrorCode.POLICY_DENIED,
                ) from None
            if (
                len(statements) != 1
                or not isinstance(statements[0], exp.Query)
                or any(
                    statements[0].find_all(
                        exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create,
                        exp.Drop, exp.Alter, exp.Command, exp.Into,
                    )
                )
            ):
                raise PolicyError(
                    "Only verified read statements are allowed in a read-only session.",
                    error_code=ErrorCode.POLICY_DENIED,
                )
            conn = self._require_sandbox()
            was_query_only = bool(conn.execute("PRAGMA query_only").fetchone()[0])
            conn.execute("PRAGMA query_only = ON")
            try:
                return self._execute_simulation_safe(
                    sql, params, step_id=step_id, raise_on_error=raise_on_error
                )
            finally:
                if not was_query_only:
                    conn.execute("PRAGMA query_only = OFF")
        return self._execute_simulation_safe(
            sql, params, step_id=step_id, raise_on_error=raise_on_error
        )

    def _execute_simulation_safe(
        self,
        sql: str,
        params: Any,
        *,
        step_id: str | None,
        raise_on_error: bool,
    ) -> ExecutionResult:
        try:
            return self._execute_simulation(sql, params, step_id=step_id, raise_on_error=raise_on_error)
        except (sqlite3.Error, sqlglot.errors.SqlglotError):
            if not self._in_transaction and self._surrogate_conn is not None:
                self._surrogate_conn.rollback()
            message = "Snowflake sandbox could not execute the statement."
            if raise_on_error:
                raise EngineError(message, error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME) from None
            return _make_result(
                step_id=step_id,
                status="error",
                error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME,
                error_message=message,
                transaction_outcome="non_transactional" if self._in_transaction else "rolled_back",
            )

    def _execute_simulation(
        self,
        sql: str,
        params: Any,
        *,
        step_id: str | None,
        raise_on_error: bool,
    ) -> ExecutionResult:
        """Execute in the SQLite sandbox after the adapter boundary checks."""
        t0 = time.perf_counter()
        clean_sql = sql.strip().rstrip(";")

        # The simulator must never silently execute only the first part of a
        # multi-statement request. Semicolons inside Snowflake dollar-quoted
        # procedure bodies are part of one SQLGlot token.
        try:
            tokens = sqlglot.tokenize(clean_sql, read="snowflake")
        except sqlglot.errors.SqlglotError:
            if raise_on_error:
                raise ValidationError(
                    "Snowflake sandbox could not parse the statement.",
                    error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
                ) from None
            return _make_result(
                step_id=step_id,
                status="error",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
                error_message="Snowflake sandbox could not parse the statement.",
            )
        if any(token.token_type == sqlglot.tokens.TokenType.SEMICOLON for token in tokens[:-1]):
            if raise_on_error:
                raise ValidationError(
                    "Expected a single Snowflake statement.",
                    error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
                )
            return _make_result(
                step_id=step_id,
                status="error",
                error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
                error_message="Expected a single Snowflake statement.",
            )

        # 1. Dialect leak check
        leak_hits = lint_sql_for_dialect_leaks(clean_sql)
        if leak_hits:
            err_msg = f"Snowflake dialect-leak error: {'; '.join(leak_hits)}"
            if raise_on_error:
                raise ValidationError(err_msg, error_code=ErrorCode.ANALYSIS_UNPARSEABLE)
            return _make_result(
                step_id=step_id,
                status="error",
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
                error_message=err_msg,
            )

        # Do not fabricate routine results in the SQLite surrogate.
        first = tokens[0].text.upper() if tokens else ""
        header = 1
        while header < len(tokens) and tokens[header].text.upper() in {
            "OR", "REPLACE", "ALTER", "TEMP", "TEMPORARY", "SECURE"
        }:
            header += 1
        is_routine = (
            first in {"CREATE", "ALTER", "DROP"}
            and header < len(tokens)
            and tokens[header].text.upper() in {"PROCEDURE", "FUNCTION"}
        )
        if is_routine or first == "CALL":
            message = (
                "The Snowflake sandbox cannot execute stored routines; "
                "live Snowflake support is not yet available."
            )
            if raise_on_error:
                raise ValidationError(message, error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT)
            return _make_result(
                step_id=step_id,
                status="error",
                error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT,
                error_message=message,
                transaction_outcome="non_transactional" if self._in_transaction else "rolled_back",
            )

        # 2. Syntax parse check using sqlglot snowflake dialect
        try:
            expressions = [
                expression
                for expression in sqlglot.parse(clean_sql, read="snowflake", error_message_context=0)
                if expression and not isinstance(expression, (exp.Comment, exp.Semicolon))
            ]
        except Exception:
            err_msg = "Snowflake parse error. Check the SQL syntax and database dialect."
            if raise_on_error:
                raise ValidationError(err_msg, error_code=ErrorCode.ANALYSIS_UNPARSEABLE) from None
            return _make_result(
                step_id=step_id,
                status="error",
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
                error_message=err_msg,
            )

        if len(expressions) != 1:
            message = "Expected a single Snowflake statement."
            if raise_on_error:
                raise ValidationError(message, error_code=ErrorCode.VALIDATION_MULTI_STATEMENT)
            return _make_result(
                step_id=step_id,
                status="error",
                error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
                error_message=message,
            )
        if isinstance(expressions[0], exp.Create) and expressions[0].args.get("clone"):
            message = (
                "The Snowflake sandbox cannot faithfully clone objects; "
                "live Snowflake support is not yet available."
            )
            if raise_on_error:
                raise ValidationError(message, error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT)
            return _make_result(
                step_id=step_id,
                status="error",
                error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT,
                error_message=message,
                transaction_outcome="non_transactional" if self._in_transaction else "rolled_back",
            )
        if any(expressions[0].find_all(exp.Explode, exp.SplitToTable)):
            message = (
                "The Snowflake sandbox cannot faithfully evaluate table flattening; "
                "live Snowflake support is not yet available."
            )
            if raise_on_error:
                raise ValidationError(message, error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT)
            return _make_result(
                step_id=step_id,
                status="error",
                error_code=ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT,
                error_message=message,
                transaction_outcome="non_transactional" if self._in_transaction else "rolled_back",
            )

        if not self.is_connected():
            self.connect()

        # Snowflake DDL commits an active transaction before executing.
        # This remains a SQLite-backed sandbox, not a live verification.
        if self._in_transaction and tokens and tokens[0].token_type in {
            sqlglot.tokens.TokenType.CREATE,
            sqlglot.tokens.TokenType.ALTER,
            sqlglot.tokens.TokenType.DROP,
        }:
            self.commit()

        # Transpile supported statements to the SQLite surrogate.
        assert self._surrogate_conn is not None
        try:
            transpiled = expressions[0].sql(dialect="sqlite")
            cur = self._surrogate_conn.cursor()
            if params is not None:
                if isinstance(params, (list, tuple, dict)):
                    cur.execute(transpiled, params)
                else:
                    cur.execute(transpiled, [params])
            else:
                cur.execute(transpiled)
            raw_rows = cur.fetchall()
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, row)) for row in raw_rows]
            is_write = cur.description is None
            affected = max(cur.rowcount, 0) if is_write else len(rows)
            if is_write and not self._in_transaction:
                self._surrogate_conn.commit()
            return _make_result(
                step_id=step_id,
                status="ok",
                rows=rows,
                columns=cols,
                rows_affected=affected,
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                transaction_outcome=(
                    "non_transactional" if self._in_transaction or not is_write else "committed"
                ),
            )
        except Exception:
            err_msg = "Snowflake sandbox could not execute the statement."
            if not self._in_transaction and self._surrogate_conn is not None:
                self._surrogate_conn.rollback()
            if raise_on_error:
                raise EngineError(err_msg, error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME) from None
            return _make_result(
                step_id=step_id,
                status="error",
                execution_time_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME,
                error_message=err_msg,
                transaction_outcome="non_transactional" if self._in_transaction else "rolled_back",
            )

    def begin(self, *, read_only: bool = False, immediate: bool = False) -> None:
        """Start transaction."""
        if self._in_transaction:
            raise EngineError(
                "A Snowflake sandbox transaction is already active.",
                error_code=ErrorCode.INTERNAL_STATE_VIOLATION,
            )
        self._require_sandbox().execute("BEGIN")
        self._in_transaction = True
        self._read_only_transaction = read_only or self.context.read_only

    def commit(self) -> None:
        """Commit transaction."""
        if self._surrogate_conn is not None:
            self._surrogate_conn.commit()
        self._in_transaction = False
        self._read_only_transaction = False

    def rollback(self) -> None:
        """Rollback transaction."""
        if self._surrogate_conn is not None:
            self._surrogate_conn.rollback()
        self._in_transaction = False
        self._read_only_transaction = False

    def create_savepoint(self, name: str) -> None:
        """Fail closed: Snowflake does not support savepoints."""
        raise PolicyError(
            "Engine 'snowflake' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def rollback_savepoint(self, name: str) -> None:
        """Fail closed: Snowflake does not support savepoints."""
        raise PolicyError(
            "Engine 'snowflake' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def release_savepoint(self, name: str) -> None:
        """Fail closed: Snowflake does not support savepoints."""
        raise PolicyError(
            "Engine 'snowflake' does not support savepoints. Fail closed per INV-09.",
            error_code=ErrorCode.POLICY_DENIED,
        )

    def cancel(self) -> None:
        """Cancel execution."""
        if self._surrogate_conn is not None:
            self._surrogate_conn.interrupt()

    def normalize_error(self, exc: Exception) -> EngineError:
        """Map exception to EngineError."""
        return EngineError(
            message="Snowflake sandbox operation failed.",
            error_code=ErrorCode.ENGINE_UNKNOWN_OUTCOME,
        )
