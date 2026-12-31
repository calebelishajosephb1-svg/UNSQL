"""Unit tests for normalized SQLite introspection and cryptographic schema fingerprinting.

Enforces D-75, D-121, and INV-05.
"""

from __future__ import annotations

import pathlib

import pytest

from unsql.domain.contracts import ConnectionCapabilities, ConnectionContext
from unsql.domain.errors import ValidationError
from unsql.engines.introspection import introspect_sqlite
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement


def make_context(
    db_path: str = ":memory:",
    *,
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
) -> ConnectionContext:
    return ConnectionContext(
        connection_id=connection_id,
        engine="sqlite",
        server_version="3.45.0",
        database_name=db_path,
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )


def test_unknown_trigger_header_fails_closed_for_all_write_events(tmp_path: pathlib.Path) -> None:
    adapter = SqliteEngineAdapter(make_context(str(tmp_path / "quoted-trigger.db")))
    with adapter:
        assert adapter.raw_connection is not None
        raw = adapter.raw_connection
        raw.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value INTEGER)")
        raw.execute('CREATE TRIGGER "update audit" AFTER UPDATE ON items BEGIN SELECT 1; END')
        snapshot = introspect_sqlite(adapter)
        trigger = next(trigger for trigger in snapshot.triggers if trigger.name == "update audit")
        assert set(trigger.events) == {"insert", "update", "delete"}
        statement = parse_statement("UPDATE items SET value = 1 WHERE id = 1", "sqlite")
        analyzed = analyze_statement(statement, schema_snapshot=snapshot, dialect="sqlite")
        assert analyzed.risk_class == "broad_write"


def test_trigger_text_in_comment_cannot_spoof_its_event(tmp_path: pathlib.Path) -> None:
    adapter = SqliteEngineAdapter(make_context(str(tmp_path / "comment-trigger.db")))
    with adapter:
        assert adapter.raw_connection is not None
        raw = adapter.raw_connection
        raw.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value INTEGER)")
        raw.execute(
            "CREATE /* CREATE TRIGGER decoy AFTER INSERT ON items */ "
            "TRIGGER actual AFTER UPDATE ON items BEGIN SELECT 1; END"
        )
        snapshot = introspect_sqlite(adapter)
        trigger = next(trigger for trigger in snapshot.triggers if trigger.name == "actual")
        assert "update" in trigger.events
        statement = parse_statement("UPDATE items SET value = 1 WHERE id = 1", "sqlite")
        assert analyze_statement(statement, schema_snapshot=snapshot).risk_class == "broad_write"


def test_attached_schema_disables_complete_dependency_claim(tmp_path: pathlib.Path) -> None:
    adapter = SqliteEngineAdapter(make_context(str(tmp_path / "attached.db")))
    with adapter:
        assert adapter.raw_connection is not None
        raw = adapter.raw_connection
        raw.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value INTEGER)")
        initial = introspect_sqlite(adapter)
        assert initial.dependency_coverage_complete
        raw.execute("ATTACH DATABASE ':memory:' AS external_scope")
        attached = introspect_sqlite(adapter)
        assert not attached.dependency_coverage_complete
        assert attached.schema_fingerprint != initial.schema_fingerprint


@pytest.mark.parametrize(
    ("ddl", "inserts", "predicate"),
    [
        (
            "CREATE TABLE items(name TEXT COLLATE NOCASE, value INTEGER);"
            "CREATE UNIQUE INDEX unique_name ON items(name COLLATE BINARY);",
            "INSERT INTO items VALUES ('a', 0), ('A', 0);",
            "name = 'a'",
        ),
        (
            "CREATE TABLE items(name TEXT COLLATE NOCASE, value INTEGER, "
            "PRIMARY KEY(name COLLATE BINARY));",
            "INSERT INTO items VALUES ('a', 0), ('A', 0);",
            "name = 'a'",
        ),
        (
            'CREATE TABLE items(name TEXT, "None" TEXT, value INTEGER);'
            "CREATE UNIQUE INDEX unique_expression ON items(lower(name));",
            "INSERT INTO items VALUES ('first', 'same', 0), ('second', 'same', 0);",
            '"None" = \'same\'',
        ),
    ],
)
def test_sqlite_unproven_index_does_not_bound_multirow_update(
    tmp_path: pathlib.Path, ddl: str, inserts: str, predicate: str
) -> None:
    with SqliteEngineAdapter(make_context(str(tmp_path / "collation.db"))) as adapter:
        assert adapter.raw_connection is not None
        raw = adapter.raw_connection
        raw.executescript(ddl + inserts)
        assert raw.execute(f"SELECT COUNT(*) FROM items WHERE {predicate}").fetchone()[0] == 2  # noqa: S608
        snapshot = introspect_sqlite(adapter)
        statement = parse_statement(f"UPDATE items SET value = 1 WHERE {predicate}", "sqlite")  # noqa: S608
        assert (
            analyze_statement(statement, schema_snapshot=snapshot, dialect="sqlite").risk_class
            == "broad_write"
        )


@pytest.mark.parametrize(
    ("ddl", "predicate"),
    [
        ("CREATE TABLE items(id INTEGER PRIMARY KEY, value INTEGER)", "id = 1"),
        (
            "CREATE TABLE items(name TEXT, value INTEGER);"
            "CREATE UNIQUE INDEX unique_name ON items(name);",
            "name = 'a'",
        ),
    ],
)
def test_sqlite_default_comparison_proves_safe_keys(
    tmp_path: pathlib.Path, ddl: str, predicate: str
) -> None:
    with SqliteEngineAdapter(make_context(str(tmp_path / "binary.db"))) as adapter:
        assert adapter.raw_connection is not None
        adapter.raw_connection.executescript(ddl)
        statement = parse_statement(f"UPDATE items SET value = 1 WHERE {predicate}", "sqlite")  # noqa: S608
        assert analyze_statement(
            statement, schema_snapshot=introspect_sqlite(adapter), dialect="sqlite"
        ).risk_class == "bounded_write"


@pytest.mark.invariant("INV-05", "positive")
def test_introspect_tables_columns_and_fk_actions(tmp_path: pathlib.Path) -> None:
    """Introspect tables, columns, constraints, and foreign key actions (D-121)."""
    db_file = tmp_path / "tables_schema.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit(
            "CREATE TABLE orgs ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "  slug TEXT NOT NULL UNIQUE, "
            "  name TEXT NOT NULL"
            ");"
        )
        adapter.execute_unit(
            "CREATE TABLE users ("
            "  id INTEGER NOT NULL, "
            "  org_id INTEGER NOT NULL, "
            "  email TEXT NOT NULL, "
            "  active INTEGER DEFAULT 1, "
            "  created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
            "  PRIMARY KEY (id, org_id), "
            "  FOREIGN KEY (org_id) REFERENCES orgs(id) ON DELETE CASCADE ON UPDATE RESTRICT"
            ");"
        )

        snapshot = introspect_sqlite(adapter)

        # Internal sqlite_sequence table is excluded (D-75)
        table_names = [t.name for t in snapshot.tables]
        assert "sqlite_sequence" not in table_names
        assert table_names == ["orgs", "users"]

        orgs_meta = next(t for t in snapshot.tables if t.name == "orgs")
        assert len(orgs_meta.columns) == 3
        slug_col = next(c for c in orgs_meta.columns if c.name == "slug")
        assert slug_col.nullable is False
        assert slug_col.data_type == "TEXT"

        users_meta = next(t for t in snapshot.tables if t.name == "users")
        assert len(users_meta.columns) == 5

        pk_cons = next(k for k in users_meta.constraints if k.type == "primary_key")
        assert pk_cons.columns == ["id", "org_id"]

        fk_cons = next(k for k in users_meta.constraints if k.type == "foreign_key")
        assert fk_cons.referenced_table == "orgs"
        assert fk_cons.columns == ["org_id"]
        assert fk_cons.on_delete == "CASCADE"
        assert fk_cons.on_update == "RESTRICT"


def test_generated_columns_and_temporary_schema_objects_are_visible(tmp_path: pathlib.Path) -> None:
    adapter = SqliteEngineAdapter(make_context(str(tmp_path / "temp_objects.db")))
    with adapter:
        conn = adapter.raw_connection
        assert conn is not None
        conn.executescript(
            "CREATE TABLE parent(id INTEGER PRIMARY KEY, n INTEGER, "
            "doubled INTEGER GENERATED ALWAYS AS (n * 2) VIRTUAL, "
            "tripled INTEGER GENERATED ALWAYS AS (n * 3) STORED);"
            "CREATE TEMP TABLE scratch(id INTEGER PRIMARY KEY, label TEXT);"
            "CREATE INDEX temp.scratch_label ON scratch(label);"
            "CREATE TEMP VIEW scratch_view AS SELECT id FROM scratch;"
            "CREATE TEMP TRIGGER temp_guard AFTER INSERT ON main.parent BEGIN SELECT 1; END;"
        )
        snapshot = introspect_sqlite(adapter)
        parent = next(table for table in snapshot.tables if table.name == "parent")
        assert {column.name for column in parent.columns} == {"id", "n", "doubled", "tripled"}
        scratch = next(table for table in snapshot.tables if table.name == "scratch")
        assert {column.name for column in scratch.columns} == {"id", "label"}
        assert any(index.name == "scratch_label" for index in scratch.indexes)
        assert any(view.name == "scratch_view" for view in snapshot.views)
        assert any(trigger.name == "temp_guard" for trigger in snapshot.triggers)
        analyzed = analyze_statement(
            parse_statement("INSERT INTO parent (id, n) VALUES (1, 2)"),
            schema_snapshot=snapshot,
        )
        assert analyzed.risk_class == "broad_write"
        assert any("temp_guard" in finding for finding in analyzed.validation_findings)


def test_sqlite_like_names_are_not_mistaken_for_internal_objects(tmp_path: pathlib.Path) -> None:
    adapter = SqliteEngineAdapter(make_context(str(tmp_path / "names.db")))
    with adapter:
        conn = adapter.raw_connection
        assert conn is not None
        conn.executescript(
            "CREATE TABLE sqliteXreport(id INTEGER);"
            "CREATE TEMP TABLE sqliteYscratch(id INTEGER);"
            "CREATE VIEW sqliteZview AS SELECT id FROM sqliteXreport;"
        )
        snapshot = introspect_sqlite(adapter)
        assert {table.name for table in snapshot.tables} == {"sqliteXreport", "sqliteYscratch"}
        assert {view.name for view in snapshot.views} == {"sqliteZview"}


def test_temporary_schema_changes_the_fingerprint_and_drop_restores_it(
    tmp_path: pathlib.Path,
) -> None:
    adapter = SqliteEngineAdapter(make_context(str(tmp_path / "temp_fingerprint.db")))
    with adapter:
        conn = adapter.raw_connection
        assert conn is not None
        conn.execute("CREATE TABLE parent(id INTEGER)")
        baseline = introspect_sqlite(adapter).schema_fingerprint
        conn.execute("CREATE TEMP TABLE scratch(id INTEGER)")
        assert introspect_sqlite(adapter).schema_fingerprint != baseline
        conn.execute("DROP TABLE temp.scratch")
        assert introspect_sqlite(adapter).schema_fingerprint == baseline


@pytest.mark.parametrize("temporary", [
    "CREATE TEMP TABLE accounts(id INTEGER)",
    "CREATE TEMP VIEW accounts AS SELECT id FROM main.accounts",
])
def test_temporary_object_shadowing_main_fails_closed(tmp_path, temporary) -> None:
    adapter = SqliteEngineAdapter(make_context(str(tmp_path / "shadow.db")))
    with adapter:
        conn = adapter.raw_connection
        assert conn is not None
        conn.execute("CREATE TABLE accounts(id INTEGER)")
        conn.execute(temporary)
        with pytest.raises(ValidationError, match="shadows"):
            introspect_sqlite(adapter)
        assert conn.execute("SELECT COUNT(*) FROM main.accounts").fetchone()[0] == 0


@pytest.mark.invariant("INV-05", "positive")
def test_introspect_views_triggers_and_indexes(tmp_path: pathlib.Path) -> None:
    """Introspect views, triggers, and partial/unique indexes."""
    db_file = tmp_path / "objects_schema.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)

    with adapter:
        adapter.execute_unit("CREATE TABLE items (id INT PRIMARY KEY, name TEXT, active INT);")
        adapter.execute_unit("CREATE UNIQUE INDEX idx_items_name ON items(name);")
        adapter.execute_unit("CREATE INDEX idx_items_active ON items(id) WHERE active = 1;")
        adapter.execute_unit(
            "CREATE VIEW active_items AS SELECT id, name FROM items WHERE active = 1;"
        )
        adapter.execute_unit(
            "CREATE TRIGGER trg_item_ins AFTER INSERT ON items "
            "WHEN (NEW.active = 1) "
            "BEGIN "
            "  SELECT 1; "
            "END;"
        )

        snapshot = introspect_sqlite(adapter)

        # Check indexes
        items_meta = snapshot.tables[0]
        assert len(items_meta.indexes) >= 2
        uq_idx = next(i for i in items_meta.indexes if i.name == "idx_items_name")
        assert uq_idx.unique is True
        part_idx = next(i for i in items_meta.indexes if i.name == "idx_items_active")
        assert part_idx.partial is True

        # Check view
        assert len(snapshot.views) == 1
        assert snapshot.views[0].name == "active_items"
        view_cols = [c.name for c in snapshot.views[0].columns]
        assert "id" in view_cols
        assert "name" in view_cols

        # Check trigger
        assert len(snapshot.triggers) == 1
        trg = snapshot.triggers[0]
        assert trg.name == "trg_item_ins"
        assert trg.timing == "after"
        assert trg.events == ["insert"]
        assert trg.when_clause is not None
        assert "NEW.active = 1" in trg.when_clause


@pytest.mark.invariant("INV-05", "positive")
def test_schema_fingerprint_determinism_and_order_invariance(tmp_path: pathlib.Path) -> None:
    """Two databases with same schema in different creation order match fingerprints (D-75)."""
    db1 = tmp_path / "db1.db"
    db2 = tmp_path / "db2.db"

    # DB 1: Create table A then table B
    adapter1 = SqliteEngineAdapter(make_context(str(db1)))
    with adapter1:
        adapter1.execute_unit("CREATE TABLE alpha (id INT PRIMARY KEY, name TEXT);")
        adapter1.execute_unit("CREATE TABLE beta (id INT PRIMARY KEY, alpha_id INT);")
        adapter1.execute_unit("CREATE VIEW v_alpha AS SELECT id FROM alpha;")
        snap1 = introspect_sqlite(adapter1)

    # DB 2: Create table B then table A
    adapter2 = SqliteEngineAdapter(make_context(str(db2)))
    with adapter2:
        adapter2.execute_unit("CREATE TABLE beta (id INT PRIMARY KEY, alpha_id INT);")
        adapter2.execute_unit("CREATE TABLE alpha (id INT PRIMARY KEY, name TEXT);")
        adapter2.execute_unit("CREATE VIEW v_alpha AS SELECT id FROM alpha;")
        snap2 = introspect_sqlite(adapter2)

    assert snap1.schema_fingerprint == snap2.schema_fingerprint
    assert snap1.tables[0].object_fingerprint == snap2.tables[0].object_fingerprint
    assert snap1.tables[1].object_fingerprint == snap2.tables[1].object_fingerprint
    assert snap1.views[0].object_fingerprint == snap2.views[0].object_fingerprint


def test_schema_fingerprint_sensitivity_to_structural_changes(tmp_path: pathlib.Path) -> None:
    """Modifications to columns or foreign key actions alter fingerprint (D-121)."""
    base_db = tmp_path / "base.db"
    with SqliteEngineAdapter(make_context(str(base_db))) as adapter:
        adapter.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        adapter.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  p_id INT REFERENCES parent(id) ON DELETE CASCADE"
            ");"
        )
        base_snap = introspect_sqlite(adapter)

    # 1. Modify column
    mod_col_db = tmp_path / "mod_col.db"
    with SqliteEngineAdapter(make_context(str(mod_col_db))) as adapter:
        adapter.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        adapter.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  p_id INT REFERENCES parent(id) ON DELETE CASCADE, "
            "  extra TEXT"
            ");"
        )
        mod_col_snap = introspect_sqlite(adapter)
    assert mod_col_snap.schema_fingerprint != base_snap.schema_fingerprint

    # 2. Modify foreign key action (CASCADE -> SET NULL per D-121)
    mod_fk_db = tmp_path / "mod_fk.db"
    with SqliteEngineAdapter(make_context(str(mod_fk_db))) as adapter:
        adapter.execute_unit("CREATE TABLE parent (id INT PRIMARY KEY);")
        adapter.execute_unit(
            "CREATE TABLE child ("
            "  id INT PRIMARY KEY, "
            "  p_id INT REFERENCES parent(id) ON DELETE SET NULL"
            ");"
        )
        mod_fk_snap = introspect_sqlite(adapter)
    assert mod_fk_snap.schema_fingerprint != base_snap.schema_fingerprint
    assert (
        mod_fk_snap.tables[0].object_fingerprint != base_snap.tables[0].object_fingerprint
        or mod_fk_snap.tables[1].object_fingerprint != base_snap.tables[1].object_fingerprint
    )
