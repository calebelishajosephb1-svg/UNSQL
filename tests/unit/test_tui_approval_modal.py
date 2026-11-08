"""Tests for Phase 10 Packet 10.4: Approval Modal and Safety UX (D-82, D-100, INV-07).

Verifies:
- Modal initial keyboard focus MUST strictly be on Deny button (D-82, INV-07).
- Action context is fully displayed: step ID, dual-encoded risk badge, targets,
  syntax/sql box, parameters, undo availability line (D-135), and verification plan.
- Destructive and privileged actions disable the Approve button by default.
- Typing confirmation matching target resource enables the Approve button.
- Bare Enter from input field never approves destructive actions without matching token.
- Escape, 'd', and Deny button dismiss with approved=False.
- SVG screenshots captured into docs/evidence/phase-10/artifacts/.
"""

from __future__ import annotations

import time

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Button, Input, Static

from unsql.domain.contracts import RiskClass
from unsql.policy.broker import ApprovalRequest, ApprovalResponse
from unsql.tui.modal import ApprovalModal
from unsql.tui.screenshot import save_test_screenshot


class ModalHostApp(App[ApprovalResponse | None]):
    """Host test harness for isolated modal testing."""

    CSS = """
    Screen {
        background: #0f172a;
    }
    """

    def __init__(self, request: ApprovalRequest) -> None:
        super().__init__()
        self.request = request
        self.modal_result: ApprovalResponse | None = None

    def compose(self) -> ComposeResult:
        yield Static("Host Root", id="host-root")

    def on_mount(self) -> None:
        def _on_dismiss(result: ApprovalResponse | None) -> None:
            self.modal_result = result

        self.push_screen(ApprovalModal(self.request), callback=_on_dismiss)


def _make_sample_request(
    risk_class: RiskClass = "bounded_write",
    target_resources: list[str] | None = None,
    required_approval_type: str = "simple",
    expected_confirmation_token: str | None = None,
    display_sql: str = "UPDATE users SET active = 1 WHERE id = 42;",
) -> ApprovalRequest:
    now = time.time()
    return ApprovalRequest(
        approval_id="app_test_01",
        step_id="stp_sample_01",
        statement_fingerprint="fp_stmt_01",
        parameter_digest="fp_param_01",
        action_fingerprint="fp_action_01",
        connection_id="con_sqlite_01",
        schema_fingerprint="fp_schema_01",
        risk_class=risk_class,
        required_approval_type=required_approval_type,  # type: ignore[arg-type]
        target_resources=target_resources or ["users"],
        display_sql=display_sql,
        masked_parameters={"id": 42},
        purpose="Activate user account",
        created_at=now,
        expires_at=now + 300,
        expected_confirmation_token=expected_confirmation_token,
    )


@pytest.mark.anyio
async def test_approval_modal_initial_focus_is_strictly_on_deny() -> None:
    """Initial keyboard focus MUST be on Deny button upon mount (D-82, INV-07)."""
    req = _make_sample_request()
    app = ModalHostApp(req)

    async with app.run_test(size=(80, 24)):
        assert isinstance(app.screen, ApprovalModal)
        focused = app.screen.focused
        assert focused is not None
        assert focused.id == "btn-deny"

        # Verify screenshot
        svg_path = save_test_screenshot(app, "10.4-modal-deny-focused.svg")
        assert svg_path.exists()
        assert "<svg" in svg_path.read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_approval_modal_deny_button_returns_denied() -> None:
    """Pressing Enter on focused Deny button dismisses with approved=False."""
    req = _make_sample_request()
    app = ModalHostApp(req)

    async with app.run_test(size=(80, 24)) as pilot:
        assert app.screen.focused is not None
        assert app.screen.focused.id == "btn-deny"

        # Press Enter on Deny
        await pilot.press("enter")
        await pilot.pause(0.05)

        assert app.modal_result is not None
        assert app.modal_result.approved is False
        assert "denied" in (app.modal_result.rejection_reason or "").lower()


@pytest.mark.anyio
async def test_approval_modal_escape_key_denies() -> None:
    """Pressing Escape key immediately dismisses modal with approved=False."""
    req = _make_sample_request()
    app = ModalHostApp(req)

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("escape")
        await pilot.pause(0.05)

        assert app.modal_result is not None
        assert app.modal_result.approved is False


@pytest.mark.anyio
async def test_approval_modal_context_rendering() -> None:
    """Modal renders required context: targets, SQL, parameters, undo line, and verification."""
    req = _make_sample_request(
        risk_class="bounded_write",
        target_resources=["accounts", "audit_log"],
        display_sql="UPDATE accounts SET balance = 100 WHERE id = 1;",
    )
    app = ModalHostApp(req)

    async with app.run_test(size=(80, 24)):
        screen = app.screen
        assert isinstance(screen, ApprovalModal)

        # Check title and risk badge
        title = screen.query_one("#modal-title", Static)
        assert "stp_sample_01" in str(title.render())

        risk_badge = screen.query_one("#modal-risk-badge", Static)
        assert "BOUNDED WRITE" in str(risk_badge.render())

        # Check targets
        targets = screen.query_one("#modal-targets", Static)
        assert "accounts, audit_log" in str(targets.render())

        # Check SQL
        sql_text = screen.query_one("#modal-sql-text", Static)
        assert "UPDATE accounts SET" in str(sql_text.render())

        # Check undo availability line (D-135)
        undo_line = screen.query_one("#modal-undo-line", Static)
        assert "Undo: Available" in str(undo_line.render())

        # Check verification plan
        veri_line = screen.query_one("#modal-verification-line", Static)
        assert "Verification:" in str(veri_line.render())


@pytest.mark.anyio
async def test_destructive_action_requires_typed_confirmation() -> None:
    """Destructive actions disable Approve until exact typed confirmation matches."""
    req = _make_sample_request(
        risk_class="destructive_structural",
        target_resources=["customers"],
        display_sql="DROP TABLE customers;",
    )
    app = ModalHostApp(req)

    async with app.run_test(size=(80, 24)) as pilot:
        screen = app.screen
        assert isinstance(screen, ApprovalModal)

        # Verify initial focus on Deny
        assert screen.focused is not None
        assert screen.focused.id == "btn-deny"

        # Verify Approve button is disabled
        btn_approve = screen.query_one("#btn-approve", Button)
        assert btn_approve.disabled is True

        # Check undo line indicates unavailable for structural DDL
        undo_line = screen.query_one("#modal-undo-line", Static)
        assert "Undo: Unavailable" in str(undo_line.render())

        # Move to input field
        confirm_input = screen.query_one("#confirm-input", Input)
        confirm_input.focus()
        await pilot.pause(0.02)

        # Type incorrect token
        confirm_input.value = "wrong_table"
        await pilot.pause(0.02)
        assert btn_approve.disabled is True

        # Type correct target name: "customers"
        confirm_input.value = "customers"
        await pilot.pause(0.02)
        assert btn_approve.disabled is False

        # Capture screenshot of enabled state
        svg_path = save_test_screenshot(app, "10.4-modal-destructive-confirmed.svg")
        assert svg_path.exists()

        # Click Approve button
        btn_approve.press()
        await pilot.pause(0.05)

        assert app.modal_result is not None
        assert app.modal_result.approved is True
        assert app.modal_result.typed_token == "customers"  # noqa: S105


@pytest.mark.anyio
async def test_bare_enter_in_input_does_not_approve_destructive_action() -> None:
    """Bare Enter inside confirmation input never immediately approves destructive action."""
    req = _make_sample_request(
        risk_class="destructive_structural",
        target_resources=["prod_orders"],
        display_sql="DROP TABLE prod_orders;",
    )
    app = ModalHostApp(req)

    async with app.run_test(size=(80, 24)) as pilot:
        screen = app.screen
        assert isinstance(screen, ApprovalModal)

        confirm_input = screen.query_one("#confirm-input", Input)
        confirm_input.focus()
        confirm_input.value = "prod_orders"
        await pilot.pause(0.02)

        # Press Enter while input is focused
        await pilot.press("enter")
        await pilot.pause(0.05)

        # Modal is still active: bare enter moved focus to Approve button instead of auto-approving
        assert isinstance(app.screen, ApprovalModal)
        assert app.modal_result is None
        assert app.screen.focused is not None
        assert app.screen.focused.id == "btn-approve"

        # Explicitly pressing Enter on Approve completes approval
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert app.modal_result is not None
        assert app.modal_result.approved is True
