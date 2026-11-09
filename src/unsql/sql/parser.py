"""Dialect-aware SQL parsing, multi-statement splitting, and parameter extraction.

Enforces D-20, D-76, and INV-04.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.expressions import Expr

from unsql.domain.errors import AnalysisError, ErrorCode, ValidationError

SUPPORTED_DIALECTS = frozenset(
    {
        "sqlite",
        "postgres",
        "mysql",
        "mariadb",
        "oracle",
        "duckdb",
        "mssql",
        "tsql",
        "sqlserver",
        "db2",
        "clickhouse",
    }
)

_PROCEDURAL_START_RE = re.compile(
    r"^\s*(?:CREATE(?:\s+OR\s+REPLACE)?(?:\s+(?:EDITIONABLE|NONEDITIONABLE))?(?:\s+(?:TEMPORARY|TEMP))?\s+(?:TRIGGER|PACKAGE(?:\s+BODY)?|PROCEDURE|FUNCTION|TYPE(?:\s+BODY)?)\b|DECLARE\b|BEGIN\b)",
    re.IGNORECASE,
)
_PROCEDURAL_END_RE = re.compile(
    r"\bEND(?:\s+[a-zA-Z0-9_$#\"]+)?\s*;?\s*(?:/\s*)?$",
    re.IGNORECASE,
)
_MULTI_STATEMENT_AFTER_END_RE = re.compile(
    r"\bEND(?:\s+[a-zA-Z0-9_$#\"]+)?\s*;\s*(?:DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE)\b",
    re.IGNORECASE,
)


def _is_single_procedural_statement(sql: str) -> bool:
    """Detect single procedural unit or PL/SQL block fail-closed against multi-statement."""
    clean = sql.strip()
    if not _PROCEDURAL_START_RE.match(clean):
        return False
    if not _PROCEDURAL_END_RE.search(clean):
        return False
    if _MULTI_STATEMENT_AFTER_END_RE.search(clean):
        return False
    norm_semi = clean if clean.endswith(";") else clean + ";"
    return sqlite3.complete_statement(norm_semi)


@dataclass(frozen=True)
class ParsedStatement:
    """Validated, normalized single statement AST with extracted parameters."""

    raw_sql: str
    dialect: str
    ast: Expr
    named_parameters: list[str]
    canonical_sql: str
    statement_fingerprint: str


def _normalize_dialect(dialect: str) -> str:
    """Normalize dialect name for sqlglot."""
    d = dialect.strip().lower()
    if d == "postgresql":
        d = "postgres"
    elif d == "mariadb":
        d = "mysql"
    elif d in ("mssql", "sqlserver"):
        d = "tsql"
    if d not in SUPPORTED_DIALECTS:
        supported = sorted(SUPPORTED_DIALECTS)
        raise ValidationError(
            message=f"Unsupported SQL dialect: {dialect!r}. Supported: {supported}",
            error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
        )
    return d


def _check_and_extract_parameters(ast: Expr) -> list[str]:
    """Extract named parameters (:name) and reject positional placeholders per D-76."""
    named_params: set[str] = set()

    for p in ast.find_all(exp.Placeholder, exp.Parameter):
        raw_target = p.this
        if raw_target is None:
            # Positional '?' placeholder
            msg = (
                "Positional placeholders ('?') are forbidden; "
                "proposals must use named ':name' (D-76)"
            )
            raise ValidationError(
                message=msg,
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        param_name = str(raw_target).strip()
        if not param_name:
            raise ValidationError(
                message="Empty parameter placeholder detected",
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        if param_name.isdigit() or param_name.startswith("$"):
            # Positional numeric placeholder like '$1' or '1'
            raise ValidationError(
                message=(
                    f"Positional parameter '{param_name}' is forbidden; "
                    "proposals must use named placeholders ':name' (D-76)"
                ),
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        # Strip leading colon if present in parsed token
        clean_name = param_name.lstrip(":")
        named_params.add(clean_name)

    return sorted(named_params)


def parse_statement(sql: str, dialect: str = "sqlite") -> ParsedStatement:
    """Parse a single SQL statement into ParsedStatement.

    Fails closed on comments-only, empty, multi-statement, or unparseable input (INV-04).
    """
    clean_sql = sql.strip()
    if not clean_sql:
        raise ValidationError(
            message="Statement is empty or whitespace only",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    norm_dialect = _normalize_dialect(dialect)

    if _is_single_procedural_statement(clean_sql):
        cmd_ast: Expr = exp.Command(this=clean_sql)
        canonical_sql = clean_sql
        fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()
        return ParsedStatement(
            raw_sql=clean_sql,
            dialect=norm_dialect,
            ast=cmd_ast,
            named_parameters=[],
            canonical_sql=canonical_sql,
            statement_fingerprint=fp,
        )

    parse_sql = clean_sql
    if norm_dialect == "sqlite" and re.match(r"^\s*REPLACE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*)REPLACE\s+INTO\b",
            r"\1INSERT OR REPLACE INTO",
            clean_sql,
            count=1,
            flags=re.IGNORECASE,
        )

    read_dialect: str | None = None if norm_dialect == "db2" else norm_dialect
    try:
        expressions = sqlglot.parse(parse_sql, read=read_dialect)
    except ParseError as exc:
        raise AnalysisError(
            message=f"SQL parse error: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        ) from exc

    # Filter out empty or None expressions (e.g. from comments or trailing semicolons)
    is_comment_on = bool(re.match(r"^\s*COMMENT\s+ON\b", clean_sql, re.IGNORECASE))
    valid_exprs = [
        e
        for e in expressions
        if e is not None and (is_comment_on or not isinstance(e, exp.Comment))
    ]
    if not valid_exprs:
        raise ValidationError(
            message="Statement contains only comments or whitespace",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    if len(valid_exprs) > 1:
        raise ValidationError(
            message=f"Expected single statement, found {len(valid_exprs)} statements in input",
            error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
        )

    statement_ast = valid_exprs[0]
    named_params = _check_and_extract_parameters(statement_ast)
    canonical_sql = (
        statement_ast.sql() if norm_dialect == "db2" else statement_ast.sql(dialect=norm_dialect)
    )
    fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()

    return ParsedStatement(
        raw_sql=clean_sql,
        dialect=norm_dialect,
        ast=statement_ast,
        named_parameters=named_params,
        canonical_sql=canonical_sql,
        statement_fingerprint=fp,
    )


def split_statements(sql: str, dialect: str = "sqlite") -> list[ParsedStatement]:
    """Parse a multi-statement SQL script into individual ParsedStatement objects."""
    clean_sql = sql.strip()
    if not clean_sql:
        raise ValidationError(
            message="SQL input is empty",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    norm_dialect = _normalize_dialect(dialect)

    if _is_single_procedural_statement(clean_sql):
        cmd_ast: Expr = exp.Command(this=clean_sql)
        canonical_sql = clean_sql
        fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()
        return [
            ParsedStatement(
                raw_sql=clean_sql,
                dialect=norm_dialect,
                ast=cmd_ast,
                named_parameters=[],
                canonical_sql=canonical_sql,
                statement_fingerprint=fp,
            )
        ]

    parse_sql = clean_sql
    if norm_dialect == "sqlite" and re.match(r"^\s*REPLACE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*)REPLACE\s+INTO\b",
            r"\1INSERT OR REPLACE INTO",
            clean_sql,
            count=1,
            flags=re.IGNORECASE,
        )

    read_dialect: str | None = None if norm_dialect == "db2" else norm_dialect
    try:
        expressions = sqlglot.parse(parse_sql, read=read_dialect)
    except ParseError as exc:
        raise AnalysisError(
            message=f"SQL parse error during split: {exc}",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        ) from exc

    is_comment_on = bool(re.match(r"^\s*COMMENT\s+ON\b", clean_sql, re.IGNORECASE))
    valid_exprs = [
        e
        for e in expressions
        if e is not None and (is_comment_on or not isinstance(e, exp.Comment))
    ]
    if not valid_exprs:
        raise ValidationError(
            message="SQL input contains only comments or whitespace",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    parsed_list: list[ParsedStatement] = []
    for item_ast in valid_exprs:
        named_params = _check_and_extract_parameters(item_ast)
        canonical_sql = (
            item_ast.sql() if norm_dialect == "db2" else item_ast.sql(dialect=norm_dialect)
        )
        fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()
        parsed_list.append(
            ParsedStatement(
                raw_sql=canonical_sql,
                dialect=norm_dialect,
                ast=item_ast,
                named_parameters=named_params,
                canonical_sql=canonical_sql,
                statement_fingerprint=fp,
            )
        )

    return parsed_list


def validate_statement_parameters(
    statement: ParsedStatement,
    parameters: dict[str, Any],
) -> None:
    """Verify that supplied parameters match required named placeholders exactly."""
    expected = set(statement.named_parameters)
    supplied = set(parameters.keys())

    missing = expected - supplied
    if missing:
        raise ValidationError(
            message=f"Missing required parameter(s): {sorted(missing)}",
            error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
        )

    extra = supplied - expected
    if extra:
        raise ValidationError(
            message=f"Unused parameter(s) supplied: {sorted(extra)}",
            error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
        )
