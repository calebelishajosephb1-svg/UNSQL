"""Tests for Phase 10 Packet 10.1: Framework spike and Pilot baseline (D-43, D-100).

Verifies:
- Textual 80x24 headless application lifecycle with `App.run_test()`.
- Cross-thread worker execution with modal interruption and dismissal without UI deadlocks.
- SVG screenshot capture into `docs/evidence/phase-10/artifacts/`.
"""

from __future__ import annotations

import pytest
from textual.widgets import Static

from unsql.tui.screenshot import save_test_screenshot
from unsql.tui.spike import ConfirmationModal, SpikeApp


@pytest.mark.anyio
async def test_spike_app_mounts_cleanly_at_80x24() -> None:
    """Spike app mounts cleanly at the standard 80x24 terminal geometry."""
    app = SpikeApp()
    async with app.run_test(size=(80, 24)) as pilot:
        assert app.is_running
        assert pilot.app.size == (80, 24)
        status = app.query_one("#status", Static)
        assert "Ready" in str(status.render())

        # Capture baseline screenshot
        svg_path = save_test_screenshot(app, "10.1-spike-baseline.svg")
        assert svg_path.exists()
        content = svg_path.read_text(encoding="utf-8")
        assert "<svg" in content
        assert "</svg>" in content


@pytest.mark.anyio
async def test_cross_thread_modal_worker_flow_denial() -> None:
    """Worker in a background thread pushes modal screen, waits for decision, and safely resumes."""
    app = SpikeApp()
    async with app.run_test(size=(80, 24)) as pilot:
        # Trigger background worker task
        await pilot.press("r")
        # Give worker a moment to trigger modal
        for _ in range(50):
            if isinstance(app.screen, ConfirmationModal):
                break
            await pilot.pause(0.02)

        assert isinstance(app.screen, ConfirmationModal)
        # Non-negotiable UX: initial focus MUST be on Deny (D-82, D-100)
        assert app.screen.focused is not None
        assert app.screen.focused.id == "deny"

        # Save screenshot with modal visible
        modal_svg = save_test_screenshot(app, "10.1-spike-modal-deny-focused.svg")
        assert modal_svg.exists()

        # Press Enter to activate focused Deny button
        await pilot.press("enter")
        # Wait for worker to finish processing denial
        for _ in range(50):
            status = app.query_one("#status", Static)
            if "Denied" in str(status.render()):
                break
            await pilot.pause(0.02)

        status = app.query_one("#status", Static)
        assert "Task Finished: Denied" in str(status.render())


@pytest.mark.anyio
async def test_cross_thread_modal_worker_flow_approval() -> None:
    """Focus can move to approve via Tab and approval flows back to worker thread cleanly."""
    app = SpikeApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("r")
        for _ in range(50):
            if isinstance(app.screen, ConfirmationModal):
                break
            await pilot.pause(0.02)

        assert isinstance(app.screen, ConfirmationModal)
        # Navigate focus from Deny to Approve
        await pilot.press("tab")
        assert app.screen.focused is not None
        assert app.screen.focused.id == "approve"

        # Press Enter to activate focused Approve button
        await pilot.press("enter")
        for _ in range(50):
            status = app.query_one("#status", Static)
            if "Approved" in str(status.render()):
                break
            await pilot.pause(0.02)

        status = app.query_one("#status", Static)
        assert "Task Finished: Approved" in str(status.render())
