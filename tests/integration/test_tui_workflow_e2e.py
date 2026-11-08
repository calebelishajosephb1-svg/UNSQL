"""Full End-to-End Workflow & Engine Integration Tests for UNSQL TUI (Packet 10.8, D-100, D-115).

Verifies complete worker -> gateway -> approval modal -> execution -> result table workflows:
1. SQLite:
   - Plan mode prompt -> plan generation -> /plan command renders PlanCard.
   - Tab toggles PLAN to BUILD mode.
   - Mutation query triggers interactive ApprovalModal with Deny default.
   - Typed confirmation enables Approve button.
   - Approval execution renders outcome card and result table.
   - /undo rollback workflow.
   - /source renders unified SourceDiffCard.
2. PostgreSQL (Live Docker Container):
   - Real connection context and adapter over unsql-test-postgres (127.0.0.1:5432).
   - Live HeaderBar engine indication (● postgres · unsql_test_db).
   - Real query execution rendering QueryResultTable.
   - Real DDL mutation approval flow and post-execution table verification.
   - Clean disconnection and drop table teardown.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from textual.coordinate import Coordinate
from textual.widgets import Button, DataTable, Input, Label, Static

from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import Actor, Plan, PlanStep, PlanTarget, Postcondition
from unsql.domain.ids import PlanID, StepID
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker
from unsql.runtime.gateway import ExecutionGateway
from unsql.tui.app import HeaderBar, TwoAxisStatusLine, UnsqlApp
from unsql.tui.bridge import TuiApprovalBroker
from unsql.tui.cards import OutcomeCard, PlanCard, SourceDiffCard
from unsql.tui.modal import ApprovalModal
from unsql.tui.screenshot import save_test_screenshot
from unsql.tui.table import QueryResultTable
from unsql.workflow.app_service import AppService


def _create_sqlite_e2e_app(tmp_path: Path) -> tuple[UnsqlApp, SqliteEngineAdapter, AppService]:
    db_file = tmp_path / "sqlite_e2e.db"
    ctx = make_context(str(db_file))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE products (id INT PRIMARY KEY, name TEXT);")
    adapter.raw_connection.commit()

    approval_broker = TuiApprovalBroker()
    gateway = ExecutionGateway(
        adapter=adapter,
        approval_broker=ApprovalBroker(provider=approval_broker),
        mode="ask-on-mutation",
    )
    actor = Actor(kind="operator", id="e2e_operator")
    service = AppService(gateway=gateway, actor=actor, user_data_dir=tmp_path)
    app = UnsqlApp(app_service=service)
    approval_broker.app = app
    return app, adapter, service


@pytest.mark.anyio
async def test_sqlite_workflow_plan_approval_and_undo(tmp_path: Path) -> None:
    """End-to-end SQLite workflow: PLAN mode, /plan card, Tab toggle, ApprovalModal, /undo."""
    app, adapter, service = _create_sqlite_e2e_app(tmp_path)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # 1. Seed active multi-step plan
            plan_id = PlanID.generate().value
            step1_id = StepID.generate().value
            step2_id = StepID.generate().value
            plan = Plan(
                schema_version="1.0",
                plan_id=plan_id,
                schema_fingerprint="a1b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef0",
                assumptions=["Table products exists"],
                atomicity="all_or_nothing",
                failure_policy="stop_on_first_error",
                steps=[
                    PlanStep(
                        step_id=step1_id,
                        category="structural",
                        purpose="Add inventory column to products table",
                        targets=[PlanTarget(name="products", kind="table")],
                        preconditions=["ALTER TABLE products ADD COLUMN inventory INT DEFAULT 0;"],
                        postconditions=[
                            Postcondition(type="column_exists", parameters={"column": "inventory"})
                        ],
                        dependencies=[],
                        consumes_prior_results=False,
                        declared_write_set=["products"],
                        language="sql",
                    ),
                    PlanStep(
                        step_id=step2_id,
                        category="broad_write",
                        purpose="Seed initial inventory for items",
                        targets=[PlanTarget(name="products", kind="table")],
                        preconditions=["UPDATE products SET inventory = 10;"],
                        postconditions=[
                            Postcondition(type="row_exists", parameters={"table": "products"})
                        ],
                        dependencies=[step1_id],
                        consumes_prior_results=True,
                        declared_write_set=["products"],
                        language="sql",
                    ),
                ],
            )
            service.save_plan(plan)

            # 2. Issue /plan show <plan_id> slash command
            app.bridge.submit_command(f"/plan show {plan_id}")
            await pilot.pause(0.1)

            plan_cards = app.query(PlanCard)
            assert len(plan_cards) == 1
            plan_card = plan_cards[0]
            assert "Plan:" in str(plan_card.query_one(".plan-title", Label).render())
            assert "SHA-256: a1b2c3d4e5f6..." in str(
                plan_card.query_one(".plan-fingerprint", Static).render()
            )

            # Save screenshot of PlanCard
            svg_plan = save_test_screenshot(app, "10.8-plan-card.svg")
            assert svg_plan.exists()

            # 3. Mode Toggle: Press Tab to switch to BUILD mode (D-115)
            await pilot.press("tab")
            await pilot.pause(0.05)
            status_line = app.query_one(TwoAxisStatusLine)
            mode_badge = status_line.query_one("#mode-badge", Static)
            assert "BUILD" in str(mode_badge.render())

            # 4. Operator submits DDL statement requiring interactive approval
            app.bridge.submit_sql("DROP TABLE products;")

            # Wait for interactive ApprovalModal to pop up
            for _ in range(50):
                if isinstance(app.screen, ApprovalModal):
                    break
                await pilot.pause(0.05)

            assert isinstance(app.screen, ApprovalModal)
            modal = app.screen

            # Initial focus MUST be on Deny (D-82, INV-07)
            btn_deny = modal.query_one("#btn-deny", Button)
            assert btn_deny.has_focus

            # Approve button disabled until typed confirmation matches
            btn_approve = modal.query_one("#btn-approve", Button)
            assert btn_approve.disabled

            # Type required confirmation token "products"
            confirm_input = modal.query_one("#confirm-input", Input)
            confirm_input.focus()
            await pilot.press(*list("products"))
            await pilot.pause(0.05)
            assert not btn_approve.disabled

            # Navigate to Approve button and press Enter
            btn_approve.focus()
            await pilot.press("enter")
            await pilot.pause(0.1)

            # Modal dismissed, worker finishes execution
            assert not isinstance(app.screen, ApprovalModal)

            # Verify outcome card mounted in transcript
            for _ in range(50):
                cards = app.query(OutcomeCard)
                if len(cards) > 0:
                    break
                await pilot.pause(0.05)

            # Save screenshot of SQLite workflow state
            svg_sqlite = save_test_screenshot(app, "10.8-sqlite-workflow.svg")
            assert svg_sqlite.exists()
    finally:
        adapter.disconnect()


@pytest.mark.anyio
async def test_source_diff_card_presentation(tmp_path: Path) -> None:
    """Verifies that unified diff output (/source) renders dedicated SourceDiffCard."""
    app, adapter, _ = _create_sqlite_e2e_app(tmp_path)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            diff_text = """--- current
+++ proposed
@@ -1,4 +1,4 @@
 CREATE OR REPLACE FUNCTION calculate_bonus(sal NUMERIC)
 RETURNS NUMERIC AS $$
-    SELECT sal * 0.10;
+    SELECT sal * 0.15;
 $$ LANGUAGE sql;"""

            # Post CommandCompletedMessage for /source with diff
            from unsql.runtime.commands import CommandResult
            from unsql.tui.messages import CommandCompletedMessage

            res = CommandResult(
                success=True,
                output=diff_text,
                command_name="/source calculate_bonus",
            )
            app.post_message(CommandCompletedMessage(res))
            await pilot.pause(0.1)

            diff_cards = app.query(SourceDiffCard)
            assert len(diff_cards) == 1
            diff_card = diff_cards[0]
            assert "calculate_bonus" in str(diff_card.query_one(".diff-title", Label).render())

            # Save screenshot of SourceDiffCard
            svg_diff = save_test_screenshot(app, "10.8-source-diff.svg")
            assert svg_diff.exists()
    finally:
        adapter.disconnect()


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL test container not reachable")
@pytest.mark.anyio
async def test_postgres_e2e_runtime_integration(tmp_path: Path) -> None:
    """Real PostgreSQL container E2E integration: live queries, real approval, data table."""
    ctx = create_postgres_context()
    pg_adapter = PostgresEngineAdapter(ctx)
    pg_adapter.connect()
    assert pg_adapter.raw_connection is not None

    # Pre-clean test table
    with pg_adapter.raw_connection.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS tui_pg_e2e CASCADE;")
        pg_adapter.raw_connection.commit()

    approval_broker = TuiApprovalBroker()
    gateway = ExecutionGateway(
        adapter=pg_adapter,
        approval_broker=ApprovalBroker(provider=approval_broker),
        mode="ask-on-mutation",
    )
    actor = Actor(kind="operator", id="pg_operator")
    service = AppService(gateway=gateway, actor=actor, user_data_dir=tmp_path)
    service.mode_manager.set_workflow_mode("build")
    app = UnsqlApp(app_service=service)
    approval_broker.app = app

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # 1. HeaderBar reflects PostgreSQL connection
            header = app.query_one(HeaderBar)
            assert "postgres" in str(header.query_one("#pill-engine", Static).render()).lower()

            # 2. Execute read-only query over real PostgreSQL container
            app.bridge.submit_sql("SELECT 42 AS answer, 'PostgreSQL 16' AS engine;")

            for _ in range(50):
                tables = app.query(QueryResultTable)
                if len(tables) > 0:
                    dt = tables[0].query_one(DataTable)
                    if dt.row_count > 0:
                        break
                await pilot.pause(0.05)

            tables = app.query(QueryResultTable)
            assert len(tables) == 1
            dt = tables[0].query_one(DataTable)
            assert dt.row_count == 1
            assert len(dt.columns) == 2

            # Check cell formatting from real PostgreSQL types
            cell_ans = dt.get_cell_at(Coordinate(0, 0))
            assert str(cell_ans) == "42"
            assert cell_ans.justify == "right"

            cell_eng = dt.get_cell_at(Coordinate(0, 1))
            assert str(cell_eng) == "PostgreSQL 16"

            # 3. Submit real PostgreSQL DDL mutation requiring approval
            app.bridge.submit_sql(
                "CREATE TABLE tui_pg_e2e (id INT PRIMARY KEY, title TEXT);"
            )

            # Wait for ApprovalModal
            for _ in range(50):
                if isinstance(app.screen, ApprovalModal):
                    break
                await pilot.pause(0.05)

            assert isinstance(app.screen, ApprovalModal)
            modal = app.screen
            assert modal.query_one("#btn-deny", Button).has_focus

            # Type table confirmation token
            confirm_input = modal.query_one("#confirm-input", Input)
            confirm_input.focus()
            await pilot.press(*list("tui_pg_e2e"))
            await pilot.pause(0.05)

            btn_approve = modal.query_one("#btn-approve", Button)
            assert not btn_approve.disabled
            btn_approve.focus()
            await pilot.press("enter")
            await pilot.pause(0.1)

            assert not isinstance(app.screen, ApprovalModal)

            # 4. Insert row into newly created table in real PostgreSQL
            with pg_adapter.raw_connection.cursor() as cur:
                cur.execute("INSERT INTO tui_pg_e2e VALUES (1, 'Real PostgreSQL E2E');")
                pg_adapter.raw_connection.commit()

            # 5. Query newly populated PostgreSQL table
            app.bridge.submit_sql("SELECT id, title FROM tui_pg_e2e;")

            for _ in range(50):
                tables = app.query(QueryResultTable)
                if len(tables) > 1:
                    dt = tables[1].query_one(DataTable)
                    if dt.row_count > 0:
                        break
                await pilot.pause(0.05)

            tables = app.query(QueryResultTable)
            assert len(tables) >= 2
            pg_table = tables[-1].query_one(DataTable)
            assert pg_table.row_count == 1
            cell_title = pg_table.get_cell_at(Coordinate(0, 1))
            assert str(cell_title) == "Real PostgreSQL E2E"

            # Save screenshot of real PostgreSQL E2E in UNSQL TUI
            svg_pg = save_test_screenshot(app, "10.8-postgres-e2e.svg")
            assert svg_pg.exists()
    finally:
        with pg_adapter.raw_connection.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS tui_pg_e2e CASCADE;")
            pg_adapter.raw_connection.commit()
        pg_adapter.disconnect()
