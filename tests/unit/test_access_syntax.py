"""Route native ACE expressions locally and preserve policy checks on their arguments."""

import pytest
from sqlglot import exp

from unsql.domain.errors import AnalysisError, ValidationError
from unsql.runtime.router import IntentRouter, RequestKind
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement
from tests.unit.schema_test_helpers import unique_key_snapshot


@pytest.mark.parametrize(
    "expression",
    [
        "Asc('a')",
        "DatePart('m', #2020-05-13#)",
        "DateDiff('d', #2020-05-13#, #2020-05-15#)",
        "StDev(Len(marker))",
        "Log(2)",
        "Format(12,'000')",
        "Minute(#12:04:05#)",
        "Year(#2020-05-13#)",
        "DAY(#5/13/2020#)",
        "DateAdd('d', 1, #2020-05-13#)",
    ],
)
def test_ace_select_uses_local_parser_and_preserves_native_text(expression):
    sql = f"SELECT {expression} AS measured FROM probe ORDER BY measured ASC"  # noqa: S608 - fixed literals
    route = IntentRouter().route(sql, dialect="access")
    assert route.kind == RequestKind.READ
    assert route.is_sql
    assert route.normalized_query == sql
    statement = parse_statement(sql, dialect="access")
    assert statement.raw_sql == sql
    assert analyze_statement(statement, dialect="access").risk_class == "read"


def test_hash_and_index_clause_inside_text_are_not_date_tokens():
    query = "SELECT '#x# WITH IGNORE NULL' AS caption, [#id] FROM probe"
    ast = parse_statement(query, dialect="access").ast
    assert ast.find(exp.Literal).this == "#x# WITH IGNORE NULL"
    assert ast.find(exp.Column).name == "#id"


def test_invalid_access_literal_cannot_hide_execution_or_trigger_planning():
    sql = "SELECT #1; DELETE FROM probe; # FROM probe"
    with pytest.raises(AnalysisError):
        parse_statement(sql, dialect="access")
    route = IntentRouter().route(sql, dialect="access")
    assert route.kind == RequestKind.CLARIFICATION_NEEDED
    assert not route.normalized_query
    with pytest.raises(ValidationError):
        parse_statement("SELECT Year(#2025-01-02#); DELETE FROM probe", dialect="access")


def test_nested_action_remains_visible_to_policy():
    sql = "SELECT Format(UnexpectedFunction(marker), '000') FROM probe"
    statement = parse_statement(sql, dialect="access")
    assert analyze_statement(statement, dialect="access").risk_class != "read"


@pytest.mark.parametrize("option", ["WITH PRIMARY", "WITH IGNORE NULL", "WITH DISALLOW NULL"])
def test_access_index_option_stays_in_original_ddl(option):
    query = f"CREATE INDEX probe_idx ON probe (marker) {option}"
    statement = parse_statement(query, "access")
    assert isinstance(statement.ast, exp.Create)
    assert statement.raw_sql == query


def test_split_preserves_native_dates_bracket_identifiers_and_quoted_semicolons():
    from unsql.sql.parser import split_statements

    read = "SELECT Year(#2024-01-02#) AS [year;shown], 'x;y' AS caption FROM probe"
    write = "DELETE FROM probe WHERE id=4"
    parts = split_statements(f"{read}; {write};", dialect="access")
    assert [part.raw_sql for part in parts] == [read, write]
    snapshot = unique_key_snapshot("probe", "id")
    assert [
        analyze_statement(part, dialect="access", schema_snapshot=snapshot).risk_class
        for part in parts
    ] == [
        "read", "bounded_write",
    ]


def test_ace_sql_review_does_not_discover_external_parser_plugins(monkeypatch):
    from importlib import metadata

    def forbid_lookup(*args, **kwargs):
        pytest.fail("Unexpected discovery of third-party dialects in the ACE request path")

    monkeypatch.setattr(metadata, "entry_points", forbid_lookup)
    sql = "SELECT Month(#2025-05-18#) FROM probe"
    assert parse_statement(sql, "access").canonical_sql == sql
