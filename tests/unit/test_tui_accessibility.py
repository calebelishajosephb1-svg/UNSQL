"""Tests for Phase 10 Packet 10.7: Accessibility, Scale, and Error UX (D-43, D-100, D-115).

Verifies:
- Strict keyboard navigation: Tab mode toggle, Ctrl+M model picker, Escape dismissal.
- Dynamic terminal resize: 80x24 baseline, compact mode (<80x24), wide mode (>120 cols).
- Large result set bounds: DataTable with 500 rows bounded within max-height.
- Structured actionable error cards: error classification, code, and recovery tips.
- SVG screenshots captured into docs/evidence/phase-10/artifacts/.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.app import App, ComposeResult
from textual.coordinate import Coordinate
from textual.widgets import DataTable, Input, Static

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.tui.app import UnsqlApp
from unsql.tui.cards import OutcomeCard
from unsql.tui.connection_modal import ConnectionInfoModal, ModelPickerModal
from unsql.tui.messages import TurnFailedMessage
from unsql.tui.screenshot import save_test_screenshot
from unsql.tui.table import QueryResultTable
from unsql.workflow.app_service import AppService


def _create_app(tmp_path: Path) -> tuple[UnsqlApp, SqliteEngineAdapter]:
    db_file = tmp_path / "a11y_test.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE products (id INT PRIMARY KEY, name TEXT);")
    adapter.raw_connection.commit()

    gateway = ExecutionGateway(
        adapter=adapter,
        approval_broker=ApprovalBroker(provider=HeadlessDenyApprovalBroker()),
        mode="ask-on-mutation",
    )
    actor = Actor(kind="operator", id="tui_operator")
    service = AppService(gateway=gateway, actor=actor, user_data_dir=tmp_path)
    app = UnsqlApp(app_service=service)
    return app, adapter


class LargeTableHostApp(App[None]):
    """Host app for testing large data table scalability."""

    CSS = "Screen { background: #09090b; }"

    def __init__(self, row_count: int = 500) -> None:
        super().__init__()
        self.row_count = row_count

    def compose(self) -> ComposeResult:
        columns = ["id", "sku", "qty", "price", "status"]
        rows = [
            [i, f"SKU-{i:04d}", i * 10, round(19.99 + (i * 0.5), 2), i % 2 == 0]
            for i in range(1, self.row_count + 1)
        ]
        yield QueryResultTable(
            columns=columns,
            rows=rows,
            execution_time_ms=12.4,
            id="large-table",
        )


@pytest.mark.anyio
async def test_keyboard_navigation_and_modal_dismissal(tmp_path: Path) -> None:
    """Verifies complete keyboard-driven navigation without focus traps."""
    app, adapter = _create_app(tmp_path)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # 1. Initial focus is on user input
            user_input = app.query_one("#user-input", Input)
            assert user_input.has_focus

            # 2. Tab toggles execution mode
            mode_badge = app.query_one("#mode-badge", Static)
            assert "PLAN" in str(mode_badge.render())
            await pilot.press("tab")
            await pilot.pause(0.05)
            assert "BUILD" in str(mode_badge.render())

            # 3. Ctrl+M opens model picker modal
            await pilot.press("ctrl+m")
            await pilot.pause(0.05)
            assert isinstance(app.screen, ModelPickerModal)

            # 4. Escape dismisses modal and restores focus to input
            await pilot.press("escape")
            await pilot.pause(0.05)
            assert not isinstance(app.screen, ModelPickerModal)
            assert app.query_one("#user-input", Input).has_focus

            # 5. /connection slash command opens connection info modal
            await pilot.press(*list("/connection"), "enter")
            await pilot.pause(0.05)
            assert isinstance(app.screen, ConnectionInfoModal)

            # 6. Escape dismisses connection info modal
            await pilot.press("escape")
            await pilot.pause(0.05)
            assert not isinstance(app.screen, ConnectionInfoModal)
            assert app.query_one("#user-input", Input).has_focus
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_dynamic_terminal_resize_adaptation(tmp_path: Path) -> None:
    """Verifies responsive adaptation across baseline (80x24), compact, and wide viewports."""
    app, adapter = _create_app(tmp_path)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # 80x24: standard layout
            assert "compact-layout" not in app.classes

            # Resize down to compact mode (< 80x24)
            await pilot.resize_terminal(70, 20)
            await pilot.pause(0.05)
            assert "compact-layout" in app.classes

            # Save compact screenshot
            svg_compact = save_test_screenshot(app, "10.7-resize-compact-70x20.svg")
            assert svg_compact.exists()

            # Resize up to wide workstation terminal (140x40)
            await pilot.resize_terminal(140, 40)
            await pilot.pause(0.05)
            assert "compact-layout" not in app.classes

            # Save wide mode screenshot
            svg_wide = save_test_screenshot(app, "10.7-resize-wide-140x40.svg")
            assert svg_wide.exists()
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_large_result_set_scalability_and_bounds() -> None:
    """Verifies that large result sets (500 rows) are smoothly bounded and navigable."""
    host_app = LargeTableHostApp(row_count=500)

    async with host_app.run_test(size=(80, 24)) as pilot:
        table_widget = host_app.query_one(QueryResultTable)
        dt = table_widget.query_one(DataTable)

        assert dt.row_count == 500
        assert len(dt.columns) == 5

        # Navigate cells with arrow keys
        dt.focus()
        await pilot.press("down")
        await pilot.press("down")
        await pilot.press("right")
        await pilot.pause(0.05)

        assert dt.cursor_coordinate == Coordinate(2, 1)

        # Save screenshot showing large table within max-height bounds
        svg_table = save_test_screenshot(host_app, "10.7-large-result-table.svg")
        assert svg_table.exists()


@pytest.mark.anyio
async def test_structured_actionable_error_cards(tmp_path: Path) -> None:
    """Verifies error classification, structured error codes, and actionable recovery tips."""
    app, adapter = _create_app(tmp_path)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # 1. Post a policy denial error
            app.post_message(
                TurnFailedMessage(
                    "Execution denied: statement violates policy gate in read-only mode"
                )
            )
            await pilot.pause(0.05)

            cards = app.query(OutcomeCard)
            assert len(cards) == 1
            card1 = cards[0]
            assert card1.error_code == "POLICY_DENIAL"
            assert "Toggle execution mode with Tab" in (card1.recovery_tip or "")

            # 2. Post a SQL syntax error
            app.post_message(TurnFailedMessage("near 'SELEKT': syntax error"))
            await pilot.pause(0.05)

            cards = app.query(OutcomeCard)
            assert len(cards) == 2
            card2 = cards[1]
            assert card2.error_code == "SQL_SYNTAX_ERROR"
            assert "syntax" in (card2.recovery_tip or "").lower()

            # 3. Post a missing table error
            app.post_message(TurnFailedMessage("no such table: imaginary_orders"))
            await pilot.pause(0.05)

            cards = app.query(OutcomeCard)
            assert len(cards) == 3
            card3 = cards[2]
            assert card3.error_code == "TABLE_NOT_FOUND"
            assert "/describe" in (card3.recovery_tip or "")

            # Save screenshot of structured error cards
            svg_err = save_test_screenshot(app, "10.7-structured-error-card.svg")
            assert svg_err.exists()
    finally:
        adapter.disconnect()
