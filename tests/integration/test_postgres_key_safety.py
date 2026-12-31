"""Live key-proof regression against an explicitly disposable PostgreSQL service."""

from __future__ import annotations

import os
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from unsql.domain.contracts import SchemaSnapshot
from unsql.domain.ids import ConnectionID
from unsql.engines.postgres import _query_pg_tables
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


@pytest.mark.real_engine
def test_postgres_collation_and_deferred_key_proofs() -> None:
    if os.environ.get("UNSQL_TEST_POSTGRES_DISPOSABLE") != "1":
        pytest.fail("This test requires an explicitly disposable PostgreSQL database")
    schema = "unsql_key_test_" + uuid.uuid4().hex
    with psycopg.connect(
        host=os.environ["UNSQL_TEST_POSTGRES_HOST"],
        port=int(os.environ["UNSQL_TEST_POSTGRES_PORT"]),
        user=os.environ["UNSQL_TEST_POSTGRES_USER"],
        password=os.environ["UNSQL_TEST_POSTGRES_PASSWORD"],
        dbname=os.environ["UNSQL_TEST_POSTGRES_DB"],
        row_factory=dict_row,
    ) as conn:
        try:
            conn.execute(sql.SQL("CREATE SCHEMA {} ").format(sql.Identifier(schema)))
            conn.execute(
                sql.SQL(
                    "CREATE COLLATION {}.case_insensitive "
                    "(provider=icu, locale='und-u-ks-level2', deterministic=false)"
                ).format(sql.Identifier(schema))
            )
            conn.execute(
                sql.SQL(
                    "CREATE TABLE {}.collated (name text COLLATE {}.case_insensitive, val integer)"
                ).format(sql.Identifier(schema), sql.Identifier(schema))
            )
            conn.execute(
                sql.SQL(
                    'CREATE UNIQUE INDEX collated_binary ON {}.collated (name COLLATE "C")'
                ).format(sql.Identifier(schema))
            )
            conn.execute(
                sql.SQL("INSERT INTO {}.collated VALUES ('a',0),('A',0)").format(
                    sql.Identifier(schema)
                )
            )
            count = conn.execute(
                sql.SQL("SELECT count(*) AS n FROM {}.collated WHERE name='a'").format(
                    sql.Identifier(schema)
                )
            ).fetchone()
            assert count is not None
            assert count["n"] == 2
            conn.execute(
                sql.SQL(
                    "CREATE TABLE {}.deferred "
                    "(id integer PRIMARY KEY DEFERRABLE INITIALLY DEFERRED, "
                    "val integer)"
                ).format(sql.Identifier(schema))
            )
            conn.execute(
                sql.SQL("INSERT INTO {}.deferred VALUES (1,0),(1,0)").format(sql.Identifier(schema))
            )
            conn.execute(
                sql.SQL("CREATE TABLE {}.immediate (id integer PRIMARY KEY, val integer)").format(
                    sql.Identifier(schema)
                )
            )
            conn.execute(
                sql.SQL("CREATE TABLE {}.indexed (code integer, val integer)").format(
                    sql.Identifier(schema)
                )
            )
            conn.execute(
                sql.SQL("CREATE UNIQUE INDEX unique_code ON {}.indexed (code)").format(
                    sql.Identifier(schema)
                )
            )
            tables, _ = _query_pg_tables(conn, schema)
            snapshot = SchemaSnapshot(
                connection_id=ConnectionID.generate().value,
                capture_time="2026-11-06T00:00:00Z",
                schema_fingerprint="0" * 64,
                tables=tables,
                views=[],
                triggers=[],
                routines=[],
            )
            for statement, risk in [
                ("UPDATE collated SET val=1 WHERE name='a'", "broad_write"),
                ("UPDATE deferred SET val=1 WHERE id=1", "broad_write"),
                ("UPDATE immediate SET val=1 WHERE id=1", "bounded_write"),
                ("UPDATE indexed SET val=1 WHERE code=1", "bounded_write"),
            ]:
                parsed = parse_statement(statement, "postgres")
                assert (
                    analyze_statement(
                        parsed, schema_snapshot=snapshot, dialect="postgres"
                    ).risk_class
                    == risk
                )
        finally:
            conn.rollback()
