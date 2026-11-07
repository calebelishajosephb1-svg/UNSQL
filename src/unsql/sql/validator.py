"""Schema validation and drift verification for SQL proposals and analyses.

Enforces D-75, D-76, D-92, and INV-05.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlglot import exp
from sqlglot.expressions import Expr

from unsql.domain.contracts import (
    AnalyzedStatement,
    SchemaSnapshot,
    TableMetadata,
    ViewMetadata,
)
from unsql.domain.errors import AnalysisError, ErrorCode
from unsql.sql.parser import ParsedStatement, parse_statement


@dataclass(frozen=True)
class SchemaValidationResult:
    """Outcome of validating statement resources and columns against SchemaSnapshot."""

    is_valid: bool
    findings: list[str] = field(default_factory=list)
    missing_tables: list[str] = field(default_factory=list)
    missing_columns: list[str] = field(default_factory=list)
    ambiguous_columns: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SchemaDriftValidation:
    """Result of checking proposal-time schema against current execution-time schema."""

    drift_detected: bool
    base_fingerprint: str
    current_fingerprint: str
    affected_targets: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)


def _get_ast(statement: ParsedStatement | str) -> Expr:
    if isinstance(statement, str):
        return parse_statement(statement).ast
    return statement.ast


def _get_cte_names(ast: Expr) -> set[str]:
    return {cte.alias_or_name.strip().lower() for cte in ast.find_all(exp.CTE) if cte.alias_or_name}


def _extract_resources(statement: AnalyzedStatement | ParsedStatement | str) -> list[str]:
    if isinstance(statement, AnalyzedStatement):
        res: set[str] = set(statement.read_resources) | set(statement.write_resources)
        for t in statement.resolved_targets:
            res.add(t.name)
        return sorted(res)

    ast = _get_ast(statement)
    cte_names = _get_cte_names(ast)
    tables: set[str] = set()
    for tbl in ast.find_all(exp.Table):
        name = tbl.name or (str(tbl.this) if tbl.this else "")
        cleaned = name.strip("\"'`[]").lower()
        if cleaned and cleaned not in cte_names:
            tables.add(cleaned)
    return sorted(tables)


def _find_table_or_view(
    name: str,
    snapshot: SchemaSnapshot,
) -> TableMetadata | ViewMetadata | None:
    low = name.lower()
    for t in snapshot.tables:
        if t.name.lower() == low:
            return t
    for v in snapshot.views:
        if v.name.lower() == low:
            return v
    return None


def _validate_columns(
    ast: Expr,
    referenced_tables: list[str],
    snapshot: SchemaSnapshot,
    cte_names: set[str],
) -> tuple[list[str], list[str], list[str]]:
    """Validate column references against snapshot tables and views."""
    missing_cols: list[str] = []
    ambiguous_cols: list[str] = []
    findings: list[str] = []

    # Map available tables to their column names
    known_objects: dict[str, set[str]] = {}
    for t_name in referenced_tables:
        obj = _find_table_or_view(t_name, snapshot)
        if obj is not None:
            known_objects[t_name.lower()] = {c.name.lower() for c in obj.columns}

    select_aliases: set[str] = {
        alias_node.alias.strip("\"'`[]").lower()
        for alias_node in ast.find_all(exp.Alias)
        if alias_node.alias
    }
    created_cols: set[str] = {
        col_def.name.strip("\"'`[]").lower()
        for col_def in ast.find_all(exp.ColumnDef)
        if col_def.name
    }
    table_aliases: dict[str, str] = {
        tbl_node.alias.strip("\"'`[]").lower(): tbl_node.name.strip("\"'`[]").lower()
        for tbl_node in ast.find_all(exp.Table)
        if tbl_node.alias and tbl_node.name
    }

    # Inspect all Column AST nodes
    for col_node in ast.find_all(exp.Column):
        col_name = col_node.name.strip("\"'`[]").lower()
        tbl_qualifier = col_node.table.strip("\"'`[]").lower() if col_node.table else ""
        if (
            not tbl_qualifier
            and isinstance(col_node.parent, exp.Schema)
            and isinstance(col_node.parent.this, exp.Table)
            and col_node.parent.this.name
        ):
            tbl_qualifier = col_node.parent.this.name.strip("\"'`[]").lower()
        resolved_qualifier = table_aliases.get(tbl_qualifier, tbl_qualifier)

        # Skip CTE columns, trigger pseudorecords (NEW/OLD), DDL column defs, aliases, or wildcards
        if resolved_qualifier and (
            resolved_qualifier in cte_names or resolved_qualifier in ("new", "old")
        ):
            continue
        if col_name in ("*", "") or col_name in select_aliases or col_name in created_cols:
            continue

        if tbl_qualifier:
            # Qualified column: table.column
            if tbl_qualifier in known_objects and col_name not in known_objects[tbl_qualifier]:
                msg = f"Column '{col_name}' does not exist on '{tbl_qualifier}'"
                missing_cols.append(msg)
                findings.append(msg)
        else:
            # Unqualified column
            matching_tables = [tbl for tbl, cols in known_objects.items() if col_name in cols]
            if len(matching_tables) == 0 and known_objects:
                msg = f"Column '{col_name}' not found in any referenced table"
                missing_cols.append(msg)
                findings.append(msg)
            elif len(matching_tables) > 1:
                msg = f"Ambiguous column '{col_name}' matches multiple tables: {matching_tables}"
                ambiguous_cols.append(msg)
                findings.append(msg)

    return missing_cols, ambiguous_cols, findings


def validate_schema_references(
    statement: AnalyzedStatement | ParsedStatement | str,
    snapshot: SchemaSnapshot,
    ast: Expr | None = None,
) -> SchemaValidationResult:
    """Validate all tables, views, and columns referenced by a statement against SchemaSnapshot.

    Fulfills INV-04 and INV-05.
    """
    cte_names: set[str] = set()
    if isinstance(statement, AnalyzedStatement):
        resources = _extract_resources(statement)
        if ast is not None:
            cte_names = _get_cte_names(ast)
    else:
        if ast is None:
            ast = _get_ast(statement)
        cte_names = _get_cte_names(ast)
        resources = _extract_resources(statement)

    missing_tables: list[str] = []
    findings: list[str] = []

    # Check existence of each referenced table/view
    for res_name in resources:
        if res_name.lower() in cte_names:
            continue
        if (
            isinstance(statement, AnalyzedStatement)
            and statement.risk_class in {"programmable_definition", "structural"}
            and any(t.name.lower() == res_name.lower() for t in statement.resolved_targets)
        ):
            continue
        if any(r.name.lower() == res_name.lower() for r in snapshot.routines):
            continue
        if any(tr.name.lower() == res_name.lower() for tr in snapshot.triggers):
            continue
        obj = _find_table_or_view(res_name, snapshot)
        if obj is None:
            msg = f"Unknown table or view '{res_name}' not found in schema snapshot"
            missing_tables.append(res_name)
            findings.append(msg)

    missing_cols: list[str] = []
    ambiguous_cols: list[str] = []
    if ast is not None:
        missing_cols, ambiguous_cols, col_findings = _validate_columns(
            ast, resources, snapshot, cte_names
        )
        findings.extend(col_findings)

    is_valid = not (missing_tables or missing_cols or ambiguous_cols)
    return SchemaValidationResult(
        is_valid=is_valid,
        findings=findings,
        missing_tables=missing_tables,
        missing_columns=missing_cols,
        ambiguous_columns=ambiguous_cols,
    )


def check_schema_drift(
    proposed_schema_fingerprint: str,
    current_snapshot: SchemaSnapshot,
    *,
    target_resources: list[str] | None = None,
    base_snapshot: SchemaSnapshot | None = None,
) -> SchemaDriftValidation:
    """Check whether schema drift occurred between proposal time and current snapshot.

    Enforces INV-05: compares current fingerprint and target object fingerprints.
    """
    current_fp = current_snapshot.schema_fingerprint
    if proposed_schema_fingerprint == current_fp:
        return SchemaDriftValidation(
            drift_detected=False,
            base_fingerprint=proposed_schema_fingerprint,
            current_fingerprint=current_fp,
            affected_targets=[],
            details=[],
        )

    # Fingerprints differ -> drift occurred
    details: list[str] = [
        f"Overall schema fingerprint drifted: {proposed_schema_fingerprint} -> {current_fp}"
    ]
    affected: list[str] = []

    if target_resources and base_snapshot is not None:
        # Check target resources individually
        base_objects: dict[str, str] = {
            t.name.lower(): t.object_fingerprint for t in base_snapshot.tables
        }
        for v in base_snapshot.views:
            base_objects[v.name.lower()] = v.object_fingerprint

        curr_objects: dict[str, str] = {
            t.name.lower(): t.object_fingerprint for t in current_snapshot.tables
        }
        for v in current_snapshot.views:
            curr_objects[v.name.lower()] = v.object_fingerprint

        for target in target_resources:
            t_low = target.lower()
            old_fp = base_objects.get(t_low)
            new_fp = curr_objects.get(t_low)
            if old_fp is None and new_fp is not None:
                affected.append(target)
                details.append(f"Target object '{target}' was added after proposal")
            elif old_fp is not None and new_fp is None:
                affected.append(target)
                details.append(f"Target object '{target}' was dropped after proposal")
            elif old_fp != new_fp:
                affected.append(target)
                details.append(
                    f"Target object '{target}' structure modified ({old_fp} -> {new_fp})"
                )
    elif target_resources:
        # No base snapshot provided: all target resources considered potentially drifted
        affected = list(target_resources)
        details.append(f"Targets {target_resources} affected by overall schema drift")

    return SchemaDriftValidation(
        drift_detected=True,
        base_fingerprint=proposed_schema_fingerprint,
        current_fingerprint=current_fp,
        affected_targets=affected,
        details=details,
    )


def ensure_valid_for_execution(
    statement: AnalyzedStatement,
    current_snapshot: SchemaSnapshot,
    *,
    proposed_schema_fingerprint: str | None = None,
    base_snapshot: SchemaSnapshot | None = None,
    parsed_statement: ParsedStatement | None = None,
) -> None:
    """Validate statement and verify no schema drift before execution.

    Raises AnalysisError if resources are unknown, ambiguous, or if schema drift occurred.
    """
    # 1. Check schema drift if proposal fingerprint is given
    if proposed_schema_fingerprint is not None:
        targets = statement.write_resources or statement.read_resources
        drift = check_schema_drift(
            proposed_schema_fingerprint=proposed_schema_fingerprint,
            current_snapshot=current_snapshot,
            target_resources=targets,
            base_snapshot=base_snapshot,
        )
        if drift.drift_detected and (not targets or drift.affected_targets):
            raise AnalysisError(
                message=f"Schema drift detected before execution: {'; '.join(drift.details)}",
                error_code=ErrorCode.ANALYSIS_SCHEMA_DRIFT,
                details={
                    "base_fingerprint": drift.base_fingerprint,
                    "current_fingerprint": drift.current_fingerprint,
                    "affected_targets": drift.affected_targets,
                    "details": drift.details,
                },
            )

    # 2. Check reference validity against current schema
    ast_to_use = parsed_statement.ast if parsed_statement is not None else None
    val = validate_schema_references(statement, current_snapshot, ast=ast_to_use)
    if not val.is_valid:
        error_code = (
            ErrorCode.ANALYSIS_AMBIGUOUS_TARGET
            if val.ambiguous_columns
            else ErrorCode.VALIDATION_SCHEMA_INVALID
        )
        raise AnalysisError(
            message=f"Schema validation failed: {'; '.join(val.findings)}",
            error_code=error_code,
            details={
                "missing_tables": val.missing_tables,
                "missing_columns": val.missing_columns,
                "ambiguous_columns": val.ambiguous_columns,
                "findings": val.findings,
            },
        )
