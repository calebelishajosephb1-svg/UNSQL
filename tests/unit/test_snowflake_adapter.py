"""Unit tests for SnowflakeEngineAdapter in STATIC mode."""

from __future__ import annotations

import traceback

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import EngineError, ErrorCode, PolicyError, ValidationError
from unsql.domain.ids import ConnectionID
from unsql.domain.tickets import mint_execution_ticket
from unsql.engines.capabilities import SNOWFLAKE_CAPABILITIES
from unsql.engines.snowflake import SnowflakeEngineAdapter, lint_sql_for_dialect_leaks


@pytest.fixture
def snowflake_adapter() -> SnowflakeEngineAdapter:
    ctx = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="snowflake",
        server_version="8.0.0",
        database_name="snowflake://test_account/test_db",
        schema_name="PUBLIC",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=False,
            cancellation=True,
            preview_rollback_safe=False,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = SnowflakeEngineAdapter(ctx)
    adapter.connect()
    return adapter


def test_snowflake_capabilities():
    assert SNOWFLAKE_CAPABILITIES.engine_type == "snowflake"
    assert SNOWFLAKE_CAPABILITIES.transactions is True
    assert SNOWFLAKE_CAPABILITIES.savepoints is False
    assert SNOWFLAKE_CAPABILITIES.ddl_transactions is False
    assert SNOWFLAKE_CAPABILITIES.cancellation is True
    assert "sql" in SNOWFLAKE_CAPABILITIES.supported_languages
    assert SNOWFLAKE_CAPABILITIES.is_managed_service is True


def test_snowflake_sandbox_does_not_advertise_unimplemented_capabilities(snowflake_adapter):
    assert snowflake_adapter.capabilities.supported_languages == ["sql"]
    assert not snowflake_adapter.capabilities.explain_supported
    assert not snowflake_adapter.capabilities.is_managed_service


def test_snowflake_health_check(snowflake_adapter: SnowflakeEngineAdapter):
    health = snowflake_adapter.health_check()
    assert health.ok is True
    assert "STATIC mode" in health.message


def test_snowflake_health_reports_closed_sandbox_as_unavailable(snowflake_adapter):
    assert snowflake_adapter.raw_connection is not None
    snowflake_adapter.raw_connection.close()
    assert not snowflake_adapter.health_check().ok
    with pytest.raises(EngineError) as exc:
        snowflake_adapter.introspect()
    assert exc.value.error_code == ErrorCode.ENGINE_CONNECT_FAILED


def test_snowflake_simulator_enforces_single_use_execution_tickets(snowflake_adapter):
    adapter = SnowflakeEngineAdapter(snowflake_adapter.context, enforce_tickets=True)
    with pytest.raises(EngineError) as denied:
        adapter.execute_unit("SELECT 1")
    assert denied.value.error_code == ErrorCode.POLICY_DENIED
    assert adapter.raw_connection is None

    ticket = mint_execution_ticket(
        statement_fingerprint="a" * 64,
        parameter_digest="b" * 64,
        connection_id=adapter.context.connection_id,
    )
    try:
        result = adapter.execute_unit(
            "SELECT 1", ticket=ticket, statement_fingerprint="a" * 64, parameter_digest="b" * 64
        )
        assert result.status == "ok"
        with pytest.raises(EngineError) as replayed:
            adapter.execute_unit(
                "SELECT 1", ticket=ticket, statement_fingerprint="a" * 64,
                parameter_digest="b" * 64,
            )
        assert replayed.value.error_code == ErrorCode.POLICY_DENIED
    finally:
        adapter.disconnect()


@pytest.mark.parametrize("mode", ["request", "transaction", "connection"])
def test_snowflake_simulator_read_only_blocks_writes(snowflake_adapter, mode):
    adapter = snowflake_adapter
    if mode == "connection":
        adapter = SnowflakeEngineAdapter(adapter.context.model_copy(update={"read_only": True}))
        adapter.connect()
    if mode == "transaction":
        adapter.begin(read_only=True)
    try:
        assert adapter.raw_connection is not None
        before = adapter.raw_connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        with pytest.raises(PolicyError):
            adapter.execute_unit("DELETE FROM orders", read_only=mode == "request")
        assert adapter.raw_connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
        assert adapter.execute_unit("SELECT 1 AS value", read_only=mode == "request").status == "ok"
    finally:
        if mode == "transaction":
            adapter.rollback()
        if mode == "connection":
            adapter.disconnect()


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders",
    "CREATE TABLE scratch (id INTEGER)",
    "SELECT 1; DELETE FROM orders",
    "WITH changed AS (DELETE FROM orders) SELECT 1",
    "SELECT 1 INTO scratch",
    "CALL dept_salaries()",
    "CREATE OR REPLACE PROCEDURE dept_salaries() RETURNS VARCHAR LANGUAGE SQL "
    "AS $$ BEGIN RETURN 'x'; END; $$",
])
def test_snowflake_simulator_read_only_rejects_non_read_statements(snowflake_adapter, sql):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    with pytest.raises(PolicyError):
        snowflake_adapter.execute_unit(sql, read_only=True)
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
    assert raw.execute("SELECT name FROM sqlite_master WHERE name = 'scratch'").fetchone() is None


@pytest.mark.parametrize("sql", [
    "DROP TABLE orders; DELETE FROM customers",
    "DELETE FROM orders; SELECT 1",
    "CREATE PROCEDURE p() RETURNS VARCHAR LANGUAGE SQL AS $$ BEGIN RETURN 'ok'; END; $$; "
    "DELETE FROM orders",
])
def test_snowflake_simulator_rejects_stacked_statements_without_side_effects(snowflake_adapter, sql):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert result.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
    assert raw.execute("SELECT name FROM sqlite_master WHERE name='orders'").fetchone()
    assert not snowflake_adapter.introspect().routines


@pytest.mark.parametrize("sql", ["SELECT 1; -- note", "SELECT 1; /* note */"])
def test_snowflake_simulator_read_only_accepts_trailing_comments(snowflake_adapter, sql):
    assert snowflake_adapter.execute_unit(sql, read_only=True).status == "ok"


def test_snowflake_simulator_read_only_enforced_by_sqlite_for_functions(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]

    def write_from_function():
        raw.execute("DELETE FROM orders")
        return 1

    raw.create_function("synthetic_writer", 0, write_from_function)
    result = snowflake_adapter.execute_unit("SELECT synthetic_writer()", read_only=True)
    assert result.status == "error"
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
    assert raw.execute("PRAGMA query_only").fetchone()[0] == 0


def test_snowflake_simulator_cannot_replace_active_read_only_transaction(snowflake_adapter):
    snowflake_adapter.begin(read_only=True)
    try:
        with pytest.raises(EngineError) as exc:
            snowflake_adapter.begin(read_only=False)
        assert exc.value.error_code == ErrorCode.INTERNAL_STATE_VIOLATION
        with pytest.raises(PolicyError):
            snowflake_adapter.execute_unit("DELETE FROM orders")
    finally:
        snowflake_adapter.rollback()


def test_snowflake_simulator_rollback_restores_explicit_transaction(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    snowflake_adapter.begin()
    result = snowflake_adapter.execute_unit("DELETE FROM orders WHERE order_id = 1")
    assert result.status == "ok"
    assert result.transaction_outcome == "non_transactional"
    snowflake_adapter.rollback()
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before


def test_snowflake_simulator_autocommits_dml_outside_transaction(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    result = snowflake_adapter.execute_unit("DELETE FROM orders WHERE order_id = 1")
    assert result.status == "ok"
    assert result.transaction_outcome == "committed"
    assert not raw.in_transaction
    snowflake_adapter.rollback()
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before - 1


def test_snowflake_simulator_ddl_commits_prior_transaction(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    snowflake_adapter.begin()
    assert snowflake_adapter.execute_unit("DELETE FROM orders WHERE order_id = 1").status == "ok"
    assert snowflake_adapter.execute_unit("CREATE TABLE orders_copy (id INTEGER)").status == "ok"
    snowflake_adapter.rollback()
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before - 1
    assert raw.execute("SELECT name FROM sqlite_master WHERE name='orders_copy'").fetchone()


@pytest.mark.parametrize("sql", [
    "CREATE TABLE orders_copy CLONE orders",
    "CREATE TABLE orders_copy CLONE orders AT (OFFSET => -1)",
])
def test_snowflake_sandbox_rejects_clone_without_fabricating_a_copy(snowflake_adapter, sql):
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert result.error_code == ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT
    assert "ORDERS_COPY" not in {table.name for table in snowflake_adapter.introspect().tables}


def test_snowflake_sandbox_does_not_drop_delete_using_clause(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    result = snowflake_adapter.execute_unit(
        "DELETE FROM orders USING customers WHERE orders.cust_id = customers.cust_id"
    )
    assert result.status == "error"
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before


def test_snowflake_sandbox_honors_drop_if_exists(snowflake_adapter):
    assert snowflake_adapter.execute_unit("DROP TABLE missing_table").status == "error"
    assert snowflake_adapter.execute_unit("DROP TABLE IF EXISTS missing_table").status == "ok"


def test_snowflake_simulator_bound_delete_can_be_rolled_back(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    snowflake_adapter.begin()
    result = snowflake_adapter.execute_unit("DELETE FROM orders WHERE order_id = :id", {"id": 1})
    assert result.status == "ok"
    assert result.rows_affected == 1
    snowflake_adapter.rollback()
    assert raw.execute("SELECT COUNT(*) FROM orders WHERE order_id=1").fetchone()[0] == 1


def test_snowflake_simulator_bound_update_autocommits(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    result = snowflake_adapter.execute_unit(
        "UPDATE orders SET status = :status WHERE order_id = :id", {"status": "test", "id": 1}
    )
    assert result.status == "ok"
    assert result.rows_affected == 1
    assert not raw.in_transaction
    snowflake_adapter.rollback()
    assert raw.execute("SELECT status FROM orders WHERE order_id=1").fetchone()[0] == "test"


def test_snowflake_introspection(snowflake_adapter: SnowflakeEngineAdapter):
    snap = snowflake_adapter.introspect()
    table_names = {t.name for t in snap.tables}
    assert "DEPARTMENTS" in table_names
    assert "EMPLOYEES" in table_names
    assert "CUSTOMERS" in table_names
    assert "PRODUCTS" in table_names
    assert "ORDERS" in table_names
    assert "ORDER_ITEMS" in table_names
    assert "AUDIT_LOG" in table_names

    # Check products.tags fixture extension
    products_tbl = next(t for t in snap.tables if t.name == "PRODUCTS")
    col_names = {c.name for c in products_tbl.columns}
    assert "TAGS" in col_names


def test_snowflake_sandbox_schema_reflects_created_and_dropped_objects(snowflake_adapter):
    before = snowflake_adapter.introspect()
    assert snowflake_adapter.execute_unit('CREATE TABLE "extra table" ("some column" INTEGER)').status == "ok"
    assert snowflake_adapter.execute_unit("CREATE TABLE sqliteXrecords (id INTEGER)").status == "ok"
    assert snowflake_adapter.execute_unit("CREATE VIEW recent_orders AS SELECT order_id FROM orders").status == "ok"
    after = snowflake_adapter.introspect()
    by_name = {table.name: table for table in after.tables}
    assert "EXTRA TABLE" in by_name
    assert by_name["EXTRA TABLE"].columns[0].name == "SOME COLUMN"
    assert "SQLITEXRECORDS" in by_name
    assert "RECENT_ORDERS" in {view.name for view in after.views}
    assert after.schema_fingerprint != before.schema_fingerprint

    assert snowflake_adapter.execute_unit("DROP VIEW recent_orders").status == "ok"
    assert snowflake_adapter.execute_unit("DROP TABLE orders").status == "ok"
    assert "ORDERS" not in {table.name for table in snowflake_adapter.introspect().tables}


def test_snowflake_sandbox_invalid_view_fails_schema_capture_closed(snowflake_adapter):
    assert snowflake_adapter.execute_unit("CREATE VIEW invalid_view AS SELECT id FROM missing").status == "ok"
    with pytest.raises(EngineError) as exc:
        snowflake_adapter.introspect()
    assert exc.value.error_code == ErrorCode.ANALYSIS_SCHEMA_DRIFT


def test_snowflake_sandbox_ambiguous_uppercase_names_fail_schema_capture_closed(snowflake_adapter):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    raw.execute('CREATE TABLE "ß" (id INTEGER)')
    raw.execute('CREATE TABLE "SS" (id INTEGER)')
    with pytest.raises(EngineError) as exc:
        snowflake_adapter.introspect()
    assert exc.value.error_code == ErrorCode.ANALYSIS_SCHEMA_DRIFT


@pytest.mark.parametrize("sql", [
    "CREATE PROCEDURE simple() RETURNS VARCHAR LANGUAGE SQL AS $$ BEGIN RETURN 'ok'; END; $$",
    "CREATE OR REPLACE TEMP SECURE PROCEDURE simple() RETURNS VARCHAR LANGUAGE SQL "
    "AS $$ BEGIN RETURN 'ok'; END; $$",
    "CALL simple()",
    "DROP PROCEDURE simple()",
    "CREATE FUNCTION f() RETURNS INTEGER AS $$ SELECT 1 $$",
])
def test_snowflake_sandbox_does_not_fabricate_procedure_results(snowflake_adapter, sql):
    before = snowflake_adapter.introspect()
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert result.error_code == ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT
    after = snowflake_adapter.introspect()
    assert not after.routines
    assert after.schema_fingerprint == before.schema_fingerprint
    snowflake_adapter.disconnect()
    snowflake_adapter.connect()
    assert not snowflake_adapter.introspect().routines


@pytest.mark.parametrize("sql", [
    "CREATE PROCEDURE p() RETURNS VARCHAR LANGUAGE SQL AS $$ BEGIN RETURN 'x'; END; $$",
    "CREATE TABLE orders_copy CLONE orders",
    "SELECT * FROM TABLE(SPLIT_TO_TABLE('a,b', ','))",
])
def test_unsupported_snowflake_sandbox_operations_do_not_commit_pending_work(
    snowflake_adapter, sql
):
    raw = snowflake_adapter.raw_connection
    assert raw is not None
    before = raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    snowflake_adapter.begin()
    assert snowflake_adapter.execute_unit("DELETE FROM orders WHERE order_id = 1").status == "ok"
    assert snowflake_adapter.execute_unit(sql).status == "error"
    snowflake_adapter.rollback()
    assert raw.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before


def test_snowflake_sandbox_does_not_fabricate_results_for_flatten_text(snowflake_adapter):
    result = snowflake_adapter.execute_unit("SELECT 'flatten' AS value")
    assert result.status == "ok"
    assert result.rows == [{"value": "flatten"}]


@pytest.mark.parametrize("sql", [
    "SELECT f.value FROM TABLE(FLATTEN(INPUT => ARRAY_CONSTRUCT(1,2))) f",
    "SELECT * FROM TABLE(SPLIT_TO_TABLE('a,b', ','))",
])
def test_snowflake_sandbox_rejects_unverified_table_flattening(snowflake_adapter, sql):
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert result.error_code == ErrorCode.ANALYSIS_UNSUPPORTED_CONSTRUCT


def test_snowflake_dialect_leak_linter():
    # Valid Snowflake syntax must not produce hits
    assert len(lint_sql_for_dialect_leaks("SELECT * FROM orders QUALIFY ROW_NUMBER() OVER (...) = 1")) == 0
    assert len(lint_sql_for_dialect_leaks("SELECT p.name, f.value::string FROM products p, LATERAL FLATTEN(input => SPLIT(p.tags, ',')) f")) == 0
    assert len(lint_sql_for_dialect_leaks("SELECT COALESCE(total, 0), NVL(status, 'unknown'), CURRENT_TIMESTAMP")) == 0

    # Forbidden constructs must produce hits
    assert any("ROWNUM" in h for h in lint_sql_for_dialect_leaks("SELECT * FROM orders WHERE ROWNUM <= 5"))
    assert any("CREATE TRIGGER" in h for h in lint_sql_for_dialect_leaks("CREATE TRIGGER trg AFTER INSERT ON orders ..."))
    assert any("CREATE INDEX" in h for h in lint_sql_for_dialect_leaks("CREATE INDEX idx_orders ON orders (cust_id)"))
    assert any("AUTO_INCREMENT" in h for h in lint_sql_for_dialect_leaks("CREATE TABLE t (id INT AUTO_INCREMENT)"))
    assert any("SERIAL" in h for h in lint_sql_for_dialect_leaks("CREATE TABLE t (id SERIAL)"))
    assert any("Backtick" in h for h in lint_sql_for_dialect_leaks("SELECT `order_id` FROM orders"))
    assert any("Bracket" in h for h in lint_sql_for_dialect_leaks("SELECT [order_id] FROM orders"))
    assert any("FOR UPDATE" in h for h in lint_sql_for_dialect_leaks("SELECT * FROM orders FOR UPDATE"))


def test_snowflake_savepoints_fail_closed(snowflake_adapter: SnowflakeEngineAdapter):
    with pytest.raises(PolicyError) as exc_info:
        snowflake_adapter.create_savepoint("sp1")
    assert "savepoints" in str(exc_info.value)


def test_snowflake_execute_unit_qualify(snowflake_adapter: SnowflakeEngineAdapter):
    sql = "SELECT cust_id, order_id, order_date, status FROM orders QUALIFY ROW_NUMBER() OVER (PARTITION BY cust_id ORDER BY order_date DESC NULLS LAST, order_id DESC) = 1 AND UPPER(status) = 'CANCELLED'"
    res = snowflake_adapter.execute_unit(sql)
    assert res.status == "ok"
    assert res.rows_affected > 0
    # Every returned row must have status CANCELLED
    for r in res.rows:
        status_val = r.get("status") or r.get("STATUS")
        assert status_val is not None and status_val.upper() == "CANCELLED"


def test_snowflake_parse_error_does_not_echo_invalid_token(snowflake_adapter):
    sql = "SELECT 1 syntheticprivatevalue syntheticprivatevalue"
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert result.error_code == "ERR_ANALYSIS_UNPARSEABLE"
    assert "syntheticprivatevalue" not in result.error_message


def test_snowflake_execution_error_does_not_echo_sql_identifier(snowflake_adapter):
    sql = "SELECT syntheticprivatevalue FROM orders"
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert "syntheticprivatevalue" not in result.error_message
    with pytest.raises(EngineError) as exc:
        snowflake_adapter.execute_unit(sql, raise_on_error=True)
    assert "syntheticprivatevalue" not in "".join(
        traceback.format_exception(exc.type, exc.value, exc.tb)
    )


def test_snowflake_delete_error_does_not_echo_sql_identifier(snowflake_adapter):
    sql = "DELETE FROM syntheticprivatevalue"
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert "syntheticprivatevalue" not in result.error_message
    with pytest.raises(EngineError) as exc:
        snowflake_adapter.execute_unit(sql, raise_on_error=True)
    assert "syntheticprivatevalue" not in "".join(
        traceback.format_exception(exc.type, exc.value, exc.tb)
    )


def test_snowflake_dialect_error_is_structured_and_can_raise(snowflake_adapter):
    sql = "SELECT * FROM orders WHERE ROWNUM <= 5"
    result = snowflake_adapter.execute_unit(sql)
    assert result.status == "error"
    assert result.error_code == "ERR_ANALYSIS_UNPARSEABLE"
    with pytest.raises(ValidationError) as exc:
        snowflake_adapter.execute_unit(sql, raise_on_error=True)
    assert exc.value.error_code.value == "ERR_ANALYSIS_UNPARSEABLE"


def test_snowflake_outline_analyzer():
    from unsql.sql.outline_analyzer import OutlineAnalyzer

    sql = """
    CREATE OR REPLACE PROCEDURE dept_salaries()
    RETURNS TABLE (dept_name VARCHAR, total_salary NUMBER)
    LANGUAGE SQL
    AS $$
    DECLARE
        res RESULTSET DEFAULT (SELECT d.name, SUM(e.salary) FROM departments d JOIN employees e ON d.dept_id = e.dept_id GROUP BY d.name);
    BEGIN
        RETURN TABLE(res);
    END;
    $$;
    """
    outline = OutlineAnalyzer().analyze(sql, dialect="snowflake")
    assert outline.kind == "procedure"
    assert outline.name == "dept_salaries"
    assert outline.language == "sql"
    assert outline.analysis_confidence == "outline"
    assert "departments" in [t.lower() for t in outline.target_tables]
    assert "employees" in [t.lower() for t in outline.target_tables]

    call_outline = OutlineAnalyzer().analyze("CALL dept_salaries();", dialect="snowflake")
    assert call_outline.kind == "call"
    assert call_outline.name == "dept_salaries"

    denied_sql = "CREATE OR REPLACE PROCEDURE p() LANGUAGE JAVA AS $$ ... $$;"
    denied_outline = OutlineAnalyzer().analyze(denied_sql, dialect="snowflake")
    assert denied_outline.analysis_confidence == "opaque"

