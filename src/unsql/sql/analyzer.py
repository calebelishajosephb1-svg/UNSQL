"""Static SQL statement analysis, resource extraction, and risk classification.

Enforces D-20, D-76, D-78, D-79, D-80, D-83, D-121, INV-04, and INV-06.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from sqlglot import exp
from sqlglot.expressions import Expr

from unsql.domain.contracts import (
    AnalyzedStatement,
    ResolvedTarget,
    RiskClass,
    SchemaSnapshot,
)
from unsql.domain.ids import StepID
from unsql.sql.parser import ParsedStatement

logger = logging.getLogger(__name__)

StatementKind = Literal[
    "select",
    "insert",
    "update",
    "delete",
    "ddl",
    "transaction_control",
    "session_set",
    "administrative",
    "programmable_definition",
    "programmable_execution",
    "dynamic_or_unknown",
]

_SQLITE_READONLY_PRAGMAS = {
    "table_info",
    "table_xinfo",
    "foreign_key_list",
    "index_list",
    "index_info",
    "index_xinfo",
    "database_list",
}


def compute_sha256(data: Any) -> str:
    """Compute deterministic SHA-256 hex digest of JSON-serializable structure."""
    canonical_json = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def compute_parameter_digest(parameters: dict[str, Any] | None) -> str:
    """Compute SHA-256 digest over canonical JSON of bound parameters (D-83)."""
    return compute_sha256(parameters or {})


def compute_action_fingerprint(
    statement_fingerprint: str,
    parameter_digest: str,
    write_resources: list[str],
) -> str:
    """Compute action fingerprint binding statement, parameters, and targets."""
    payload = {
        "action": [
            statement_fingerprint,
            parameter_digest,
            sorted(write_resources),
        ]
    }
    return compute_sha256(payload)


_FUNC_ALLOWLISTS: dict[str, tuple[set[str], set[str]]] = {}


def _load_function_lists(dialect: str = "sqlite") -> tuple[set[str], set[str]]:
    """Load allowed and denied functions for dialect from TOML (D-79)."""
    if dialect in _FUNC_ALLOWLISTS:
        return _FUNC_ALLOWLISTS[dialect]

    filename = f"functions_{dialect}.toml"
    path = Path(__file__).parent / filename
    if not path.is_file():
        path = Path(__file__).parent / "functions_sqlite.toml"

    if not path.is_file():
        return set(), set()

    with open(path, "rb") as f:
        data = tomllib.load(f)

    allowed: set[str] = set()
    allow_sect = data.get("allow", {})
    for group in ("scalar", "aggregate", "window"):
        for name in allow_sect.get(group, []):
            allowed.add(name.lower())

    denied: set[str] = set()
    deny_sect = data.get("deny", {})
    for name in deny_sect.get("functions", []):
        denied.add(name.lower())

    _FUNC_ALLOWLISTS[dialect] = (allowed, denied)
    return allowed, denied


def _extract_table_name(tbl: exp.Table | None) -> str | None:
    if tbl is None:
        return None
    name = tbl.name
    if not name and tbl.this:
        name = str(tbl.this)
    if name:
        name = name.strip("\"'`[]")
    return name.strip() if name else None


def _check_dynamic_sql(ast: Expr, raw_sql: str) -> bool:
    """Detect dynamic SQL execution constructs."""
    upper = raw_sql.upper()
    if any(kw in upper for kw in ("EXECUTE IMMEDIATE", "SP_EXECUTESQL", "PREPARE ", "EXEC(")):
        return True
    for cmd in ast.find_all(exp.Command):
        cmd_str = str(cmd.this).upper()
        if any(kw in cmd_str for kw in ("EXECUTE", "EXEC", "PREPARE")):
            return True
    return False


_AST_KIND_MAP: tuple[tuple[type[Expr], StatementKind], ...] = (
    (exp.Select, "select"),
    (exp.Union, "select"),
    (exp.Intersect, "select"),
    (exp.Except, "select"),
    (exp.Insert, "insert"),
    (exp.Update, "update"),
    (exp.Delete, "delete"),
    (exp.Drop, "ddl"),
    (exp.Alter, "ddl"),
    (exp.TruncateTable, "ddl"),
    (exp.Transaction, "transaction_control"),
    (exp.Commit, "transaction_control"),
    (exp.Rollback, "transaction_control"),
    (exp.Set, "session_set"),
    (exp.Pragma, "administrative"),
)


def _classify_from_ast(ast: Expr) -> StatementKind | None:
    if isinstance(ast, exp.Create):
        target = ast.this
        if isinstance(target, exp.UserDefinedFunction):
            return "programmable_definition"
        kind_str = str(ast.args.get("kind", "")).upper()
        if kind_str in ("TRIGGER", "PROCEDURE", "FUNCTION", "PACKAGE", "TYPE"):
            return "programmable_definition"
        return "ddl"

    for ast_type, kind in _AST_KIND_MAP:
        if isinstance(ast, ast_type):
            return kind
    return None


_PREFIX_KIND_MAP: tuple[tuple[tuple[str, ...], StatementKind], ...] = (
    (("BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE"), "transaction_control"),
    (("PRAGMA", "ATTACH", "DETACH"), "administrative"),
    (("CALL", "DO", "EXEC"), "programmable_execution"),
    (("CREATE", "ALTER", "DROP", "TRUNCATE", "ANALYZE", "REINDEX", "VACUUM"), "ddl"),
    (("INSERT", "REPLACE"), "insert"),
    (("UPDATE",), "update"),
    (("DELETE",), "delete"),
    (("SELECT", "WITH", "EXPLAIN"), "select"),
)


def _classify_statement(ast: Expr, raw_sql: str) -> StatementKind:
    """Classify the root statement kind."""
    if _check_dynamic_sql(ast, raw_sql):
        return "dynamic_or_unknown"

    ast_kind = _classify_from_ast(ast)
    if ast_kind is not None:
        return ast_kind

    tok = raw_sql[:20].strip().upper()
    for prefixes, kind in _PREFIX_KIND_MAP:
        if any(tok.startswith(k) for k in prefixes):
            return kind

    return "dynamic_or_unknown"


def _extract_resources(
    ast: Expr,
    kind: StatementKind,
) -> tuple[list[str], list[str], list[ResolvedTarget]]:
    """Extract distinct read and written resource table names and targets."""
    written: set[str] = set()
    read: set[str] = set()
    targets: list[ResolvedTarget] = []

    cte_names = {cte.alias_or_name.strip() for cte in ast.find_all(exp.CTE) if cte.alias_or_name}

    if kind in ("insert", "update", "delete", "ddl"):
        for tbl in ast.find_all(exp.Table):
            t_name = _extract_table_name(tbl)
            if t_name and t_name not in cte_names:
                written.add(t_name)
                targets.append(ResolvedTarget(name=t_name, kind="table"))
                if kind != "ddl":
                    break

    for tbl in ast.find_all(exp.Table):
        t_name = _extract_table_name(tbl)
        if t_name and t_name not in cte_names and t_name not in written:
            read.add(t_name)

    return sorted(read), sorted(written), targets


def _extract_eq_columns(cond: Expr) -> dict[str, Expr]:
    """Extract equality columns from top-level conjunctions."""
    conjuncts: list[Expr] = []
    if isinstance(cond, exp.And):
        conjuncts.extend(cond.flatten())
    else:
        conjuncts.append(cond)

    eq_cols: dict[str, Expr] = {}
    for conj in conjuncts:
        if not isinstance(conj, exp.EQ):
            continue
        left, right = conj.left, conj.right
        col_node: exp.Column | None = None
        val_node: Expr | None = None

        if isinstance(left, exp.Column):
            col_node = left
            val_node = right
        elif isinstance(right, exp.Column):
            col_node = right
            val_node = left

        if col_node is None or val_node is None:
            continue
        if not isinstance(val_node, (exp.Literal, exp.Placeholder, exp.Parameter)):
            continue

        eq_cols[col_node.name.strip("\"'`[]").lower()] = conj

    return eq_cols


def _validate_where_ast(ast: Expr) -> tuple[Expr | None, str | None]:
    """Validate WHERE AST structure per D-80."""
    where_node = ast.find(exp.Where)
    if where_node is None or where_node.this is None:
        return None, "No WHERE clause present on mutating statement"
    cond = where_node.this
    if list(cond.find_all(exp.Or)):
        return None, "Predicate contains OR expression, failing bounded-write proof"
    if list(cond.find_all(exp.Select, exp.Subquery)):
        return None, "Predicate contains subquery, failing bounded-write proof"
    return cond, None


def _check_d80_bounded_proof(
    ast: Expr,
    target_table_name: str,
    schema_snapshot: SchemaSnapshot | None,
) -> tuple[bool, dict[str, Any] | None, list[str]]:
    """Evaluate D-80 bounded-write proof against target table keys and snapshot."""
    cond, err = _validate_where_ast(ast)
    if err is not None or cond is None:
        return False, None, [err or "Invalid WHERE clause"]

    eq_cols = _extract_eq_columns(cond)
    if not eq_cols:
        return False, None, ["Predicate has no direct column equality comparisons"]

    if schema_snapshot is None:
        return True, {"target_table": target_table_name, "unverified": True}, []

    tbl_meta = next(
        (t for t in schema_snapshot.tables if t.name.lower() == target_table_name.lower()),
        None,
    )
    if tbl_meta is None:
        return False, None, [f"Target table '{target_table_name}' not found in snapshot"]

    candidate_keys: list[tuple[str, list[str]]] = [
        (
            "primary_key" if c.type == "primary_key" else "unique_constraint",
            [col.lower() for col in c.columns],
        )
        for c in tbl_meta.constraints
        if c.type in ("primary_key", "unique")
    ]
    for idx in tbl_meta.indexes:
        if idx.unique:
            candidate_keys.append(("unique_index", [col.lower() for col in idx.columns]))

    eq_set = set(eq_cols.keys())
    for key_type, key_cols in candidate_keys:
        if key_cols and set(key_cols).issubset(eq_set):
            evidence = {
                "target_table": target_table_name,
                "bounded_by": key_type,
                "key_columns": key_cols,
                "matched_equalities": [eq_cols[col].sql() for col in key_cols],
            }
            return True, evidence, []

    return False, None, [f"Predicate does not cover primary/unique key on '{target_table_name}'"]


_SKIP_FUNC_NODES = (
    exp.Connector,
    exp.Binary,
    exp.Case,
    exp.If,
    exp.Cast,
    exp.Exists,
    exp.Collate,
    exp.TsOrDsToTimestamp,
    exp.TsOrDsToDate,
    exp.DateToDi,
    exp.DiToDate,
    exp.TsOrDsAdd,
    exp.TsOrDsDiff,
)

_SQLGLOT_KEY_TO_SQLITE = {
    "str_position": "instr",
    "strposition": "instr",
    "chr": "char",
    "time_to_str": "strftime",
    "timetostr": "strftime",
    "rand": "random",
}

_SQLGLOT_KEY_TO_POSTGRES = {
    "time_to_str": "to_char",
    "timetostr": "to_char",
    "timestamp_trunc": "date_trunc",
    "timestamptrunc": "date_trunc",
    "group_concat": "string_agg",
    "groupconcat": "string_agg",
    "str_position": "strpos",
    "strposition": "strpos",
}


def _extract_function_name(func: Expr, dialect: str = "sqlite") -> str:  # noqa: PLR0911
    """Extract canonical function name for dialect."""
    if isinstance(func, exp.Anonymous):
        name = str(func.this).strip().lower()
        if "." in name:
            name = name.split(".")[-1]
        return name

    sn = (
        func.sql_name().lower()
        if hasattr(func, "sql_name") and func.sql_name()
        else func.key.lower()
    )
    if dialect == "sqlite":
        if sn in _SQLGLOT_KEY_TO_SQLITE:
            return _SQLGLOT_KEY_TO_SQLITE[sn]
        if func.key.lower() in _SQLGLOT_KEY_TO_SQLITE:
            return _SQLGLOT_KEY_TO_SQLITE[func.key.lower()]
    elif dialect == "postgres":
        if sn in _SQLGLOT_KEY_TO_POSTGRES:
            return _SQLGLOT_KEY_TO_POSTGRES[sn]
        if func.key.lower() in _SQLGLOT_KEY_TO_POSTGRES:
            return _SQLGLOT_KEY_TO_POSTGRES[func.key.lower()]
        try:
            native_sql = func.sql(dialect="postgres").split("(")[0].strip().lower()
            if native_sql and not any(ch in native_sql for ch in " ,;:"):
                return native_sql
        except Exception as exc:
            logger.debug("Failed extracting native postgres function name: %s", exc)

    return sn


def _validate_functions(
    ast: Expr,
    dialect: str = "sqlite",
) -> tuple[list[str], bool]:
    """Check function calls against allowed and denied function lists (D-79)."""
    allowed, denied = _load_function_lists(dialect)
    findings: list[str] = []
    has_denied = False

    for func in ast.find_all(exp.Anonymous, exp.Func):
        if isinstance(func, _SKIP_FUNC_NODES):
            continue
        func_name = _extract_function_name(func, dialect=dialect)
        if not func_name:
            continue
        if func_name in denied:
            findings.append(f"Explicitly denied function called: {func_name}")
            has_denied = True
        elif allowed and func_name not in allowed:
            findings.append(f"Function not in allow-list: {func_name}")
            has_denied = True

    return findings, has_denied


def _classify_mutation_risk(
    kind: StatementKind,
    ast: Expr,
    target_table: str | None,
    schema_snapshot: SchemaSnapshot | None,
    findings: list[str],
) -> tuple[RiskClass, dict[str, Any] | None]:
    has_trg = bool(
        target_table
        and schema_snapshot
        and any(tr.table_name.lower() == target_table.lower() for tr in schema_snapshot.triggers)
    )

    if kind == "insert":
        if list(ast.find_all(exp.Select)):
            findings.append("INSERT ... SELECT detected (broad write)")
            return "broad_write", None
        ast_sql = ast.sql().upper()
        if list(ast.find_all(exp.OnConflict)) or "ON CONFLICT" in ast_sql or "REPLACE" in ast_sql:
            findings.append("Upsert or REPLACE detected (broad write)")
            return "broad_write", None
        if has_trg:
            findings.append(f"Target '{target_table}' has triggers: broad write")
            return "broad_write", None
        return "bounded_write", {"type": "insert_values", "target": target_table}

    # update or delete
    if not target_table or has_trg:
        if has_trg:
            findings.append(f"Target '{target_table}' has triggers: broad write")
        return "broad_write", None

    bounded, evidence, proof_findings = _check_d80_bounded_proof(ast, target_table, schema_snapshot)
    findings.extend(proof_findings)
    return ("bounded_write" if bounded else "broad_write"), evidence


def _classify_ddl_risk(ast: Expr, raw_sql: str) -> RiskClass:
    if isinstance(ast, exp.Drop):
        return "destructive_structural"
    if isinstance(ast, exp.TruncateTable) or "TRUNCATE" in raw_sql.upper():
        return "destructive_structural"
    if isinstance(ast, exp.Alter):
        upper = raw_sql.upper()
        if any(w in upper for w in ("DROP", "MODIFY", "TYPE")):
            return "destructive_structural"
    return "structural"


def _classify_select_risk(ast: Expr, raw_sql: str, findings: list[str]) -> RiskClass:  # noqa: PLR0911
    upper = raw_sql.upper()
    if upper.startswith("EXPLAIN") and "ANALYZE" in upper:
        if any(term in upper for term in ("DROP", "TRUNCATE")):
            findings.append("EXPLAIN ANALYZE on destructive statement executes real changes (D-95)")
            return "destructive_structural"
        if any(term in upper for term in ("DELETE", "UPDATE", "INSERT")):
            findings.append("EXPLAIN ANALYZE on mutating statement executes real mutations (D-95)")
            return "broad_write"
        findings.append("EXPLAIN ANALYZE detected (structural)")
        return "structural"
    if ast.find(exp.Lock) or re.search(
        r"\bFOR\s+(?:NO\s+KEY\s+)?UPDATE\b|\bFOR\s+(?:KEY\s+)?SHARE\b", upper
    ):
        findings.append("Locking SELECT clause (FOR UPDATE / FOR SHARE)")
        return "broad_write"
    if list(ast.find_all(exp.Into)):
        findings.append("SELECT INTO clause detected")
        return "broad_write"
    if list(ast.find_all(exp.Insert, exp.Update, exp.Delete)):
        findings.append("Data-modifying CTE or subquery detected inside SELECT")
        return "broad_write"
    return "read"


@dataclass(frozen=True)
class _AnalysisContext:
    kind: StatementKind
    ast: Expr
    raw_sql: str
    target_table: str | None
    schema_snapshot: SchemaSnapshot | None
    has_denied_func: bool


def _determine_risk_class(
    ctx: _AnalysisContext,
    findings: list[str],
) -> tuple[RiskClass, dict[str, Any] | None]:
    """Determine the deterministic risk class per D-78, D-80, and D-121."""
    if ctx.has_denied_func or ctx.kind == "dynamic_or_unknown":
        return "unknown", None
    if ctx.kind == "transaction_control":
        findings.append("Transaction control statement proposed (INV-04)")
        return "unknown", None
    if ctx.kind in ("session_set", "programmable_definition", "programmable_execution"):
        kind_map: dict[StatementKind, RiskClass] = {
            "session_set": "privileged",
            "programmable_definition": "programmable_definition",
            "programmable_execution": "programmable_execution",
        }
        return kind_map[ctx.kind], None
    if ctx.kind == "administrative":
        match = re.match(r"PRAGMA\s+([A-Za-z0-9_]+)", ctx.raw_sql, re.IGNORECASE)
        is_ro = bool(match and match.group(1).lower() in _SQLITE_READONLY_PRAGMAS)
        return ("read" if is_ro else "privileged"), None
    if ctx.kind in ("insert", "update", "delete"):
        return _classify_mutation_risk(
            ctx.kind, ctx.ast, ctx.target_table, ctx.schema_snapshot, findings
        )
    risk: RiskClass = (
        _classify_select_risk(ctx.ast, ctx.raw_sql, findings)
        if ctx.kind == "select"
        else (_classify_ddl_risk(ctx.ast, ctx.raw_sql) if ctx.kind == "ddl" else "unknown")
    )
    return risk, None


def analyze_statement(
    statement: ParsedStatement,
    *,
    parameters: dict[str, Any] | None = None,
    step_id: str | None = None,
    schema_snapshot: SchemaSnapshot | None = None,
    dialect: str = "sqlite",
) -> AnalyzedStatement:
    """Perform deterministic semantic, resource, and security analysis on a ParsedStatement.

    Fulfills D-20, D-76, D-78, D-79, D-80, D-83, D-121, and INV-04.
    """
    ast = statement.ast
    raw_sql = statement.raw_sql

    kind = _classify_statement(ast, raw_sql)
    read_res, write_res, targets = _extract_resources(ast, kind)
    target_table = write_res[0] if write_res else None

    eff_dialect = statement.dialect if statement.dialect else dialect
    func_findings, has_denied_func = _validate_functions(ast, dialect=eff_dialect)
    findings: list[str] = list(func_findings)

    ctx = _AnalysisContext(
        kind=kind,
        ast=ast,
        raw_sql=raw_sql,
        target_table=target_table,
        schema_snapshot=schema_snapshot,
        has_denied_func=has_denied_func,
    )
    risk_class, scope_evidence = _determine_risk_class(ctx, findings)

    if risk_class == "unknown":
        confidence: Literal["full", "outline", "opaque"] = "opaque"
    elif risk_class in ("programmable_definition", "programmable_execution"):
        confidence = "outline"
    else:
        confidence = "full"

    preview_safe = risk_class in ("read", "bounded_write", "broad_write")
    observability: Literal["observed", "unobserved"] = (
        "unobserved" if risk_class in ("unknown", "privileged") else "observed"
    )

    param_digest = compute_parameter_digest(parameters)
    action_fp = compute_action_fingerprint(
        statement_fingerprint=statement.statement_fingerprint,
        parameter_digest=param_digest,
        write_resources=write_res,
    )

    assigned_step_id = step_id or StepID.generate().value

    return AnalyzedStatement(
        step_id=assigned_step_id,
        parsed_kind=kind,
        statement_fingerprint=statement.statement_fingerprint,
        parameter_digest=param_digest,
        action_fingerprint=action_fp,
        resolved_targets=targets,
        read_resources=read_res,
        write_resources=write_res,
        risk_class=risk_class,
        analysis_confidence=confidence,
        effect_observability=observability,
        preview_rollback_safe=preview_safe,
        validation_findings=findings,
        scope_evidence=scope_evidence,
    )
