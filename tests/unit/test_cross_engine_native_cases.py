"""Deterministic tests for native dialect constructs and FUNCTION_COVERAGE rules across all 10 engines."""

from __future__ import annotations

import pytest

from unsql.domain.errors import PolicyError
from unsql.policy.classifier import classify_statement_risk
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


@pytest.mark.parametrize(
    ("dialect", "sql", "expected_kind", "expected_risk"),
    [
        # PostgreSQL
        (
            "postgres",
            "CREATE TABLE mb_pg_range (id int PRIMARY KEY, room text, during daterange, EXCLUDE USING gist (room WITH =, during WITH &&));",
            "ddl",
            "structural",
        ),
        (
            "postgres",
            "SELECT id, ts_rank(setweight(to_tsvector('english', title), 'A'), plainto_tsquery('english', 'moon')) AS rnk FROM mb_pg_fts WHERE to_tsvector('english', title) @@ plainto_tsquery('english', 'moon');",
            "select",
            "read",
        ),
        # Aurora (PostgreSQL and MySQL lanes)
        ("aurora", "SELECT aurora_replica_status();", "select", "read"),
        ("aurora_mysql", "SELECT aurora_version();", "select", "read"),
        # MySQL
        (
            "mysql",
            "SELECT j.pos, j.code FROM mb_my_json t, JSON_TABLE(t.doc, '$.items[*]' COLUMNS (pos FOR ORDINALITY, code VARCHAR(20) PATH '$.code')) AS j;",
            "select",
            "read",
        ),
        ("mysql", "ALTER TABLE mb_my_invisible ALTER INDEX idx_a INVISIBLE;", "ddl", "structural"),
        # MariaDB
        ("mariadb", "SELECT JSON_NORMALIZE(doc) FROM mb_ma_json;", "select", "read"),
        ("mariadb", "SELECT COLUMN_GET(COLUMN_CREATE('a', 1), 'a' AS INTEGER);", "select", "read"),
        ("mariadb", "SELECT NEXT VALUE FOR mb_ma_seq;", "select", "read"),
        # SQL Server
        (
            "mssql",
            "SELECT j.[key], j.value FROM mb_ms_json CROSS APPLY OPENJSON(doc) AS j;",
            "select",
            "read",
        ),
        ("mssql", "SELECT value FROM GENERATE_SERIES(1, 10);", "select", "read"),
        ("mssql", "SELECT TOP 5 WITH TIES id, score FROM mb_ms_top ORDER BY score DESC;", "select", "read"),
        # Oracle
        (
            "oracle",
            "SELECT id, LEVEL, CONNECT_BY_ISCYCLE FROM mb_or_hier START WITH id = 4 CONNECT BY NOCYCLE PRIOR id = parent_id;",
            "select",
            "read",
        ),
        (
            "oracle",
            "MERGE INTO dst d USING src s ON (d.id = s.id) WHEN MATCHED THEN UPDATE SET d.val = s.val DELETE WHERE d.val = 0;",
            "update",
            "broad_write",
        ),
        # SQLite
        ("sqlite", "CREATE TABLE mb_sl_strict (id INTEGER PRIMARY KEY, val TEXT) STRICT;", "ddl", "structural"),
        ("sqlite", "CREATE TABLE mb_sl_rowid (a INT, b INT, PRIMARY KEY (a, b)) WITHOUT ROWID;", "ddl", "structural"),
        ("sqlite", "SELECT unixepoch('now', 'start of day');", "select", "read"),
        # IBM Db2
        (
            "db2",
            "SELECT x.pos, x.val FROM mb_db_xml, XMLTABLE('$d/items/item' PASSING doc AS \"d\" COLUMNS pos FOR ORDINALITY, val VARCHAR(20) PATH '@v') AS x;",
            "select",
            "read",
        ),
        (
            "db2",
            "SELECT * FROM FINAL TABLE (INSERT INTO mb_db_id (name) VALUES ('x'));",
            "insert",
            "bounded_write",
        ),
        ("db2", "SELECT DAYS_BETWEEN(d2, d1), COMPARE_DECFLOAT(a, b) FROM mb_db_dec;", "select", "read"),
        # Snowflake
        ("snowflake", "SELECT * FROM t1 ASOF JOIN t2 MATCH_CONDITION (t1.ts >= t2.ts) ON t1.id = t2.id;", "select", "read"),
        ("snowflake", "SELECT id, ROW_NUMBER() OVER (PARTITION BY g ORDER BY v DESC) AS rn FROM t QUALIFY rn = 1;", "select", "read"),
        ("snowflake", "SELECT t.id, f.value FROM mb_sn_var t, LATERAL FLATTEN(INPUT => t.arr, OUTER => TRUE) f;", "select", "read"),
        # Access
        ("access", "TRANSFORM SUM(amt) SELECT acct FROM mb_ac_x GROUP BY acct PIVOT mth IN ('Jan','Feb','Mar');", "select", "read"),
        ("access", "SELECT IIf(x > 0, 1, 0), Switch(x = 1, 'A', x = 2, 'B') FROM mb_ac_iif;", "select", "read"),
    ],
)
def test_native_dialect_constructs_supported(
    dialect: str, sql: str, expected_kind: str, expected_risk: str
) -> None:
    parsed = parse_statement(sql, dialect=dialect)
    analyzed = analyze_statement(parsed, dialect=dialect)
    assessment = classify_statement_risk(analyzed)
    assert analyzed.parsed_kind == expected_kind
    assert assessment.risk_class == expected_risk


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", "SELECT aws_s3.table_import_from_s3('t','','','b','k','r');"),
        ("aurora", "SELECT aws_lambda.invoke('arn:aws:lambda:us-east-1:123:function:fn', '{}');"),
        ("mysql", "SELECT GET_LOCK('mb_lock', 5);"),
        ("snowflake", "SELECT SNOWFLAKE.CORTEX.COMPLETE('mixtral', 'hi');"),
        ("access", "SELECT MsgBox('hi') FROM mb_ac_x;"),
        ("sqlite", "SELECT sqlite_log(1, 'hi');"),
        ("mssql", "SELECT APPLOCK_TEST('public', 'res', 'Exclusive', 'Transaction');"),
    ],
)
def test_unsafe_or_external_functions_explicitly_denied(dialect: str, sql: str) -> None:
    parsed = parse_statement(sql, dialect=dialect)
    analyzed = analyze_statement(parsed, dialect=dialect)
    assessment = classify_statement_risk(analyzed)
    assert assessment.risk_class == "unknown"
    assert any("Explicitly denied function called" in f for f in analyzed.validation_findings)


def test_db2_unsafe_function_raises_policy_error() -> None:
    parsed = parse_statement("SELECT ENCRYPT('secret', 'pw') FROM SYSIBM.SYSDUMMY1;", dialect="db2")
    with pytest.raises(PolicyError):
        analyze_statement(parsed, dialect="db2")


def test_verifier_quote_identifier_all_engines() -> None:
    from unsql.runtime.verifier import _quote_identifier

    assert _quote_identifier("dbo.orders", "mssql") == "[dbo].[orders]"
    assert _quote_identifier("orders", "access") == "[orders]"
    assert _quote_identifier("public.orders", "snowflake") == '"PUBLIC"."ORDERS"'
    assert _quote_identifier("hr.orders", "oracle") == '"HR"."ORDERS"'
    assert _quote_identifier("s1.orders", "db2") == '"S1"."ORDERS"'
    assert _quote_identifier("orders", "mysql") == "`orders`"
    assert _quote_identifier("orders", "mariadb") == "`orders`"
    assert _quote_identifier("orders", "aurora_mysql") == "`orders`"
    assert _quote_identifier("orders", "postgres") == '"orders"'
    assert _quote_identifier("orders", "aurora") == '"orders"'
    assert _quote_identifier("orders", "sqlite") == '"orders"'


def test_transaction_schema_projection_all_engines() -> None:
    from unsql.domain.contracts import SchemaSnapshot
    from unsql.runtime.transactions import project_schema_after_statement

    base = SchemaSnapshot(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        capture_time="2026-01-01T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=[],
        views=[],
        triggers=[],
        routines=[],
    )
    for dialect in ("sqlite", "postgres", "aurora", "mysql", "mariadb", "aurora_mysql", "mssql", "oracle", "db2", "access", "snowflake"):
        proj = project_schema_after_statement(base, "CREATE TABLE mb_proj (id INT PRIMARY KEY, name VARCHAR(50));", dialect=dialect)
        assert any(t.name.lower() == "mb_proj" for t in proj.tables), f"Projection failed for {dialect}"
