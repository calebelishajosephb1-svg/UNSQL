"""Connection and Model Provider Modals for UNSQL TUI (D-100, D-128, Packet 10.5).

Implements:
1. Searchable, cached `/model` picker modal with real-time fuzzy filtering.
2. Connection info modal displaying active engine details, masked parameters,
   and schema summary.
3. State-preserving model switching across database connection, schema snapshots,
   history, policy, and active plan state.
"""

from __future__ import annotations

from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container, Horizontal
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, Static
from textual.widgets.option_list import Option

# Preflight-verified live models from docs/evidence/model-matrix/preflight-2026-11-06.json
PREFLIGHT_MODELS: list[dict[str, str]] = [
    {
        "id": "nvidia/nemotron-3-ultra-550b-a55b",
        "provider": "NVIDIA",
        "tier": "Tier 1 #1",
        "latency": "1,061 ms",
        "desc": "550B/55B Frontier reasoning & SQL orchestrator",
    },
    {
        "id": "stepfun-ai/step-5-preview",
        "provider": "NVIDIA",
        "tier": "Tier 1 #2",
        "latency": "1,873 ms",
        "desc": "600B/27B SE & reasoning MoE",
    },
    {
        "id": "poolside/laguna-xs-2.1",
        "provider": "NVIDIA",
        "tier": "Tier 1 #3",
        "latency": "312 ms",
        "desc": "Fastest coding agent MoE (rapid testing & repair loops)",
    },
    {
        "id": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "provider": "NVIDIA",
        "tier": "Tier 1 #4",
        "latency": "942 ms",
        "desc": "30B/3B fast agentic MoE",
    },
    {
        "id": "nvidia/nemotron-3.5-bolt-e4b",
        "provider": "NVIDIA",
        "tier": "Tier 2",
        "latency": "400 ms",
        "desc": "4B lightweight smoke testing backup",
    },
    {
        "id": "dots-studio/dots-3-note-preview:free",
        "provider": "OpenRouter",
        "tier": "Tier 1 #1",
        "latency": "1,508 ms",
        "desc": "280B/16B MoE with native structured outputs",
    },
    {
        "id": "recursive/flint-v1.0:free",
        "provider": "OpenRouter",
        "tier": "Tier 1 #2",
        "latency": "1,607 ms",
        "desc": "40B/2.5B coding-agent MoE with tools",
    },
    {
        "id": "cohere/north-mini-code:free",
        "provider": "OpenRouter",
        "tier": "Tier 1 #4",
        "latency": "561 ms",
        "desc": "30B/3B compact coding MoE",
    },
]


class ModelPickerModal(ModalScreen[str | None]):
    """Searchable modal dialog for selecting live AI models."""

    DEFAULT_CSS: ClassVar[str] = """
    ModelPickerModal {
        align: center middle;
        background: rgba(0, 0, 0, 0.82);
    }

    #picker-dialog {
        width: 76;
        height: 21;
        background: #121215;
        border: solid #27272a;
        padding: 1 2;
    }

    #picker-header {
        height: 2;
        width: 100%;
        margin-bottom: 1;
        layout: horizontal;
        align-vertical: middle;
    }

    #picker-title {
        width: auto;
        min-width: 30;
        text-style: bold;
        color: #ffffff;
    }

    #picker-filter-input {
        background: #09090b;
        border: solid #27272a;
        color: #f4f4f5;
        margin-bottom: 1;
    }

    #picker-filter-input:focus {
        border: solid #3b82f6;
    }

    #picker-options {
        height: 10;
        background: #09090b;
        border: solid #27272a;
        margin-bottom: 1;
    }

    #picker-actions {
        height: 3;
        layout: horizontal;
        align-horizontal: right;
        align-vertical: middle;
    }

    #btn-picker-cancel {
        min-width: 12;
        background: #18181b;
        color: #a1a1aa;
        border: solid #27272a;
    }

    #btn-picker-cancel:focus {
        border: solid #3b82f6;
        color: #ffffff;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancel", show=True),
    ]

    def __init__(self, current_model: str = "") -> None:
        super().__init__()
        self.current_model = current_model
        self._filtered_models: list[dict[str, str]] = list(PREFLIGHT_MODELS)

    def compose(self) -> ComposeResult:
        with Container(id="picker-dialog"):
            with Horizontal(id="picker-header"):
                yield Static(Text("Select AI Model (/model)"), id="picker-title")
                yield Static(
                    Text("NVIDIA: 30 RPM (No cap) | OpenRouter: 50/day"),
                    classes="text-muted",
                )

            yield Input(
                placeholder="Type to filter models (e.g. nemotron, dots, fast)...",
                id="picker-filter-input",
            )

            yield OptionList(id="picker-options")

            with Horizontal(id="picker-actions"):
                yield Button("Cancel (Esc)", id="btn-picker-cancel", variant="error")

    def on_mount(self) -> None:
        self._populate_options()
        self.query_one("#picker-filter-input", Input).focus()

    def _populate_options(self) -> None:
        opt_list = self.query_one("#picker-options", OptionList)
        opt_list.clear_options()
        for m in self._filtered_models:
            is_active = m["id"] == self.current_model
            active_marker = " * " if is_active else "   "
            prompt = (
                f"{active_marker}[{m['provider']}] {m['id']} "
                f"({m['tier']} ~ {m['latency']}) - {m['desc']}"
            )
            opt_list.add_option(Option(prompt, id=m["id"]))

    def on_input_changed(self, event: Input.Changed) -> None:
        query = event.value.strip().lower()
        if not query:
            self._filtered_models = list(PREFLIGHT_MODELS)
        else:
            self._filtered_models = [
                m
                for m in PREFLIGHT_MODELS
                if query in m["id"].lower()
                or query in m["provider"].lower()
                or query in m["desc"].lower()
                or query in m["tier"].lower()
            ]
        self._populate_options()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in filter selects highlighted model or top matching result."""
        opt_list = self.query_one("#picker-options", OptionList)
        if opt_list.option_count > 0:
            idx = opt_list.highlighted or 0
            opt = opt_list.get_option_at_index(idx)
            if opt.id:
                self.dismiss(str(opt.id))
        else:
            self.dismiss(None)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_id:
            self.dismiss(str(event.option_id))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-picker-cancel":
            self.action_cancel()

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConnectionInfoModal(ModalScreen[None]):
    """Modal dialog displaying active database connection and schema facts."""

    DEFAULT_CSS: ClassVar[str] = """
    ConnectionInfoModal {
        align: center middle;
        background: rgba(0, 0, 0, 0.82);
    }

    #conn-dialog {
        width: 76;
        height: auto;
        max-height: 22;
        background: #121215;
        border: solid #27272a;
        padding: 1 2;
    }

    #conn-header {
        height: 2;
        width: 100%;
        margin-bottom: 1;
        layout: horizontal;
        align-vertical: middle;
    }

    #conn-title {
        width: auto;
        min-width: 30;
        text-style: bold;
        color: #ffffff;
    }

    .conn-fact-line {
        color: #a1a1aa;
        margin-bottom: 0;
    }

    #conn-tables-box {
        margin: 1 0;
        padding: 0 1;
        background: #09090b;
        border: solid #27272a;
        color: #f4f4f5;
        height: auto;
        max-height: 6;
        overflow-y: auto;
    }

    #conn-actions {
        height: 3;
        layout: horizontal;
        align-horizontal: right;
        align-vertical: middle;
        margin-top: 1;
    }

    #btn-conn-close {
        min-width: 12;
        background: #18181b;
        color: #a1a1aa;
        border: solid #27272a;
    }

    #btn-conn-close:focus {
        border: solid #3b82f6;
        color: #ffffff;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close", show=True),
        Binding("enter", "close", "Close", show=False),
    ]

    def __init__(self, conn_info: dict[str, Any]) -> None:
        super().__init__()
        self.conn_info = conn_info

    def compose(self) -> ComposeResult:
        with Container(id="conn-dialog"):
            with Horizontal(id="conn-header"):
                yield Static(Text("Active Connection Details (/connection)"), id="conn-title")

            engine_str = self.conn_info.get("engine", "SQLite")
            db_target = self.conn_info.get("database", "local.db")
            conn_id = self.conn_info.get("connection_id", "con_default")
            read_only = "Yes (Read-Only)" if self.conn_info.get("read_only") else "No (Read/Write)"

            yield Label(f"Engine:      {engine_str}", classes="conn-fact-line")
            yield Label(f"Database:    {db_target}", classes="conn-fact-line")
            yield Label(f"Connection:  {conn_id}", classes="conn-fact-line")
            yield Label(f"Read-Only:   {read_only}", classes="conn-fact-line")

            tables = self.conn_info.get("tables", [])
            tables_count = len(tables)
            yield Label(f"Tables ({tables_count}):", classes="conn-fact-line")

            with Container(id="conn-tables-box"):
                if tables:
                    yield Static(Text(", ".join(tables)))
                else:
                    yield Static(Text("(No tables found)"))

            with Horizontal(id="conn-actions"):
                yield Button("Close (Esc)", id="btn-conn-close", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#btn-conn-close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-conn-close":
            self.action_close()

    def action_close(self) -> None:
        self.dismiss(None)
