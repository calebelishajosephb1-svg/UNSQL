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


def _has_key_bound(predicate: exp.Expression | None, name: str, value: int) -> bool:
    """Demand the literal key as a necessary predicate, not merely a token in SQL."""
    while isinstance(predicate, exp.Paren):
        predicate = predicate.this
    if isinstance(predicate, exp.And):
        return _has_key_bound(predicate.this, name, value) or _has_key_bound(
            predicate.expression, name, value,
        )
    if isinstance(predicate, exp.Or):
        return _has_key_bound(predicate.this, name, value) and _has_key_bound(
            predicate.expression, name, value,
        )
    if not isinstance(predicate, exp.EQ):
        return False
    column, literal = predicate.this, predicate.expression
    if isinstance(literal, exp.Column):
        column, literal = literal, column
    return (
        isinstance(column, exp.Column) and column.name.casefold() == name
        and isinstance(literal, exp.Literal) and literal.is_int
        and literal.this == str(value)
    )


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
            where = ast.args.get("where")
            if (
                len(identifiers) != 1 or not isinstance(where, exp.Where)
                or any(not _has_key_bound(where.this, key, value) for key, value in identifiers)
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
