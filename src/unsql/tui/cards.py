"""Turn and Statement Outcome Cards for UNSQL Terminal UI (D-100, D-88, Packet 10.6).

Aesthetic: OpenCode / Cursor CLI Precision Instrument.
Renders visually distinct, auditable outcome cards for all execution outcomes:
- Success (Emerald): Query results data table or rows affected summary.
- Partial (Amber): Interrupted or partially executed plan with step completion ratio.
- Failed (Crimson): Statement or policy failure with error code, message, and recovery tip.
- Repairing (Precision Blue): Active autonomous SQL self-repair loop iteration.
- Cancelled (Orange): Execution halted by operator cancellation.
- Unknown (Purple): Ambiguous or disconnect state requiring verification check.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Container, Horizontal
from textual.widget import Widget
from textual.widgets import Label, Static

from unsql.tui.table import QueryResultTable

OutcomeType = Literal["Success", "Partial", "Failed", "Repairing", "Cancelled", "Unknown"]


class OutcomeCard(Widget):
    """Card widget rendering execution outcome with dual-encoded status badges."""

    DEFAULT_CSS: ClassVar[str] = """
    OutcomeCard {
        width: 100%;
        height: auto;
        margin-bottom: 1;
        padding: 1 2;
        background: #121215;
        border: solid #27272a;
    }

    .outcome-card-success {
        border-left: thick #10b981;
    }

    .outcome-card-partial {
        border-left: thick #f59e0b;
    }

    .outcome-card-failed {
        border-left: thick #ef4444;
    }

    .outcome-card-repairing {
        border-left: thick #3b82f6;
    }

    .outcome-card-cancelled {
        border-left: thick #f97316;
    }

    .outcome-card-unknown {
        border-left: thick #a855f7;
    }

    .outcome-header {
        height: auto;
        width: 100%;
        margin-bottom: 1;
        layout: horizontal;
        align-vertical: middle;
    }

    .outcome-title {
        width: auto;
        min-width: 30;
        text-style: bold;
        color: #f4f4f5;
    }

    .outcome-badge {
        padding: 0 1;
        text-style: bold;
        height: 1;
        margin-left: 2;
    }

    .badge-success {
        background: #062b1a;
        color: #10b981;
        border: solid #10b981;
    }

    .badge-partial {
        background: #281a05;
        color: #f59e0b;
        border: solid #f59e0b;
    }

    .badge-failed {
        background: #270e0e;
        color: #ef4444;
        border: solid #ef4444;
    }

    .badge-repairing {
        background: #172554;
        color: #60a5fa;
        border: solid #3b82f6;
    }

    .badge-cancelled {
        background: #2b1405;
        color: #f97316;
        border: solid #f97316;
    }

    .badge-unknown {
        background: #2e1065;
        color: #c084fc;
        border: solid #a855f7;
    }

    .outcome-sql-box {
        margin: 1 0;
        padding: 0 1;
        background: #09090b;
        border: solid #27272a;
        color: #93c5fd;
    }

    .outcome-summary {
        color: #f4f4f5;
        margin-bottom: 1;
    }

    .outcome-error-box {
        margin: 1 0;
        padding: 1 1;
        background: #270e0e;
        border: solid #ef4444;
        color: #fca5a5;
    }

    .outcome-recovery-tip {
        color: #a1a1aa;
        text-style: italic;
    }

    .outcome-meta {
        color: #71717a;
        margin-top: 1;
    }
    """

    def __init__(  # noqa: PLR0913
        self,
        outcome: OutcomeType,
        title: str,
        summary: str,
        *,
        sql: str | None = None,
        columns: list[str] | None = None,
        rows: list[list[Any]] | list[dict[str, Any]] | None = None,
        execution_time_ms: float = 0.0,
        error_code: str | None = None,
        error_message: str | None = None,
        recovery_tip: str | None = None,
        step_progress: str | None = None,
        sensitive_columns: set[str] | None = None,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.outcome = outcome
        self.card_title = title
        self.summary = summary
        self.sql = sql
        self.columns = columns
        self.rows: list[list[Any]] | list[dict[str, Any]] | None = rows
        self.execution_time_ms = execution_time_ms
        self.error_code = error_code
        self.error_message = error_message
        self.recovery_tip = recovery_tip
        self.step_progress = step_progress
        self.sensitive_columns = sensitive_columns

        # Apply card border accent class based on outcome
        self.add_class(f"outcome-card-{outcome.lower()}")

    def compose(self) -> ComposeResult:
        with Horizontal(classes="outcome-header"):
            yield Label(self.card_title, classes="outcome-title")
            badge_class = f"badge-{self.outcome.lower()}"
            yield Static(
                Text(f"[{self.outcome.upper()}]"),
                classes=f"outcome-badge {badge_class}",
            )

        # Summary text
        if self.summary:
            yield Static(Text(self.summary), classes="outcome-summary")

        # Step progression for partial / multi-step execution
        if self.step_progress:
            yield Label(f"Progress: {self.step_progress}", classes="outcome-meta")

        # SQL block if present
        if self.sql:
            with Container(classes="outcome-sql-box"):
                yield Static(Text(self.sql))

        # Tabular results if present
        if self.columns and self.rows is not None:
            yield QueryResultTable(
                columns=self.columns,
                rows=self.rows,
                execution_time_ms=self.execution_time_ms,
                sensitive_columns=self.sensitive_columns,
            )

        # Structured error box if failed or error
        if self.error_message or self.error_code:
            code_str = f"[{self.error_code}] " if self.error_code else ""
            err_text = f"Error: {code_str}{self.error_message or 'Unknown execution failure'}"
            with Container(classes="outcome-error-box"):
                yield Static(Text(err_text))

        # Recovery tip for errors
        if self.recovery_tip:
            yield Static(
                Text(f"Tip: {self.recovery_tip}"),
                classes="outcome-recovery-tip",
            )


class PlanCard(Widget):
    """Widget displaying structured execution plan with action fingerprints and risk levels."""

    DEFAULT_CSS: ClassVar[str] = """
    PlanCard {
        width: 100%;
        height: auto;
        margin-bottom: 1;
        padding: 1 2;
        background: #121215;
        border: solid #27272a;
        border-left: thick #3b82f6;
    }

    .plan-header {
        height: auto;
        width: 100%;
        margin-bottom: 1;
        layout: horizontal;
        align-vertical: middle;
    }

    .plan-title {
        width: auto;
        min-width: 25;
        text-style: bold;
        color: #ffffff;
    }

    .plan-badge {
        background: #172554;
        color: #60a5fa;
        border: solid #3b82f6;
        padding: 0 1;
        text-style: bold;
        height: 1;
        margin-left: 2;
    }

    .plan-fingerprint {
        width: 1fr;
        text-align: right;
        color: #71717a;
    }

    .plan-step-box {
        margin: 1 0;
        padding: 0 1;
        background: #09090b;
        border: solid #27272a;
    }

    .plan-step-line {
        color: #f4f4f5;
    }

    .plan-step-sql {
        color: #93c5fd;
        margin-left: 2;
    }

    .plan-undo-line {
        color: #a1a1aa;
        margin-top: 1;
        text-style: italic;
    }
    """

    def __init__(
        self,
        plan_id: str,
        fingerprint: str,
        steps: list[dict[str, Any]],
        undo_available: bool = True,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.plan_id = plan_id
        self.fingerprint = fingerprint
        self.steps = steps
        self.undo_available = undo_available

    def compose(self) -> ComposeResult:
        with Horizontal(classes="plan-header"):
            yield Label(f"Plan: {self.plan_id}", classes="plan-title")
            yield Static(Text("[PLAN]"), classes="plan-badge")
            yield Static(Text(f"SHA-256: {self.fingerprint[:12]}..."), classes="plan-fingerprint")

        for idx, step in enumerate(self.steps, start=1):
            with Container(classes="plan-step-box"):
                desc = step.get("description", "Execute SQL")
                risk = step.get("risk_class", "mutation")
                yield Static(
                    Text.from_markup(
                        f"[bold #3b82f6]{idx}.[/bold #3b82f6] "
                        f"[bold]{desc}[/bold] [dim]({risk})[/dim]"
                    ),
                    classes="plan-step-line",
                )
                sql = step.get("sql")
                if sql:
                    yield Static(Text(sql), classes="plan-step-sql")

        undo_msg = (
            "Undo: Available (atomic transaction rollback)"
            if self.undo_available
            else "Undo: None"
        )
        yield Static(Text(undo_msg), classes="plan-undo-line")


class SourceDiffCard(Widget):
    """Widget displaying unified syntax diff for replaced programmable objects (/source)."""

    DEFAULT_CSS: ClassVar[str] = """
    SourceDiffCard {
        width: 100%;
        height: auto;
        margin-bottom: 1;
        padding: 1 2;
        background: #121215;
        border: solid #27272a;
        border-left: thick #a855f7;
    }

    .diff-header {
        height: auto;
        width: 100%;
        margin-bottom: 1;
        layout: horizontal;
        align-vertical: middle;
    }

    .diff-title {
        width: auto;
        min-width: 25;
        text-style: bold;
        color: #ffffff;
    }

    .diff-badge {
        background: #2e1065;
        color: #c084fc;
        border: solid #a855f7;
        padding: 0 1;
        text-style: bold;
        height: 1;
        margin-left: 2;
    }

    .diff-content-box {
        margin: 1 0;
        padding: 0 1;
        background: #09090b;
        border: solid #27272a;
        height: auto;
        max-height: 12;
        overflow-y: auto;
    }
    """

    def __init__(
        self,
        object_name: str,
        diff_text: str,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.object_name = object_name
        self.diff_text = diff_text

    def compose(self) -> ComposeResult:
        with Horizontal(classes="diff-header"):
            yield Label(f"Source Diff: {self.object_name}", classes="diff-title")
            yield Static(Text("[DIFF]"), classes="diff-badge")

        with Container(classes="diff-content-box"):
            for line in self.diff_text.splitlines():
                if line.startswith("+"):
                    yield Static(Text(line, style="#10b981"))
                elif line.startswith("-"):
                    yield Static(Text(line, style="#ef4444"))
                elif line.startswith("@"):
                    yield Static(Text(line, style="#60a5fa"))
                else:
                    yield Static(Text(line, style="#a1a1aa"))

