"""Interactive Result Data Table for UNSQL Terminal UI (D-100, D-88, Packet 10.6).

Aesthetic: OpenCode / Cursor CLI Precision Instrument.
Features:
- Right-aligned numeric data cells (int, float, Decimal).
- Distinct styled representation for NULL / None values (dim italic zinc).
- Masked indicators for privacy-excluded or sensitive columns ([REDACTED]).
- Clean column headers in precision blue (#3b82f6) with crisp row separators.
- Subtle row cursor navigation.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.widget import Widget
from textual.widgets import DataTable, Label


class QueryResultTable(Widget):
    """Widget wrapping Textual DataTable with database-centric formatting."""

    DEFAULT_CSS: ClassVar[str] = """
    QueryResultTable {
        height: auto;
        max-height: 14;
        margin: 1 0;
        background: #121215;
        border: solid #27272a;
        padding: 0 1;
    }

    #table-meta {
        height: 1;
        color: #71717a;
        margin-bottom: 0;
    }

    #data-table {
        height: auto;
        max-height: 11;
        background: #09090b;
    }

    #data-table > .datatable--header {
        background: #18181b;
        color: #3b82f6;
        text-style: bold;
    }

    #data-table > .datatable--cursor {
        background: #1e293b;
        color: #f4f4f5;
    }
    """

    def __init__(
        self,
        columns: list[str] | None = None,
        rows: list[list[Any]] | list[dict[str, Any]] | None = None,
        execution_time_ms: float = 0.0,
        sensitive_columns: set[str] | None = None,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.initial_columns = columns or []
        self.initial_rows = rows or []
        self.execution_time_ms = execution_time_ms
        self.sensitive_columns = {c.lower() for c in (sensitive_columns or set())}

    def compose(self) -> ComposeResult:
        row_count = len(self.initial_rows)
        col_count = len(self.initial_columns)
        meta_str = (
            f"Query Results: {row_count} row{'s' if row_count != 1 else ''} "
            f"| {col_count} column{'s' if col_count != 1 else ''} "
            f"| {self.execution_time_ms:.1f}ms"
        )
        yield Label(meta_str, id="table-meta")
        yield DataTable(id="data-table", cursor_type="cell", zebra_stripes=True)

    def on_mount(self) -> None:
        if self.initial_columns:
            self.populate(
                columns=self.initial_columns,
                rows=self.initial_rows,
                execution_time_ms=self.execution_time_ms,
                sensitive_columns=self.sensitive_columns,
            )

    def populate(
        self,
        columns: list[str],
        rows: list[list[Any]] | list[dict[str, Any]],
        execution_time_ms: float = 0.0,
        sensitive_columns: set[str] | None = None,
    ) -> None:
        """Populate DataTable with schema-formatted and aligned cells."""
        sens = {c.lower() for c in (sensitive_columns or self.sensitive_columns)}
        table = self.query_one(DataTable)
        table.clear(columns=True)

        # Add column headers
        table.add_columns(*columns)

        # Add formatted rows
        for row in rows:
            formatted_cells: list[Text] = []
            for idx, col_name in enumerate(columns):
                if isinstance(row, dict):
                    val = row.get(col_name)
                else:
                    val = row[idx] if idx < len(row) else None

                if col_name.lower() in sens:
                    # Redacted sensitive column
                    formatted_cells.append(Text("[REDACTED]", style="dim #f59e0b"))
                elif val is None:
                    # NULL / None indicator
                    formatted_cells.append(Text("NULL", style="dim italic #71717a"))
                elif isinstance(val, bool):
                    # Colored boolean indicator
                    bool_text = "TRUE" if val else "FALSE"
                    bool_style = "#10b981" if val else "#ef4444"
                    formatted_cells.append(Text(bool_text, style=bool_style))
                elif isinstance(val, (int, float, Decimal)):
                    # Right-aligned numeric value
                    formatted_cells.append(Text(str(val), justify="right", style="#60a5fa"))
                else:
                    # Default string / representation
                    formatted_cells.append(Text(str(val), style="#f4f4f5"))

            table.add_row(*formatted_cells)

        # Update meta line
        meta_label = self.query_one("#table-meta", Label)
        r_cnt = len(rows)
        c_cnt = len(columns)
        meta_label.update(
            f"Query Results: {r_cnt} row{'s' if r_cnt != 1 else ''} "
            f"| {c_cnt} column{'s' if c_cnt != 1 else ''} "
            f"| {execution_time_ms:.1f}ms"
        )
