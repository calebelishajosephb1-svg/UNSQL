"""Production Terminal User Interface for UNSQL (D-43, D-100, D-115).

Implements the Cool Blue / Nord Marine aesthetic with:
- Top Header with connection, environment, and model pills.
- Scrollable Transcript with user/assistant turn cards.
- Two-Axis Status Line (PLAN vs BUILD, policy mode, undo availability).
- Sleek Input Bar with slash-command dispatch and Tab mode-toggle.
- Responsive compact mode (< 80x24).
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import ClassVar, cast

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container, Horizontal, VerticalScroll
from textual.events import Resize
from textual.widget import Widget
from textual.widgets import Input, Label, Static

from unsql.policy.broker import ApprovalResponse
from unsql.tui.bridge import SessionBridge
from unsql.tui.cards import OutcomeCard, OutcomeType, PlanCard, SourceDiffCard
from unsql.tui.connection_modal import ConnectionInfoModal, ModelPickerModal
from unsql.tui.messages import (
    ApprovalRequestedMessage,
    CommandCompletedMessage,
    StatementExecutedMessage,
    TurnCancelledMessage,
    TurnCompletedMessage,
    TurnFailedMessage,
)
from unsql.tui.modal import ApprovalModal
from unsql.workflow.app_service import AppService

MIN_WIDTH: int = 80
MIN_HEIGHT: int = 24


class HeaderBar(Widget):
    """Top bar displaying app brand, active connection, environment, and model."""

    DEFAULT_CSS: ClassVar[str] = """
    HeaderBar {
        height: 2;
        dock: top;
    }
    """

    def __init__(
        self,
        engine_name: str = "SQLite",
        db_name: str = "local.db",
        env_tag: str = "dev",
        model_name: str = "nemotron-3-ultra-550b",
    ) -> None:
        super().__init__(id="app-header")
        self.engine_name = engine_name
        self.db_name = db_name
        self.env_tag = env_tag
        self.model_name = model_name

    def compose(self) -> ComposeResult:
        yield Label("UNSQL", id="header-title")
        with Horizontal(id="header-badges"):
            yield Static(
                Text.from_markup(
                    f"[green]●[/green] [bold #f4f4f5]{self.engine_name.lower()}[/bold #f4f4f5] "
                    f"[dim #71717a]·[/dim #71717a] {self.db_name}"
                ),
                classes="header-item",
                id="pill-engine",
            )
            env_color = "#ef4444" if self.env_tag == "production" else "#a1a1aa"
            env_markup = (
                f"[dim #71717a][[/dim #71717a][{env_color}]{self.env_tag}"
                f"[/{env_color}][dim #71717a]][/dim #71717a]"
            )
            yield Static(Text.from_markup(env_markup), classes="header-item", id="pill-env")
            display_model = self.model_name.rsplit("/", maxsplit=1)[-1]
            yield Static(Text(display_model), classes="header-item", id="pill-model")
        now_str = datetime.datetime.now(datetime.UTC).strftime("%H:%M UTC")
        yield Label(now_str, id="header-clock")

    def set_model_name(self, model_name: str) -> None:
        """Update live model badge."""
        self.model_name = model_name
        display_name = model_name.rsplit("/", maxsplit=1)[-1]
        pill = self.query_one("#pill-model", Static)
        pill.update(Text(display_name))


class TranscriptPane(VerticalScroll):
    """Scrollable conversation history and execution log."""

    def __init__(self) -> None:
        super().__init__(id="transcript-container")

    def add_user_card(self, prompt: str) -> None:
        """Add a formatted user turn card."""
        with self.app.batch_update():
            card = Container(
                Label("❯ Operator", classes="turn-header"),  # noqa: RUF001
                Static(Text(prompt), classes="turn-content"),
                classes="turn-card turn-user",
            )
            self.mount(card)
            card.scroll_visible()

    def add_assistant_card(
        self,
        content: str,
        sql: str | None = None,
        meta: str | None = None,
    ) -> None:
        """Add an assistant response card with optional syntax-highlighted SQL."""
        with self.app.batch_update():
            widgets: list[Widget] = [
                Label("UNSQL Assistant", classes="turn-header"),
                Static(Text(content), classes="turn-content"),
            ]
            if sql:
                widgets.append(Static(Text(sql), classes="turn-sql-box"))
            if meta:
                widgets.append(Static(Text(meta), classes="turn-meta"))
            card = Container(*widgets, classes="turn-card turn-assistant")
            self.mount(card)
            card.scroll_visible()

    def add_error_card(self, error: str) -> None:
        """Add an actionable error card."""
        with self.app.batch_update():
            card = Container(
                Label("Error / Refusal", classes="turn-header"),
                Static(Text(error), classes="turn-content"),
                classes="turn-card turn-assistant",
            )
            self.mount(card)
            card.scroll_visible()

    def add_outcome_card(self, card: OutcomeCard) -> None:
        """Add a rich execution outcome card."""
        with self.app.batch_update():
            self.mount(card)
            card.scroll_visible()

    def add_plan_card(self, card: PlanCard) -> None:
        """Add a structured multi-step plan card."""
        with self.app.batch_update():
            self.mount(card)
            card.scroll_visible()

    def add_diff_card(self, card: SourceDiffCard) -> None:
        """Add a unified source diff card."""
        with self.app.batch_update():
            self.mount(card)
            card.scroll_visible()


class TwoAxisStatusLine(Widget):
    """Two-axis status line displaying workflow mode and safety policy mode (D-115)."""

    DEFAULT_CSS: ClassVar[str] = """
    TwoAxisStatusLine {
        height: 2;
        dock: bottom;
    }
    """

    def __init__(self) -> None:
        super().__init__(id="two-axis-status")

    def compose(self) -> ComposeResult:
        yield Static("[PLAN]", id="mode-badge", classes="mode-badge-plan")
        yield Static("[READ-ONLY]", id="policy-badge", classes="policy-badge-readonly")
        yield Static("Undo: Available", id="undo-status-badge")
        yield Static(
            "Tab: Mode | Ctrl+M: Models | Ctrl+C: Cancel",
            id="status-shortcuts",
        )

    def set_status(
        self,
        mode: str,
        policy_mode: str,
        undo_available: bool = True,
        undo_note: str = "",
    ) -> None:
        """Update live status badges."""
        mode_upper = mode.upper()
        mode_badge = self.query_one("#mode-badge", Static)
        mode_badge.update(Text(f"[{mode_upper}]"))
        mode_badge.set_class(mode.lower() == "plan", "mode-badge-plan")
        mode_badge.set_class(mode.lower() == "build", "mode-badge-build")

        pol_upper = policy_mode.upper()
        pol_badge = self.query_one("#policy-badge", Static)
        pol_badge.update(Text(f"[{pol_upper}]"))
        pol_badge.set_class("read-only" in policy_mode.lower(), "policy-badge-readonly")
        pol_badge.set_class("mutation" in policy_mode.lower(), "policy-badge-mutation")
        pol_badge.set_class("elevated" in policy_mode.lower(), "policy-badge-elevated")

        undo_badge = self.query_one("#undo-status-badge", Static)
        if undo_available:
            undo_badge.update(f"Undo: Available{f' ({undo_note})' if undo_note else ''}")
        else:
            undo_badge.update("Undo: None")


class InputBar(Widget):
    """Bottom input bar with prompt symbol and command entry."""

    DEFAULT_CSS: ClassVar[str] = """
    InputBar {
        height: 3;
        dock: bottom;
    }
    """

    def __init__(self) -> None:
        super().__init__(id="input-bar")

    def compose(self) -> ComposeResult:
        yield Label("❯", id="input-prompt-label")  # noqa: RUF001
        yield Input(
            placeholder="Type a query or /command... [Tab: toggle mode]",
            id="user-input",
        )


class UnsqlApp(App[None]):
    """Main production Terminal User Interface for UNSQL."""

    CSS_PATH = "styles/app.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("tab", "toggle_mode", "Toggle Plan/Build", priority=True),
        Binding("ctrl+m", "pick_model", "Model Picker"),
        Binding("ctrl+c", "cancel_active", "Cancel"),
        Binding("ctrl+l", "clear_transcript", "Clear"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, app_service: AppService) -> None:
        super().__init__()
        self.app_service = app_service
        self.bridge = SessionBridge(app=self, app_service=app_service)

    def compose(self) -> ComposeResult:
        # Determine connection metadata for header
        adapter = getattr(self.app_service.gateway, "adapter", None)
        engine_name = "SQLite"
        db_name = "database"
        if adapter is not None:
            ctx = getattr(adapter, "context", None)
            if ctx is not None:
                engine_name = str(
                    getattr(ctx, "engine", getattr(ctx, "engine_type", "SQLite"))
                ).capitalize()
                raw_db = getattr(
                    ctx,
                    "database_name",
                    getattr(ctx, "database", getattr(ctx, "file_path", "database")),
                )
                db_name = Path(str(raw_db)).name

        model_name = self.app_service.get_model().split("/")[-1]
        yield HeaderBar(engine_name=engine_name, db_name=db_name, model_name=model_name)
        yield TranscriptPane()
        yield TwoAxisStatusLine()
        yield InputBar()

    def on_mount(self) -> None:
        """Initialize UI state and set keyboard focus to the input box."""
        self.refresh_status_line()
        self.query_one("#user-input", Input).focus()

        # Check initial size
        if self.size.width < MIN_WIDTH or self.size.height < MIN_HEIGHT:
            self.add_class("compact-layout")

    def on_resize(self, event: Resize) -> None:
        """Adapt to terminal dimensions with responsive compact mode."""
        if event.size.width < MIN_WIDTH or event.size.height < MIN_HEIGHT:
            self.add_class("compact-layout")
        else:
            self.remove_class("compact-layout")

    def refresh_status_line(self) -> None:
        """Synchronize the two-axis status line with AppService state."""
        status = self.app_service.get_status()
        status_line = self.query_one(TwoAxisStatusLine)
        status_line.set_status(
            mode=status.workflow_mode,
            policy_mode=status.policy_mode,
        )

    def action_toggle_mode(self) -> None:
        """Toggle execution mode between PLAN and BUILD (D-115)."""
        new_mode = self.app_service.mode_manager.toggle()
        self.refresh_status_line()
        self.notify(f"Switched to {new_mode.upper()} mode")

    def action_cancel_active(self) -> None:
        """Cancel the actively running turn or task."""
        self.bridge.cancel_active()
        self.notify("Cancellation requested", severity="warning")

    def action_clear_transcript(self) -> None:
        """Clear all turn cards from the transcript."""
        transcript = self.query_one(TranscriptPane)
        for child in list(transcript.children):
            child.remove()

    def action_pick_model(self) -> None:
        """Open the searchable model picker modal."""

        def _on_model_selected(selected_model: str | None) -> None:
            if selected_model:
                self.app_service.set_model(selected_model)
                header = self.query_one(HeaderBar)
                header.set_model_name(selected_model)
                transcript = self.query_one(TranscriptPane)
                transcript.add_assistant_card(
                    f"Switched model to {selected_model} (connection, schema, and state preserved)."
                )
                self.notify(f"Model switched to {selected_model}")

        modal = ModelPickerModal(current_model=self.app_service.get_model())
        self.push_screen(modal, callback=_on_model_selected)

    def action_show_connection(self) -> None:
        """Open the connection details drawer/modal."""
        conn_info = self.app_service.get_connection_info()
        modal = ConnectionInfoModal(conn_info)
        self.push_screen(modal)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Handle prompt or command submission from the input box."""
        raw_val = event.value.strip()
        if not raw_val:
            return

        event.input.value = ""
        transcript = self.query_one(TranscriptPane)
        transcript.add_user_card(raw_val)

        if raw_val.lower() == "/model":
            self.action_pick_model()
            return
        if raw_val.lower() in ("/connection", "/conn"):
            self.action_show_connection()
            return

        if raw_val.startswith(("/", ".")):
            self.bridge.submit_command(raw_val)
        elif raw_val.upper().startswith(
            ("SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "TRUNCATE")
        ):
            self.bridge.submit_sql(raw_val)
        else:
            self.bridge.submit_prompt(raw_val)

    def on_command_completed_message(self, message: CommandCompletedMessage) -> None:
        """Render command output in the transcript."""
        transcript = self.query_one(TranscriptPane)
        cmd_tokens = message.result.command_name.split()
        cmd = cmd_tokens[0].lower() if cmd_tokens else ""

        if cmd == "/plan":
            if message.result.output.startswith("# Plan:"):
                first_line = message.result.output.split("\n", 1)[0]
                plan_id = first_line.replace("# Plan:", "").strip()
                try:
                    plan = self.app_service.load_plan(plan_id)
                    steps_data = [
                        {
                            "description": step.purpose or step.step_id,
                            "risk_class": step.category,
                            "sql": step.preconditions[0] if step.preconditions else "",
                        }
                        for step in plan.steps
                    ]
                    plan_card = PlanCard(
                        plan_id=plan.plan_id,
                        fingerprint=plan.schema_fingerprint,
                        steps=steps_data,
                        undo_available=True,
                    )
                    transcript.add_plan_card(plan_card)
                    self.refresh_status_line()
                    return
                except Exception:
                    transcript.add_assistant_card(message.result.output)
            else:
                transcript.add_assistant_card(message.result.output)
        elif cmd in ("/source", "/diff") and (
            "---" in message.result.output
            or "+++" in message.result.output
            or "\n+" in message.result.output
            or "\n-" in message.result.output
        ):
            obj_name = cmd_tokens[1] if len(cmd_tokens) > 1 else "object"
            diff_card = SourceDiffCard(object_name=obj_name, diff_text=message.result.output)
            transcript.add_diff_card(diff_card)
        else:
            transcript.add_assistant_card(message.result.output)

        if message.result.command_name == "/model":
            header = self.query_one(HeaderBar)
            header.set_model_name(self.app_service.get_model())
        self.refresh_status_line()

    def on_statement_executed_message(self, message: StatementExecutedMessage) -> None:
        """Render statement outcome in the transcript."""
        transcript = self.query_one(TranscriptPane)
        resp = message.response
        if resp.columns and resp.rows is not None:
            card = OutcomeCard(
                outcome="Success",
                title="Statement Executed",
                summary=f"Query returned {len(resp.rows)} rows in {resp.execution_time_ms:.1f}ms",
                columns=resp.columns,
                rows=resp.rows,
                execution_time_ms=resp.execution_time_ms,
            )
            transcript.add_outcome_card(card)
        else:
            summary = (
                f"Rows affected: {resp.rows_affected} | "
                f"Execution time: {resp.execution_time_ms:.1f}ms"
            )
            transcript.add_assistant_card(summary)
        self.refresh_status_line()

    def on_turn_completed_message(self, message: TurnCompletedMessage) -> None:
        """Render AI turn outcome in the transcript."""
        transcript = self.query_one(TranscriptPane)
        raw_outcome = message.result.outcome
        valid_outcomes = {"Success", "Partial", "Failed", "Repairing", "Cancelled", "Unknown"}
        outcome: OutcomeType = cast(
            OutcomeType, raw_outcome if raw_outcome in valid_outcomes else "Success"
        )
        card = OutcomeCard(
            outcome=outcome,
            title=f"Turn Completed: {message.result.turn_id}",
            summary=message.result.summary,
            step_progress=f"{len(message.result.step_results)} steps executed",
        )
        transcript.add_outcome_card(card)
        self.refresh_status_line()

    def on_turn_failed_message(self, message: TurnFailedMessage) -> None:
        """Render turn error or policy refusal card with structured classification."""
        transcript = self.query_one(TranscriptPane)
        err = message.error_message.lower()

        if "denied" in err or "policy" in err or "read-only" in err:
            err_code = "POLICY_DENIAL"
            summary = "Statement execution denied by active safety policy gate."
            recovery_tip = (
                "Toggle execution mode with Tab, or adjust policy gate to permit mutations."
            )
        elif "syntax" in err or "near" in err or "parse error" in err:
            err_code = "SQL_SYNTAX_ERROR"
            summary = "SQL statement could not be parsed by target engine."
            recovery_tip = (
                "Verify statement syntax against engine dialect and check keyword spelling."
            )
        elif "no such table" in err or "does not exist" in err or "undefined table" in err:
            err_code = "TABLE_NOT_FOUND"
            summary = "Referenced table or relation does not exist in active database."
            recovery_tip = (
                "Check table name with /describe, verify casing, or inspect connection schema."
            )
        else:
            err_code = "EXECUTION_ERROR"
            summary = "Statement execution failed in database runtime."
            recovery_tip = "Inspect engine logs or verify connection credentials and state."

        card = OutcomeCard(
            outcome="Failed",
            title="Execution Failed",
            summary=summary,
            error_code=err_code,
            error_message=message.error_message,
            recovery_tip=recovery_tip,
        )
        transcript.add_outcome_card(card)
        self.refresh_status_line()

    def on_turn_cancelled_message(self, message: TurnCancelledMessage) -> None:
        """Render cancellation card."""
        transcript = self.query_one(TranscriptPane)
        card = OutcomeCard(
            outcome="Cancelled",
            title="Execution Cancelled",
            summary="Operation was cancelled by operator request.",
        )
        transcript.add_outcome_card(card)
        self.refresh_status_line()

    def on_approval_requested_message(self, message: ApprovalRequestedMessage) -> None:
        """Present actionable approval modal to the operator."""

        def _on_dismiss(decision: ApprovalResponse | None) -> None:
            if decision is None:
                decision = ApprovalResponse(
                    approved=False,
                    approval_id=message.request.approval_id,
                    rejection_reason="Modal dismissed without decision",
                    reason="Modal dismissed without decision",
                )
            message.response_queue.put(decision)

        modal = ApprovalModal(message.request)
        self.push_screen(modal, callback=_on_dismiss)
