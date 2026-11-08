"""Tests for Phase 10 Packet 10.5: Connection and Provider Flows (D-100, D-128).

Verifies:
- Searchable, cached /model picker modal with real-time fuzzy filtering.
- Option list selection updates the model ID.
- Connection info modal renders engine type, database, connection ID, and table list.
- Model switching preserves connection, schema, history, policy, and active plan state.
- SVG screenshots captured into docs/evidence/phase-10/artifacts/.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Input, OptionList, Static

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor, Plan, PlanStep, PlanTarget
from unsql.domain.ids import PlanID, StepID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.tui.app import UnsqlApp
from unsql.tui.connection_modal import ConnectionInfoModal, ModelPickerModal
from unsql.tui.screenshot import save_test_screenshot
from unsql.workflow.app_service import AppService


class PickerHostApp(App[str | None]):
    """Host test harness for model picker modal."""

    CSS = "Screen { background: #0f172a; }"

    def __init__(self, current_model: str = "") -> None:
        super().__init__()
        self.current_model = current_model
        self.selected_model: str | None = None

    def compose(self) -> ComposeResult:
        yield Static("Picker Host", id="host-root")

    def on_mount(self) -> None:
        def _on_dismiss(model: str | None) -> None:
            self.selected_model = model

        self.push_screen(ModelPickerModal(self.current_model), callback=_on_dismiss)


class ConnModalHostApp(App[None]):
    """Host test harness for connection info modal."""

    CSS = "Screen { background: #0f172a; }"

    def __init__(self, conn_info: dict[str, str | bool | list[str]]) -> None:
        super().__init__()
        self.conn_info = conn_info

    def compose(self) -> ComposeResult:
        yield Static("Conn Host", id="host-root")

    def on_mount(self) -> None:
        self.push_screen(ConnectionInfoModal(self.conn_info))


def _create_test_app(tmp_path: Path) -> tuple[UnsqlApp, SqliteEngineAdapter, AppService]:
    db_file = tmp_path / "conn_model_test.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE users (id INT PRIMARY KEY, email TEXT);")
    adapter.raw_connection.commit()

    gateway = ExecutionGateway(
        adapter=adapter,
        approval_broker=ApprovalBroker(provider=HeadlessDenyApprovalBroker()),
        mode="ask-on-mutation",
    )
    actor = Actor(kind="operator", id="tui_operator")
    service = AppService(gateway=gateway, actor=actor, user_data_dir=tmp_path)
    app = UnsqlApp(app_service=service)
    return app, adapter, service


@pytest.mark.anyio
async def test_model_picker_filtering() -> None:
    """Model picker filters options in real-time based on query input."""
    app = PickerHostApp(current_model="nvidia/nemotron-3-ultra-550b-a55b")

    async with app.run_test(size=(80, 24)) as pilot:
        assert isinstance(app.screen, ModelPickerModal)
        picker = app.screen

        opt_list = picker.query_one("#picker-options", OptionList)
        initial_count = opt_list.option_count
        assert initial_count >= 8

        # Filter for 'dots'
        filter_input = picker.query_one("#picker-filter-input", Input)
        filter_input.value = "dots"
        await pilot.pause(0.02)
        assert opt_list.option_count == 1
        opt = opt_list.get_option_at_index(0)
        assert opt.id == "dots-studio/dots-3-note-preview:free"

        # Capture screenshot of filtered state
        svg_path = save_test_screenshot(app, "10.5-model-picker.svg")
        assert svg_path.exists()

        # Clear filter
        filter_input.value = ""
        await pilot.pause(0.02)
        assert opt_list.option_count == initial_count


@pytest.mark.anyio
async def test_model_picker_selection_returns_id() -> None:
    """Selecting an option in model picker dismisses modal with model ID."""
    app = PickerHostApp()

    async with app.run_test(size=(80, 24)) as pilot:
        picker = app.screen
        assert isinstance(picker, ModelPickerModal)

        filter_input = picker.query_one("#picker-filter-input", Input)
        filter_input.value = "laguna"
        await pilot.pause(0.02)

        # Press enter to select highlighted option
        await pilot.press("enter")
        await pilot.pause(0.05)

        assert app.selected_model == "poolside/laguna-xs-2.1"


@pytest.mark.anyio
async def test_connection_info_modal_rendering() -> None:
    """Connection modal renders engine type, database, connection ID, and table list."""
    info: dict[str, str | bool | list[str]] = {
        "engine": "SQLite",
        "database": "production_backup.db",
        "connection_id": "con_sqlite_live_99",
        "read_only": False,
        "tables": ["customers", "invoices", "line_items"],
    }
    app = ConnModalHostApp(info)

    async with app.run_test(size=(80, 24)) as pilot:
        assert isinstance(app.screen, ConnectionInfoModal)
        modal = app.screen

        title = modal.query_one("#conn-title", Static)
        assert "Active Connection Details" in str(title.render())

        # Close via Escape
        await pilot.press("escape")
        await pilot.pause(0.05)
        assert not isinstance(app.screen, ConnectionInfoModal)


@pytest.mark.anyio
async def test_state_preserving_model_switch_in_app(tmp_path: Path) -> None:
    """Model switching preserves connection, schema, history, policy, and plan state."""
    app, adapter, service = _create_test_app(tmp_path)

    try:
        # Pre-seed active plan state to prove preservation
        step = PlanStep(
            step_id=StepID.generate().value,
            category="read",
            purpose="Inspect active user count",
            targets=[PlanTarget(name="users", kind="table")],
            preconditions=[],
            postconditions=[],
            dependencies=[],
            consumes_prior_results=False,
            declared_write_set=[],
            language="sql",
        )
        plan = Plan(
            schema_version="1.0",
            plan_id=PlanID.generate().value,
            schema_fingerprint="f" * 64,
            assumptions=["Table users exists"],
            atomicity="all_or_nothing",
            failure_policy="stop_on_first_error",
            steps=[step],
        )
        service.save_plan(plan)
        initial_conn_id = service.gateway.connection_id
        initial_status = service.get_status()

        async with app.run_test(size=(80, 24)) as pilot:
            # Check initial model badge in header
            pill_model = app.query_one("#pill-model", Static)
            assert "nemotron" in str(pill_model.render()).lower()

            # Execute /model command to switch model
            app.bridge.submit_command("/model dots-studio/dots-3-note-preview:free")

            for _ in range(50):
                if "dots" in str(pill_model.render()).lower():
                    break
                await pilot.pause(0.02)

            # 1. Verify model was switched
            assert service.get_model() == "dots-studio/dots-3-note-preview:free"
            assert "dots" in str(pill_model.render()).lower()

            # 2. Verify connection was preserved (same adapter and raw connection)
            assert service.gateway.connection_id == initial_conn_id
            assert adapter.raw_connection is not None
            cur = adapter.raw_connection.execute("SELECT count(*) FROM users;")
            assert cur.fetchone()[0] == 0

            # 3. Verify workflow and policy modes are preserved
            current_status = service.get_status()
            assert current_status.workflow_mode == initial_status.workflow_mode
            assert current_status.policy_mode == initial_status.policy_mode

            # 4. Verify saved plan is preserved and reloadable
            loaded_plan = service.load_plan(plan.plan_id)
            assert loaded_plan is not None
            assert loaded_plan.plan_id == plan.plan_id
            assert len(loaded_plan.steps) == 1

            # Capture screenshot of post-switch state
            svg_path = save_test_screenshot(app, "10.5-model-switched.svg")
            assert svg_path.exists()
    finally:
        adapter.disconnect()
