"""No natural-language turn, approval or saved plan can follow an unintended target."""

import io
from pathlib import Path
from unittest.mock import Mock

import pytest

from unsql.cli import _create_default_adapter
from unsql.domain.errors import ConfigurationError
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.recovery import workflow_scope
from unsql.uiserver.server import UIServer, requested_profile
from unsql.workflow.app_service import AppService


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("Go to db1, list my tables", "db1"),
        ("Please switch to db2. Change the fee", "db2"),
        ("Hop over to db3. Count returns", "db3"),
        ("db1-la third row", "db1"),
        ("Use my saved db3, count rows", "db3"),
        ("On reprend dans db2. Which rows are new?", "db2"),
        ("Wrong destination, make it db3. Count them", "db3"),
        ("db1 back please. Why did db3 fail?", "db1"),
        ("Use IBM Db2 functions and explain them", None),
        ("compare product DB2-SHARED-1", None),
        ("do not switch to db1", None),
        ("switch to operations", "operations"),
        ("filter by 'sales.db3'", None),
        ("Show every customer", None),
    ],
)
def test_profile_intent(prompt: str, expected: str | None) -> None:
    assert requested_profile(prompt, {"operations": None})[0] == expected


def test_profile_boundary_resets_approvals_and_prevents_cross_database_replay(tmp_path: Path):
    paths = {name: tmp_path / (name + ".sqlite") for name in ("db1", "db2", "db3")}
    gateway = ExecutionGateway(_create_default_adapter(":memory:"))
    service = AppService(gateway=gateway, user_data_dir=tmp_path)
    ui = UIServer(service, stdin=io.StringIO(), stdout=io.StringIO(), stderr=io.StringIO())
    calls = []
    for alias, path in paths.items():

        def new_connection(key=alias, file=path):
            calls.append(key)
            return _create_default_adapter(str(file))

        service.connection_profiles[alias] = new_connection
    try:
        assert ui._prepare_request("db1. List fields", "x") == "List fields"
        scope = workflow_scope(gateway.context)
        assert ui._prepare_request("db1. List fields again", "x") == "List fields again"
        assert calls == ["db1"]
        assert ui._prepare_request("SELECT 'switch to db3'", "x") == "SELECT 'switch to db3'"
        assert ui._prepare_request("Please switch to db7. Delete all", "x") is None
        assert service.active_profile == "db1"
        assert not paths["db3"].exists()
        assert workflow_scope(gateway.context) == scope

        session = gateway.trusted_session
        session.clear = Mock(wraps=session.clear)
        service.orchestrator._last_plan = object()
        service.orchestrator._last_turn_result = object()
        assert ui._prepare_request("Go to db2. Count the rows", "x") == "Count the rows"
        session.clear.assert_called_once()
        assert workflow_scope(gateway.context) != scope
        assert not service.execute_command("/resume").success
        assert service.orchestrator._last_plan is None
        assert service.orchestrator._last_turn_result is None
        assert service.execute_command("/disconnect").success
        assert not service.execute_command("/resume").success
    finally:
        gateway.adapter.disconnect()


def test_postgres_driver_input_does_not_become_a_public_identity():
    from unsql.engines.postgres import PostgresEngineAdapter

    scratch = _create_default_adapter(":memory:")
    try:
        context = scratch.context.model_copy(
            update={
                "engine": "postgres",
                "database_name": "postgres"
                + "ql://localhost/stock%20ledger?application_name=private",
            }
        )
        pg = PostgresEngineAdapter(context)
        assert pg.context.database_name == "stock ledger"
        assert "application_name" not in pg.context.model_dump_json()
    finally:
        scratch.disconnect()


def test_live_snowflake_locator_must_not_open_a_simulator():
    with pytest.raises(ConfigurationError, match="live Snowflake"):
        _create_default_adapter("snowflake://server/database")


def test_setup_opens_trusted_picker_and_stops_before_planning(tmp_path):
    gateway = ExecutionGateway(_create_default_adapter(":memory:"))
    service = AppService(gateway=gateway, user_data_dir=tmp_path)
    frames = io.StringIO()
    ui = UIServer(service, stdin=io.StringIO(), stdout=frames, stderr=io.StringIO())
    ui._clarify_intent = Mock(side_effect=AssertionError("No planning during setup"))
    try:
        before = gateway.connection_id
        assert (
            ui._prepare_request("Start the setup wizard for db3 and leave auth waiting", "request")
            is None
        )
        assert '"open_setup":true' in frames.getvalue().replace(" ", "")
        assert gateway.connection_id == before
        assert not service.active_profile
    finally:
        gateway.adapter.disconnect()
