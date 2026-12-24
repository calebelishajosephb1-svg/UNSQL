"""Atomic, user-local preferences and connection metadata."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


def read_local_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_local_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(value, handle, ensure_ascii=False)
            handle.flush()
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def last_model(directory: Path) -> str:
    try:
        value = read_local_json(directory / "tui-model.json")
    except (OSError, ValueError):
        return ""
    return value if isinstance(value, str) and len(value) <= 256 and value.isprintable() else ""
