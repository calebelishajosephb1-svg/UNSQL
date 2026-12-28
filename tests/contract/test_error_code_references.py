"""Error paths must reference codes that actually exist."""

import ast
from pathlib import Path

from unsql.domain.errors import ErrorCode


def test_error_code_references_exist() -> None:
    source = Path(__file__).resolve().parents[2] / "src" / "unsql"
    defined = set(ErrorCode.__members__)
    missing = []
    for path in source.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "ErrorCode"
                and node.attr not in defined
            ):
                missing.append(f"{path.relative_to(source)}:{node.lineno}: {node.attr}")
    assert not missing, "Unknown error codes: " + ", ".join(missing)
