"""Tests for Phase 10 Packet 10.2: Session bridge and async worker (D-100).

Verifies:
- Worker thread owns AppService runtime execution without blocking UI thread.
- TuiApprovalBroker pauses worker, pushes modal screen, and returns ApprovalResponse.
- Responsive cancellation via CancellationToken.
- Typed Textual messages emitted for turn lifecycle.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Static

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, ApprovalRequest, ApprovalResponse
from unsql.runtime.gateway import ExecutionGateway
from unsql.tui.bridge import SessionBridge, TuiApprovalBroker
from unsql.tui.messages import (
    ApprovalRequestedMessage,
    CommandCompletedMessage,
    TurnCancelledMessage,
    TurnCompletedMessage,
    TurnFailedMessage,
    TurnStartedMessage,
)
from unsql.tui.screenshot import save_test_screenshot
from unsql.workflow.app_service import AppService


class BridgeTestModal(ModalScreen[ApprovalResponse]):
    """Modal for testing TuiApprovalBroker."""

    DEFAULT_CSS: ClassVar[str] = """
    BridgeTestModal {
        align: center middle;
    }
    #dialog {
        width: 60;
        height: auto;
        border: thick $primary;
        background: $surface;
        padding: 1 2;
    }
    """

    def __init__(self, request: ApprovalRequest) -> None:
        super().__init__()
        self.request = request

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(f"Approve statement: {self.request.display_sql}", id="stmt")
            yield Button("Deny", id="deny", variant="error")
            yield Button("Approve", id="approve", variant="success")

    def on_mount(self) -> None:
        self.query_one("#deny", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        approved = event.button.id == "approve"
        token = self.request.expected_confirmation_token if approved else None
        self.dismiss(
            ApprovalResponse(
                approved=approved,
                approval_id=self.request.approval_id,
                typed_token=token,
                rejection_reason=None if approved else "User clicked Deny",
            )
        )


class BridgeTestApp(App[None]):
    """Test Textual app hosting SessionBridge."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("c", "cancel_turn", "Cancel"),
    ]

    def __init__(self, app_service: AppService) -> None:
        super().__init__()
        self.app_service = app_service
        self.bridge = SessionBridge(app=self, app_service=app_service)
        self.last_command_output: str | None = None
        self.last_turn_status: str = "idle"
        self.approval_count: int = 0

    def compose(self) -> ComposeResult:
        yield Static("Status: Ready", id="status")
        yield Static("Output: Empty", id="output")

    def on_command_completed_message(self, message: CommandCompletedMessage) -> None:
        self.last_command_output = message.result.output
        self.query_one("#output", Static).update(f"Output: {message.result.output}")

    def on_turn_started_message(self, message: TurnStartedMessage) -> None:
        self.last_turn_status = "running"
        self.query_one("#status", Static).update("Status: Running")

    def on_turn_completed_message(self, message: TurnCompletedMessage) -> None:
        self.last_turn_status = "completed"
        self.query_one("#status", Static).update("Status: Completed")

    def on_turn_cancelled_message(self, message: TurnCancelledMessage) -> None:
        self.last_turn_status = "cancelled"
        self.query_one("#status", Static).update("Status: Cancelled")

    def on_turn_failed_message(self, message: TurnFailedMessage) -> None:
        self.last_turn_status = "failed"
        msg = f"Status: Failed - {message.error_message[:40]}"
        self.query_one("#status", Static).update(Text(msg))

    def on_approval_requested_message(self, message: ApprovalRequestedMessage) -> None:
        self.approval_count += 1
        modal = BridgeTestModal(message.request)

        def _on_dismiss(decision: ApprovalResponse | None) -> None:
            if decision is not None:
                message.response_queue.put(decision)
            else:
                message.response_queue.put(
                    ApprovalResponse(
                        approved=False,
                        approval_id=message.request.approval_id,
                        rejection_reason="Modal dismissed without decision",
                    )
                )

        self.push_screen(modal, callback=_on_dismiss)

    def action_cancel_turn(self) -> None:
        self.bridge.cancel_active()


def _make_test_app_service(
    tmp_path: Path,
    approval_broker: ApprovalBroker,
    mode: str = "ask-on-mutation",
) -> tuple[AppService, SqliteEngineAdapter]:
    db_file = tmp_path / "bridge_test.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE products (id INT PRIMARY KEY, name TEXT);")
    adapter.raw_connection.commit()

    gateway = ExecutionGateway(
        adapter=adapter,
        approval_broker=approval_broker,
        mode=mode,  # type: ignore[arg-type]
    )
    actor = Actor(kind="operator", id="tui_user")
    service = AppService(gateway=gateway, actor=actor, user_data_dir=tmp_path)
    service.mode_manager.set_workflow_mode("build")
    return service, adapter


@pytest.mark.anyio
async def test_session_bridge_command_execution(tmp_path: Path) -> None:
    """Commands executed via SessionBridge post CommandCompletedMessage without blocking UI."""
    broker = ApprovalBroker(provider=TuiApprovalBroker(app=None))
    service, adapter = _make_test_app_service(tmp_path, broker)
    app = BridgeTestApp(app_service=service)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # Submit command through bridge
            app.bridge.submit_command("/mode")

            for _ in range(50):
                if app.last_command_output is not None:
                    break
                await pilot.pause(0.02)

            assert app.last_command_output is not None
            assert "Current status:" in app.last_command_output
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_session_bridge_modal_denial_flow(tmp_path: Path) -> None:
    """TuiApprovalBroker pauses worker thread, modal pops up on UI thread, deny resumes worker."""
    dummy_broker = ApprovalBroker(provider=TuiApprovalBroker(app=None))
    service, adapter = _make_test_app_service(tmp_path, dummy_broker, mode="ask-on-mutation")
    app = BridgeTestApp(app_service=service)
    # Wire actual app into the broker
    tui_broker = TuiApprovalBroker(app=app)
    service.gateway.approval_broker = ApprovalBroker(provider=tui_broker)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # Worker executes mutation query requiring approval
            app.bridge.submit_sql("INSERT INTO products VALUES (1, 'Widget');")

            # Wait for modal to pop up
            for _ in range(50):
                if isinstance(app.screen, BridgeTestModal):
                    break
                await pilot.pause(0.02)

            assert isinstance(app.screen, BridgeTestModal)
            assert app.screen.focused is not None
            assert app.screen.focused.id == "deny"

            # Press Enter to activate Deny
            await pilot.press("enter")

            # Wait for worker to finish
            for _ in range(50):
                status_text = str(app.query_one("#status", Static).render())
                if "Failed" in status_text or "Completed" in status_text:
                    break
                await pilot.pause(0.02)

            # Record screenshot of denial outcome
            save_test_screenshot(app, "10.2-bridge-modal-denied.svg")
            assert app.approval_count == 1
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_session_bridge_modal_approval_flow(tmp_path: Path) -> None:
    """TuiApprovalBroker approval unblocks worker and completes mutation successfully."""
    dummy_broker = ApprovalBroker(provider=TuiApprovalBroker(app=None))
    service, adapter = _make_test_app_service(tmp_path, dummy_broker, mode="ask-on-mutation")
    app = BridgeTestApp(app_service=service)
    tui_broker = TuiApprovalBroker(app=app)
    service.gateway.approval_broker = ApprovalBroker(provider=tui_broker)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            app.bridge.submit_sql("INSERT INTO products VALUES (2, 'Gadget');")

            for _ in range(50):
                if isinstance(app.screen, BridgeTestModal):
                    break
                await pilot.pause(0.02)

            assert isinstance(app.screen, BridgeTestModal)
            # Focus Approve button
            await pilot.press("tab")
            assert app.screen.focused is not None
            assert app.screen.focused.id == "approve"

            # Press Enter to approve
            await pilot.press("enter")

            for _ in range(50):
                status_text = str(app.query_one("#status", Static).render())
                if "Completed" in status_text:
                    break
                await pilot.pause(0.02)

            status_text = str(app.query_one("#status", Static).render())
            assert "Completed" in status_text
            save_test_screenshot(app, "10.2-bridge-modal-approved.svg")

            # Verify row actually inserted into database
            assert adapter.raw_connection is not None
            cur = adapter.raw_connection.execute("SELECT name FROM products WHERE id = 2;")
            assert cur.fetchone()[0] == "Gadget"
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_session_bridge_responsive_cancellation(tmp_path: Path) -> None:
    """SessionBridge cancel_active() cancels running worker promptly without freezing UI."""
    dummy_broker = ApprovalBroker(provider=TuiApprovalBroker(app=None))
    service, adapter = _make_test_app_service(tmp_path, dummy_broker)
    app = BridgeTestApp(app_service=service)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # Trigger simulated long task with cancellation
            app.bridge.submit_long_task_for_testing()

            for _ in range(50):
                if app.last_turn_status == "running":
                    break
                await pilot.pause(0.02)

            assert app.last_turn_status == "running"

            # Press 'c' to trigger action_cancel_turn
            await pilot.press("c")

            for _ in range(50):
                if app.last_turn_status == "cancelled":
                    break
                await pilot.pause(0.02)

            assert app.last_turn_status == "cancelled"
            status_text = str(app.query_one("#status", Static).render())
            assert "Cancelled" in status_text
    finally:
        adapter.disconnect()
