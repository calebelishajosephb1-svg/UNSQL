"""Privileged-session safety classification (replaces D-165).

Enforces:
- Split batches and procedural blocks respecting quotes/comments.
- Classify EVERY statement independently; if any statement cannot be
  classified, treat it as destructive.
- Require typed confirmation (object or database name) for:
  DROP, TRUNCATE, ALTER SYSTEM/DATABASE, user/role/permission changes,
  system-schema modifications, UPDATE/DELETE without WHERE, and any
  unclassifiable statement.
- Report honestly whether a statement auto-commits and cannot be rolled back.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SYSTEM_SCHEMAS = (
    "sys.",
    "system.",
    "pg_catalog.",
    "mysql.",
    "information_schema.",
    "master.",
    "msdb.",
    "sysibm.",
    "syscat.",
    "performance_schema.",
)
_AUTO_COMMIT_DDL_ENGINES = {"oracle", "mysql", "mariadb", "db2"}


@dataclass(frozen=True)
class StatementSafety:
    sql: str
    category: str  # read | write | ddl | admin | procedure | destructive | unknown
    requires_manual_approval: bool
    requires_typed_confirmation: bool
    confirmation_target: str | None
    reason: str
    auto_commits: bool


@dataclass(frozen=True)
class BatchSafety:
    statements: tuple[StatementSafety, ...]
    requires_manual_approval: bool
    requires_typed_confirmation: bool
    confirmation_target: str | None
    reasons: tuple[str, ...]
    auto_commits: bool


def _strip_comments_and_quotes(sql: str) -> str:
    """Replace string literals and comments with spaces while preserving structure."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            while i < n and sql[i] != "\n":
                i += 1
            out.append("\n")
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
        elif ch == "'":
            out.append(" ")
            i += 1
            while i < n:
                if sql[i] == "'" and i + 1 < n and sql[i + 1] == "'":
                    i += 2
                    continue
                if sql[i] == "'":
                    i += 1
                    break
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def split_statements(sql: str) -> list[str]:
    """Split a SQL script or batch on top-level semicolons and GO separators."""
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False
    block_depth = 0
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if in_line_comment:
            buf.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            buf.append(ch)
            if ch == "*" and nxt == "/":
                buf.append(nxt)
                i += 2
                in_block_comment = False
            else:
                i += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "'" and nxt == "'":
                buf.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            buf.extend((ch, nxt))
            i += 2
            in_line_comment = True
            continue
        if ch == "/" and nxt == "*":
            buf.extend((ch, nxt))
            i += 2
            in_block_comment = True
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue

        # Track BEGIN ... END depth for procedural blocks so inner semicolons stay together.
        if ch.isalpha():
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            word = sql[i:j].upper()
            if word == "BEGIN":
                block_depth += 1
            elif word == "END" and block_depth > 0:
                block_depth -= 1
            elif word == "GO" and block_depth == 0:
                prev_ok = i == 0 or sql[i - 1] in "\r\n"
                next_ok = j >= n or sql[j] in " \t\r\n"
                if prev_ok and next_ok:
                    part = "".join(buf).strip()
                    if part:
                        statements.append(part)
                    buf = []
                    i = j
                    continue
            buf.append(sql[i:j])
            i = j
            continue

        if ch == ";" and block_depth == 0:
            part = "".join(buf).strip()
            if part:
                statements.append(part)
            buf = []
            i += 1
            continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _extract_target(cleaned: str, fallback_db: str) -> str:
    patterns = (
        r"(?i)\b(?:DROP|TRUNCATE)\s+(?:TABLE|VIEW|INDEX|SCHEMA|DATABASE|USER|ROLE|LOGIN|PROCEDURE|FUNCTION|TRIGGER)\s+(?:IF\s+EXISTS\s+)?([\w.\[\]\"]+)",
        r"(?i)\b(?:CREATE|ALTER)\s+(?:USER|ROLE|LOGIN|DATABASE|SCHEMA|TABLE|VIEW|INDEX|PROCEDURE|FUNCTION|TRIGGER)\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?([\w.\[\]\"]+)",
        r"(?i)\b(?:UPDATE|DELETE\s+FROM|INSERT\s+INTO)\s+([\w.\[\]\"]+)",
    )
    for pat in patterns:
        match = re.search(pat, cleaned)
        if match:
            return match.group(1).strip('[]" ')
    return fallback_db or "CONFIRM"


def _classify_one(stmt: str, engine: str, database_name: str) -> StatementSafety:
    cleaned = " ".join(_strip_comments_and_quotes(stmt).split())
    upper = cleaned.upper()
    lower = cleaned.lower()
    if not upper:
        return StatementSafety(stmt, "read", False, False, None, "empty statement", False)

    auto_ddl = engine.lower() in _AUTO_COMMIT_DDL_ENGINES
    target = _extract_target(cleaned, database_name)
    is_sys_schema = any(schema in lower for schema in _SYSTEM_SCHEMAS)

    # Procedural blocks — inspect inner body too and treat as requiring manual approval.
    if upper.startswith(("BEGIN ", "DECLARE ", "DO ")):
        if is_sys_schema or re.search(r"\b(DROP|TRUNCATE|ALTER\s+SYSTEM|ALTER\s+DATABASE|GRANT|REVOKE|CREATE\s+USER|DROP\s+USER|ALTER\s+USER)\b", upper):
            return StatementSafety(
                stmt, "destructive", True, True, target,
                "procedural block contains destructive or admin operations", auto_ddl,
            )
        return StatementSafety(
            stmt, "procedure", True, True, database_name or target,
            "procedural block cannot be statically guaranteed non-destructive", auto_ddl,
        )

    # Pure read-only statements
    if re.match(r"^(SELECT|WITH|SHOW|DESCRIBE|DESC|EXPLAIN|PRAGMA\s+TABLE_INFO)\b", upper):
        if re.search(r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|TRUNCATE|ALTER|CREATE|GRANT|REVOKE)\b", upper):
            return StatementSafety(
                stmt, "write", True, False, None,
                "CTE/query contains data-modifying or DDL keyword", False,
            )
        return StatementSafety(stmt, "read", False, False, None, "read-only query", False)

    # Destructive / admin commands always requiring typed confirmation
    if re.match(r"^DROP\b", upper):
        return StatementSafety(stmt, "destructive", True, True, target, "DROP requires typed confirmation", auto_ddl)
    if re.match(r"^TRUNCATE\b", upper):
        return StatementSafety(stmt, "destructive", True, True, target, "TRUNCATE requires typed confirmation", auto_ddl)
    if re.match(r"^ALTER\s+(SYSTEM|DATABASE)\b", upper):
        return StatementSafety(
            stmt, "destructive", True, True, database_name or target,
            "ALTER SYSTEM/DATABASE requires typed confirmation", True,
        )
    if re.match(r"^(CREATE|ALTER|DROP)\s+(USER|ROLE|LOGIN)\b", upper) or re.match(r"^(GRANT|REVOKE)\b", upper):
        return StatementSafety(
            stmt, "admin", True, True, target,
            "user, role, or permission change requires typed confirmation", auto_ddl,
        )

    # System schema modification
    if is_sys_schema and re.match(r"^(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|REPLACE)\b", upper):
        return StatementSafety(
            stmt, "destructive", True, True, target,
            "system-schema modification requires typed confirmation", auto_ddl,
        )

    # UPDATE / DELETE without WHERE -> destructive + typed confirmation
    if re.match(r"^UPDATE\b", upper):
        if not re.search(r"\bWHERE\b", upper):
            return StatementSafety(
                stmt, "destructive", True, True, target,
                "UPDATE without WHERE requires typed confirmation", False,
            )
        return StatementSafety(stmt, "write", True, False, None, "UPDATE requires manual approval", False)
    if re.match(r"^DELETE\b", upper):
        if not re.search(r"\bWHERE\b", upper):
            return StatementSafety(
                stmt, "destructive", True, True, target,
                "DELETE without WHERE requires typed confirmation", False,
            )
        return StatementSafety(stmt, "write", True, False, None, "DELETE requires manual approval", False)

    if re.match(r"^(INSERT|MERGE|REPLACE)\b", upper):
        return StatementSafety(stmt, "write", True, False, None, "write requires manual approval", False)
    if re.match(r"^(CREATE|ALTER|RENAME|COMMENT)\b", upper):
        return StatementSafety(
            stmt, "ddl", True, False, None,
            "DDL requires manual approval" + (" (auto-commits; cannot be rolled back)" if auto_ddl else ""),
            auto_ddl,
        )
    if re.match(r"^(CALL|EXEC|EXECUTE)\b", upper):
        return StatementSafety(stmt, "procedure", True, False, None, "procedure call requires manual approval", auto_ddl)

    # Unclassifiable statement -> fail closed as destructive (requires typed confirmation)
    return StatementSafety(
        stmt, "unknown", True, True, database_name or "CONFIRM",
        "unclassifiable statement treated as destructive", auto_ddl,
    )


def classify_privileged_batch(sql: str, engine: str, database_name: str = "") -> BatchSafety:
    """Classify every statement in a SQL batch/script for privileged session enforcement."""
    parts = split_statements(sql)
    if not parts:
        return BatchSafety((), False, False, None, (), False)
    results = tuple(_classify_one(part, engine, database_name) for part in parts)
    req_manual = any(s.requires_manual_approval for s in results)
    req_typed = any(s.requires_typed_confirmation for s in results)
    target = next((s.confirmation_target for s in results if s.requires_typed_confirmation and s.confirmation_target), None)
    reasons = tuple(s.reason for s in results if s.requires_manual_approval)
    auto_commits = any(s.auto_commits for s in results)
    return BatchSafety(results, req_manual, req_typed, target, reasons, auto_commits)
