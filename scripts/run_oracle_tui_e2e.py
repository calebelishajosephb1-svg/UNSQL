"""Drive the released Go client in Windows ConPTY against a dedicated Oracle PDB account."""

# This is an assertion-driven test, and SQL interpolations use fixed values
# and identifiers generated inside the test.
# ruff: noqa: S101, S608
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import keyring
import oracledb
import pyte
from PIL import Image, ImageDraw, ImageFont
from winpty import PtyProcess

from unsql.events.audit import AuditReader

ROOT = Path(__file__).resolve().parents[1]
USER = "UNSQL_TUI_E2E"
SERVICE = "unsql-oracle-tui-e2e"
TARGET = "localhost:1521/FREEPDB1"
COLS, ROWS = 134, 37
PALETTE = {
    "black": "#000000",
    "red": "#f4a6ad",
    "green": "#8bd0a9",
    "yellow": "#f2c179",
    "blue": "#79afff",
    "magenta": "#c5a1ed",
    "cyan": "#9ad4f2",
    "white": "#f0f4fc",
    "brightblack": "#8195ae",
    "brightred": "#ffb8be",
    "brightgreen": "#a9e5c4",
    "brightyellow": "#ffd79d",
    "brightblue": "#a3c7ff",
    "brightmagenta": "#d2baff",
    "brightcyan": "#b4eafa",
    "brightwhite": "#ffffff",
}


def terminal_color(value: str, default: str) -> str:
    if re.fullmatch(r"[0-9a-fA-F]{6}", value):
        return "#" + value
    return PALETTE.get(value, default)


class TerminalScreen(pyte.Screen):
    """Track DEC 1049 so captures restore the original shell cells on exit."""

    normal_state: dict[str, object] | None = None
    alternate_entered = False
    alternate_restored = False

    def set_mode(self, *modes: int, **kwargs: bool) -> None:
        if kwargs.get("private") and 1049 in modes and self.normal_state is None:
            self.normal_state = copy.deepcopy(vars(self))
            self.reset()
            self.alternate_entered = True
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes: int, **kwargs: bool) -> None:
        if kwargs.get("private") and 1049 in modes and self.normal_state is not None:
            vars(self).update(self.normal_state)
            self.normal_state = None
            self.alternate_restored = True
        super().reset_mode(*modes, **kwargs)


class Terminal:
    def __init__(self, binary: Path, directory: Path, env: dict[str, str]) -> None:
        self.directory = directory
        self.screen = TerminalScreen(COLS, ROWS)
        self.stream = pyte.Stream(self.screen)
        self.lock = threading.Lock()
        self.activity = threading.Event()
        # A dedicated shell prints a sentinel after the binary returns.
        launcher = directory / "launch.cmd"
        launcher.write_text(
            f'@echo off\n"{binary}" --color\nif errorlevel 1 exit /b 1\n'
            "echo UNSQL_E2E_SHELL_RESTORED\n",
            encoding="utf-8",
        )
        self.process = PtyProcess.spawn(
            ["cmd.exe", "/d", "/c", str(launcher)],
            cwd=str(directory),
            env=env,
            dimensions=(ROWS, COLS),
        )
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        self.index = 0
        self.commands: set[str] = set()

    def _read(self) -> None:
        while True:
            try:
                chunk = self.process.read(4096)
            except (EOFError, OSError):
                return
            if not chunk:
                return
            with self.lock:
                self.stream.feed(chunk)
            self.activity.set()

    def text(self) -> str:
        with self.lock:
            return "\n".join(line.rstrip() for line in self.screen.display)

    def require_row(self, *cells: str) -> None:
        pattern = r"^\s*" + r"\s+".join(re.escape(cell) for cell in cells) + r"\s*$"
        assert any(re.fullmatch(pattern, line) for line in self.text().splitlines()), cells

    def wait(self, expected: str, timeout: float = 18.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            text = self.text()
            if expected.casefold() in text.casefold():
                return text
            self.activity.wait(0.08)
            self.activity.clear()
        raise AssertionError(f"Terminal never showed {expected!r}:\n{self.text()}")

    def key(self, key: str) -> None:
        self.process.write(key)
        time.sleep(0.15)

    def type(self, text: str) -> None:
        self.key(text)

    def enter(self, text: str) -> None:
        self.type(text)
        self.key("\r")

    def capture(self, label: str) -> None:
        self.index += 1
        fonts = Path(os.environ["WINDIR"]) / "Fonts"
        normal = ImageFont.truetype(str(fonts / "consola.ttf"), 18)
        bold = ImageFont.truetype(str(fonts / "consolab.ttf"), 18)
        symbols = ImageFont.truetype(str(fonts / "seguisym.ttf"), 17)
        cell_w, cell_h = 10, 21
        image = Image.new("RGB", (COLS * cell_w + 24, ROWS * cell_h + 24), "#000000")
        draw = ImageDraw.Draw(image)
        with self.lock:
            text = "\n".join(line.rstrip() for line in self.screen.display)
            for y in range(ROWS):
                for x in range(COLS):
                    cell = self.screen.buffer[y][x]
                    fg = terminal_color(cell.fg, "#f0f4fc")
                    bg = terminal_color(cell.bg, "#000000")
                    if cell.reverse:
                        fg, bg = bg, fg
                    left, top = x * cell_w + 12, y * cell_h + 12
                    if bg != "#000000":
                        draw.rectangle((left, top, left + cell_w - 1, top + cell_h - 1), fill=bg)
                    if cell.data not in {"", " "}:
                        face = (
                            symbols if cell.data in "◀▶▲▼←→↑↓" else (bold if cell.bold else normal)
                        )
                        draw.text(
                            (left, top + 1),
                            cell.data,
                            fill=fg,
                            font=face,
                        )
        stem = f"{self.index:02d}-{label}"
        image.save(self.directory / f"{stem}.png")
        (self.directory / f"{stem}.txt").write_text(text.strip() + "\n", encoding="utf-8")
        print(f"Captured {stem}", flush=True)

    def open_command(
        self,
        command: str,
        expected: str,
        label: str,
        *,
        unavailable: bool = False,
    ) -> str:
        self.enter(command)
        self.commands.add(command.split(maxsplit=1)[0])
        if command not in {"/connect", "/model", "/models", "/export", "/to_csv", "/to-csv"}:
            self.wait("Scroll")
            self.wait("Action unavailable" if unavailable else "Complete")
            for _ in range(12):
                if expected.casefold() in self.text().casefold():
                    break
                self.key("\x1b[6~")
        text = self.wait(expected)
        self.capture(label)
        return text

    def dismiss(self) -> None:
        self.key("\x1b")

    def close(self) -> None:
        if self.process.isalive():
            self.process.terminate(force=True)


def config(directory: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["UNSQL_DB"] = f"oracle://{USER}:{quote(f'keyring:{SERVICE}/{USER}', safe='')}@{TARGET}"
    env["UNSQL_CORE"] = str(ROOT / ".venv" / "Scripts" / "unsql.exe")
    env["UNSQL_CONNECTION_PROFILES"] = json.dumps(
        {
            "oracle-local": "UNSQL_DB",
            "missing-oracle": "UNSQL_E2E_MISSING_ORACLE_DSN",
        }
    )
    env["UNSQL_DATA_DIR"] = str(directory / "runtime")
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["CLICOLOR_FORCE"] = "1"
    env.pop("NO_COLOR", None)
    env.pop("UNSQL_MODEL", None)
    env.pop("UNSQL_E2E_MISSING_ORACLE_DSN", None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def main() -> int:  # noqa: PLR0915
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--exit-command", choices=("/exit", "/quit"), default="/exit")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    password = keyring.get_password(SERVICE, USER)
    if not password:
        raise RuntimeError("The dedicated Oracle TUI account has no Credential Manager entry.")
    with oracledb.connect(user=USER, password=password, dsn=TARGET) as conn:
        version = conn.version
        with conn.cursor() as cur:
            cur.execute("SELECT SYS_CONTEXT('USERENV','CON_NAME'), USER FROM DUAL")
            assert cur.fetchone() == ("FREEPDB1", USER)
            cur.execute("SELECT banner_full FROM v$version")
            banner = cur.fetchone()[0]
            assert "Oracle AI Database 26ai Free" in banner
    terminal = Terminal(binary, directory, config(directory))
    try:
        terminal.wait("Session ready.", timeout=30)
        terminal.wait(USER)
        time.sleep(0.8)
        assert "Query workspace" not in terminal.text()
        terminal.capture("home")
        terminal.key("\r")
        assert "Query workspace" not in terminal.text()
        terminal.type("select 42 as TUI_VALUE from dual")
        terminal.wait("TUI_VALUE")
        assert "Query workspace" not in terminal.text()
        terminal.capture("draft-stays-home")
        terminal.key("\r")
        terminal.wait("Rows 1")
        assert re.search(r"(?m)^\s*42\s*$", terminal.text())
        terminal.capture("oracle-select")
        if not args.smoke:
            full_run(terminal, directory, password)
        terminal.type(args.exit_command)
        terminal.wait(args.exit_command)
        terminal.capture("exit-command")
        terminal.commands.add(args.exit_command)
        terminal.key("\r")
        terminal.wait("UNSQL_E2E_SHELL_RESTORED")
        terminal.capture("shell-restored")
        assert terminal.screen.alternate_entered
        assert terminal.screen.alternate_restored
        assert "Query workspace" not in terminal.text()
        if not args.smoke:
            palette = (ROOT / "clients/tui/app/homescreen.go").read_text(encoding="utf-8")
            advertised = set(re.findall(r'Command: "(/[\w-]+)"', palette))
            assert advertised <= terminal.commands, advertised - terminal.commands
        audit_dir = directory / "runtime" / "audit"
        (audit,) = tuple(audit_dir.glob("*.jsonl"))
        proof = AuditReader(session_id=audit.stem, base_dir=audit_dir).verify()
        assert proof.status.value == "ok", proof.details
        record = {
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "oracle_version": version,
            "oracle_release": banner.splitlines()[0],
            "local_service": "FREEPDB1",
            "test_user": USER,
            "screens": terminal.index,
            "audit_verified_events": proof.verified_events_count,
            "alternate_screen_restored": True,
            "slash_commands": sorted(terminal.commands),
            "scope": "smoke" if args.smoke else "full",
        }
        (directory / "result.json").write_text(
            json.dumps(record, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception:
        terminal.capture("failure")
        raise
    finally:
        terminal.close()
    return 0


def full_run(terminal: Terminal, directory: Path, password: str) -> None:
    table = f"TUI_PAY_{uuid4().hex[:8].upper()}"
    terminal.open_command("/mode build", "Switched to build mode", "build-mode")
    terminal.dismiss()
    terminal.wait("Build")

    def mutation(sql: str, label: str) -> None:
        terminal.enter(sql)
        card = terminal.wait("APPROVAL REQUIRED")
        terminal.capture(label + "-approval")
        token = re.search(r'Confirmation Token Required: "([^"]+)"', card)
        if token:
            terminal.type(token.group(1))
        terminal.key("\t")
        terminal.key("\r")
        terminal.wait("[SUCCESS]")
        terminal.capture(label)

    mutation(
        f"CREATE TABLE {table} (ID NUMBER PRIMARY KEY, NAME VARCHAR2(30), BASE_PAY NUMBER)",
        "create-table",
    )
    for key, name, pay in ((1, "Meera", 26000), (2, "Nila", 31000), (3, "Asha", 29500)):
        mutation(
            f"INSERT INTO {table} (ID, NAME, BASE_PAY) VALUES ({key}, '{name}', {pay})",
            f"insert-{key}",
        )
    mutation(f"UPDATE {table} SET BASE_PAY = 27000 WHERE ID = 1", "update-pay")
    view = f"{table}_V"
    mutation(f"CREATE VIEW {view} AS SELECT ID, NAME FROM {table}", "create-view")

    queries = [
        (
            f"SELECT ID, NAME, BASE_PAY FROM {table} ORDER BY ID",
            ("1", "Meera", "27000"),
            "ordered-read",
        ),
        (
            f"SELECT COUNT(*) AS EMPLOYEE_COUNT, SUM(BASE_PAY) AS PAY_TOTAL FROM {table}",
            ("3", "87500"),
            "sum-pay",
        ),
        (
            f"SELECT NAME, BASE_PAY FROM {table} WHERE BASE_PAY > "
            f"(SELECT AVG(BASE_PAY) FROM {table})",
            ("Nila", "31000"),
            "subquery",
        ),
        (f"SELECT NAME FROM {table} WHERE ID = 999", (), "zero-rows"),
        (
            f"SELECT NAME FROM {table} WHERE BASE_PAY < 30000 ORDER BY ID",
            ("Asha",),
            "bounded-filter",
        ),
        (f"SELECT NAME FROM {view} WHERE ID = 2", ("Nila",), "view-read"),
        (
            f"SELECT a.NAME, b.BASE_PAY FROM {view} a JOIN {table} b ON a.ID = b.ID ORDER BY a.ID",
            ("Nila", "31000"),
            "join-view",
        ),
        (
            f"SELECT NAME, DENSE_RANK() OVER (ORDER BY BASE_PAY DESC) AS PAY_RANK FROM {table}",
            ("Nila", "1"),
            "rank-pay",
        ),
        (
            f"SELECT NAME, BASE_PAY, MEDIAN(BASE_PAY) OVER () AS MEDIAN_PAY, "
            f"MEDIAN(BASE_PAY) OVER () - BASE_PAY AS PAY_GAP FROM {table} ORDER BY ID",
            ("Meera", "27000", "29500", "2500"),
            "median-pay-gap",
        ),
        (
            "SELECT CAST(9007199254740993 AS NUMBER(16)) AS EXACT_INT, NULL AS ABSENT FROM DUAL",
            ("9007199254740993", "NULL"),
            "exact-oracle-number",
        ),
    ]
    for sql, expected, label in queries:
        terminal.enter(sql)
        terminal.wait("[SUCCESS]")
        terminal.wait("Results")
        if expected:
            terminal.require_row(*expected)
        else:
            terminal.wait("0 rows returned.")
        terminal.capture(label)

    with oracledb.connect(user=USER, password=password, dsn=TARGET) as conn:
        rows = (
            conn.cursor().execute(f"SELECT ID, NAME, BASE_PAY FROM {table} ORDER BY ID").fetchall()
        )
    assert rows == [(1, "Meera", 27000), (2, "Nila", 31000), (3, "Asha", 29500)], rows
    (directory / "verified-rows.json").write_text(
        json.dumps({"table": table, "view": view, "rows": rows}, indent=2),
        encoding="utf-8",
    )

    terminal.key("\x1b[A")
    terminal.key("\r")
    terminal.wait("Row 1")
    terminal.capture("record-inspector")
    terminal.dismiss()
    terminal.dismiss()
    inspect_wide_result(terminal, table)

    terminal.enter(f"DROP TABLE {table}")
    terminal.wait("APPROVAL REQUIRED")
    terminal.wait("Confirmation Token Required")
    terminal.capture("drop-table-denied-at-approval")
    terminal.dismiss()
    terminal.wait("[FAILED]")
    terminal.capture("drop-table-denied")
    with oracledb.connect(user=USER, password=password, dsn=TARGET) as conn:
        assert conn.cursor().execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (3,)

    command_run(terminal, directory, table, view)


def inspect_wide_result(terminal: Terminal, table: str) -> None:
    terminal.enter(
        "SELECT ID AS EMPLOYEE_ID, NAME AS EMPLOYEE_DISPLAY_NAME, BASE_PAY AS MONTHLY_BASE_PAY, "
        "BASE_PAY * 12 AS ANNUAL_BASE_PAY, MEDIAN(BASE_PAY) OVER () AS TEAM_MONTHLY_MEDIAN, "
        "MEDIAN(BASE_PAY) OVER () - BASE_PAY AS MONTHLY_MEDIAN_SHORTFALL, "
        "BASE_PAY * 0.1 AS MONTHLY_PAY_TAX_ESTIMATE, BASE_PAY * 0.9 AS MONTHLY_NET_PAY_ESTIMATE, "
        f"DENSE_RANK() OVER (ORDER BY BASE_PAY DESC) AS TEAM_PAY_RANK FROM {table} ORDER BY ID",
    )
    terminal.wait("3 rows  /  9 columns")
    terminal.wait("Cols 1")
    terminal.capture("nine-column-pay-analysis")
    terminal.key("\x1b[A")
    for _ in range(3):
        terminal.key("\x1b[C")
    terminal.wait("Cols 4")
    terminal.capture("panned-result-columns")
    terminal.key("\r")
    terminal.wait("Row 1 of 3")
    terminal.wait("TEAM_PAY_RANK:  3")
    terminal.capture("inspect-nine-fields")
    terminal.dismiss()
    terminal.dismiss()


def command_run(terminal: Terminal, directory: Path, table: str, view: str) -> None:  # noqa: PLR0915

    terminal.enter(
        "Create chain, restaurant and employees. Ask me which fields I want for each table."
    )
    terminal.wait("Fields for chain")
    terminal.capture("table-choices")
    terminal.key("\r")
    terminal.wait("Fields for restaurant")
    terminal.key("\r")
    terminal.wait("Fields for employees")
    terminal.key("\x1b[B")
    terminal.key("\x1b[B")
    terminal.key("\r")
    terminal.wait("Enter column names")
    terminal.capture("custom-fields")
    terminal.type("employee_id, restaurant_id, name, monthly_pay")
    terminal.key("\r")
    terminal.wait("Review your table choices")
    terminal.capture("review-fields")
    terminal.dismiss()
    terminal.wait("[CANCELLED]")

    terminal.enter("Show underpaid employees")
    terminal.wait("What counts as underpaid?")
    terminal.capture("underpaid-choices")
    terminal.key("\x1b[B")
    terminal.key("\x1b[B")
    terminal.key("\r")
    terminal.wait("Monthly INR threshold")
    terminal.capture("numeric-clarification")
    terminal.dismiss()
    terminal.wait("[CANCELLED]")

    terminal.enter(f"SELECT ID, NAME, BASE_PAY FROM {table} ORDER BY ID")
    terminal.wait("Rows 1")
    terminal.wait("[SUCCESS]")
    terminal.type("/")
    terminal.wait("Commands")
    terminal.capture("command-palette")
    terminal.dismiss()
    terminal.open_command("/connect", "DATABASE CONNECTIONS", "connect")
    terminal.type("oracle-local")
    terminal.key("\r")
    terminal.wait("Connected to profile oracle-local")
    terminal.capture("connect-selected-profile")
    terminal.dismiss()
    terminal.open_command("/model", "MODEL SELECTOR", "model")
    terminal.dismiss()
    terminal.enter(f"SELECT ID, NAME, BASE_PAY FROM {table} ORDER BY ID")
    terminal.wait("3 rows  /  3 columns")
    for command, expected, label in (
        (f"/schema {table}", f"CREATE TABLE {table}", "schema"),
        ("/tables", table, "tables"),
        (f"/describe {table}", "BASE_PAY", "describe"),
        (f"/explain SELECT ID FROM {table} WHERE ID = 1", "Plan hash value", "explain"),
        ("/mode", "Current status", "mode"),
        ("/help", "/describe", "help"),
        ("/connections", "oracle-local", "connections"),
        ("/triggers", "trigger", "triggers"),
        ("/routines", "routine", "routines"),
        ("/sequences", "sequence", "sequences"),
        (f"/source {view}", "SOURCE SHA-256", "source"),
        ("/errors", "Action requires approval but was not approved", "errors"),
        ("/audit", "Session Transcript", "audit"),
        ("/plan", "Successfully executed plan", "plan"),
        ("/report", "**Status**: `Success`", "report"),
        ("/init", "UNSQL.md", "init"),
    ):
        terminal.open_command(command, expected, label)
        terminal.dismiss()

    terminal.open_command("/undo", "No verified reversal", "undo", unavailable=True)
    terminal.dismiss()
    terminal.open_command(
        "/trust-function",
        "Pinning Oracle functions is unavailable",
        "trust-function",
        unavailable=True,
    )
    terminal.dismiss()
    terminal.open_command(
        "/use missing-oracle",
        "UNSQL_E2E_MISSING_ORACLE_DSN",
        "credential-recovery",
        unavailable=True,
    )
    terminal.dismiss()
    terminal.open_command("/use oracle-local", "Connected to profile oracle-local", "use")
    terminal.dismiss()
    terminal.enter(
        f"SELECT a.ID AS FIRST_ID, b.ID AS SECOND_ID, c.ID AS THIRD_ID FROM {table} a "
        f"CROSS JOIN {table} b CROSS JOIN {table} c ORDER BY a.ID, b.ID, c.ID",
    )
    terminal.wait("27 rows")
    terminal.capture("paginated-query")
    terminal.open_command("/more", "Page: rows 21-27 of 27", "more")
    terminal.dismiss()
    terminal.open_command("/prev", "Page: rows 1-20 of 27", "prev")
    terminal.dismiss()

    terminal.enter(f"SELECT ID, NAME, BASE_PAY FROM {table} ORDER BY ID")
    terminal.wait("BASE_PAY")
    terminal.wait("[SUCCESS]")
    terminal.open_command("/export", "EXPORT QUERY TO CSV", "export")
    terminal.key("\r")
    terminal.wait("Exported")
    terminal.capture("export-complete")
    terminal.dismiss()
    exports = list(directory.rglob("export.csv"))
    assert len(exports) == 1, exports
    with exports[0].open(encoding="utf-8", newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["ID", "NAME", "BASE_PAY"],
            ["1", "Meera", "27000"],
            ["2", "Nila", "31000"],
            ["3", "Asha", "29500"],
        ]
    alias_commands(terminal, directory, table)
    terminal.enter("/clear")
    terminal.commands.add("/clear")
    terminal.wait("New query")
    assert "Query workspace" not in terminal.text()
    assert USER in terminal.text()
    terminal.capture("clear")
    terminal.open_command("/disconnect", "Database disconnected.", "disconnect")
    terminal.dismiss()
    terminal.wait("(none)")
    terminal.enter("SELECT 99 AS SHOULD_NOT_RUN FROM DUAL")
    terminal.wait("Connect to a profile before running a query.")
    terminal.capture("query-while-disconnected")
    terminal.open_command("/use oracle-local", "Connected to profile oracle-local", "reconnect")
    terminal.dismiss()
    terminal.enter("SELECT 42 AS RECONNECTED FROM DUAL")
    terminal.wait("Results")
    terminal.require_row("42")
    terminal.capture("query-after-reconnect")


def alias_commands(terminal: Terminal, directory: Path, table: str) -> None:
    for command, expected, label in (
        ("/conn", "Engine:", "conn"),
        ("/connection", "Engine:", "connection"),
        ("/session", "SESSION ID", "session"),
        ("/sessions", "SESSION ID", "sessions"),
        ("/list", table, "list"),
        ("/functions", "No routines found in database", "functions"),
        ("/set apikey", "Set a provider environment variable", "provider-credentials"),
        ("/models", "MODEL SELECTOR", "models"),
        ("/to_csv", "EXPORT QUERY TO CSV", "to-csv-dialog"),
        ("/to-csv quoted.csv SELECT 'a  b' AS LABEL FROM dual", "Exported 1 rows", "to-csv"),
    ):
        terminal.open_command(command, expected, label)
        terminal.dismiss()
    with (directory / "runtime" / "exports" / "quoted.csv").open(encoding="utf-8") as stream:
        assert list(csv.reader(stream)) == [["LABEL"], ["a  b"]]
    terminal.open_command(
        "/export quoted.csv SELECT 99 AS LABEL FROM dual",
        "already exists",
        "overwrite-denied",
        unavailable=True,
    )
    terminal.dismiss()
    with (directory / "runtime" / "exports" / "quoted.csv").open(encoding="utf-8") as stream:
        assert list(csv.reader(stream)) == [["LABEL"], ["a  b"]]


if __name__ == "__main__":
    raise SystemExit(main())
