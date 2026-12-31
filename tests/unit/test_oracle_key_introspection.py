"""Oracle catalog mapping tests; these do not claim a live Oracle run."""

from __future__ import annotations

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext, SchemaSnapshot
from unsql.domain.ids import ConnectionID
from unsql.engines.oracle import OracleEngineAdapter
from unsql.policy.modes import evaluate_mode_policy
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


class CatalogCursor:
    def __init__(
        self, *, status="ENABLED", validated="VALIDATED", deferrable="NOT DEFERRABLE",
        index_status=None, index_type="NORMAL",
    ):
        self.status = status
        self.validated = validated
        self.deferrable = deferrable
        self.index_status = index_status
        self.index_type = index_type
        self.rows = []
        self.statements = []

    def execute(self, sql, **kwargs):
        assert kwargs == {"owner": "APP"}
        self.statements.append(sql)
        if "FROM all_tab_columns" in sql:
            self.rows = [
                ("ITEMS", "PART_A", "NUMBER", "N", None),
                ("ITEMS", "PART_B", "NUMBER", "N", None),
                ("ITEMS", "VALUE", "VARCHAR2", "Y", None),
                ("CHILD", "A", "NUMBER", "Y", None),
                ("CHILD", "B", "NUMBER", "Y", None),
            ]
        elif "FROM all_constraints c" in sql:
            self.rows = [
                ("CHILD", "FK_CHILD", "R", "A", "ITEMS", "ENABLED", "VALIDATED",
                 "NOT DEFERRABLE", "CASCADE", "PART_A", "APP"),
                ("CHILD", "FK_CHILD", "R", "B", "ITEMS", "ENABLED", "VALIDATED",
                 "NOT DEFERRABLE", "CASCADE", "PART_B", "APP"),
                ("ITEMS", "PK_ITEMS", "P", "PART_A", None, self.status, self.validated,
                 self.deferrable, None, None, None),
                ("ITEMS", "PK_ITEMS", "P", "PART_B", None, self.status, self.validated,
                 self.deferrable, None, None, None),
            ]
        elif "FROM all_ind_columns" in sql:
            self.rows = (
                [("IDX_ITEMS", "PART_A"), ("IDX_ITEMS", "PART_B")]
                if self.index_status else []
            )
        elif "FROM all_indexes" in sql:
            self.rows = (
                [("ITEMS", "IDX_ITEMS", "UNIQUE", self.index_status, self.index_type)]
                if self.index_status else []
            )
        else:
            raise AssertionError("Unexpected Oracle metadata query")

    def fetchall(self):
        return self.rows


def make_adapter():
    context = ConnectionContext(
        connection_id=ConnectionID.generate().value,
        engine="oracle", server_version="test", database_name="test", schema_name="APP",
        role_name="test", read_only=False, policy_set_id="test", secret_references={},
        capabilities=ConnectionCapabilities(
            transactional_ddl=False, savepoints=True, cancellation=True,
            preview_rollback_safe=False, write_observation=False,
        ),
    )
    return OracleEngineAdapter(context)


def snapshot(adapter, cursor):
    return SchemaSnapshot(
        connection_id=adapter.context.connection_id, capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64, tables=adapter._introspect_tables(cursor, "APP"),
        views=[], triggers=[], routines=[],
    )


def test_composite_key_requires_every_column_and_preserves_foreign_key():
    adapter = make_adapter()
    snap = snapshot(adapter, CatalogCursor())
    items = next(table for table in snap.tables if table.name == "ITEMS")
    child = next(table for table in snap.tables if table.name == "CHILD")
    assert items.constraints[0].columns == ["PART_A", "PART_B"]
    assert child.constraints[0].columns == ["A", "B"]
    assert child.constraints[0].referenced_columns == ["PART_A", "PART_B"]
    assert child.constraints[0].on_delete == "CASCADE"
    partial = analyze_statement(
        parse_statement("UPDATE items SET value='x' WHERE part_a=1", "oracle"),
        schema_snapshot=snap, dialect="oracle",
    )
    full = analyze_statement(
        parse_statement("UPDATE items SET value='x' WHERE part_a=1 AND part_b=2", "oracle"),
        schema_snapshot=snap, dialect="oracle",
    )
    assert partial.risk_class == "broad_write"
    assert evaluate_mode_policy(partial, "ask-on-elevated-risk").effect == "ask"
    assert full.risk_class == "bounded_write"


def test_disabled_unvalidated_or_deferrable_key_cannot_prove_bound():
    adapter = make_adapter()
    for cursor in (
        CatalogCursor(status="DISABLED"),
        CatalogCursor(validated="NOT VALIDATED"),
        CatalogCursor(deferrable="DEFERRABLE"),
        CatalogCursor(status=None),
    ):
        snap = snapshot(adapter, cursor)
        statement = parse_statement(
            "UPDATE items SET value='x' WHERE part_a=1 AND part_b=2", "oracle"
        )
        analyzed = analyze_statement(statement, schema_snapshot=snap, dialect="oracle")
        assert analyzed.risk_class == "broad_write"


def test_key_status_changes_object_fingerprint():
    adapter = make_adapter()
    enabled = snapshot(adapter, CatalogCursor())
    disabled = snapshot(adapter, CatalogCursor(status="DISABLED"))
    a = next(table for table in enabled.tables if table.name == "ITEMS")
    b = next(table for table in disabled.tables if table.name == "ITEMS")
    assert a.object_fingerprint != b.object_fingerprint


def test_only_valid_plain_unique_index_can_prove_oracle_key():
    adapter = make_adapter()
    statement = parse_statement(
        "UPDATE items SET value='x' WHERE part_a=1 AND part_b=2", "oracle"
    )
    valid = snapshot(adapter, CatalogCursor(status="DISABLED", index_status="VALID"))
    invalid = snapshot(adapter, CatalogCursor(status="DISABLED", index_status="UNUSABLE"))
    expression = snapshot(adapter, CatalogCursor(
        status="DISABLED", index_status="VALID", index_type="FUNCTION-BASED NORMAL"
    ))
    assert (
        analyze_statement(statement, schema_snapshot=valid, dialect="oracle").risk_class
        == "bounded_write"
    )
    assert (
        analyze_statement(statement, schema_snapshot=invalid, dialect="oracle").risk_class
        == "broad_write"
    )
    assert (
        analyze_statement(statement, schema_snapshot=expression, dialect="oracle").risk_class
        == "broad_write"
    )
    valid_table = next(t for t in valid.tables if t.name == "ITEMS")
    invalid_table = next(t for t in invalid.tables if t.name == "ITEMS")
    assert valid_table.object_fingerprint != invalid_table.object_fingerprint
