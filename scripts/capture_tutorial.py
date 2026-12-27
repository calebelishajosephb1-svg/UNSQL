"""Drive the actual Windows TUI through ConPTY, using only a disposable SQLite project."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from scripts.run_sqlite_nvidia_tui_e2e import seed
from scripts.run_windows_tui_walkthrough import verify_read, verify_writes
from scripts.tui_capture import Terminal

ROOT = Path(__file__).resolve().parents[1]


def walkthrough(t: Terminal, fixture: Path) -> None:  # noqa: PLR0915
    def snap(label: str) -> None:
        time.sleep(0.25)
        t.capture(label)

    def command(line: str, label: str, expected: str = "Complete") -> None:
        t.enter(line)
        if expected == "Complete":
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if any(
                    marker in t.text()
                    for marker in ("Complete", "Action unavailable", "Failed", "[FAILED]")
                ):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"No response panel for {line}")
        else:
            t.wait(expected, timeout=9)
        snap(label)
        t.dismiss()

    t.wait("Session ready.", timeout=40)
    snap("home")
    t.key("/")
    t.wait("Commands 1/")
    snap("palette")
    t.type("database")
    t.wait("/connect")
    snap("search")
    t.dismiss()
    t.enter("/conect")
    t.wait("Did you mean /connect?")
    snap("suggestion")
    t.dismiss()
    t.dismiss()
    command("/help", "help", "Commands & shortcuts")
    t.key("\x0f")
    t.wait("Add a connection")
    snap("connect")
    t.key("\r")
    t.wait("Choose a database engine")
    snap("engines")
    t.type("sqlite")
    t.key("\r")
    t.wait("Add a connection")
    t.key("\x1bOQ")
    t.wait("Database files in this folder")
    t.wait("shipments.sqlite")
    snap("files")
    t.key("\r")
    t.wait("Add a connection")
    t.type("training")
    snap("sqlite")
    t.key("\x13")
    t.wait("Session ready.")
    command("/status", "status")
    t.enter("/model")
    t.wait("Add an AI provider")
    snap("providers")
    t.key("\r")
    t.wait("OpenAI-compatible")
    t.type("local")
    t.key("\t")
    snap("provider-edit")
    t.dismiss()
    t.wait("Environment models")
    t.type("environment")
    t.key("\r")
    t.wait("MODEL SELECTOR")
    snap("model")
    t.type("lightning")
    snap("model-search")
    t.dismiss()
    if "MODEL SELECTOR" in t.text():
        t.dismiss()
    command("/workflow plan", "workflow")
    verify_read(t, fixture)
    for line, label in (
        ("/tables", "tables"),
        ("/describe shipments", "describe"),
        ("/schema shipments", "schema"),
        ("/explain SELECT id FROM shipments WHERE id=101", "explain"),
        ("/more", "more"),
        ("/prev", "prev"),
        ("/plan", "plan"),
        ("/plan list", "plan-list"),
        ("/sessions", "sessions"),
        ("/audit", "audit"),
        ("/triggers", "triggers"),
        ("/routines", "routines"),
        ("/sequences", "sequences"),
        ("/source shipments", "source"),
        ("/report", "report"),
        ("/trust-function", "trust-function"),
        ("/init", "init"),
        ("/resume", "resume"),
    ):
        command(line, label)
    command("/export", "export", "EXPORT QUERY TO CSV")
    t.enter("SELECT id FROM unknown_table;")
    t.wait("[FAILED]")
    snap("query-error")
    command("/errors", "errors")
    verify_writes(t, fixture)
    t.enter("/clear")
    t.wait("v1.0.0")
    snap("clear")
    t.enter("/disconnect")
    t.wait("disconnected")
    snap("disconnect")
    t.dismiss()
    t.type("/exit")
    snap("exit")
    t.key("\r")
    t.wait("UNSQL_E2E_SHELL_RESTORED")
    if not t.screen.alternate_restored:
        raise RuntimeError("Terminal remained on the alternate screen")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument(
        "--core-python", type=Path, default=Path(sys.executable),
        help="Use the driver-complete core while keeping capture dependencies isolated.",
    )
    parser.add_argument("--output", type=Path, default=ROOT / "docs/screenshots")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="tutorial-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        fixture = work / "shipments.sqlite"
        seed(fixture)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(
                (
                    "UNSQL_",
                    "NVIDIA",
                    "OPENAI",
                    "GOOGLE",
                    "GEMINI",
                    "ANTHROPIC",
                    "OPENROUTER",
                    "NO_COLOR",
                )
            )
        }
        env.update(
            UNSQL_DB="shipments.sqlite",
            UNSQL_DATA_DIR=str(work / "state"),
            UNSQL_CONNECTION_PROFILES='{"demo":"UNSQL_DB"}',
            UNSQL_CORE_PYTHON=str(args.core_python.resolve(strict=True)),
            PYTHONPATH=str(ROOT / "src"),
            TERM="xterm-256color",
            COLORTERM="truecolor",
            PYTHONIOENCODING="utf-8",
            HTTPS_PROXY="http://127.0.0.1:1",
        )
        t = Terminal(binary, work, env)
        try:
            walkthrough(t, fixture)
        except Exception:
            t.capture("failed-state")
            raise
        finally:
            t.close()
        args.output.mkdir(parents=True, exist_ok=True)
        frames = sorted(work.glob("*.png"))
        for frame in frames:
            raw = frame.with_suffix(".txt").read_text(encoding="utf-8")
            Terminal.check_capture(raw)
            if re.search(r"(?i)[a-z]:[\\/]|/Users/|/home/|[^\s]+@[^\s]+|://", raw) or any(
                x and len(x) > 2 and x.lower() in raw.lower()
                for x in (os.environ.get("USERNAME"), os.environ.get("USER"), str(work))
            ):
                raise RuntimeError(f"Private material detected on {frame.stem}")
        for frame in frames:
            shutil.copyfile(frame, args.output / frame.name.split("-", 1)[1])


if __name__ == "__main__":
    main()
