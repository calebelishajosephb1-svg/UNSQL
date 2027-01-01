"""Tests for connection discovery, wizard, error paths, and reconnection (Section 5)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from tests.unit.test_sqlite_adapter import make_context
from unsql.cli import _create_default_adapter
from unsql.domain.contracts import Actor
from unsql.domain.errors import ConfigurationError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.events.audit import AuditWriter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.testing.doubles import ScriptedProvider
from unsql.uiserver.protocol import (
    ClientHelloFrame,
    CommandFrame,
    SubmitRequestFrame,
    serialize_frame,
)
from unsql.uiserver.server import UIServer
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager


def _make_service(tmp_path: Path, db_name: str = "db1.sqlite") -> tuple[AppService, SqliteEngineAdapter]:
    db_path = tmp_path / db_name
    ctx = make_context(db_path=str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    audit = AuditWriter("ses_test", tmp_path / "audit")
    gateway = ExecutionGateway(
        adapter,
        approval_broker=ApprovalBroker(provider=HeadlessDenyApprovalBroker()),
        audit_writer=audit,
    )
    actor = Actor(kind="operator", id="test:op")
    orch = SessionOrchestrator(
        gateway=gateway,
        actor=actor,
        default_provider=ScriptedProvider(),
    )
    svc = AppService(
        gateway=gateway,
        orchestrator=orch,
        mode_manager=WorkflowModeManager(initial_mode="plan"),
        actor=actor,
        user_data_dir=tmp_path / "user_data",
    )
    return svc, adapter


def test_unsupported_scheme_fails_closed() -> None:
    with pytest.raises(ConfigurationError):
        _create_default_adapter("cockroachdb://user@localhost:26257/defaultdb")


def test_connection_discovery_failed_switch_and_reconnection(tmp_path: Path) -> None:
    svc, adapter1 = _make_service(tmp_path, "db1.sqlite")

    def make_db2() -> SqliteEngineAdapter:
        ctx2 = make_context(db_path=str(tmp_path / "db2.sqlite"))
        ad2 = SqliteEngineAdapter(ctx2)
        ad2.connect()
        return ad2

    def make_broken() -> SqliteEngineAdapter:
        raise RuntimeError("Missing password in keyring for db3")

    svc.connection_profiles["db1"] = lambda: adapter1
    svc.connection_profiles["db2"] = make_db2
    svc.connection_profiles["db3"] = make_broken

    # Discovery via /connections
    res_conns = svc.execute_command("/connections")
    assert res_conns.success is True
    assert "db1" in res_conns.output
    assert "db2" in res_conns.output

    # Failed switch to db3 leaves db1 active
    prior_db = svc.get_connection_info(include_tables=False)["database"]
    res_fail = svc.execute_command("/use db3")
    assert res_fail.success is False
    assert svc.get_connection_info(include_tables=False)["database"] == prior_db

    # Valid switch to db2 succeeds
    res_ok = svc.execute_command("/use db2")
    assert res_ok.success is True
    assert "db2.sqlite" in svc.get_connection_info(include_tables=False)["database"]

    # Disconnect and reconnect
    res_disc = svc.execute_command("/disconnect")
    assert res_disc.success is True
    assert svc.database_connected is False
    res_reconn = svc.execute_command("/use db2")
    assert res_reconn.success is True
    assert svc.database_connected is True
