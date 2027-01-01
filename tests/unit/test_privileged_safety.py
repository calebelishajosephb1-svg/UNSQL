"""Tests for privileged-session access and safety nets (replaces D-165)."""

from __future__ import annotations

import pytest

from tests.samples import sample
from unsql.config.connections import ConnectionDraft
from unsql.engines.base import PrivilegeInfo
from unsql.engines.db2 import parse_db2_dsn
from unsql.engines.mssql import parse_mssql_dsn
from unsql.engines.mysql import parse_mysql_dsn
from unsql.engines.oracle import parse_oracle_dsn
from unsql.engines.postgres import parse_managed_pg_dsn
from unsql.policy.privileged import classify_privileged_batch, split_statements


def test_all_engines_allow_admin_accounts_without_env_flags(monkeypatch) -> None:
    """SYS, SYSTEM, root, sa, db2inst1, postgres must parse without refusal."""
    monkeypatch.setattr("unsql.config.connections._require_driver", lambda *_args: None)
    pw = sample("password", 16)

    sys_cfg = parse_oracle_dsn(f"oracle://sys:{pw}@localhost:1521/FREEPDB1")
    assert sys_cfg["user"] == "sys"
    assert sys_cfg["auth_mode"] == "sysdba"

    sysoper_cfg = parse_oracle_dsn(f"oracle://sys:{pw}@localhost:1521/FREEPDB1?mode=sysoper")
    assert sysoper_cfg["auth_mode"] == "sysoper"

    system_cfg = parse_oracle_dsn(f"oracle://system:{pw}@localhost:1521/FREEPDB1")
    assert system_cfg["user"] == "system"
    assert system_cfg["auth_mode"] == "normal"

    draft = ConnectionDraft(
        engine="oracle", host="localhost", port=1521, user="sys",
        database="FREEPDB1", password=pw, auth_mode="sysdba",
    )
    assert "mode=sysdba" in draft.locator()

    assert parse_mysql_dsn(f"mysql://root:{pw}@127.0.0.1:3306/app").user == "root"
    assert parse_mssql_dsn(f"mssql://sa:{pw}@127.0.0.1:1433/master").user == "sa"
    assert parse_db2_dsn(f"db2://db2inst1:{pw}@127.0.0.1:50000/unsqldb").user == "db2inst1"
    assert parse_managed_pg_dsn(f"postgresql://postgres:{pw}@db.example:5432/unsql_test_db?sslmode=require").user == "postgres"


@pytest.mark.parametrize(
    ("engine", "sql", "expect_typed"),
    [
        ("oracle", "DROP TABLE customers", True),
        ("oracle", "TRUNCATE TABLE customers", True),
        ("oracle", "ALTER SYSTEM SET open_cursors = 400", True),
        ("postgres", "ALTER DATABASE app_db SET work_mem = '64MB'", True),
        ("mysql", "GRANT ALL PRIVILEGES ON *.* TO 'alice'@'%'", True),
        ("mssql", "CREATE LOGIN bad_user WITH PASSWORD = 'x'", True),
        ("oracle", "UPDATE SYS.USER$ SET name = 'x' WHERE user# = 1", True),
        ("postgres", "DELETE FROM orders", True),
        ("mysql", "UPDATE orders SET status = 'cancelled'", True),
        ("db2", "CALL SYSPROC.ADMIN_CMD('REORG TABLE t')", False),
        ("oracle", "MYSTERY_ADMIN_DIRECTIVE foo bar", True),
        ("sqlite", "SELECT 1", False),
    ],
)
def test_privileged_classifier_enforces_manual_and_typed_confirmation(
    engine: str, sql: str, expect_typed: bool,
) -> None:
    batch = classify_privileged_batch(sql, engine, "appdb")
    if sql == "SELECT 1":
        assert batch.requires_manual_approval is False
        assert batch.requires_typed_confirmation is False
    else:
        assert batch.requires_manual_approval is True
        assert batch.requires_typed_confirmation is expect_typed
        if expect_typed:
            assert batch.confirmation_target


def test_batch_checks_each_statement_separately_and_handles_procedural_blocks() -> None:
    batch = classify_privileged_batch(
        "SELECT 1; -- safe read\nDROP TABLE audit_logs;",
        "postgres",
        "appdb",
    )
    assert len(batch.statements) == 2
    assert batch.requires_manual_approval is True
    assert batch.requires_typed_confirmation is True
    assert batch.confirmation_target == "audit_logs"

    proc_parts = split_statements("BEGIN DELETE FROM t; END; SELECT 1;")
    assert len(proc_parts) == 2
    proc_batch = classify_privileged_batch("BEGIN DELETE FROM t; END;", "oracle", "FREEPDB1")
    assert proc_batch.requires_manual_approval is True
    assert proc_batch.requires_typed_confirmation is True


def test_auto_commit_reported_honestly() -> None:
    assert classify_privileged_batch("CREATE TABLE t (id INT)", "oracle", "FREEPDB1").auto_commits is True
    assert classify_privileged_batch("CREATE TABLE t (id INT)", "mysql", "app").auto_commits is True
    assert classify_privileged_batch("CREATE TABLE t (id INT)", "postgres", "app").auto_commits is False
    assert classify_privileged_batch("UPDATE t SET a = 1 WHERE id = 1", "oracle", "FREEPDB1").auto_commits is False


def test_privilege_info_dataclass_defaults() -> None:
    info = PrivilegeInfo(is_privileged=True, roles=("DBA", "SYSDBA"), reason="test", auth_mode="sysdba")
    assert info.is_privileged is True
    assert "SYSDBA" in info.roles
