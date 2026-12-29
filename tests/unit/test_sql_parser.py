"""Unit tests for dialect-aware parser integration and parameter extraction.

Enforces D-20, D-76, and INV-04.
"""

from __future__ import annotations

import logging
import sqlite3
import traceback

import pytest
from sqlglot import exp

from unsql.domain.errors import AnalysisError, ErrorCode, ValidationError
from unsql.runtime.router import IntentRouter
from unsql.sql.analyzer import _extract_function_name, analyze_statement
from unsql.sql.parser import (
    _sqlite_conflict_analysis_sql,
    parse_statement,
    split_statements,
    validate_statement_parameters,
)


@pytest.mark.invariant("INV-04", "positive")
def test_parse_valid_single_statement_with_named_parameters() -> None:
    """Parse single statement, extract named parameters, and produce canonical fingerprint."""
    sql = "SELECT id, name FROM users WHERE id = :user_id AND email = :email"
    parsed = parse_statement(sql, dialect="sqlite")

    assert parsed.dialect == "sqlite"
    assert parsed.named_parameters == ["email", "user_id"]
    assert len(parsed.statement_fingerprint) == 64
    assert "users" in parsed.canonical_sql


def test_reject_positional_qmark_parameters() -> None:
    """Positional '?' placeholders are strictly forbidden in proposals per D-76."""
    sql = "SELECT * FROM users WHERE id = ?"
    with pytest.raises(ValidationError) as exc_info:
        parse_statement(sql, dialect="sqlite")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Positional placeholders ('?') are forbidden" in exc_info.value.message


def test_reject_positional_dollar_parameters() -> None:
    """Positional '$1' numeric placeholders are strictly forbidden per D-76."""
    sql = "SELECT * FROM users WHERE id = $1"
    with pytest.raises(ValidationError) as exc_info:
        parse_statement(sql, dialect="postgres")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Positional parameter" in exc_info.value.message


@pytest.mark.invariant("INV-04", "negative")
def test_reject_multi_statement_in_single_statement_parser() -> None:
    """Providing multiple statements when expecting a single statement fails closed (INV-04)."""
    sql = "CREATE TABLE a (id INT); DROP TABLE b;"
    with pytest.raises(ValidationError) as exc_info:
        parse_statement(sql, dialect="sqlite")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT
    assert "Expected single statement" in exc_info.value.message


def test_reject_empty_and_comments_only_statements() -> None:
    """Empty or comments-only strings fail closed with VALIDATION_EMPTY_STATEMENT."""
    with pytest.raises(ValidationError) as exc1:
        parse_statement("   ", dialect="sqlite")
    assert exc1.value.error_code == ErrorCode.VALIDATION_EMPTY_STATEMENT

    with pytest.raises(ValidationError) as exc2:
        parse_statement("-- only a comment\n/* block comment */", dialect="sqlite")
    assert exc2.value.error_code == ErrorCode.VALIDATION_EMPTY_STATEMENT


@pytest.mark.invariant("INV-04", "negative")
def test_reject_unparseable_syntax_fails_closed() -> None:
    """Unparseable SQL fails closed with ANALYSIS_UNPARSEABLE (INV-04)."""
    sql = "SELECT FROM WHERE GROUP HAVING ; ;"
    with pytest.raises(AnalysisError) as exc_info:
        parse_statement(sql, dialect="sqlite")
    assert exc_info.value.error_code == ErrorCode.ANALYSIS_UNPARSEABLE


def test_reject_unsupported_dialect() -> None:
    """Unsupported SQL dialect names are rejected."""
    with pytest.raises(ValidationError) as exc_info:
        parse_statement("SELECT 1;", dialect="unsupported_engine")
    assert exc_info.value.error_code == ErrorCode.VALIDATION_DIALECT_UNSUPPORTED


def test_split_statements_multi_statement_script() -> None:
    """Multi-statement scripts are split into individual ParsedStatement objects."""
    script = (
        "CREATE TABLE items (id INT, title TEXT);\n"
        "INSERT INTO items VALUES (1, :title);\n"
        "SELECT * FROM items;"
    )
    statements = split_statements(script, dialect="sqlite")
    assert len(statements) == 3
    assert statements[0].named_parameters == []
    assert statements[1].named_parameters == ["title"]
    assert statements[2].named_parameters == []


def test_sqlite_strict_fingerprint_and_script_preserve_native_semantics() -> None:
    strict = "CREATE TABLE probe (id INTEGER PRIMARY KEY, value INTEGER) STRICT"
    ordinary = "CREATE TABLE probe (id INTEGER PRIMARY KEY, value INTEGER)"
    strict_parsed = parse_statement(strict, dialect="sqlite")
    assert (
        strict_parsed.statement_fingerprint
        != parse_statement(ordinary, "sqlite").statement_fingerprint
    )
    statements = split_statements(strict + "; SELECT 'semicolon; inside';", dialect="sqlite")
    assert statements[0].raw_sql == strict
    assert statements[0].statement_fingerprint == strict_parsed.statement_fingerprint
    assert statements[1].raw_sql == "SELECT 'semicolon; inside'"
    with sqlite3.connect(":memory:") as conn:
        conn.execute(statements[0].raw_sql)
        conn.execute("INSERT INTO probe VALUES (1, '42'), (2, NULL)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO probe VALUES (3, 'not-an-integer')")
        rows = conn.execute("SELECT id, value, typeof(value) FROM probe ORDER BY id").fetchall()
        assert rows == [
            (1, 42, "integer"), (2, None, "null")
        ]


@pytest.mark.parametrize("options", ["STRICT, WITHOUT ROWID", "WITHOUT ROWID, STRICT"])
def test_sqlite_strict_and_without_rowid_in_either_order(options: str) -> None:
    sql = "CREATE TABLE probe (id INTEGER PRIMARY KEY, value INTEGER) " + options
    statement = parse_statement(sql, "sqlite")
    assert statement.raw_sql == sql
    assert statement.canonical_sql == sql
    assert split_statements(sql + "; SELECT 1", "sqlite")[0].raw_sql == sql
    with sqlite3.connect(":memory:") as conn:
        conn.execute(statement.raw_sql)
        table = next(row for row in conn.execute("PRAGMA table_list") if row[1] == "probe")
        assert table[4:] == (1, 1)  # WITHOUT ROWID and STRICT are both enabled.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO probe VALUES (1, 'not-an-integer')")


@pytest.mark.parametrize("prefix", ["CREATE TEMP TABLE", "-- local note\nCREATE TABLE"])
def test_sqlite_without_rowid_with_temporary_or_commented_create(prefix: str) -> None:
    sql = prefix + " probe (id INTEGER PRIMARY KEY) WITHOUT ROWID"
    parsed = parse_statement(sql, "sqlite")
    assert parsed.raw_sql == sql
    assert parsed.canonical_sql == sql
    assert split_statements(sql + "; SELECT 1", "sqlite")[0].raw_sql == sql
    with sqlite3.connect(":memory:") as conn:
        conn.execute(parsed.raw_sql)
        table = next(row for row in conn.execute("PRAGMA table_list") if row[1] == "probe")
        assert table[4] == 1


@pytest.mark.parametrize("suffix", [
    "WITHOUT ROWID; -- trailing note",
    "WITHOUT ROWID /* trailing note */;",
    "WITHOUT /* between words */ ROWID;",
    "STRICT, WITHOUT ROWID /* trailing note */;",
    "WITHOUT ROWID, STRICT; -- trailing note",
])
def test_sqlite_without_rowid_preserves_trailing_comments_and_options(suffix: str) -> None:
    sql = "CREATE TEMP TABLE probe (id INTEGER PRIMARY KEY) " + suffix
    parsed = parse_statement(sql, "sqlite")
    assert parsed.raw_sql == sql
    assert parsed.canonical_sql == sql
    with sqlite3.connect(":memory:") as conn:
        conn.execute(parsed.raw_sql)
        table = next(row for row in conn.execute("PRAGMA table_list") if row[1] == "probe")
        assert table[4] == 1
        assert table[5] == int("STRICT" in suffix)


def test_sqlite_without_rowid_comment_does_not_hide_second_statement() -> None:
    sql = "CREATE TABLE probe (id INTEGER PRIMARY KEY) WITHOUT ROWID; DROP TABLE probe"
    with pytest.raises(ValidationError) as exc:
        parse_statement(sql, "sqlite")
    assert exc.value.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT


@pytest.mark.parametrize("policy", ["ROLLBACK", "ABORT", "FAIL", "IGNORE", "REPLACE"])
@pytest.mark.parametrize("constraint", [
    "v TEXT UNIQUE ON CONFLICT {policy}",
    "v TEXT NOT NULL ON CONFLICT {policy}",
    "v TEXT, UNIQUE(v) ON CONFLICT {policy}",
    "v TEXT PRIMARY KEY ON CONFLICT {policy}",
])
def test_sqlite_constraint_conflict_policy_preserves_native_statement(policy, constraint) -> None:
    sql = "CREATE TABLE probe (" + constraint.format(policy=policy) + ")"
    statement = parse_statement(sql, "sqlite")
    assert statement.raw_sql == sql
    assert statement.canonical_sql == sql
    assert analyze_statement(statement, dialect="sqlite").risk_class == "structural"
    with sqlite3.connect(":memory:") as conn:
        conn.execute(statement.raw_sql)


def test_sqlite_conflict_policies_retain_distinct_approval_and_execution_behavior() -> None:
    ignore = "CREATE TABLE probe (id INTEGER PRIMARY KEY, v TEXT UNIQUE ON CONFLICT IGNORE)"
    replace = "CREATE TABLE probe (id INTEGER PRIMARY KEY, v TEXT UNIQUE ON CONFLICT REPLACE)"
    parsed_ignore = parse_statement(ignore, "sqlite")
    parsed_replace = parse_statement(replace, "sqlite")
    assert parsed_ignore.statement_fingerprint != parsed_replace.statement_fingerprint
    assert analyze_statement(parsed_ignore).action_fingerprint != analyze_statement(
        parsed_replace
    ).action_fingerprint
    for stmt, expected in [(parsed_ignore, 1), (parsed_replace, 2)]:
        with sqlite3.connect(":memory:") as conn:
            conn.execute(stmt.raw_sql)
            conn.execute("INSERT INTO probe VALUES (1, 'same')")
            conn.execute("INSERT INTO probe VALUES (2, 'same')")
            assert conn.execute("SELECT id FROM probe").fetchone() == (expected,)


def test_sqlite_conflict_rewrite_keeps_literals_and_script_boundaries() -> None:
    literal = "CREATE TABLE untouched (v TEXT DEFAULT 'UNIQUE ON CONFLICT IGNORE')"
    assert _sqlite_conflict_analysis_sql(literal) == (literal, False)
    ddl = "CREATE TABLE probe (v TEXT UNIQUE /* safe */ ON CONFLICT IGNORE)"
    pieces = split_statements("SELECT 1; " + ddl + "; SELECT 'x;y'", "sqlite")
    assert [piece.raw_sql for piece in pieces] == ["SELECT 1", ddl, "SELECT 'x;y'"]
    assert pieces[1].canonical_sql == ddl
    with pytest.raises(ValidationError) as exc:
        parse_statement(ddl + "; DROP TABLE probe", "sqlite")
    assert exc.value.error_code == ErrorCode.VALIDATION_MULTI_STATEMENT


def test_sqlite_conflict_rewrite_handles_multiple_constraints_and_native_options() -> None:
    sql = (
        "CREATE TABLE probe (id INTEGER PRIMARY KEY, "
        "v TEXT NOT NULL ON CONFLICT FAIL UNIQUE ON CONFLICT IGNORE) "
        "STRICT, WITHOUT ROWID"
    )
    parsed = parse_statement(sql, "sqlite")
    assert parsed.raw_sql == sql
    assert parsed.canonical_sql == sql
    with sqlite3.connect(":memory:") as conn:
        conn.execute(parsed.raw_sql)
        conn.execute("INSERT INTO probe VALUES (1, 'same')")
        conn.execute("INSERT INTO probe VALUES (2, 'same')")
        assert conn.execute("SELECT count(*) FROM probe").fetchone() == (1,)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO probe VALUES (3, NULL)")


def test_sqlite_table_primary_key_conflict_and_quoted_names() -> None:
    sql = (
        'CREATE TABLE probe ("ON" INTEGER, "CONFLICT" INTEGER, '
        'PRIMARY KEY("ON", "CONFLICT") ON CONFLICT FAIL)'
    )
    parsed = parse_statement(sql, "sqlite")
    assert parsed.raw_sql == sql
    assert parsed.canonical_sql == sql
    with sqlite3.connect(":memory:") as conn:
        conn.execute(parsed.raw_sql)
        conn.execute("INSERT INTO probe VALUES (1, 2)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO probe VALUES (1, 2)")


def test_split_preserves_comments_and_semicolons_inside_literals() -> None:
    statements = split_statements(
        "-- retained; comment\nSELECT 'a;b' AS label; /* next; comment */ SELECT :value;",
        dialect="sqlite",
    )
    assert len(statements) == 2
    assert "-- retained; comment" in statements[0].raw_sql
    assert "'a;b'" in statements[0].raw_sql
    assert "/* next; comment */" in statements[1].raw_sql
    assert statements[1].named_parameters == ["value"]


@pytest.mark.parametrize(
    "dialect",
    ["sqlite", "postgres", "mysql", "mariadb", "oracle", "mssql", "db2", "snowflake"],
)
def test_script_split_retains_literal_content_across_dialects(dialect: str) -> None:
    sql = "SELECT 'first;value' AS label; SELECT 'second' AS label"
    statements = split_statements(sql, dialect=dialect)
    assert [item.raw_sql for item in statements] == [
        "SELECT 'first;value' AS label", "SELECT 'second' AS label"
    ]


@pytest.mark.parametrize(
    ("dialect", "first"),
    [
        ("postgres", "SELECT $$a;b$$ AS label"),
        ("mssql", "SELECT [a;b] FROM records"),
    ],
)
def test_script_split_respects_native_delimiters(dialect: str, first: str) -> None:
    statements = split_statements(first + "; SELECT 1", dialect=dialect)
    assert [item.raw_sql for item in statements] == [first, "SELECT 1"]


def test_unsupported_native_sql_does_not_leak_input_to_dependency_logs(caplog) -> None:
    marker = "synthetic-private-payload"
    statement = (
        "CREATE TABLE audit_log (id INT DEFAULT 'synthetic-private-payload') WITH SYSTEM VERSIONING"
    )
    with caplog.at_level(logging.WARNING, logger="sqlglot"):
        parse_statement(statement, dialect="mariadb")
        split_statements(statement + "; SELECT 1", dialect="mariadb")
        IntentRouter().route(statement, dialect="mariadb")
    assert caplog.records  # Exercise the fallback warning, rather than only a quiet path.
    assert marker not in caplog.text


def test_parse_errors_do_not_include_sql_context() -> None:
    marker = "synthetic-private-payload"
    with pytest.raises(AnalysisError) as exc:
        parse_statement("SELECT 'synthetic-private-payload' FROM )", dialect="sqlite")
    assert marker not in str(exc.value)


@pytest.mark.parametrize("split", [False, True])
def test_invalid_token_is_not_echoed_in_parse_errors(split: bool) -> None:
    sql = "SELECT 1 syntheticprivatevalue syntheticprivatevalue"
    parse = split_statements if split else parse_statement
    with pytest.raises(AnalysisError) as exc:
        parse(sql, "sqlite")
    assert "syntheticprivatevalue" not in str(exc.value)
    assert "line 1" in str(exc.value)


def test_unsupported_command_error_does_not_echo_identifier() -> None:
    sql = "CREATE TABLE syntheticprivatevalue (id INT) WITH SYSTEM VERSIONING"
    with pytest.raises(AnalysisError) as exc:
        parse_statement(sql, "sqlite")
    assert "syntheticprivatevalue" not in str(exc.value)


@pytest.mark.parametrize("prefix", ["/* note */ ", "-- note\n", "/* one */ -- two\n"])
def test_sqlite_commented_trigger_is_one_statement_and_preserves_sql(prefix: str) -> None:
    sql = prefix + "CREATE TEMP TRIGGER trg AFTER INSERT ON t BEGIN SELECT 1; END; -- done"
    parsed = parse_statement(sql, "sqlite")
    assert parsed.raw_sql == sql
    assert isinstance(parsed.ast, exp.Command)


@pytest.mark.parametrize("suffix", [" SELECT 2;", " DROP TABLE t;", " /* x */ DELETE FROM t;"])
def test_sqlite_commented_trigger_rejects_appended_statement(suffix: str) -> None:
    sql = "/* note */ CREATE TEMP TRIGGER trg AFTER INSERT ON t BEGIN SELECT 1; END;" + suffix
    with pytest.raises(ValidationError):
        parse_statement(sql, "sqlite")


def test_sqlite_trigger_with_comments_between_keywords_is_one_statement() -> None:
    sql = (
        "/* lead */ CREATE /* first */ TEMP /* second */ TRIGGER trg "
        "AFTER INSERT ON t BEGIN SELECT 1; END;"
    )
    parsed = parse_statement(sql, "sqlite")
    assert parsed.raw_sql == sql
    assert analyze_statement(parsed).risk_class == "programmable_definition"
    with pytest.raises(ValidationError):
        parse_statement(
            "/* lead */ CREATE /* first */ TEMP /* second */ TRIGGER trg "
            "AFTER INSERT ON t BEGIN SELECT 1; END; DELETE FROM t;",
            "sqlite",
        )


def test_programmable_tokenizer_error_does_not_echo_source_in_traceback() -> None:
    sql = "CREATE TRIGGER syntheticprivatevalue AFTER INSERT ON t BEGIN SELECT 'unfinished"
    with pytest.raises(AnalysisError) as exc:
        parse_statement(sql, "sqlite")
    trace = "".join(traceback.format_exception(exc.type, exc.value, exc.tb))
    assert "syntheticprivatevalue" not in trace


def test_function_analysis_does_not_log_unsupported_generator_arguments(caplog) -> None:
    marker = "synthetic-private-payload"
    statement = "SELECT LOG(5, 'synthetic-private-payload')"
    with caplog.at_level(logging.DEBUG):
        parsed = parse_statement(statement, dialect="clickhouse")
        with pytest.raises(ValidationError, match="function identity") as exc:
            analyze_statement(parsed, dialect="clickhouse")
    assert marker not in str(exc.value)
    assert marker not in caplog.text


def test_unrenderable_qualified_function_is_not_downgraded_to_unqualified(monkeypatch) -> None:
    parsed = parse_statement("SELECT untrusted.length(1)", dialect="postgres")
    function = next(parsed.ast.find_all(exp.Anonymous))

    def fail_render(*args, **kwargs):
        raise ValueError("synthetic-sensitive-detail")

    monkeypatch.setattr(exp.Dot, "sql", fail_render)
    with pytest.raises(ValidationError, match="qualified function identity") as exc:
        _extract_function_name(function, dialect="postgres")
    assert "synthetic-sensitive-detail" not in str(exc.value)


def test_validate_statement_parameters_matching_and_mismatches() -> None:
    """Parameter validation enforces exact matching without missing or extra keys."""
    sql = "UPDATE accounts SET balance = :amount WHERE id = :acc_id"
    stmt = parse_statement(sql, dialect="sqlite")

    # Happy path: exact match
    validate_statement_parameters(stmt, {"amount": 100.5, "acc_id": 42})

    # Missing parameter
    with pytest.raises(ValidationError) as exc_missing:
        validate_statement_parameters(stmt, {"amount": 100.5})
    assert exc_missing.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Missing required parameter" in exc_missing.value.message

    # Extra unused parameter
    with pytest.raises(ValidationError) as exc_extra:
        validate_statement_parameters(stmt, {"amount": 100.5, "acc_id": 42, "extra": "spam"})
    assert exc_extra.value.error_code == ErrorCode.VALIDATION_PARAMETER_MISMATCH
    assert "Unused parameter" in exc_extra.value.message


def test_parse_mariadb_next_value_for() -> None:
    """MariaDB sequences support NEXT VALUE FOR <seq> in expressions."""
    sql = "INSERT INTO orders (order_id, cust_id) VALUES (NEXT VALUE FOR invoice_seq, 1)"
    parsed = parse_statement(sql, dialect="mariadb")
    assert parsed.dialect == "mysql"
    assert "invoice_seq" in parsed.raw_sql


def test_parse_mariadb_system_versioning() -> None:
    """MariaDB supports ALTER TABLE ... ADD SYSTEM VERSIONING as a native command."""
    sql = "ALTER TABLE employees ADD SYSTEM VERSIONING;"
    parsed = parse_statement(sql, dialect="mariadb")
    assert parsed.dialect == "mysql"
    assert "ADD SYSTEM VERSIONING" in parsed.raw_sql


def test_mysql_session_variables_not_treated_as_named_parameters() -> None:
    """MySQL @var session variables are not named bind parameters (D-76)."""
    sql = "SELECT @rank := @rank + 1 AS rank_val, :limit_val AS lim FROM t"
    parsed = parse_statement(sql, dialect="mysql")
    assert parsed.named_parameters == ["limit_val"]
