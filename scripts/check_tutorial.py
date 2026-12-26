"""Fail CI if the released command catalogue and illustrated reference diverge."""

from __future__ import annotations

import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def validate() -> None:
    catalog = (ROOT / "clients/tui/app/commands.go").read_text(encoding="utf-8")
    reference = (ROOT / "TUTORIAL.md").read_text(encoding="utf-8")
    actions = re.findall(r'^\s*\{"(/[\w-]+)",\s*"[^"]+",', catalog, re.M)
    if not actions or len(actions) != len(set(actions)):
        raise ValueError("Empty or duplicate command catalogue")
    menu = catalog.split("var commandAliases = ")[1].split("\n}")[0]
    spellings = re.findall(r'"([/.][a-z_-]+)":\s*"(/[-a-z]+)"', menu)
    if not spellings or len(spellings) != len(set(spellings)):
        raise ValueError("Empty or repeated compatibility mapping")
    for old, new in spellings:
        if new not in actions or f"| {chr(96)}{old}{chr(96)} |" not in reference:
            raise ValueError(f"Missing or unrecognized mapping for {old}")
    links = set()
    for name in actions:
        header = f"#### {name}\n"
        if reference.count(header) != 1:
            raise ValueError(f"Expected a single guide section for {name}")
        example = reference.split(header)[1].split("\n#")[0]
        if f"Example: {chr(96)}{name}" not in example or f"[View {name}](" not in reference:
            raise ValueError(f"Missing command or example for {name}")
        match = re.search(r"!\[([^\]]+)\]\((docs/screenshots/[\w-]+\.png)\)", example)
        if not match or name not in match[1] or match[2] in links:
            raise ValueError(f"Missing unique, labelled TUI capture for {name}")
        links.add(match[2])
    verify_links(reference)
    print(f"Verified {len(actions)} illustrated commands and {len(spellings)} migration entries")


def verify_links(reference: str) -> None:
    for document in ("README.md", "TUTORIAL.md", "NOVELTY.md"):
        content = (ROOT / document).read_text(encoding="utf-8")
        for href in re.findall(r"\]\(([^)]+)\)", content):
            target = href.split("#")[0]
            if target and not target.startswith("https://") and not (ROOT / target).exists():
                raise ValueError(f"Broken link in {document}: {target}")
    for frame in (ROOT / "docs/screenshots").glob("*.png"):
        data = frame.read_bytes()
        if data[:8] != b"\x89PNG\r\n\x1a\n" or data[25] != 2:
            raise ValueError(f"Expected an RGB terminal capture for {frame.stem}")
        width, height = struct.unpack(">II", data[16:24])
        if width < 800 or height < 400 or len(data) < 5000:
            raise ValueError(f"Incomplete terminal capture for {frame.stem}")
        if frame.name not in reference:
            raise ValueError(f"Unreferenced capture: {frame.name}")


if __name__ == "__main__":
    validate()
