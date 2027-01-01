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
from sqlglot.dialects.mysql import MySQL
from sqlglot.errors import ErrorLevel, ParseError, TokenError
from sqlglot.expressions import Expr
from sqlglot.tokens import Token, TokenType

# Ensure MySQL/MariaDB parser recognizes ANSI NEXT VALUE FOR (supported by MariaDB)
if "NEXT" not in MySQL.Parser.NO_PAREN_FUNCTION_PARSERS:
    MySQL.Parser.NO_PAREN_FUNCTION_PARSERS["NEXT"] = lambda self: self._parse_next_value_for()

from unsql.domain.errors import AnalysisError, ErrorCode, ValidationError
from unsql.sql.access_syntax import AccessSyntax, analysis_input, native_fragments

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
        "access",
        "snowflake",
        "aurora",
        "aurora_postgres",
        "aurora_mysql",
    }
)

_PROCEDURAL_START_RE = re.compile(
    r"^\s*(?:CREATE(?:\s+OR\s+(?:REPLACE|ALTER))?(?:\s+DEFINER\s*=\s*(?:CURRENT_USER|`[^`]+`|'[^']+'|[a-zA-Z0-9_@%]+))?(?:\s+(?:EDITIONABLE|NONEDITIONABLE))?(?:\s+(?:TEMPORARY|TEMP))?\s+(?:TRIGGER|PACKAGE(?:\s+BODY)?|PROCEDURE|FUNCTION|TYPE(?:\s+BODY)?)\b|DECLARE\b|BEGIN\b)",
    re.IGNORECASE,
)
_LEADING_SQL_COMMENTS = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*[\s\S]*?\*/)*")


def strip_leading_sql_comments(sql: str) -> str:
    """Remove complete leading SQL comments for detection, never for execution."""
    return _LEADING_SQL_COMMENTS.sub("", sql, count=1)


def is_sqlite_trigger(sql: str) -> bool:
    """Identify a SQLite trigger header, including comments between keywords."""
    try:
        tokens = sqlglot.tokenize(sql, read="sqlite")
    except TokenError:
        return False
    kinds = [token.token_type for token in tokens[:3]]
    return kinds[:2] == [TokenType.CREATE, TokenType.TRIGGER] or kinds == [
        TokenType.CREATE, TokenType.TEMPORARY, TokenType.TRIGGER
    ]


_PROCEDURAL_END_RE = re.compile(
    r"\bEND(?:\s+[a-zA-Z0-9_$#\"]+)?\s*;?\s*(?:(?:\$\$|\$[a-zA-Z0-9_]+\$)?\s*[^;]*;?|/\s*)?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_MULTI_STATEMENT_AFTER_END_RE = re.compile(
    r"\bEND(?:\s+[a-zA-Z0-9_$#\"]+)?\s*;?\s*(?:(?:\$\$|\$[a-zA-Z0-9_]+\$)?\s*[^;]*;?|/\s*)?\s*;\s*(?:DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE)\b",
    re.IGNORECASE | re.DOTALL,
)
_PG_IDENTIFIER = r'(?:[a-z_][\w$]*|"(?:[^"]|"")+")'
_PG_DOMAIN_CREATE = re.compile(
    rf"^CREATE\s+DOMAIN\s+(?P<name>{_PG_IDENTIFIER}(?:\s*\.\s*{_PG_IDENTIFIER})?)"
    r"\s+(?:AS\s+)?(?P<definition>.+?)\s*;?$",
    re.IGNORECASE | re.DOTALL,
)
_PG_DOMAIN_DROP = re.compile(r"^(DROP\s+)DOMAIN\b", re.IGNORECASE)
_NATIVE_COMMANDS = {
    "postgres": re.compile(
        r"^(?:ALTER\s+SEQUENCE\s+[\w.\"]+\s+RESTART(?:\s+(?:WITH\s+)?[+-]?\d+)?|"
        r"(?:ALTER|CREATE|DROP)\s+(?:ROLE|USER)\b.*|"
        r"ALTER\s+(?:DATABASE|TYPE)\b.*|"
        r"ALTER\s+TABLE\s+[\w.\"]+\s+(?:ENABLE|DISABLE)\s+TRIGGER\b.*|"
        r"(?:CREATE|DROP|ALTER)\s+(?:EVENT\s+)?TRIGGER\b.*|"
        r"(?:CREATE|DROP)\s+EXTENSION\b.*)\s*;?$",
        re.IGNORECASE | re.DOTALL,
    ),
    "clickhouse": re.compile(r'^ALTER\s+TABLE\s+[\w.`"]+\s+(?:UPDATE|DELETE)\s+', re.IGNORECASE),
    "access": re.compile(r"^\s*(?:TRANSFORM|PARAMETERS)\b", re.IGNORECASE | re.DOTALL),
    "mysql": re.compile(
        r"^(?:CREATE\s+(?:OR\s+REPLACE\s+)?TABLE\b.*\bWITH\s+SYSTEM\s+VERSIONING\b.*|"
        r"ALTER\s+TABLE\s+[\w.`\"]+\s+(?:ADD|DROP)\s+SYSTEM\s+VERSIONING\b.*|"
        r"ALTER\s+TABLE\s+[\w.`\"]+\s+(?:ADD|DROP)\s+PERIOD\s+FOR\b.*|"
        r"ALTER\s+TABLE\s+[\w.`\"]+\s+ADD\s+COLUMN\s+[\w.`\"]+.*GENERATED\s+ALWAYS\s+AS\s+ROW.*|"
        r"(?:CREATE|ALTER|DROP)\s+SEQUENCE\b.*)\s*;?$",
        re.IGNORECASE | re.DOTALL,
    ),
}


def _is_single_procedural_statement(sql: str, dialect: str) -> bool:
    """Detect single procedural unit or PL/SQL block fail-closed against multi-statement."""
    clean = sql.strip()
    if dialect == "sqlite":
        clean = strip_leading_sql_comments(clean)
    pg_block = dialect == "postgres" and bool(re.match(r"^DO\s+\$", clean, re.IGNORECASE))
    if dialect == "sqlite":
        if not is_sqlite_trigger(clean):
            return False
    elif not pg_block and not _PROCEDURAL_START_RE.match(clean):
        return False
    if dialect in {"sqlite", "postgres"}:
        if dialect == "postgres" and re.match(r"^(?:BEGIN|DECLARE)\b", clean, re.IGNORECASE):
            return False
        try:
            tokens = sqlglot.tokenize(clean, read=dialect)
        except TokenError:
            raise AnalysisError(
                "Could not tokenize programmable SQL",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            ) from None
        if dialect == "postgres" and not any(
            token.token_type == TokenType.HEREDOC_STRING for token in tokens
        ):
            return False
        for index, token in enumerate(tokens):
            if token.token_type != TokenType.SEMICOLON:
                continue
            if dialect == "sqlite" and not sqlite3.complete_statement(clean[: token.end + 1]):
                continue
            if index != len(tokens) - 1:
                raise ValidationError(
                    "Expected a single programmable statement",
                    error_code=ErrorCode.VALIDATION_MULTI_STATEMENT,
                )
            return True
        return dialect == "postgres" or sqlite3.complete_statement(clean + ";")
    if _MULTI_STATEMENT_AFTER_END_RE.search(clean):
        return False
    # Handle dollar-quoted routines (PostgreSQL $$ or $body$) where internal quotes
    # or comments confuse SQLite's statement completer, or SQL functions without END
    dollar_tags = re.findall(r"\$[a-zA-Z0-9_]*\$", clean)
    if dollar_tags and len(dollar_tags) >= 2 and dollar_tags[0] == dollar_tags[-1]:
        return True
    if not _PROCEDURAL_END_RE.search(clean):
        return False
    norm_semi = clean if clean.endswith(";") else clean + ";"
    if sqlite3.complete_statement(norm_semi):
        return True
    # Handle trailing slash in Oracle PL/SQL blocks
    if clean.endswith("/"):
        norm_no_slash = clean[:-1].strip()
        if not norm_no_slash.endswith(";"):
            norm_no_slash += ";"
        if sqlite3.complete_statement(norm_no_slash):
            return True
    return True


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
    elif d in ("aurora", "aurora_postgres", "aurora-postgresql"):
        d = "postgres"
    elif d in ("aurora_mysql", "aurora-mysql"):
        d = "mysql"
    elif d in ("mssql", "sqlserver"):
        d = "tsql"
    elif d in ("access", "msaccess", "jet"):
        d = "access"
    if d not in SUPPORTED_DIALECTS:
        supported = sorted(SUPPORTED_DIALECTS)
        raise ValidationError(
            message=f"Unsupported SQL dialect: {dialect!r}. Supported: {supported}",
            error_code=ErrorCode.VALIDATION_DIALECT_UNSUPPORTED,
        )
    return d


def _sqlite_create_table_position(tokens: list[Token]) -> int | None:
    if not tokens or tokens[0].token_type != TokenType.CREATE:
        return None
    position = 1
    if len(tokens) > position and tokens[position].token_type == TokenType.TEMPORARY:
        position += 1
    if len(tokens) <= position or tokens[position].token_type != TokenType.TABLE:
        return None
    return position


def _sqlite_without_rowid_analysis_sql(sql: str) -> tuple[str, bool]:
    """Remove native table options from analysis, preserving the submitted SQL."""
    if "ROWID" not in sql.upper():
        return sql, False
    try:
        tokens = sqlglot.tokenize(sql, read="sqlite")
    except TokenError:
        return sql, False
    if _sqlite_create_table_position(tokens) is None:
        return sql, False
    if tokens and tokens[-1].token_type == TokenType.SEMICOLON:
        tokens = tokens[:-1]
    if any(token.token_type == TokenType.SEMICOLON for token in tokens):
        return sql, False
    patterns = (
        ("STRICT", ",", "WITHOUT", "ROWID"),
        ("WITHOUT", "ROWID", ",", "STRICT"),
        ("WITHOUT", "ROWID"),
    )
    for pattern in patterns:
        if len(tokens) <= len(pattern):
            continue
        start = len(tokens) - len(pattern)
        if tokens[start - 1].token_type != TokenType.R_PAREN:
            continue
        tail = tokens[start:]
        if all(
            token.text.upper() == word
            and token.token_type == (TokenType.COMMA if word == "," else TokenType.VAR)
            for token, word in zip(tail, pattern, strict=True)
        ):
            return sql[:tail[0].start] + sql[tail[-1].end + 1:], True
    return sql, False


def _sqlite_conflict_analysis_sql(sql: str) -> tuple[str, bool]:
    """Remove recognized table-constraint policies only from the analysis copy.

    SQLite executes the original SQL; keeping it for fingerprinting is essential
    because IGNORE, REPLACE, and the other policies have different effects.
    """
    try:
        tokens = sqlglot.tokenize(sql, read="sqlite")
    except TokenError:
        return sql, False  # The regular parser reports invalid input.
    table_pos = _sqlite_create_table_position(tokens)
    if table_pos is None:
        return sql, False
    opening = next(
        (i for i in range(table_pos + 1, len(tokens))
         if tokens[i].token_type in {TokenType.L_PAREN, TokenType.ALIAS, TokenType.SEMICOLON}),
        len(tokens),
    )
    if opening == len(tokens) or tokens[opening].token_type != TokenType.L_PAREN:
        return sql, False

    def follows_constraint(index: int) -> bool:
        prior = index - 1
        if prior >= opening and tokens[prior].token_type in {TokenType.ASC, TokenType.DESC}:
            prior -= 1
        if prior < opening:
            return False
        if tokens[prior].token_type in {TokenType.UNIQUE, TokenType.PRIMARY_KEY}:
            return True
        if tokens[prior].token_type == TokenType.NULL:
            return prior > opening and tokens[prior - 1].token_type == TokenType.NOT
        if tokens[prior].token_type != TokenType.R_PAREN:
            return False
        depth = 1
        for i in range(prior - 1, opening, -1):
            if tokens[i].token_type == TokenType.R_PAREN:
                depth += 1
            elif tokens[i].token_type == TokenType.L_PAREN:
                depth -= 1
                if depth == 0:
                    return i > opening and tokens[i - 1].token_type in {
                        TokenType.UNIQUE, TokenType.PRIMARY_KEY
                    }
        return False

    removals: list[tuple[int, int]] = []
    depth = 0
    for i in range(opening, len(tokens)):
        token = tokens[i]
        if token.token_type == TokenType.L_PAREN:
            depth += 1
        elif token.token_type == TokenType.R_PAREN:
            depth -= 1
            if depth == 0:
                break
        if (
            depth == 1 and token.token_type == TokenType.ON and i + 2 < len(tokens)
            and tokens[i + 1].token_type == TokenType.VAR
            and tokens[i + 1].text.upper() == "CONFLICT"
            and tokens[i + 2].token_type not in {TokenType.STRING, TokenType.IDENTIFIER}
            and tokens[i + 2].text.upper() in {"ROLLBACK", "ABORT", "FAIL", "IGNORE", "REPLACE"}
            and follows_constraint(i)
        ):
            removals.append((token.start, tokens[i + 2].end + 1))
    for start, end in reversed(removals):
        sql = sql[:start] + " " + sql[end:]
    return sql, bool(removals)


def _parse_error_message(exc: Exception, *, split: bool = False) -> str:
    """Report a location without echoing source text or an offending token."""
    prefix = "SQL parse error during split" if split else "SQL parse error"
    if isinstance(exc, ParseError) and exc.errors:
        error = exc.errors[0]
        line, column = error.get("line"), error.get("col")
        if isinstance(line, int) and isinstance(column, int) and line > 0 and column > 0:
            return f"{prefix} at line {line}, column {column}. Check the syntax and dialect."
    return f"{prefix}. Check the syntax and database dialect."


def _parse_postgres_domain(sql: str) -> Expr | None:
    """Parse PostgreSQL domain constraints with the shared SQL expression grammar."""
    definition = _PG_DOMAIN_CREATE.fullmatch(sql)
    if definition is not None:
        name = definition.group("name")
        body = definition.group("definition")
        expressions = sqlglot.parse(
            f"CREATE TABLE {name} (unsql_domain_value {body})", read="postgres",
            error_message_context=0,
        )
        if len(expressions) != 1 or not isinstance(expressions[0], exp.Create):
            return None
        create = expressions[0]
        schema = create.this
        if not isinstance(schema, exp.Schema) or len(schema.expressions) != 1:
            return None
        column = schema.expressions[0]
        if not isinstance(column, exp.ColumnDef) or not isinstance(column.kind, exp.DataType):
            return None
        allowed_constraints = (
            exp.CheckColumnConstraint,
            exp.CollateColumnConstraint,
            exp.DefaultColumnConstraint,
            exp.NotNullColumnConstraint,
        )
        if any(not isinstance(c.kind, allowed_constraints) for c in column.constraints):
            return None
        if column.find(exp.Subquery, exp.Query) is not None:
            return None
        create.set("kind", "DOMAIN")
        return create

    if _PG_DOMAIN_DROP.match(sql):
        equivalent = _PG_DOMAIN_DROP.sub(r"\1TYPE", sql, count=1)
        drop = sqlglot.parse_one(equivalent, read="postgres", error_message_context=0)
        if isinstance(drop, exp.Drop):
            drop.set("kind", "DOMAIN")
            return drop
    return None


def _check_and_extract_parameters(ast: Expr) -> list[str]:
    """Extract named parameters (:name) and reject positional placeholders per D-76."""
    named_params: set[str] = set()

    for p in ast.find_all(exp.Placeholder, exp.Parameter):
        raw_target = p.this
        if isinstance(p, exp.Parameter) and (
            isinstance(raw_target, (exp.Var, exp.Identifier))
            or (isinstance(raw_target, exp.Literal) and raw_target.is_string)
        ):
            # Session variable reference (e.g. MySQL/MariaDB/T-SQL `@rank`, `@prev := ...`),
            # not a named bind parameter.
            continue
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
                    "proposals must use named placeholders ':name' (D-76) — "
                    "or inline concrete literal values (e.g. NULL, '', 0, 1, -1) directly instead of $1/$2!"
                ),
                error_code=ErrorCode.VALIDATION_PARAMETER_MISMATCH,
            )
        # Strip leading colon if present in parsed token
        clean_name = param_name.lstrip(":")
        named_params.add(clean_name)

    return sorted(named_params)


def _reject_account_ddl(text: str) -> None:
    # Account setup belongs in the trusted connection flow. Never infer,
    # rewrite or retain a password from an SQL proposal.
    prefix = re.sub(r"/\*.*?\*/|--[^\n]*", " ", text, flags=re.S)
    if re.search(
        r"(?:^|;)\s*(?:CREATE|ALTER)\s+(?:OR\s+REPLACE\s+)?(?:USER|LOGIN)\b", prefix, re.I
    ):
        raise ValidationError(
            message="Manage database accounts outside the query editor. Use /connect to sign in.",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )


def parse_statement(sql: str, dialect: str = "sqlite") -> ParsedStatement:
    """Parse a single SQL statement into ParsedStatement.

    Fails closed on comments-only, empty, multi-statement, or unparseable input (INV-04).
    """
    clean_sql = sql.strip()
    if clean_sql.startswith("```"):
        clean_sql = re.sub(r"^```(?:sql|postgresql|postgres|[a-z0-9_-]+)?\s*", "", clean_sql, flags=re.IGNORECASE)
        clean_sql = re.sub(r"\s*```$", "", clean_sql).strip()
    if not clean_sql:
        raise ValidationError(
            message="Statement is empty or whitespace only",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    norm_dialect = _normalize_dialect(dialect)
    _reject_account_ddl(clean_sql)

    if _is_single_procedural_statement(clean_sql, norm_dialect):
        cmd_ast: Expr = exp.Command(this=clean_sql)
        canonical_sql = clean_sql
        fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()
        raw_named_params = [
            p
            for p in re.findall(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)", clean_sql)
            if p.lower() not in ("new", "old")
        ]
        return ParsedStatement(
            raw_sql=clean_sql,
            dialect=norm_dialect,
            ast=cmd_ast,
            named_parameters=sorted(set(raw_named_params)),
            canonical_sql=canonical_sql,
            statement_fingerprint=fp,
        )

    parse_sql = clean_sql
    removed_sqlite_clause = False
    if norm_dialect == "sqlite":
        parse_sql, removed_sqlite_clause = _sqlite_without_rowid_analysis_sql(parse_sql)
        parse_sql, removed_conflict = _sqlite_conflict_analysis_sql(parse_sql)
        removed_sqlite_clause = removed_sqlite_clause or removed_conflict
    if norm_dialect == "sqlite" and re.match(r"^\s*REPLACE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*)REPLACE\s+INTO\b",
            r"\1INSERT OR REPLACE INTO",
            parse_sql,
            count=1,
            flags=re.IGNORECASE,
        )
    if norm_dialect == "oracle" and re.match(r"^\s*MERGE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"\bDELETE\s+WHERE\b.*?(?=\bWHEN\s+NOT\s+MATCHED\b|\s*;?\s*$)",
            "",
            parse_sql,
            flags=re.IGNORECASE | re.DOTALL,
        )
    read_dialect: str | None = None if norm_dialect == "db2" else norm_dialect
    if norm_dialect == "db2":
        if re.search(r"\bXMLTABLE\s*\(", parse_sql, re.IGNORECASE):
            read_dialect = "oracle"
            parse_sql = re.sub(
                r'\bPASSING\s+(.*?)\s+AS\s+"[^"]+"',
                r"PASSING \1",
                parse_sql,
                flags=re.IGNORECASE,
            )
            parse_sql = re.sub(r"\bFOR\s+ORDINALITY\b", "INT", parse_sql, flags=re.IGNORECASE)
        ft_match = re.search(r"\b(?:FINAL|NEW|OLD)\s+TABLE\s*\(", parse_sql, re.IGNORECASE)
        if ft_match:
            start = ft_match.end()
            depth = 1
            idx = start
            while idx < len(parse_sql) and depth > 0:
                if parse_sql[idx] == "(":
                    depth += 1
                elif parse_sql[idx] == ")":
                    depth -= 1
                idx += 1
            if depth == 0:
                inner_dml = parse_sql[start : idx - 1].strip()
                if inner_dml:
                    parse_sql = inner_dml
    if (
        (norm_dialect == "access" and re.match(r"^\s*(?:TRANSFORM|PARAMETERS)\b", clean_sql, re.IGNORECASE))
        or re.match(r"^\s*(?:CREATE|DROP|ALTER)\s+(?:USER|ROLE)\b", clean_sql, re.IGNORECASE)
    ):
        expressions = [exp.Command(this=clean_sql)]
    else:
        try:
            if norm_dialect == "access":
                expressions = sqlglot.parse(
                    analysis_input(parse_sql), read=AccessSyntax, error_message_context=0
                )
            else:
                expressions = sqlglot.parse(parse_sql, read=read_dialect, error_message_context=0)
        except (AttributeError, IndexError, RecursionError):
            # Some SQLGlot dialect builders fail before they can return a ParseError
            # for malformed argument lists. Do not expose query text or use a fallback.
            raise AnalysisError(
                message="Invalid SQL expression. Check the function's arguments and dialect.",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            ) from None
        except (ParseError, TokenError) as exc:
            native_command = _NATIVE_COMMANDS.get(norm_dialect)
            if native_command and native_command.match(clean_sql):
                expressions = [exp.Command(this=clean_sql)]
            else:
                raise AnalysisError(
                    message=_parse_error_message(exc),
                    error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
                ) from None

    # Filter out empty or None expressions (e.g. from comments or trailing semicolons)
    is_comment_on = bool(re.match(r"^\s*COMMENT\s+ON\b", clean_sql, re.IGNORECASE))
    valid_exprs = [
        e
        for e in expressions
        if e is not None
        and not isinstance(e, exp.Semicolon)
        and (is_comment_on or not isinstance(e, exp.Comment))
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
    if norm_dialect == "postgres" and statement_ast.find(exp.Qualify):
        raise AnalysisError(
            "PostgreSQL does not support QUALIFY. Filter the window result in an outer query.",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        )
    native_domain = False
    if norm_dialect == "postgres" and isinstance(statement_ast, exp.Command):
        try:
            domain_ast = _parse_postgres_domain(clean_sql)
        except (ParseError, TokenError) as exc:
            raise AnalysisError(
                message=_parse_error_message(exc),
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            ) from None
        if domain_ast is not None:
            statement_ast = domain_ast
            native_domain = True
    if isinstance(statement_ast, exp.Command):
        cmd_str = str(statement_ast.this or "").strip().upper()
        if (
            cmd_str in ("CREATE", "SELECT", "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "WITH")
            and not _PROCEDURAL_START_RE.match(clean_sql)
            and not (
                (native_command := _NATIVE_COMMANDS.get(norm_dialect))
                and native_command.match(clean_sql)
            )
        ):
            raise AnalysisError(
                message="SQL parse error: unsupported or invalid syntax for this database.",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            )

    named_params = _check_and_extract_parameters(statement_ast)
    if not named_params and isinstance(statement_ast, exp.Command):
        named_params = sorted(
            {
                p
                for p in re.findall(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)", clean_sql)
                if p.lower() not in ("new", "old")
            }
        )
    canonical_sql = clean_sql
    # ACE SQL uses native date tokens and Access-only DDL. Rendering it
    # through another generator can change its meaning. SQLGlot has no
    # native Access generator, so avoid plugin discovery per statement.
    if norm_dialect != "access" and not removed_sqlite_clause and not native_domain:
        try:
            canonical_sql = (
                statement_ast.sql(unsupported_level=ErrorLevel.RAISE)
                if norm_dialect == "db2"
                else statement_ast.sql(dialect=norm_dialect, unsupported_level=ErrorLevel.RAISE)
            )
        except Exception:
            canonical_sql = clean_sql
    fp = hashlib.sha256(canonical_sql.encode("utf-8")).hexdigest()

    return ParsedStatement(
        raw_sql=clean_sql,
        dialect=norm_dialect,
        ast=statement_ast,
        named_parameters=named_params,
        canonical_sql=canonical_sql,
        statement_fingerprint=fp,
    )


def _source_fragments(sql: str, dialect: str | None) -> list[str]:
    """Split on tokenized semicolons while preserving the original source."""
    try:
        tokens = sqlglot.tokenize(sql, read=dialect)
    except TokenError:
        raise AnalysisError(
            message="SQL could not be tokenized during split.",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        ) from None
    pieces: list[str] = []
    start = 0
    has_content = False
    for token in tokens:
        if token.token_type == TokenType.SEMICOLON:
            if has_content:
                pieces.append(sql[start:token.start].strip())
            start = token.end + 1
            has_content = False
        else:
            has_content = True
    if has_content:
        pieces.append(sql[start:].strip())
    return pieces


def _sqlite_conflict_script_analysis_sql(sql: str) -> str:
    """Rewrite each analysis fragment while preserving its original separators."""
    spans: list[str] = []
    cursor = 0
    for fragment in _source_fragments(sql, "sqlite"):
        start = sql.find(fragment, cursor)
        if start < 0:
            raise AnalysisError(
                "SQL statement boundaries could not be verified.",
                error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
            )
        transformed, _ = _sqlite_conflict_analysis_sql(fragment)
        spans.extend((sql[cursor:start], transformed))
        cursor = start + len(fragment)
    spans.append(sql[cursor:])
    return "".join(spans)


def split_statements(sql: str, dialect: str = "sqlite") -> list[ParsedStatement]:
    """Parse a multi-statement SQL script into individual ParsedStatement objects."""
    clean_sql = sql.strip()
    if clean_sql.startswith("```"):
        clean_sql = re.sub(r"^```(?:sql|postgresql|postgres|[a-z0-9_-]+)?\s*", "", clean_sql, flags=re.IGNORECASE)
        clean_sql = re.sub(r"\s*```$", "", clean_sql).strip()
    if not clean_sql:
        raise ValidationError(
            message="SQL input is empty",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    norm_dialect = _normalize_dialect(dialect)
    _reject_account_ddl(clean_sql)

    if _is_single_procedural_statement(clean_sql, norm_dialect):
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

    if norm_dialect == "access":
        pieces = native_fragments(clean_sql)
        if not pieces:
            raise ValidationError(
                message="No SQL statement to split.",
                error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
            )
        return [parse_statement(piece, dialect="access") for piece in pieces]

    parse_sql = clean_sql
    if norm_dialect == "sqlite":
        parse_sql = _sqlite_conflict_script_analysis_sql(clean_sql)
    if norm_dialect == "sqlite" and re.match(r"^\s*REPLACE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"^(\s*)REPLACE\s+INTO\b",
            r"\1INSERT OR REPLACE INTO",
            parse_sql,
            count=1,
            flags=re.IGNORECASE,
        )
    if norm_dialect == "oracle" and re.match(r"^\s*MERGE\s+INTO\b", clean_sql, re.IGNORECASE):
        parse_sql = re.sub(
            r"\bDELETE\s+WHERE\b.*?(?=\bWHEN\s+NOT\s+MATCHED\b|\s*;?\s*$)",
            "",
            parse_sql,
            flags=re.IGNORECASE | re.DOTALL,
        )
    read_dialect: str | None = None if norm_dialect == "db2" else norm_dialect
    if norm_dialect == "db2":
        if re.search(r"\bXMLTABLE\s*\(", parse_sql, re.IGNORECASE):
            read_dialect = "oracle"
            parse_sql = re.sub(
                r'\bPASSING\s+(.*?)\s+AS\s+"[^"]+"',
                r"PASSING \1",
                parse_sql,
                flags=re.IGNORECASE,
            )
            parse_sql = re.sub(r"\bFOR\s+ORDINALITY\b", "INT", parse_sql, flags=re.IGNORECASE)
        ft_match = re.search(r"\b(?:FINAL|NEW|OLD)\s+TABLE\s*\(", parse_sql, re.IGNORECASE)
        if ft_match:
            start = ft_match.end()
            depth = 1
            idx = start
            while idx < len(parse_sql) and depth > 0:
                if parse_sql[idx] == "(":
                    depth += 1
                elif parse_sql[idx] == ")":
                    depth -= 1
                idx += 1
            if depth == 0:
                inner_dml = parse_sql[start : idx - 1].strip()
                if inner_dml:
                    parse_sql = inner_dml
    try:
        expressions = sqlglot.parse(parse_sql, read=read_dialect, error_message_context=0)
    except (AttributeError, IndexError, RecursionError):
        raise AnalysisError(
            message="Invalid SQL expression. Check the function's arguments and dialect.",
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        ) from None
    except (ParseError, TokenError) as exc:
        raise AnalysisError(
            message=_parse_error_message(exc, split=True),
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        ) from None

    is_comment_on = bool(re.match(r"^\s*COMMENT\s+ON\b", clean_sql, re.IGNORECASE))
    valid_exprs = [
        e
        for e in expressions
        if e is not None
        and not isinstance(e, exp.Semicolon)
        and (is_comment_on or not isinstance(e, exp.Comment))
    ]
    if not valid_exprs:
        raise ValidationError(
            message="SQL input contains only comments or whitespace",
            error_code=ErrorCode.VALIDATION_EMPTY_STATEMENT,
        )

    # Do not regenerate executable SQL from the AST: a generator can silently
    # drop native clauses (for example SQLite STRICT), changing the proposal.
    # Token offsets preserve literals and comments, including quoted semicolons.
    pieces = _source_fragments(clean_sql, read_dialect)
    if len(pieces) != len(valid_exprs):
        raise AnalysisError(
            message=(
                "SQL statement boundaries could not be verified. "
                "Submit one statement at a time."
            ),
            error_code=ErrorCode.ANALYSIS_UNPARSEABLE,
        )
    return [parse_statement(piece, dialect=norm_dialect) for piece in pieces]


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
