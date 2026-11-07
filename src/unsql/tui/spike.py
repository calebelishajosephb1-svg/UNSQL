"""Textual spike implementation verifying core lifecycle, workers, and modals (D-43, D-100)."""

from __future__ import annotations

import queue
from typing import ClassVar

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Header, Label, Static


class ConfirmationModal(ModalScreen[bool]):
    """Modal confirmation dialog with mandatory default focus on Deny (D-82, D-100)."""

    DEFAULT_CSS: ClassVar[str] = """
    ConfirmationModal {
        align: center middle;
    }

    #dialog {
        width: 60;
        height: auto;
        border: thick $primary;
        background: $surface;
        padding: 1 2;
    }

    #question {
        width: 100%;
        content-align: center middle;
        margin-bottom: 1;
        text-style: bold;
    }

    #buttons {
        width: 100%;
        height: auto;
        align: center middle;
    }

    Button {
        margin: 0 1;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss_deny", "Deny"),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label("Confirm dangerous action?", id="question")
            with Horizontal(id="buttons"):
                yield Button("Deny", id="deny", variant="error")
                yield Button("Approve", id="approve", variant="success")

    def on_mount(self) -> None:
        """Enforce strict focus on Deny at presentation time."""
        self.query_one("#deny", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "approve":
            self.dismiss(True)
        else:
            self.dismiss(False)

    def action_dismiss_deny(self) -> None:
        self.dismiss(False)


class SpikeApp(App[None]):
    """Demonstration app testing Textual lifecycle, background worker, and modal flow."""

    CSS = """
    Screen {
        background: $background;
    }

    #content {
        padding: 1 2;
        height: 1fr;
    }

    #status {
        margin-top: 1;
        color: $accent;
        text-style: bold;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("r", "run_task", "Run Task"),
        Binding("q", "quit", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Container(id="content"):
            yield Label("UNSQL TUI Spike App (D-43, D-100)")
            yield Static("Status: Ready", id="status")
        yield Footer()

    def action_run_task(self) -> None:
        """Trigger background worker task."""
        self.run_background_worker()

    @work(thread=True, exclusive=True)
    def run_background_worker(self) -> None:
        """Execute task in worker thread, pausing for interactive modal decision."""
        self.call_from_thread(
            lambda: self.query_one("#status", Static).update(
                "Status: Running, requesting confirmation..."
            )
        )

        decision_queue: queue.Queue[bool] = queue.Queue()

        def _present_modal() -> None:
            self.push_screen(
                ConfirmationModal(),
                callback=lambda decision: decision_queue.put(bool(decision)),
            )

        self.call_from_thread(_present_modal)

        # Worker thread blocks safely waiting for user's modal decision
        approved = decision_queue.get()

        status_text = "Task Finished: Approved" if approved else "Task Finished: Denied"
        self.call_from_thread(
            lambda: self.query_one("#status", Static).update(f"Status: {status_text}")
        )
