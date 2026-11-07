"""Screenshot capture utilities for headless Textual tests (D-43, D-100)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from textual.app import App

DEFAULT_ARTIFACTS_DIR = Path("docs/evidence/phase-10/artifacts")


def save_test_screenshot(
    app: App[Any],
    filename: str,
    directory: Path | None = None,
) -> Path:
    """Export an SVG screenshot of the current Textual App state."""
    target_dir = directory or DEFAULT_ARTIFACTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename

    svg_content = app.export_screenshot(title=filename)
    target_path.write_text(svg_content, encoding="utf-8")
    return target_path
