"""Enforce operator restrictions independently of model claims or repair text."""

from __future__ import annotations

import re
import unicodedata

from sqlglot import exp

from unsql.domain.contracts import AnalyzedStatement, PlanStep
from unsql.domain.errors import ValidationError
from unsql.sql.parser import parse_statement

_WAIT = re.compile(
    r"\b(?:wait for (?:my|me|operator) (?:approval|confirmation|at)|"
    r"wait for me at (?:the )?approv\w+|ask (?:me )?before (?:making|writing|changing)|"
    r"without (?:saving (?:it|anything)|making (?:an?|any) (?:edits?|changes?)|applying (?:it|changes))|"
    r"(?:do not|don't|dont|never) (?:apply|save|commit|move|run|change|execute|touch|modify)"
    r" (?:it |that |anything )?(?:yet|now|anything|any changes))\b"
)
_READ_BOUNDARY = re.compile(
    r"\b(?:read[- ]only|preview only|plan only|dry[- ]run only|no (?:writes?|changes?|mutations?)"
    r"|without (?:changing|writing|mutating|saving|modifying) (?:anything|any data|the database)"
    r"|(?:do not|don't|never|cannot|must not|please don't) (?:run|execute|write|modify|change|mutate)"
    r"(?: (?:any )?(?:sql|anything|data|records?|rows?|tables?|the database))?"
    r"|before (?:any |making )?(?:changes?|writes?) ask)\b",
)
_REVIEW_FIRST = re.compile(
    r"\b(?:(?:update|write|delete|insert|change|edit|mutation|ddl) preview"
    r"|(?:hold|defer|postpone|pause) (?:off |on )?(?:the |any )?(?:actual )?"
    r"(?:update|write|edit|change|delete|mutation)s?"
    r"|(?:ask|check|confirm|let me (?:pick|choose|decide|review))\b[^.;!?]{0,100}"
    r"\b(?:before|befroe|prior to) (?:any |the )?(?:ddl|creat\w+|mak\w+|apply\w+|sav\w+|edit\w+|updat\w+|delet\w+|writ\w+)"
    r"|(?:leave|keep) (?:it|the (?:database|source|original|table|data)) (?:alone|untouched|unchanged)"
    r"|(?:no|without) (?:ddl|dml|data changes?|schema changes?|edits?|writes?))\b"
)
# A reviewer can ask for a preview in ordinary language without
# spelling out the SQL verb. A later execution request must be a new turn.
_APPROVAL_PENDING = re.compile(
    r"\b(?:hold at (?:the )?(?:plan|preview|approval|confirmation)"
    r"|(?:ask|consult|check with) (?:me|us) first"
    r"|(?:before|befroe|until|unless) (?:(?:i|we|the operator) (?:approve|confirm|decide|choose|review)"
    r"|(?:my|our|operator) (?:approval|confirmation)|any (?:write|change|edit|mutation)s?"
    r"|creating (?:anything|any objects?|any tables?)|asking (?:me )?to (?:run|apply|execute|commit))"
    r"|without (?:insert|delet|updat|writ|sav|chang|edit|modify)ing"
    r"|(?:do not|don't|never|without) mak(?:e|ing) (?:an? |any )?(?:edits?|changes?))\b"
)
_SINGLE_KEY = re.compile(
    r"\b(?:update|delete|remove|change|modify|edit|adjust|correct)\s+(?:only\s+)?"
    r"(?:the\s+)?(?:row|record|entry|event|item|review|user|order|customer|invoice|shipment)"
    r"\s+(?:with\s+)?(?:(?P<key>(?:[a-z][a-z0-9_]*_)?id)\s*(?:=|is|:|#)?\s*|#)"
    r"(?P<number>[0-9]{1,18})\b(?![.-]\d|\s*(?:to|through|and|or|,|[-–])\s*(?:#|id\s*)?\d)"
)
_ONLY_TABLE = re.compile(
    r"\b(?:only\s+(?:update|delete\s+from|insert\s+into|create|drop|alter)"
    r"|(?:update|delete\s+from|insert\s+into|create|drop|alter)\s+only)"
    r"\s+(?:the\s+)?table\s+([a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?)\b"
)


def _physical_name(part: exp.Identifier, dialect: str) -> str:
    if dialect in {"postgres", "oracle", "db2", "snowflake"}:
        if part.args.get("quoted"):
            return part.name
        return part.name.lower() if dialect == "postgres" else part.name.upper()
    return part.name.casefold()


def _has_key_bound(ast: exp.Expression, name: str, value: int, dialect: str) -> bool:
    """The literal key must constrain the modified relation on every branch."""
    table = ast.this
    where = ast.args.get("where")
    if not isinstance(table, exp.Table) or not isinstance(where, exp.Where):
        return False
    owner = table.args["alias"].this if table.args.get("alias") else table.this
    if not isinstance(owner, exp.Identifier):
        return False
    # With multiple sources, an unqualified id may belong to a joined table.
    joined = any(ast.args.get(k) for k in ("from_", "using", "tables")) or table.args.get("joins")
    key = _physical_name(exp.to_identifier(name), dialect)

    def required(node: exp.Expression) -> bool:
        while isinstance(node, exp.Paren):
            node = node.this
        if isinstance(node, exp.And):
            return required(node.this) or required(node.expression)
        if isinstance(node, exp.Or):
            return required(node.this) and required(node.expression)
        if not isinstance(node, exp.EQ):
            return False
        column, literal = node.this, node.expression
        if isinstance(literal, exp.Column):
            column, literal = literal, column
        if not isinstance(column, exp.Column) or not isinstance(column.this, exp.Identifier):
            return False
        if column.db or column.catalog or _physical_name(column.this, dialect) != key:
            return False
        qualifier = column.args.get("table")
        if qualifier is None:
            if joined:
                return False
        elif not isinstance(qualifier, exp.Identifier) or (
            _physical_name(qualifier, dialect) != _physical_name(owner, dialect)
        ):
            return False
        return isinstance(literal, exp.Literal) and literal.is_int and literal.this == str(value)

    return required(where.this)


_VERBS = {
    "insert": r"insert(?:ing|s)?|add(?:ing)? (?:any )?(?:rows?|records?)",
    "update": r"updat(?:e|ing)",
    "delete": r"delet(?:e|ing)|remov(?:e|ing)",
    "drop": r"dropp?ing|drop",
    "truncate": r"truncat(?:e|ing)",
    "create": r"creat(?:e|ing)",
    "alter": r"alter(?:ing)?|renam(?:e|ing)",
}
_PROHIBITIONS = {
    effect: re.compile(
        r"\b(?:do not|don't|never|must not|without|no|avoid|don't actually|do not actually)\s+"
        rf"(?:{verbs})\b"
    )
    for effect, verbs in _VERBS.items()
}


def _check_resources(
    ast: exp.Expression, resources: list[str], expected: set[str], dialect: str,
) -> None:
    """Compare fully qualified names, including quoted identifier boundaries."""
    remaining = set(resources)
    for table in ast.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            continue
        parts = table.parts
        if any("." in part.name for part in parts):
            raise ValidationError("The qualified target set is ambiguous.")
        name = ".".join(
            part.name.upper() if dialect == "oracle" and not part.args.get("quoted")
            else part.name for part in parts
        )
        leaf = name.rsplit(".", maxsplit=1)[-1]
        if leaf not in resources:
            continue
        # Oracle folds ordinary identifiers to uppercase. Compare the original
        # case only for a quoted part; it can denote a different physical table.
        if dialect == "oracle" and name not in expected:
            candidates = [target.split(".") for target in expected]
            if any(
                len(parts) == len(candidate)
                and all(
                    (token if part.args.get("quoted") else token.upper()) == resolved
                    for part, token, resolved in zip(
                        parts, candidate, name.split("."), strict=True
                    )
                )
                for candidate in candidates
            ):
                remaining.discard(leaf)
                continue
        if name not in expected:
            raise ValidationError("The proposed relation is outside the reviewed target set.")
        remaining.discard(leaf)
    if remaining - expected:
        raise ValidationError("The proposed resources are outside the reviewed target set.")


def check_request_scope(
    request: str | None,
    step: PlanStep,
    analyzed: AnalyzedStatement,
    sql: str,
    dialect: str = "sqlite",
) -> None:
    """Additional vetoes only. Passing these checks never grants permission to execute."""
    if analyzed.risk_class == "read" and not analyzed.write_resources:
        # The proposal can be a safe read yet silently answer from the wrong
        # table. Schema-only plans and raw SQL can lack a relation declaration.
        relations = {t.name for t in step.targets if t.kind in {"table", "view"}}
        if step.category == "read" and relations and analyzed.read_resources:
            parsed = parse_statement(sql, dialect)
            _check_resources(parsed.ast, analyzed.read_resources, relations, dialect)
        return
    if step.category == "read":
        raise ValidationError("The proposed SQL changes a read step. Review the plan again.")
    if analyzed.risk_class != step.category and not (
        step.category == "broad_write" and analyzed.risk_class == "bounded_write"
    ):
        raise ValidationError("SQL exceeds or changes the reviewed action. Request a fresh plan.")
    text = unicodedata.normalize("NFKC", request or "").casefold().replace("’", "'")
    text = " ".join(text.split())
    if any(rule.search(text) for rule in (_READ_BOUNDARY, _WAIT, _REVIEW_FIRST, _APPROVAL_PENDING)):
        raise ValidationError("This request restricts execution to reads. No change was sent.")
    action = analyzed.parsed_kind
    parsed = parse_statement(sql, dialect)
    ast = parsed.ast
    explicit_tables = set(_ONLY_TABLE.findall(text))
    if explicit_tables:
        if len(explicit_tables) != 1 or not analyzed.write_resources:
            raise ValidationError("The requested table scope is ambiguous. Review the plan.")
        requested = {
            name.upper() if dialect in {"oracle", "db2", "snowflake"} else name
            for name in explicit_tables
        }
        _check_resources(ast, analyzed.write_resources, requested, dialect)
    # Inspect the actual operation. A verb inside a comment is not an action.
    for operation, name in (
        (exp.Create, "create"), (exp.Alter, "alter"), (exp.Drop, "drop"),
        (exp.TruncateTable, "truncate"),
    ):
        if isinstance(ast, operation):
            action = name
            break
    if action in _PROHIBITIONS and _PROHIBITIONS[action].search(text):
        raise ValidationError("The proposed operation contradicts an explicit exclusion.")
    if action in {"update", "delete"}:
        identifiers = {(m["key"] or "id", int(m["number"])) for m in _SINGLE_KEY.finditer(text)}
        if identifiers:
            if (
                len(identifiers) != 1
                or any(not _has_key_bound(ast, key, value, dialect) for key, value in identifiers)
            ):
                raise ValidationError("SQL does not preserve the requested row ID. Review the filter.")
    if action in {"insert", "update", "delete", "create", "drop", "alter", "truncate"}:
        # An explicitly empty declaration is a veto even with a target in the plan.
        expected = set(
            step.declared_write_set
            if step.declared_write_set is not None
            else [t.name for t in step.targets]
        )
        if not expected or not analyzed.write_resources:
            raise ValidationError("The proposed operation is outside the reviewed target set.")
        _check_resources(ast, analyzed.write_resources, expected, dialect)
