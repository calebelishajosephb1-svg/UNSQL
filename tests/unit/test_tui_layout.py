"""Tests for Phase 10 Packet 10.3: Core shell layout and styling (D-43, D-100, D-115).

Verifies:
- Production shell layout at 80x24 minimum geometry with Cool Blue / Nord styling.
- Two-axis status line reflecting execution mode and safety policy mode (D-115).
- Tab key toggles between PLAN and BUILD modes.
- Responsive adaptation to compact mode when dimensions fall below 80x24.
- SVG screenshots saved to docs/evidence/phase-10/artifacts/.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.widgets import Input, Label, Static

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.tui.app import UnsqlApp
from unsql.tui.screenshot import save_test_screenshot
from unsql.workflow.app_service import AppService


def _create_app(tmp_path: Path) -> tuple[UnsqlApp, SqliteEngineAdapter]:
    db_file = tmp_path / "layout_test.db"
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
    return app, adapter


@pytest.mark.anyio
async def test_unsql_app_layout_at_80x24(tmp_path: Path) -> None:
    """App mounts with header, transcript, status bar, and input bar at 80x24."""
    app, adapter = _create_app(tmp_path)
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            assert app.is_running
            assert pilot.app.size == (80, 24)

            # Check header
            assert app.query_one("#header-title", Label) is not None
            # Check transcript container
            assert app.query_one("#transcript-container") is not None
            # Check two-axis status line
            status_line = app.query_one("#two-axis-status")
            assert status_line is not None
            mode_badge = app.query_one("#mode-badge", Static)
            assert "PLAN" in str(mode_badge.render())
            # Check input
            user_input = app.query_one("#user-input", Input)
            assert user_input is not None
            assert user_input.has_focus

            # Capture baseline SVG screenshot
            svg_path = save_test_screenshot(app, "10.3-shell-80x24-baseline.svg")
            assert svg_path.exists()
            content = svg_path.read_text(encoding="utf-8")
            assert "<svg" in content
            assert "#09090b" in content  # Obsidian canvas background token
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_tab_key_toggles_mode_axis(tmp_path: Path) -> None:
    """Tab key toggles execution mode between PLAN and BUILD (D-115)."""
    app, adapter = _create_app(tmp_path)
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            mode_badge = app.query_one("#mode-badge", Static)
            assert "PLAN" in str(mode_badge.render())

            # Press Tab to toggle to BUILD mode
            await pilot.press("tab")
            await pilot.pause(0.05)
            assert "BUILD" in str(mode_badge.render())
            assert "mode-badge-build" in mode_badge.classes

            # Save screenshot showing BUILD mode state
            save_test_screenshot(app, "10.3-shell-build-mode.svg")

            # Press Tab again to toggle back to PLAN mode
            await pilot.press("tab")
            await pilot.pause(0.05)
            assert "PLAN" in str(mode_badge.render())
            assert "mode-badge-plan" in mode_badge.classes
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_input_submission_updates_transcript(tmp_path: Path) -> None:
    """Submitting text into the input bar renders user turn card into transcript."""
    app, adapter = _create_app(tmp_path)
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            user_input = app.query_one("#user-input", Input)
            user_input.value = "SELECT * FROM users;"
            await pilot.press("enter")
            await pilot.pause(0.1)

            # Transcript should contain user query card
            transcript = app.query_one("#transcript-container")
            cards = transcript.query(".turn-card")
            assert len(cards) >= 1

            # Input field should be cleared for next prompt
            assert user_input.value == ""
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_responsive_compact_mode_below_80x24(tmp_path: Path) -> None:
    """When terminal size drops below 80x24, app adapts to compact layout."""
    app, adapter = _create_app(tmp_path)
    try:
        # Start in compact dimensions (70x20)
        async with app.run_test(size=(70, 20)) as pilot:
            assert pilot.app.size == (70, 20)
            assert "compact-layout" in app.classes

            # Capture compact mode SVG screenshot
            svg_path = save_test_screenshot(app, "10.3-shell-compact-mode.svg")
            assert svg_path.exists()
    finally:
        adapter.disconnect()
