"""Windows terminal capture shared by the end-to-end runners."""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path

import pyte
from PIL import Image, ImageDraw, ImageFont
from winpty import PtyProcess

from unsql.domain.redaction import Redactor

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
    def __init__(
        self, binary: Path, directory: Path, env: dict[str, str], *, record: bool = False
    ) -> None:
        self.directory = directory
        self.screen = TerminalScreen(COLS, ROWS)
        self.stream = pyte.Stream(self.screen)
        self.lock = threading.Lock()
        self.activity = threading.Event()
        self.record = record
        self.started = time.monotonic()
        self.frames: list[tuple[float, str, str]] = []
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
                if self.record:
                    self.frames.append((round(time.monotonic() - self.started, 6), "o", chunk))
            self.activity.set()

    def text(self) -> str:
        with self.lock:
            return "\n".join(line.rstrip() for line in self.screen.display)

    def require_row(self, *cells: str) -> None:
        pattern = r"^\s*" + r"\s+".join(re.escape(cell) for cell in cells) + r"\s*$"
        if not any(re.fullmatch(pattern, line) for line in self.text().splitlines()):
            raise AssertionError(f"Expected result row {cells!r} is missing.")

    def wait(self, expected: str, timeout: float = 18.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            text = self.text()
            if expected.casefold() in text.casefold():
                return text
            self.activity.wait(0.08)
            self.activity.clear()
        raise AssertionError(
            f"Terminal never showed {expected!r}:\n{Redactor().scrub_string(self.text())}"
        )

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
            self.check_capture(text)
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
        self.thread.join(timeout=2)
        if self.record:
            raw = "".join(chunk for _, _, chunk in self.frames)
            self.check_capture(raw)
            header = {"version": 2, "width": COLS, "height": ROWS, "title": "UNSQL SQLite E2E"}
            with (self.directory / "session.cast").open("w", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(header) + "\n")
                for frame in self.frames:
                    f.write(json.dumps(frame, ensure_ascii=False) + "\n")

    @staticmethod
    def check_capture(text: str) -> None:
        if Redactor().scrub_string(text) != text:
            raise RuntimeError("Terminal capture suppressed due to credential-shaped output.")
