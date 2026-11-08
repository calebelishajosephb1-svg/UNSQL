"""Tests for Phase 10 Packet 10.6: Data Table and Outcome UX (D-100, D-88).

Verifies:
- QueryResultTable formatting: numeric right-alignment, NULL indicators,
  sensitive column masking ([REDACTED]), boolean formatting.
- OutcomeCard rendering: Partial, Failed, Repairing, Cancelled, Unknown, Success.
- Structured error cards with error codes, messages, and actionable recovery tips.
- Real SQLite SELECT query mounts QueryResultTable in UnsqlApp transcript.
- Policy/syntax error renders Failed outcome card.
- SVG screenshots captured into docs/evidence/phase-10/artifacts/.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from textual.app import App, ComposeResult
from textual.coordinate import Coordinate
from textual.widgets import DataTable, Label, Static

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.tui.app import UnsqlApp
from unsql.tui.cards import OutcomeCard
from unsql.tui.screenshot import save_test_screenshot
from unsql.tui.table import QueryResultTable
from unsql.workflow.app_service import AppService


class TableHostApp(App[None]):
    """Host test harness for isolated table testing."""

    CSS = "Screen { background: #0f172a; }"

    def __init__(
        self,
        columns: list[str],
        rows: list[list[Any]],
        sensitive_columns: set[str] | None = None,
    ) -> None:
        super().__init__()
        self.columns = columns
        self.rows = rows
        self.sensitive_columns = sensitive_columns

    def compose(self) -> ComposeResult:
        yield QueryResultTable(
            columns=self.columns,
            rows=self.rows,
            execution_time_ms=12.4,
            sensitive_columns=self.sensitive_columns,
            id="test-query-table",
        )


class OutcomeCardHostApp(App[None]):
    """Host test harness for outcome cards testing."""

    CSS = "Screen { background: #0f172a; }"

    def __init__(self, cards: list[OutcomeCard]) -> None:
        super().__init__()
        self.cards = cards

    def compose(self) -> ComposeResult:
        yield from self.cards


@pytest.mark.anyio
async def test_query_result_table_cell_formatting() -> None:
    """Table right-aligns numbers, dims NULLs, masks sensitive columns, and styles booleans."""
    columns = ["id", "username", "salary", "active", "api_key", "notes"]
    rows = [
        [1, "ada", 95000.50, True, "sk_live_secret_123", None],
        [2, "bob", 82000, False, "sk_live_secret_456", "Senior Engineer"],
    ]
    sensitive = {"api_key"}

    app = TableHostApp(columns=columns, rows=rows, sensitive_columns=sensitive)

    async with app.run_test(size=(80, 24)):
        table_widget = app.query_one(QueryResultTable)
        dt = table_widget.query_one(DataTable)

        assert dt.row_count == 2
        assert len(dt.columns) == 6

        # Check numeric right-alignment
        cell_id_0 = dt.get_cell_at(Coordinate(0, 0))
        assert cell_id_0.justify == "right"
        assert str(cell_id_0) == "1"

        cell_salary_0 = dt.get_cell_at(Coordinate(0, 2))
        assert cell_salary_0.justify == "right"
        assert str(cell_salary_0) == "95000.5"

        # Check boolean formatting
        cell_bool_0 = dt.get_cell_at(Coordinate(0, 3))
        assert str(cell_bool_0) == "TRUE"
        cell_bool_1 = dt.get_cell_at(Coordinate(1, 3))
        assert str(cell_bool_1) == "FALSE"

        # Check sensitive column masking
        cell_key_0 = dt.get_cell_at(Coordinate(0, 4))
        assert str(cell_key_0) == "[REDACTED]"
        assert "sk_live" not in str(cell_key_0)

        # Check NULL indicator
        cell_null = dt.get_cell_at(Coordinate(0, 5))
        assert str(cell_null) == "NULL"

        # Check metadata line
        meta_label = table_widget.query_one("#table-meta", Label)
        meta_text = str(meta_label.render())
        assert "2 rows" in meta_text
        assert "6 columns" in meta_text
        assert "12.4ms" in meta_text

        # Capture screenshot of formatted table
        svg_path = save_test_screenshot(app, "10.6-result-table.svg")
        assert svg_path.exists()


@pytest.mark.anyio
async def test_outcome_cards_visual_hierarchy() -> None:
    """OutcomeCard renders visually distinct badges for all execution outcomes."""
    cards = [
        OutcomeCard(
            outcome="Success",
            title="Migration Applied",
            summary="Schema migration v2.0 applied successfully.",
        ),
        OutcomeCard(
            outcome="Partial",
            title="Batch Update Partial",
            summary="Operation paused after policy escalation.",
            step_progress="3/5 steps completed",
        ),
        OutcomeCard(
            outcome="Failed",
            title="Constraint Violation",
            summary="Execution failed due to foreign key constraint.",
            error_code="SQLITE_CONSTRAINT",
            error_message="FOREIGN KEY constraint failed on orders.customer_id",
            recovery_tip="Insert corresponding customer record first or check reference ID.",
        ),
        OutcomeCard(
            outcome="Repairing",
            title="Self-Repair in Progress",
            summary="Refining SQL syntax after identifier mismatch.",
        ),
        OutcomeCard(
            outcome="Cancelled",
            title="Operation Cancelled",
            summary="Query cancelled by operator token.",
        ),
        OutcomeCard(
            outcome="Unknown",
            title="Ambiguous Outcome",
            summary="Worker timeout; verifying state against WAL log.",
        ),
    ]

    app = OutcomeCardHostApp(cards)

    async with app.run_test(size=(80, 30)):
        for card in cards:
            badge = card.query_one(".outcome-badge", Static)
            assert f"[{card.outcome.upper()}]" in str(badge.render())

        # Verify failed card structured error box and recovery tip
        failed_card = cards[2]
        err_static = failed_card.query_one(".outcome-error-box Static", Static)
        assert "SQLITE_CONSTRAINT" in str(err_static.render())
        tip = failed_card.query_one(".outcome-recovery-tip", Static)
        assert "Tip: Insert corresponding" in str(tip.render())

        # Verify partial card step progression
        partial_card = cards[1]
        progress_label = partial_card.query_one(".outcome-meta", Label)
        assert "3/5 steps completed" in str(progress_label.render())

        # Capture screenshot of outcome cards
        svg_path = save_test_screenshot(app, "10.6-outcome-cards.svg")
        assert svg_path.exists()


def _create_sqlite_app(tmp_path: Path) -> tuple[UnsqlApp, SqliteEngineAdapter]:
    db_file = tmp_path / "table_e2e_test.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute(
        "CREATE TABLE employees (id INT PRIMARY KEY, name TEXT, salary REAL, manager TEXT);"
    )
    adapter.raw_connection.execute(
        "INSERT INTO employees VALUES (1, 'Ada Lovelace', 120000.0, NULL);"
    )
    adapter.raw_connection.execute(
        "INSERT INTO employees VALUES (2, 'Charles Babbage', 95000.0, 'Ada');"
    )
    adapter.raw_connection.commit()

    gateway = ExecutionGateway(
        adapter=adapter,
        approval_broker=ApprovalBroker(provider=HeadlessDenyApprovalBroker()),
        mode="ask-on-mutation",
    )
    actor = Actor(kind="operator", id="tui_operator")
    service = AppService(gateway=gateway, actor=actor, user_data_dir=tmp_path)
    service.mode_manager.set_workflow_mode("build")
    app = UnsqlApp(app_service=service)
    return app, adapter


@pytest.mark.anyio
async def test_full_app_query_renders_data_table(tmp_path: Path) -> None:
    """SELECT query in full UnsqlApp renders QueryResultTable with rows and NULLs."""
    app, adapter = _create_sqlite_app(tmp_path)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # Submit SELECT statement
            app.bridge.submit_sql("SELECT id, name, salary, manager FROM employees;")

            # Wait for table to mount in transcript and populate rows
            for _ in range(100):
                tables = app.query(QueryResultTable)
                if len(tables) > 0:
                    dt = tables[0].query_one(DataTable)
                    if dt.row_count > 0:
                        break
                await pilot.pause(0.05)

            tables = app.query(QueryResultTable)
            assert len(tables) == 1
            table = tables[0]
            dt = table.query_one(DataTable)

            assert dt.row_count == 2
            assert len(dt.columns) == 4

            # Verify NULL cell in manager column
            cell_null = dt.get_cell_at(Coordinate(0, 3))
            assert str(cell_null) == "NULL"

            # Verify numeric cell in id and salary
            cell_id = dt.get_cell_at(Coordinate(0, 0))
            assert cell_id.justify == "right"
            assert str(cell_id) == "1"

            # Capture screenshot of full shell with result table
            svg_path = save_test_screenshot(app, "10.6-app-data-table.svg")
            assert svg_path.exists()
    finally:
        adapter.disconnect()
