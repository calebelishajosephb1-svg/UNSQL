"""Production Approval Modal and Safety UX for UNSQL (D-82, D-100, INV-07).

Invariants enforced:
1. Keyboard focus STRICTLY defaults to Deny upon mount (D-82, INV-07).
2. For destructive and privileged actions, the Approve button is disabled
   until the operator enters exact matching typed confirmation.
3. Bare Enter never approves destructive operations.
4. Non-coercive UI with no pressure countdown timers.
5. Dual-encoded risk badges with text label and semantic color.
6. Displays target resources, proposed SQL, masked parameters, undo availability,
   and verification plan.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from unsql.policy.broker import ApprovalRequest, ApprovalResponse


class ApprovalModal(ModalScreen[ApprovalResponse]):
    """Modal screen presenting an actionable approval request to human operator."""

    DEFAULT_CSS: ClassVar[str] = """
    ApprovalModal {
        align: center middle;
        background: rgba(0, 0, 0, 0.82);
    }

    #modal-dialog {
        width: 76;
        height: auto;
        max-height: 24;
        background: #121215;
        border: solid #27272a;
        padding: 1 2;
    }

    #modal-dialog.destructive-dialog {
        border-left: thick #ef4444;
    }

    #modal-header {
        height: auto;
        width: 100%;
        margin-bottom: 1;
        layout: horizontal;
        align-vertical: middle;
    }

    #modal-title {
        width: auto;
        min-width: 35;
        text-style: bold;
        color: #f4f4f5;
    }

    .risk-badge {
        padding: 0 1;
        text-style: bold;
        height: 1;
        margin-left: 2;
    }

    .risk-destructive {
        background: #270e0e;
        color: #ef4444;
        border: solid #ef4444;
    }

    .risk-elevated {
        background: #281a05;
        color: #f59e0b;
        border: solid #f59e0b;
    }

    .risk-mutation {
        background: #172554;
        color: #60a5fa;
        border: solid #3b82f6;
    }

    #modal-body-scroll {
        height: auto;
        max-height: 12;
        overflow-y: auto;
        margin-bottom: 1;
    }

    #modal-sql-container {
        margin: 1 0;
        padding: 0 1;
        background: #09090b;
        border: solid #27272a;
        color: #93c5fd;
        height: auto;
        max-height: 5;
        overflow-y: auto;
    }

    .modal-detail-line {
        color: #a1a1aa;
        height: auto;
    }

    #modal-confirm-container {
        margin-top: 1;
        height: auto;
    }

    #modal-confirm-label {
        color: #ef4444;
        text-style: bold;
    }

    #confirm-input {
        background: #09090b;
        border: solid #27272a;
        color: #f4f4f5;
        margin-top: 0;
    }

    #confirm-input:focus {
        border: solid #3b82f6;
    }

    #modal-actions {
        height: 3;
        layout: horizontal;
        align-horizontal: right;
        align-vertical: middle;
        margin-top: 1;
    }

    #modal-shortcuts-hint {
        width: 1fr;
        color: #71717a;
    }

    #btn-deny {
        margin-right: 2;
        min-width: 14;
        background: #270e0e;
        color: #ef4444;
        border: solid #ef4444;
    }

    #btn-deny:focus {
        background: #450a0a;
        color: #ffffff;
        text-style: bold;
    }

    #btn-approve {
        min-width: 14;
        background: #062b1a;
        color: #10b981;
        border: solid #10b981;
    }

    #btn-approve:focus {
        background: #064e3b;
        color: #ffffff;
        text-style: bold;
    }

    #btn-approve:disabled {
        background: #18181b;
        color: #52525b;
        border: solid #27272a;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "deny", "Deny action", show=True),
        Binding("d", "deny", "Deny action", show=False),
        Binding("n", "deny", "Deny action", show=False),
        Binding("a", "approve", "Approve action", show=False),
    ]

    def __init__(self, request: ApprovalRequest) -> None:
        super().__init__()
        self.request = request
        self._typed_input_value: str = ""

        # Determine confirmation requirements (D-82, INV-07)
        self.requires_typed_confirmation: bool = (
            self.request.required_approval_type == "typed_confirmation"
            or self.request.risk_class in ("destructive_structural", "privileged")
        )

        if self.request.expected_confirmation_token:
            self.expected_token = self.request.expected_confirmation_token
        elif self.request.target_resources:
            self.expected_token = self.request.target_resources[0]
        else:
            self.expected_token = "CONFIRM"  # noqa: S105

    def compose(self) -> ComposeResult:
        is_destructive = self.request.risk_class in ("destructive_structural", "privileged")
        dialog_classes = "destructive-dialog" if is_destructive else ""
        with Container(id="modal-dialog", classes=dialog_classes):
            # Header with title and dual-encoded risk badge
            with Horizontal(id="modal-header"):
                yield Static(
                    Text(f"Approval Required: {self.request.step_id}"),
                    id="modal-title",
                )
                risk_str = str(self.request.risk_class).replace("_", " ").upper()
                risk_class_name = "risk-mutation"
                if self.request.risk_class in ("destructive_structural", "privileged"):
                    risk_class_name = "risk-destructive"
                elif self.request.risk_class in ("broad_write", "structural"):
                    risk_class_name = "risk-elevated"
                yield Static(
                    Text(f"[{risk_str}]"),
                    classes=f"risk-badge {risk_class_name}",
                    id="modal-risk-badge",
                )

            with VerticalScroll(id="modal-body-scroll"):
                # Target resources
                targets_str = (
                    ", ".join(self.request.target_resources)
                    if self.request.target_resources
                    else "None specified"
                )
                yield Static(
                    Text(f"Targets: {targets_str}"),
                    classes="modal-detail-line",
                    id="modal-targets",
                )

                # Purpose
                if self.request.purpose:
                    yield Static(
                        Text(f"Purpose: {self.request.purpose}"),
                        classes="modal-detail-line",
                        id="modal-purpose",
                    )

                # Proposed SQL box
                with Container(id="modal-sql-container"):
                    yield Static(
                        Text(self.request.display_sql),
                        id="modal-sql-text",
                    )

                # Masked parameters
                if self.request.masked_parameters:
                    params_repr = str(self.request.masked_parameters)
                    yield Static(
                        Text(f"Parameters: {params_repr}"),
                        classes="modal-detail-line",
                        id="modal-params",
                    )

                # Undo availability line (D-135)
                if self.request.risk_class in ("destructive_structural", "privileged"):
                    undo_line = (
                        "Undo: Unavailable (Structural DDL requires manual/compensating migration)"
                    )
                elif self.request.risk_class in ("broad_write", "bounded_write"):
                    undo_line = (
                        "Undo: Available (Pre-image snapshot captured for transaction rollback)"
                    )
                else:
                    undo_line = "Undo: Standard rollback"

                yield Static(
                    Text(undo_line),
                    classes="modal-detail-line",
                    id="modal-undo-line",
                )

                # Verification plan
                veri_text = (
                    "Verification: Post-execution schema fingerprint and row-count assertions"
                )
                yield Static(
                    Text(veri_text),
                    classes="modal-detail-line",
                    id="modal-verification-line",
                )

                # Typed confirmation block if required (D-82, INV-07)
                if self.requires_typed_confirmation:
                    with Vertical(id="modal-confirm-container"):
                        prompt_msg = (
                            f"Type '{self.expected_token}' to enable approval "
                            f"(destructive operation):"
                        )
                        yield Static(
                            Text(prompt_msg),
                            id="modal-confirm-label",
                        )
                        yield Input(
                            placeholder=f"Type '{self.expected_token}' here...",
                            id="confirm-input",
                        )

            # Action buttons: Deny and Approve
            with Horizontal(id="modal-actions"):
                yield Static("[Esc] Deny   [Enter] Approve", id="modal-shortcuts-hint")
                yield Button(
                    "Deny",
                    id="btn-deny",
                    variant="error",
                )
                yield Button(
                    "Approve",
                    id="btn-approve",
                    variant="success",
                    disabled=self.requires_typed_confirmation,
                )

    def on_mount(self) -> None:
        """Initial focus MUST default to Deny button (D-82, INV-07)."""
        self.query_one("#btn-deny", Button).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        """Dynamically enable or disable Approve button based on typed confirmation."""
        if not self.requires_typed_confirmation:
            return

        self._typed_input_value = event.value.strip()
        matches = self._typed_input_value == self.expected_token
        btn_approve = self.query_one("#btn-approve", Button)
        btn_approve.disabled = not matches

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Never approve on bare Enter from input; only move focus if matched."""
        if not self.requires_typed_confirmation:
            return

        matches = event.value.strip() == self.expected_token
        if matches:
            # Move keyboard focus to Approve button, requiring intentional activation
            self.query_one("#btn-approve", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button activations."""
        if event.button.id == "btn-deny":
            self.action_deny()
        elif event.button.id == "btn-approve":
            self.action_approve()

    def action_deny(self) -> None:
        """Operator explicitly denies execution."""
        response = ApprovalResponse(
            approved=False,
            approval_id=self.request.approval_id,
            rejection_reason="Operator denied approval in modal",
            reason="Operator denied approval in modal",
        )
        self.dismiss(response)

    def action_approve(self) -> None:
        """Operator approves execution (only if confirmation requirements met)."""
        if self.requires_typed_confirmation and self._typed_input_value != self.expected_token:
            return  # Guard against bypassed button state

        response = ApprovalResponse(
            approved=True,
            approval_id=self.request.approval_id,
            typed_token=self._typed_input_value if self.requires_typed_confirmation else None,
        )
        self.dismiss(response)
