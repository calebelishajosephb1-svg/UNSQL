"""PostgreSQL catalog mapping tests; no live-server claim is made here."""

import pytest

from unsql.domain.contracts import SchemaSnapshot
from unsql.domain.ids import ConnectionID
from unsql.engines.postgres import _query_pg_tables
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


class Catalog:
    def __init__(self, deferrable, key_valid=True, compatible=True):
        self.deferrable = deferrable
        self.key_valid = key_valid
        self.compatible = compatible
        self.rows = []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params):
        assert params == ("public",)
        if "FROM pg_class c" in sql:
            self.rows = [{"relname": "items", "relrowsecurity": False}]
        elif "FROM information_schema.columns" in sql:
            self.rows = [
                {
                    "table_name": "items",
                    "column_name": "id",
                    "is_nullable": "NO",
                    "data_type": "integer",
                    "column_default": None,
                }
            ]
        elif "FROM information_schema.table_constraints" in sql:
            assert "tc.table_name = kcu.table_name" in sql
            assert "pi.indisvalid" in sql
            self.rows = [
                {
                    "table_name": "items",
                    "column_name": "id",
                    "is_deferrable": self.deferrable,
                    "key_valid": self.key_valid,
                    "comparison_compatible": self.compatible,
                }
            ]
        elif "FROM pg_index" in sql:
            assert "ix.indimmediate" in sql
            self.rows = []
        else:
            raise AssertionError("Unexpected catalog query")

    def fetchall(self):
        return self.rows


@pytest.mark.parametrize(
    ("setting", "valid", "compatible", "expected"),
    [
        ("NO", True, True, "bounded_write"),
        ("NO", True, False, "broad_write"),
        ("NO", True, None, "broad_write"),
        ("NO", False, True, "broad_write"),
        ("NO", None, True, "broad_write"),
        ("YES", True, True, "broad_write"),
        (None, True, True, "broad_write"),
    ],
)
def test_key_deferrability_controls_bounded_proof(setting, valid, compatible, expected):
    tables, _ = _query_pg_tables(Catalog(setting, valid, compatible), "public")
    snap = SchemaSnapshot(
        connection_id=ConnectionID.generate().value,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=tables,
        views=[],
        triggers=[],
        routines=[],
    )
    statement = parse_statement("UPDATE items SET id = 2 WHERE id = 1", "postgres")
    assert (
        analyze_statement(statement, dialect="postgres", schema_snapshot=snap).risk_class
        == expected
    )
