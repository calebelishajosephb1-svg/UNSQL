"""Deterministic postcondition framework and verification executor (D-84, INV-11).

Enforces:
- Closed postcondition vocabulary:
  row_exists, row_absent, row_count_equals, column_value_equals,
  table_exists, table_absent, column_exists, index_exists, object_absent, result_shape.
- Deterministic read queries built by code, never by AI.
- Queries pass analysis as reads and run with engine read-only enforcement.
- Verification uses observed state (INV-11).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlglot import exp

from unsql.domain.contracts import (
    ExecutionResult,
    Postcondition,
    SchemaSnapshot,
)
from unsql.domain.errors import ErrorCode, ValidationError
from unsql.domain.ids import StepID
from unsql.domain.redaction import Redactor
from unsql.domain.tickets import mint_execution_ticket
from unsql.engines.base import EngineAdapter
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import ParsedStatement, parse_statement

_IDENTIFIER_PATTERN = re.compile(r"^#{0,2}[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED_IDENTIFIER_PATTERN = re.compile(r"^#{0,2}[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$")


def _validate_identifier(name: str, *, allow_qualified: bool = False) -> str:
    """Validate that a string is a safe SQL identifier; fail closed otherwise."""
    pattern = _QUALIFIED_IDENTIFIER_PATTERN if allow_qualified else _IDENTIFIER_PATTERN
    if not isinstance(name, str) or not pattern.fullmatch(name):
        raise ValidationError(
            message=f"Invalid or unsafe SQL identifier: {name!r}",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            details={"identifier": name},
        )
    return name


def _quote_identifier(name: str, engine: str) -> str:
    """Safely quote a SQL identifier, preserving schema qualification."""
    _validate_identifier(name, allow_qualified=True)
    eng = (engine or "").lower()
    if eng in {"mysql", "mariadb", "aurora_mysql"}:
        return ".".join(f"`{part}`" for part in name.split("."))
    if eng in {"mssql", "sqlserver", "tsql", "access"}:
        return ".".join(f"[{part}]" for part in name.split("."))
    if eng in {"oracle", "db2", "snowflake"}:
        return ".".join(f'"{part.upper()}"' for part in name.split("."))
    return ".".join(f'"{part}"' for part in name.split("."))


def _build_probe_query(
    projection: str, quoted_table: str, where_sql: str, engine: str, *, unique: bool = False,
) -> str:
    """Look for a second match when a check assumes a unique scalar."""
    limit = 2 if unique else 1
    source = f"{quoted_table}{where_sql}"
    if engine in {"mssql", "access"}:
        return f"SELECT TOP {limit} {projection} FROM {source};"
    if engine in {"oracle", "db2"}:
        return f"SELECT {projection} FROM {source} FETCH FIRST {limit} ROWS ONLY;"
    return f"SELECT {projection} FROM {source} LIMIT {limit};"


@dataclass(frozen=True)
class PostconditionFailure:
    """Represents a failed postcondition evaluation."""

    postcondition: Postcondition
    reason: str
    observed_mismatch: bool = False


@dataclass(frozen=True)
class VerificationReport:
    """Consolidated postcondition verification outcome."""

    passed: bool
    failures: list[PostconditionFailure]
    details: str
    verified_count: int


class StaleDerivedResultError(Exception):
    """Raised when consuming an invalidated derived result after table mutation (D-84)."""


class DerivedResultTracker:
    """Tracks table read dependencies and invalidates prior derived results on mutation."""

    def __init__(self) -> None:
        self._step_read_tables: dict[str, set[str]] = {}
        self._step_results: dict[str, Any] = {}
        self._stale_steps: set[str] = set()

    def record_step_read(self, step_id: str, tables: list[str], result: Any) -> None:
        """Record read dependencies and result payload for a step."""
        normalized_tables = {t.lower().strip() for t in tables if t}
        self._step_read_tables[step_id] = normalized_tables
        self._step_results[step_id] = result

    def record_step_mutation(self, step_id: str, tables: list[str]) -> set[str]:
        """Record table mutations and invalidate any prior step results that read from them.

        Returns the set of newly invalidated step_ids.
        """
        mutated_tables = {t.lower().strip() for t in tables if t}
        invalidated_now: set[str] = set()

        for prior_step_id, read_tables in self._step_read_tables.items():
            if prior_step_id not in self._stale_steps and (read_tables & mutated_tables):
                self._stale_steps.add(prior_step_id)
                invalidated_now.add(prior_step_id)

        return invalidated_now

    def is_stale(self, step_id: str) -> bool:
        """Return True if step_id has been invalidated by a subsequent mutation."""
        return step_id in self._stale_steps

    def get_valid_result(self, step_id: str) -> Any:
        """Return cached result if valid; raise StaleDerivedResultError if stale."""
        if self.is_stale(step_id):
            msg = (
                f"Derived result from step '{step_id}' is stale because one or more "
                f"underlying tables were mutated by a subsequent step."
            )
            raise StaleDerivedResultError(msg)
        return self._step_results.get(step_id)


def _build_where_clause(conditions: Any, engine: str) -> tuple[str, dict[str, Any]]:
    """Build a deterministic parameterized WHERE clause and parameter dictionary."""
    if not isinstance(conditions, dict):
        raise ValidationError(
            "Verification conditions must be an object keyed by column name",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )
    if not conditions:
        return "", {}

    where_parts: list[str] = []
    bind_params: dict[str, Any] = {}

    dict_ops = {
        "$lt": "<", "lt": "<",
        "$lte": "<=", "lte": "<=",
        "$gt": ">", "gt": ">",
        "$gte": ">=", "gte": ">=",
        "$ne": "!=", "ne": "!=",
        "$eq": "=", "eq": "=",
    }
    for idx, (col_name, val) in enumerate(sorted(conditions.items())):
        _validate_identifier(col_name)
        quoted_col = _quote_identifier(col_name, engine)
        if val is None:
            where_parts.append(f"{quoted_col} IS NULL")
        elif isinstance(val, dict):
            matched_op = False
            for sub_idx, (op_key, op_val) in enumerate(sorted(val.items())):
                k_low = str(op_key).lower()
                if k_low in ("$in", "in", "$nin", "nin") and isinstance(op_val, (list, tuple)):
                    vals_list = list(op_val)
                    if not vals_list:
                        where_parts.append("1=0" if k_low in ("$in", "in") else "1=1")
                        matched_op = True
                        continue
                    in_op = "IN" if k_low in ("$in", "in") else "NOT IN"
                    ph_keys = []
                    for item_idx, item_v in enumerate(vals_list):
                        pk = f"v_{idx}_{sub_idx}_{item_idx}"
                        ph_keys.append(f":{pk}")
                        bind_params[pk] = item_v
                    where_parts.append(f"{quoted_col} {in_op} ({', '.join(ph_keys)})")
                    matched_op = True
                    continue
                sql_op = dict_ops.get(k_low)
                if not sql_op or (op_val is None and sql_op not in ("=", "!=")):
                    raise ValidationError("Unsupported verification predicate")
                matched_op = True
                if op_val is None:
                    where_parts.append(
                        f"{quoted_col} {'IS NOT NULL' if sql_op == '!=' else 'IS NULL'}"
                    )
                else:
                    param_key = f"v_{idx}_{sub_idx}"
                    where_parts.append(f"{quoted_col} {sql_op} :{param_key}")
                    bind_params[param_key] = op_val
            if not matched_op:
                raise ValidationError("An empty comparison cannot verify a row")
        else:
            param_key = f"v_{idx}"
            where_parts.append(f"{quoted_col} = :{param_key}")
            bind_params[param_key] = val

    if not where_parts:
        return "", {}
    return " WHERE " + " AND ".join(where_parts), bind_params


def _resolve_condition_columns(
    table_name: str,
    conditions: Any,
    snap: SchemaSnapshot,
    *,
    ptype: str = "row_exists",
) -> dict[str, Any]:
    """The legacy inspection API accepts symbolic numeric placeholders.

    Only standalone row lookups support these. Execution and replay check the
    complete condition map against the exact schema instead.
    """
    names = _exact_columns(table_name, list(conditions), snap)
    resolved = {names[k]: v for k, v in conditions.items()}
    if ptype == "row_exists" and len(resolved) > 1:
        for table in snap.tables:
            if table.name.lower() != table_name.lower():
                continue
            for col in table.columns:
                value = resolved.get(col.name)
                if (
                    isinstance(value, str)
                    and re.fullmatch(r"(?:new|updated)_[a-z_]*value", value)
                    and "int" in (col.data_type or "").lower()
                    and len(resolved) > 1
                ):
                    del resolved[col.name]
    return resolved


def _execute_verification_read(
    adapter: EngineAdapter,
    sql: str,
    parameters: dict[str, Any],
    step_id: str | None = None,
    *,
    timeout_ms: int | None = None,
) -> ExecutionResult:
    """Execute a deterministic verification query under engine read-only enforcement."""
    dialect = adapter.context.engine
    parsed = parse_statement(sql, dialect=dialect)
    analyzed = analyze_statement(parsed, parameters=parameters)

    # Verification queries must strictly classify as Read (D-84)
    if analyzed.risk_class != "read":
        raise ValidationError(
            message=f"Verification query must be read-only; classified as {analyzed.risk_class}",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            details={"sql": sql, "risk_class": analyzed.risk_class},
        )

    ticket = mint_execution_ticket(
        statement_fingerprint=analyzed.statement_fingerprint,
        parameter_digest=analyzed.parameter_digest,
        connection_id=adapter.context.connection_id,
        approval_id="system-verification",
    )

    sid = step_id or StepID.generate().value
    return adapter.execute(
        sql,
        parameters,
        ticket=ticket,
        statement_fingerprint=analyzed.statement_fingerprint,
        parameter_digest=analyzed.parameter_digest,
        step_id=sid,
        read_only=True,
        timeout_ms=timeout_ms,
    )


def count_unfiltered_postgres_write(
    adapter: EngineAdapter, statement: ParsedStatement, step_id: str
) -> int | None:
    """Count visible target rows for simple unfiltered DML without running the write."""
    mutation = statement.ast
    if statement.dialect != "postgres" or not isinstance(mutation, (exp.Delete, exp.Update)):
        return None
    if not isinstance(mutation.this, exp.Table) or any(
        mutation.args.get(key) for key in ("where", "with_", "from_", "using", "only", "limit")
    ):
        return None
    target = mutation.this.copy()
    target.set("alias", None)
    query = exp.select("COUNT(*) AS row_count").from_(target).sql(dialect="postgres")
    result = _execute_verification_read(adapter, query, {}, step_id, timeout_ms=2_000)
    return int(result.rows[0]["row_count"]) if result.status == "ok" and result.rows else None


def _check_database_or_schema_exists(
    adapter: EngineAdapter, table_name: str, engine: str, step_id: str | None
) -> bool:
    """Check if an identifier exists as a database, schema, or attached db when not in tables/views."""
    try:
        _validate_identifier(table_name)
        eng = (engine or "").lower()
        chk_sql = None
        if eng in ("mysql", "mariadb", "aurora_mysql"):
            chk_sql = f"SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = '{table_name}';"
        elif eng in ("postgres", "postgresql", "aurora", "aurora_postgres"):
            chk_sql = f"SELECT schema_name FROM information_schema.schemata WHERE schema_name = '{table_name}' UNION SELECT datname FROM pg_database WHERE datname = '{table_name}';"
        elif eng in ("mssql", "sqlserver", "tsql"):
            chk_sql = f"SELECT name FROM sys.databases WHERE name = '{table_name}' UNION SELECT schema_name FROM sys.schemas WHERE schema_name = '{table_name}';"
        elif eng == "oracle":
            chk_sql = f"SELECT username FROM all_users WHERE username = UPPER('{table_name}');"
        elif eng == "db2":
            chk_sql = f"SELECT schemaname FROM syscat.schemata WHERE schemaname = UPPER('{table_name}');"
        elif eng == "snowflake":
            chk_sql = f"SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = UPPER('{table_name}');"
        elif eng == "sqlite":
            chk_sql = "PRAGMA database_list;"

        if chk_sql:
            chk_res = _execute_verification_read(adapter, chk_sql, {}, step_id=step_id)
            if chk_res.status == "ok" and chk_res.rows:
                if eng == "sqlite":
                    return any(str(r.get("name", "")).lower() == table_name.lower() for r in chk_res.rows)
                return True
    except Exception:
        pass
    return False


def _exact_columns(table: str, names: list[str], snapshot: SchemaSnapshot) -> dict[str, str]:
    """Never guess. SQLite can interpret unknown quoted columns as strings."""
    matches = [
        obj for obj in (*snapshot.tables, *snapshot.views)
        if obj.name.casefold() == table.casefold()
    ]
    if len(matches) != 1:
        raise ValidationError("Verification requires an unambiguous table or view")
    columns = [c.name for c in matches[0].columns]
    resolved: dict[str, str] = {}
    for name in names:
        _validate_identifier(name)
        candidates = [c for c in columns if c.casefold() == name.casefold()]
        if len(candidates) != 1 or candidates[0] in resolved.values():
            raise ValidationError("Unknown or ambiguous verification column")
        resolved[name] = candidates[0]
    return resolved


def verify_postconditions(  # noqa: PLR0912, PLR0915
    adapter: EngineAdapter,
    postconditions: list[Postcondition],
    execution_result: ExecutionResult | None = None,
    *,
    step_id: str | None = None,
) -> VerificationReport:
    """Evaluate declared postconditions against observed database state and execution result.

    Enforces D-84:
    Closed vocabulary: row_exists, row_absent, row_count_equals, column_value_equals,
    table_exists, table_absent, column_exists, index_exists, object_absent, result_shape.
    """
    if not postconditions:
        return VerificationReport(
            passed=True,
            failures=[],
            details="No postconditions declared",
            verified_count=0,
        )

    # A standalone inspection can resolve legacy model aliases. Execution and
    # resume always carry a step ID or result and require exact predicates.
    exact = step_id is not None or execution_result is not None
    failures: list[PostconditionFailure] = []
    snapshot: SchemaSnapshot | None = None
    engine = adapter.context.engine

    def get_snapshot() -> SchemaSnapshot:
        nonlocal snapshot
        if snapshot is None:
            snapshot = adapter.introspect()
        return snapshot

    for pc in postconditions:
        ptype = pc.type
        params = pc.parameters
        where_sql = ""
        binds: dict[str, Any] = {}
        if ptype in {"row_exists", "row_absent", "row_count_equals", "column_value_equals"}:
            table_name = str(
                params.get("table")
                or params.get("name")
                or params.get("target")
                or params.get("table_name")
                or ""
            ).strip()
            if table_name:
                _validate_identifier(table_name, allow_qualified=True)
            conditions = params.get("conditions", params.get("where", {}))
            try:
                if not isinstance(conditions, dict):
                    failures.append(PostconditionFailure(pc, "Expected a condition mapping"))
                    continue
                if table_name and conditions:
                    snap = get_snapshot()
                    if exact:
                        names = _exact_columns(table_name, list(conditions), snap)
                        conditions = {names[k]: v for k, v in conditions.items()}
                    else:
                        conditions = _resolve_condition_columns(table_name, conditions, snap, ptype=ptype)
                where_sql, binds = _build_where_clause(conditions, engine)
            except ValidationError as exc:
                failures.append(PostconditionFailure(pc, str(exc)))
                continue

        if ptype == "result_shape":
            if execution_result is None or execution_result.status != "ok":
                failures.append(
                    PostconditionFailure(
                        pc, "A successful execution result is required to verify its shape"
                    )
                )
                continue

            expected_cols = params.get("expected_columns", params.get("columns"))
            if expected_cols is not None and not isinstance(expected_cols, list):
                failures.append(PostconditionFailure(pc, "Expected a list of result columns"))
                continue
            if any(
                type(params[k]) is not int or params[k] < 0
                for k in ("exact_rows", "min_rows", "max_rows") if k in params
            ):
                failures.append(PostconditionFailure(pc, "Expected nonnegative integer row limits"))
                continue
            if expected_cols is not None:
                obs_lower = [c.lower() for c in execution_result.columns]
                exp_lower = [str(c).lower() for c in expected_cols]
                missing = [c for c in exp_lower if c not in obs_lower and c != "*" and not c.endswith(".*")]
                if missing:
                    failures.append(
                        PostconditionFailure(
                            pc,
                            (
                                f"Expected columns {expected_cols!r}, "
                                f"observed {execution_result.columns!r} (missing: {missing!r})"
                            ),
                        )
                    )
                    continue

            exact_rows = params.get("exact_rows")
            if execution_result.truncated and (
                exact_rows is not None or params.get("max_rows") is not None
            ):
                failures.append(PostconditionFailure(pc, "Result rows were truncated"))
                continue
            if exact_rows is not None and len(execution_result.rows) != int(exact_rows):
                failures.append(
                    PostconditionFailure(
                        pc,
                        f"Expected exact {exact_rows} rows, observed {len(execution_result.rows)}",
                    )
                )
                continue

            min_rows = params.get("min_rows")
            if min_rows is not None and len(execution_result.rows) < int(min_rows):
                failures.append(
                    PostconditionFailure(
                        pc,
                        f"Expected at least {min_rows} rows, observed {len(execution_result.rows)}",
                    )
                )
                continue

            max_rows = params.get("max_rows")
            if max_rows is not None and len(execution_result.rows) > int(max_rows):
                failures.append(
                    PostconditionFailure(
                        pc,
                        f"Expected at most {max_rows} rows, observed {len(execution_result.rows)}",
                    )
                )
                continue

        elif ptype in {"row_exists", "row_absent"}:
            table_name = str(
                params.get("table")
                or params.get("name")
                or params.get("target")
                or params.get("table_name")
                or ""
            ).strip()
            if not table_name:
                if (
                    execution_result is not None
                    and execution_result.status == "ok"
                    and execution_result.columns
                    and not conditions
                    and not execution_result.truncated
                ):
                    has_row = len(execution_result.rows) > 0
                    if ptype == "row_exists" and not has_row:
                        failures.append(PostconditionFailure(pc, "No rows returned by query"))
                    elif ptype == "row_absent" and has_row:
                        failures.append(
                            PostconditionFailure(pc, "Rows unexpectedly returned by query")
                        )
                    continue
                failures.append(
                    PostconditionFailure(pc, f"Missing table parameter for postcondition '{ptype}'")
                )
                continue
            # Only standalone legacy inspection supports parent-key aliases.
            self_fk_map: dict[str, str] = {}
            if not exact and ptype == "row_exists":
                for table in get_snapshot().tables:
                    if table.name.lower() != table_name.lower():
                        continue
                    for constraint in table.constraints:
                        if (constraint.type == "foreign_key"
                                and (constraint.referenced_table or "").lower() == table_name.lower()):
                            for local, remote in zip(constraint.columns, constraint.referenced_columns or [], strict=False):
                                self_fk_map[remote.lower()] = local

            quoted_table = _quote_identifier(table_name, engine)

            # Safe deterministic SQL: quoted identifiers and parameterized values
            query = _build_probe_query(
                "1 AS probe", quoted_table, where_sql, adapter.context.engine
            )
            res = _execute_verification_read(adapter, query, binds, step_id=step_id)
            if res.status != "ok":
                failures.append(PostconditionFailure(pc, f"Could not verify rows in {table_name}"))
                continue
            has_row = len(res.rows) > 0

            if ptype == "row_exists" and not has_row and isinstance(conditions, dict):
                # Fallback 1: Self-referencing foreign keys (e.g. jar_id aliased for predecessor_id)
                if self_fk_map:
                    alt_conds = {}
                    has_sub = False
                    for ck, cv in conditions.items():
                        ck_lower = str(ck).lower()
                        if (
                            ck_lower in self_fk_map
                            and self_fk_map[ck_lower].lower() not in [k.lower() for k in conditions]
                        ):
                            alt_conds[self_fk_map[ck_lower]] = cv
                            has_sub = True
                        else:
                            alt_conds[ck] = cv
                    if has_sub:
                        try:
                            alt_where, alt_binds = _build_where_clause(alt_conds, engine)
                            alt_query = _build_probe_query(
                                "1 AS probe", quoted_table, alt_where, adapter.context.engine
                            )
                            alt_res = _execute_verification_read(adapter, alt_query, alt_binds, step_id=step_id)
                            if alt_res.status == "ok" and len(alt_res.rows) > 0:
                                has_row = True
                        except Exception:
                            pass

            if ptype == "row_exists" and not has_row:
                failures.append(
                    PostconditionFailure(
                        pc, f"No matching row exists in {table_name} for the declared conditions",
                        observed_mismatch=True,
                    )
                )
            elif ptype == "row_absent" and has_row:
                failures.append(
                    PostconditionFailure(
                        pc, f"Row unexpectedly exists in {table_name} matching the declared conditions",
                        observed_mismatch=True,
                    )
                )

        elif ptype == "row_count_equals":
            table_name = str(
                params.get("table")
                or params.get("name")
                or params.get("target")
                or params.get("table_name")
                or ""
            ).strip()
            expected_count = params.get("expected", params.get("count", params.get("expected_count")))
            if type(expected_count) is not int or expected_count < 0:
                failures.append(
                    PostconditionFailure(pc, "Expected row count must be a nonnegative integer")
                )
                continue

            if table_name:
                quoted_table = _quote_identifier(table_name, engine)
                query = f"SELECT COUNT(*) AS row_cnt FROM {quoted_table}{where_sql};"  # noqa: S608
                res = _execute_verification_read(adapter, query, binds, step_id=step_id)
                if res.status != "ok" or not res.rows or not res.columns:
                    failures.append(PostconditionFailure(pc, f"Could not count rows in {table_name}"))
                    continue
                actual_count = int(res.rows[0][res.columns[0]])
                target = table_name
            elif (
                not conditions
                and execution_result is not None
                and execution_result.status == "ok"
                and execution_result.columns
                and not execution_result.truncated
            ):
                actual_count = len(execution_result.rows)
                target = "the result"
            else:
                failures.append(PostconditionFailure(pc, "A table or complete result is required"))
                continue

            if actual_count != expected_count:
                failures.append(
                    PostconditionFailure(
                        pc,
                        f"Expected {expected_count} rows in {target}, observed {actual_count}",
                    )
                )

        elif ptype == "column_value_equals":
            table_name = str(
                params.get("table")
                or params.get("name")
                or params.get("target")
                or params.get("table_name")
                or ""
            ).strip()
            column_name = str(params.get("column") or params.get("col") or "").strip()
            if not table_name or not column_name:
                failures.append(
                    PostconditionFailure(
                        pc, f"Missing table or column parameter for postcondition '{ptype}'"
                    )
                )
                continue
            try:
                column_name = _exact_columns(table_name, [column_name], get_snapshot())[column_name]
            except ValidationError as exc:
                failures.append(PostconditionFailure(pc, str(exc)))
                continue
            quoted_table = _quote_identifier(table_name, engine)
            _validate_identifier(column_name)
            if "expected" not in params:
                failures.append(PostconditionFailure(pc, "Expected column value is required"))
                continue
            expected_val = params.get("expected")
            quoted_column = _quote_identifier(column_name, engine)

            # Safe deterministic SQL: quoted identifiers and parameterized values
            query = _build_probe_query(
                f"{quoted_column} AS col_val", quoted_table, where_sql, engine, unique=True,
            )
            res = _execute_verification_read(adapter, query, binds, step_id=step_id)

            if res.status != "ok" or not res.rows or not res.columns:
                failures.append(
                    PostconditionFailure(
                        pc,
                        (
                            f"No row found in {table_name} matching the declared conditions "
                            f"to verify column {column_name}"
                        ),
                    )
                )
            elif len(res.rows) != 1 or res.truncated:
                failures.append(PostconditionFailure(
                    pc, "Multiple rows match the verification filter. Specify one unique row.",
                ))
            else:
                actual_val = res.rows[0][res.columns[0]]
                if actual_val != expected_val:
                    # Keep the reviewed expectation visible, never the actual database value.
                    safe = Redactor().redact({column_name: expected_val})[column_name]
                    failures.append(
                        PostconditionFailure(pc, f"Expected column {column_name} to equal {safe!r}")
                    )

        elif ptype == "table_exists":
            table_name = str(
                params.get("table")
                or params.get("name")
                or params.get("target")
                or params.get("table_name")
                or ""
            ).strip()
            if not table_name:
                failures.append(
                    PostconditionFailure(pc, f"Missing table parameter for postcondition '{ptype}'")
                )
                continue
            _validate_identifier(table_name)
            if engine == "mssql" and table_name.startswith("#"):
                q = f"SELECT OBJECT_ID('tempdb..{table_name}') AS obj_id;"
                res = _execute_verification_read(adapter, q, {}, step_id=step_id)
                exists = bool(res.status == "ok" and res.rows and res.rows[0].get("obj_id") is not None)
            else:
                snap = get_snapshot()
                exists = (
                    any(t.name.lower() == table_name.lower() for t in snap.tables)
                    or any(v.name.lower() == table_name.lower() for v in snap.views)
                    or any(s.name.lower() == table_name.lower() for s in getattr(snap, "sequences", []))
                    or any(r.name.lower() == table_name.lower() for r in getattr(snap, "routines", []))
                    or any(tr.name.lower() == table_name.lower() for tr in getattr(snap, "triggers", []))
                    or any(idx.name.lower() == table_name.lower() for t in snap.tables for idx in getattr(t, "indexes", []))
                )
                if not exists:
                    exists = _check_database_or_schema_exists(adapter, table_name, engine, step_id)
            if not exists:
                failures.append(
                    PostconditionFailure(pc, f"Table or view {table_name!r} does not exist in schema")
                )

        elif ptype == "table_absent":
            table_name = str(
                params.get("table")
                or params.get("name")
                or params.get("target")
                or params.get("table_name")
                or ""
            ).strip()
            if not table_name:
                failures.append(
                    PostconditionFailure(pc, f"Missing table parameter for postcondition '{ptype}'")
                )
                continue
            _validate_identifier(table_name)
            if engine == "mssql" and table_name.startswith("#"):
                q = f"SELECT OBJECT_ID('tempdb..{table_name}') AS obj_id;"
                res = _execute_verification_read(adapter, q, {}, step_id=step_id)
                exists = bool(res.status == "ok" and res.rows and res.rows[0].get("obj_id") is not None)
            else:
                snap = get_snapshot()
                exists = (
                    any(t.name.lower() == table_name.lower() for t in snap.tables)
                    or any(v.name.lower() == table_name.lower() for v in snap.views)
                    or any(s.name.lower() == table_name.lower() for s in getattr(snap, "sequences", []))
                    or any(r.name.lower() == table_name.lower() for r in getattr(snap, "routines", []))
                    or any(tr.name.lower() == table_name.lower() for tr in getattr(snap, "triggers", []))
                    or any(idx.name.lower() == table_name.lower() for t in snap.tables for idx in getattr(t, "indexes", []))
                )
                if not exists:
                    exists = _check_database_or_schema_exists(adapter, table_name, engine, step_id)
            if exists:
                failures.append(
                    PostconditionFailure(pc, f"Table or view {table_name!r} unexpectedly exists in schema")
                )

        elif ptype == "column_exists":
            table_name = str(
                params.get("table")
                or params.get("name")
                or params.get("target")
                or params.get("table_name")
                or ""
            ).strip()
            column_name = str(params.get("column") or params.get("col") or "").strip()
            if not table_name or not column_name:
                failures.append(
                    PostconditionFailure(
                        pc, f"Missing table or column parameter for postcondition '{ptype}'"
                    )
                )
                continue
            _validate_identifier(table_name)
            _validate_identifier(column_name)
            snap = get_snapshot()
            tbl = next((t for t in snap.tables if t.name.lower() == table_name.lower()), None) or next(
                (v for v in snap.views if v.name.lower() == table_name.lower()), None
            )
            if tbl is None:
                failures.append(
                    PostconditionFailure(
                        pc, f"Table or view {table_name!r} does not exist to check column {column_name!r}"
                    )
                )
            elif not any(c.name.lower() == column_name.lower() for c in tbl.columns):
                failures.append(
                    PostconditionFailure(
                        pc, f"Column {column_name!r} does not exist in relation {table_name!r}"
                    )
                )

        elif ptype == "index_exists":
            idx_name = str(params.get("index") or params.get("name", ""))
            target_table: str | None = (
                str(params["table"]) if params.get("table") is not None else None
            )
            _validate_identifier(idx_name)
            snap = get_snapshot()
            found = False
            for tbl in snap.tables:
                if target_table and tbl.name.lower() != target_table.lower():
                    continue
                if any(idx.name.lower() == idx_name.lower() for idx in tbl.indexes):
                    found = True
                    break
            if not found:
                failures.append(
                    PostconditionFailure(pc, f"Index {idx_name!r} does not exist in schema")
                )

        elif ptype == "object_absent":
            obj_name = str(params.get("name") or params.get("object", ""))
            obj_kind = params.get("kind")
            if obj_kind not in (None, "table", "view", "index", "trigger", "routine"):
                failures.append(PostconditionFailure(pc, "Unknown object kind"))
                continue
            _validate_identifier(obj_name)
            snap = get_snapshot()
            found = False
            if obj_kind in (None, "table") and any(
                t.name.lower() == obj_name.lower() for t in snap.tables
            ):
                found = True
            if obj_kind in (None, "view") and any(
                v.name.lower() == obj_name.lower() for v in snap.views
            ):
                found = True
            if obj_kind in (None, "index") and any(
                idx.name.lower() == obj_name.lower() for t in snap.tables for idx in t.indexes
            ):
                found = True
            if obj_kind in (None, "trigger") and any(
                trg.name.lower() == obj_name.lower() for trg in snap.triggers
            ):
                found = True
            if obj_kind in (None, "routine") and any(
                r.name.lower() == obj_name.lower() for r in snap.routines
            ):
                found = True

            if found:
                failures.append(
                    PostconditionFailure(
                        pc,
                        f"Object {obj_name!r} ({obj_kind or 'any'}) unexpectedly exists in schema",
                    )
                )

    passed = len(failures) == 0
    details = (
        f"Verified {len(postconditions)} postconditions successfully"
        if passed
        else f"Failed {len(failures)}/{len(postconditions)} postconditions: "
        + "; ".join(f.reason for f in failures)
    )

    return VerificationReport(
        passed=passed,
        failures=failures,
        details=details,
        verified_count=len(postconditions) - len(failures),
    )
