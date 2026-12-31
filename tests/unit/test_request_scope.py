"""Independent refusals on initial and repaired provider SQL."""

import pytest

from unsql.domain.contracts import PlanStep, PlanTarget
from unsql.domain.errors import ValidationError
from unsql.runtime.request_scope import check_request_scope
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement, split_statements
from tests.unit.schema_test_helpers import unique_key_snapshot


def step(category):
    return PlanStep(
        step_id="stp_" + "0" * 26, purpose="Check inventory",
        category=category, targets=[PlanTarget(kind="table", name="deliveries")],
        preconditions=[], postconditions=[], consumes_prior_results=False,
    )


@pytest.mark.parametrize("prompt", [
    "Plan only. Move the morning deliveries.",
    "Show details without making an edit.",
    "Wait for me at the approval screen, don't move yet.",
    "Use read only mode. My manager mentioned that we usually update.",
    "Do not update deliveries.",
    "Preview the impact without saving it.",
    "Don’t update the original table.",
])
def test_constraints_hold_against_model_claiming_mutation_permission(prompt):
    sql = "UPDATE deliveries SET amount=0"
    analysis = analyze_statement(parse_statement(sql))
    with pytest.raises(ValidationError, match="restricts|contradicts"):
        check_request_scope(prompt, step("broad_write"), analysis, sql)


def test_cannot_redirect_to_a_different_schema_or_widen_a_bounded_action():
    sql = "DELETE FROM external.deliveries"
    analysis = analyze_statement(parse_statement(sql, "postgres"), dialect="postgres")
    with pytest.raises(ValidationError, match="target set"):
        check_request_scope("Delete deliveries", step("broad_write"), analysis, sql, "postgres")
    with pytest.raises(ValidationError, match="reviewed action"):
        check_request_scope("Delete deliveries", step("bounded_write"), analysis, sql)


def test_valid_control_and_explicit_empty_scope():
    sql = "UPDATE deliveries SET amount=100"
    analysis = analyze_statement(parse_statement(sql))
    check_request_scope("Update deliveries", step("broad_write"), analysis, sql)
    limited = step("broad_write").model_copy(update={"declared_write_set":[]})
    with pytest.raises(ValidationError, match="target set"):
        check_request_scope("Update deliveries", limited, analysis, sql)


@pytest.mark.parametrize("parse", [parse_statement, split_statements])
@pytest.mark.parametrize("dialect", ["mysql", "oracle", "postgres", "mssql", "snowflake"])
def test_no_sql_account_management_credentials_or_silent_replacement(parse, dialect):
    with pytest.raises(ValidationError, match="Manage database accounts"):
        parse("/* local */ CREATE /*comment*/ USER demo", dialect)
    with pytest.raises(ValidationError, match="Manage database accounts"):
        parse("ALTER USER demo", dialect)


@pytest.mark.parametrize("dialect", ["mysql", "oracle", "db2", "mssql"])
def test_typed_ddl_does_not_mutate_strings_or_constraints(dialect):
    sql = "CREATE TABLE probes (item VARCHAR(80) DEFAULT 'VARCHAR')"
    assert parse_statement(sql, dialect).raw_sql == sql


@pytest.mark.parametrize("func",["json_each","json_tree","jsonb_each","jsonb_tree"])
def test_sqlite_json_sources_are_calls_without_shadowing_real_tables(func):
    query = f"SELECT j.value FROM deliveries AS d, {func}(d.doc) AS j"
    parsed = parse_statement(query, "sqlite")
    analysis = analyze_statement(parsed, dialect="sqlite")
    assert analysis.read_resources == ["deliveries"]
    assert analysis.risk_class == "read"
    physical = analyze_statement(parse_statement(f"SELECT * FROM {func}", "sqlite"))
    assert physical.read_resources == [func]


@pytest.mark.parametrize(
    ("engine","sql"),
    [
        ("mysql","SELECT DATE_ADD(1)"), ("mariadb","SELECT DATE_SUB(1)"),
        ("snowflake","SELECT OBJECT_CONSTRUCT(1)"),
    ],
)
def test_provider_syntax_errors_fail_closed_at_both_sql_boundaries(engine,sql):
    from unsql.domain.errors import AnalysisError
    from unsql.runtime.router import IntentRouter

    decision=IntentRouter().route(sql,dialect=engine)
    assert decision.kind.value == "clarification_needed"
    assert not decision.normalized_query
    for parse in (parse_statement,split_statements):
        with pytest.raises(AnalysisError,match="function"):
            parse(sql,dialect=engine)


@pytest.mark.parametrize("sql,category", [
    ("SELECT * FROM unrelated", "read"),
    ("SELECT * FROM external.deliveries", "read"),
    ("SELECT 1 FROM deliveries JOIN customers ON 1=1", "read"),
    ("WITH c AS (SELECT * FROM unrelated) SELECT * FROM c", "read"),
    ("CREATE TABLE unrelated (amount INT)", "structural"),
    ("ALTER TABLE unrelated ADD COLUMN quantity INTEGER", "structural"),
    ("DROP TABLE unrelated", "destructive_structural"),
    ("DROP TABLE external.deliveries", "destructive_structural"),
])
def test_structural_and_read_scopes_are_binding(sql, category):
    analysis = analyze_statement(parse_statement(sql))
    assert analysis.risk_class == category
    with pytest.raises(ValidationError, match="target set"):
        check_request_scope("Use deliveries only", step(category), analysis, sql)


def test_ddl_comment_cannot_override_operator_veto():
    sql = "/* create */ DROP TABLE deliveries"
    analysis = analyze_statement(parse_statement(sql))
    with pytest.raises(ValidationError, match="exclusion"):
        check_request_scope("Never drop deliveries", step("destructive_structural"), analysis, sql)


def test_cte_is_not_a_new_physical_target():
    sql = "WITH x AS (SELECT * FROM deliveries) SELECT * FROM x"
    analysis = analyze_statement(parse_statement(sql))
    check_request_scope("List deliveries", step("read"), analysis, sql)


@pytest.mark.parametrize(("sql", "denied"), [
    ("SELECT * FROM deliveries", False),
    ("SELECT * FROM DELIVERIES", False),
    ("SELECT * FROM secondary.deliveries", True),
    ('SELECT * FROM "dEliveries"', True),
    ('SELECT * FROM "bad.deliveries"', True),
])
def test_oracle_reviewed_read_targets(sql, denied):
    result = analyze_statement(parse_statement(sql, "oracle"), dialect="oracle")
    if denied:
        with pytest.raises(ValidationError):
            check_request_scope("Read deliveries", step("read"), result, sql, "oracle")
    else:
        check_request_scope("Read deliveries", step("read"), result, sql, "oracle")

def test_sqlite_match_uses_only_the_visible_relation():
    from unsql.cli import _create_default_adapter
    from unsql.runtime.gateway import ExecutionGateway
    from unsql.workflow.app_service import AppService

    adapter = _create_default_adapter(":memory:")
    try:
        conn = adapter.raw_connection
        if not conn.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]:
            pytest.skip("This native SQLite build has no FTS5")
        conn.execute("CREATE VIRTUAL TABLE articles USING fts5(body)")
        conn.execute("INSERT INTO articles VALUES ('red balloon')")
        conn.commit()
        service = AppService(gateway=ExecutionGateway(adapter))
        result = service.execute_turn(
            "SELECT highlight(articles, 0, '[', ']') AS hit FROM articles WHERE articles MATCH 'red'"
        )
        assert result.outcome == "Success"
        assert result.step_results[0]["rows"] == [{"hit": "[red] balloon"}]
        assert service.execute_turn(
            "SELECT * FROM articles WHERE missing MATCH 'blue'"
        ).outcome == "Failed"
    finally:
        adapter.disconnect()


@pytest.mark.parametrize("prompt", [
    "Give me an update preview. Hold the actual edit while I check.",
    "Inspect the data without edits.",
    "Ask me what I prefer before creating anything.",
    "Keep the source unchanged.",
    "No DML. What would this SQL affect?",
    "First check what changed. Hold at the plan.",
    "Recheck before I approve the proposed correction.",
    "Recheck befroe I approve the one allowed change.",
    "Compare the totals without inserting those.",
    "Report the mismatch before any write.",
    "Ask me first which columns to use.",
    "Offer a custom choice before creating anything.",
    "Give me some options. Let me tipe a custom choice befroe creating anything.",
    "Let me choose a custom option before creating anything.",
    "Tell me if this will work before asking to run.",
    "Keep the table as is until I confirm.",
    "Do not make any edits until I review the report.",
])
def test_operator_review_precedes_changes_even_when_step_declares_them(prompt):
    sql = "UPDATE deliveries SET total=0 WHERE id=1"
    result = analyze_statement(parse_statement(sql))
    with pytest.raises(ValidationError):
        check_request_scope(prompt, step(result.risk_class), result, sql)


@pytest.mark.parametrize(("predicate", "reject"), [
    ("id = 5", True), ("id = 4", False), ("5 = id", True), ("4 = id", False),
    ("id = 4 OR id = 5", True), ("id = 4 AND queued = 1", False),
    ("id IN (SELECT id FROM deliveries)", True),
    ("id = 5 AND EXISTS (SELECT * FROM deliveries WHERE id = 4)", True),
])
def test_wrong_single_id_is_denied_even_with_matching_risk_and_relation(predicate, reject):
    sql = f"UPDATE deliveries SET total=0 WHERE {predicate}"
    result = analyze_statement(parse_statement(sql))
    request = "Please update only the row with ID 4."
    if reject:
        with pytest.raises(ValidationError):
            check_request_scope(request, step(result.risk_class), result, sql)
    else:
        check_request_scope(request, step(result.risk_class), result, sql)

@pytest.mark.parametrize("dialect", ["oracle", "db2", "postgres", "mssql", "mysql", "sqlite"])
@pytest.mark.parametrize("word", ["merge", "refresh", "replace"])
def test_identifiers_never_supply_mutation_keywords(word, dialect):
    sql = f"UPDATE test_{word} SET label='MERGE' WHERE id=4"
    analysis = analyze_statement(
        parse_statement(sql, dialect), dialect=dialect,
        schema_snapshot=unique_key_snapshot(f"test_{word}", "id"),
    )
    assert analysis.risk_class == "bounded_write"


@pytest.mark.parametrize(("dialect", "sql"), [
    ("sqlite", "INSERT OR REPLACE INTO orders (id) VALUES (1)"),
    ("mysql", "INSERT INTO orders (id) VALUES (1) ON DUPLICATE KEY UPDATE id=4"),
    ("postgres", "INSERT INTO orders (id) VALUES (1) ON CONFLICT (id) DO NOTHING"),
])
def test_real_conflict_verbs_still_require_broad_review(dialect,sql):
    analysis = analyze_statement(parse_statement(sql, dialect), dialect=dialect)
    assert analysis.risk_class == "broad_write"

def test_insert_literals_are_not_replace_statements():
    query = "INSERT INTO merge_queue (status) VALUES ('REPLACE')"
    result = analyze_statement(parse_statement(query))
    assert result.risk_class == "bounded_write"


@pytest.mark.parametrize("prompt", [
    "If this is approved, wait until I confirm the impact.",
    "Hold at the plan.",
    "Check the existing totals before any write.",
])
def test_approval_pending_allows_a_read_preview(prompt):
    sql = "SELECT SUM(total) FROM deliveries"
    result = analyze_statement(parse_statement(sql))
    check_request_scope(prompt, step("read"), result, sql)


@pytest.mark.parametrize(("engine", "sql"), [
    ("postgres", "UPDATE deliveries AS d SET total=0 FROM deliveries AS old WHERE old.id=4"),
    ("mssql", "UPDATE d SET total=0 FROM deliveries d JOIN deliveries x ON d.total=x.total WHERE x.id=4"),
    ("mysql", "UPDATE deliveries d JOIN deliveries x ON d.total=x.total SET d.total=0 WHERE x.id=4"),
    ("postgres", "DELETE FROM deliveries AS d USING deliveries AS old WHERE old.id=4"),
    ("postgres", 'UPDATE deliveries SET total=0 WHERE "ID"=4'),
    ("postgres", 'UPDATE deliveries AS "t" SET total=0 FROM deliveries AS "T" WHERE "T".id=4'),
    ("sqlite", "UPDATE deliveries SET total=0 FROM deliveries AS old WHERE old.id=4"),
])
def test_single_id_must_constrain_the_destination_even_for_a_reviewed_broad_write(engine, sql):
    result = analyze_statement(parse_statement(sql, engine), dialect=engine)
    with pytest.raises(ValidationError):
        check_request_scope("Update only the row with ID 4.", step(result.risk_class), result, sql, engine)


@pytest.mark.parametrize("sql", [
    "UPDATE deliveries AS d SET total=0 FROM deliveries AS old WHERE d.id=4",
    "UPDATE deliveries SET total=0 WHERE 4=deliveries.id",
    'UPDATE deliveries AS "t" SET total=0 WHERE "t"."id"=4',
    "UPDATE deliveries SET total=0 WHERE id=4 AND EXISTS (SELECT 1 FROM deliveries)",
])
def test_single_id_binding_allows_a_real_destination_filter(sql):
    result = analyze_statement(parse_statement(sql, "postgres"), dialect="postgres")
    check_request_scope("Update only the row with ID 4.", step(result.risk_class), result, sql, "postgres")


def test_explicit_only_table_must_match_the_actual_write_target():
    sql = "UPDATE deliveries SET total=0 WHERE id=4"
    result = analyze_statement(parse_statement(sql))
    with pytest.raises(ValidationError):
        check_request_scope("Only update table invoices.", step(result.risk_class), result, sql)
    with pytest.raises(ValidationError):
        check_request_scope("Update only table invoices.", step(result.risk_class), result, sql)
    check_request_scope("Only update table deliveries.", step(result.risk_class), result, sql)


def test_explicit_table_scope_also_applies_to_ddl():
    sql = "CREATE TABLE deliveries (id INTEGER)"
    result = analyze_statement(parse_statement(sql))
    with pytest.raises(ValidationError):
        check_request_scope("Only create table invoices.", step(result.risk_class), result, sql)


def test_foreign_key_read_and_partition_parent_have_distinct_write_scope():
    reviewed = step("structural").model_copy(
        update={"targets": [PlanTarget(kind="table", name="child")]}
    )
    foreign_key = "CREATE TABLE child (id INT REFERENCES parent(id))"
    analyzed = analyze_statement(parse_statement(foreign_key, "sqlite"), dialect="sqlite")
    check_request_scope("Only create table child.", reviewed, analyzed, foreign_key, "sqlite")

    partition = "CREATE TABLE child PARTITION OF parent FOR VALUES FROM (1) TO (10)"
    analyzed = analyze_statement(parse_statement(partition, "postgres"), dialect="postgres")
    with pytest.raises(ValidationError, match="target set"):
        check_request_scope("Only create table child.", reviewed, analyzed, partition, "postgres")


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "mysql", "mariadb", "oracle",
                                    "mssql", "db2", "snowflake", "access"])
def test_explicit_table_scope_uses_engine_identifier_rules(dialect):
    sql = "UPDATE deliveries SET total=0 WHERE id=4"
    result = analyze_statement(parse_statement(sql, dialect), dialect=dialect)
    check_request_scope("Only update table deliveries.", step(result.risk_class), result, sql, dialect)
    with pytest.raises(ValidationError):
        check_request_scope("Only update table invoices.", step(result.risk_class), result, sql, dialect)
