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

from unsql.domain.contracts import (
    ExecutionResult,
    Postcondition,
    SchemaSnapshot,
)
from unsql.domain.errors import ErrorCode, ValidationError
from unsql.domain.ids import StepID
from unsql.domain.tickets import mint_execution_ticket
from unsql.engines.base import EngineAdapter
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$")


def _validate_identifier(name: str, *, allow_qualified: bool = False) -> str:
    """Validate that a string is a safe SQL identifier; fail closed otherwise."""
    pattern = _QUALIFIED_IDENTIFIER_PATTERN if allow_qualified else _IDENTIFIER_PATTERN
    if not pattern.match(name):
        raise ValidationError(
            message=f"Invalid or unsafe SQL identifier: {name!r}",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
            details={"identifier": name},
        )
    return name


def _quote_identifier(name: str) -> str:
    """Safely quote a SQL identifier, preserving schema qualification."""
    _validate_identifier(name, allow_qualified=True)
    if "." in name:
        parts = name.split(".", 1)
        return f'"{parts[0]}"."{parts[1]}"'
    return f'"{name}"'


@dataclass(frozen=True)
class PostconditionFailure:
    """Represents a failed postcondition evaluation."""

    postcondition: Postcondition
    reason: str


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


def _build_where_clause(conditions: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Build a deterministic parameterized WHERE clause and parameter dictionary."""
    if not conditions:
        return "", {}

    where_parts: list[str] = []
    bind_params: dict[str, Any] = {}

    for idx, (col_name, val) in enumerate(sorted(conditions.items())):
        _validate_identifier(col_name)
        quoted_col = f'"{col_name}"'
        if val is None:
            where_parts.append(f"{quoted_col} IS NULL")
        else:
            param_key = f"v_{idx}"
            where_parts.append(f"{quoted_col} = :{param_key}")
            bind_params[param_key] = val

    return " WHERE " + " AND ".join(where_parts), bind_params


def _execute_verification_read(
    adapter: EngineAdapter,
    sql: str,
    parameters: dict[str, Any],
    step_id: str | None = None,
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
    )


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

    failures: list[PostconditionFailure] = []
    snapshot: SchemaSnapshot | None = None

    def get_snapshot() -> SchemaSnapshot:
        nonlocal snapshot
        if snapshot is None:
            snapshot = adapter.introspect()
        return snapshot

    for pc in postconditions:
        ptype = pc.type
        params = pc.parameters

        if ptype == "result_shape":
            if execution_result is None:
                failures.append(
                    PostconditionFailure(
                        pc, "ExecutionResult required to verify result_shape postcondition"
                    )
                )
                continue

            expected_cols = params.get("expected_columns")
            if expected_cols is not None and execution_result.columns != list(expected_cols):
                failures.append(
                    PostconditionFailure(
                        pc,
                        (
                            f"Expected columns {expected_cols!r}, "
                            f"observed {execution_result.columns!r}"
                        ),
                    )
                )
                continue

            exact_rows = params.get("exact_rows")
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
            table_name = str(params.get("table", ""))
            quoted_table = _quote_identifier(table_name)
            conditions = params.get("conditions") or params.get("where") or {}
            where_sql, binds = _build_where_clause(conditions)

            # Safe deterministic SQL: quoted identifiers and parameterized values
            query = f"SELECT 1 AS probe FROM {quoted_table}{where_sql} LIMIT 1;"  # noqa: S608
            res = _execute_verification_read(adapter, query, binds, step_id=step_id)
            has_row = len(res.rows) > 0

            if ptype == "row_exists" and not has_row:
                failures.append(
                    PostconditionFailure(
                        pc, f"No matching row exists in {table_name} matching {conditions}"
                    )
                )
            elif ptype == "row_absent" and has_row:
                failures.append(
                    PostconditionFailure(
                        pc, f"Row unexpectedly exists in {table_name} matching {conditions}"
                    )
                )

        elif ptype == "row_count_equals":
            table_name = str(params.get("table", ""))
            quoted_table = _quote_identifier(table_name)
            expected_count = int(params.get("expected", 0))
            conditions = params.get("conditions") or params.get("where") or {}
            where_sql, binds = _build_where_clause(conditions)

            # Safe deterministic SQL: quoted identifiers and parameterized values
            query = f"SELECT COUNT(*) AS row_cnt FROM {quoted_table}{where_sql};"  # noqa: S608
            res = _execute_verification_read(adapter, query, binds, step_id=step_id)
            actual_count = int(res.rows[0]["row_cnt"]) if res.rows else 0

            if actual_count != expected_count:
                failures.append(
                    PostconditionFailure(
                        pc,
                        f"Expected {expected_count} rows in {table_name}, observed {actual_count}",
                    )
                )

        elif ptype == "column_value_equals":
            table_name = str(params.get("table", ""))
            column_name = str(params.get("column", ""))
            expected_val = params.get("expected")
            quoted_table = _quote_identifier(table_name)
            _validate_identifier(column_name)
            quoted_column = f'"{column_name}"'

            conditions = params.get("conditions") or params.get("where") or {}
            where_sql, binds = _build_where_clause(conditions)

            # Safe deterministic SQL: quoted identifiers and parameterized values
            query = f"SELECT {quoted_column} AS col_val FROM {quoted_table}{where_sql} LIMIT 1;"  # noqa: S608
            res = _execute_verification_read(adapter, query, binds, step_id=step_id)

            if not res.rows:
                failures.append(
                    PostconditionFailure(
                        pc,
                        (
                            f"No row found in {table_name} matching {conditions} "
                            f"to verify column {column_name}"
                        ),
                    )
                )
            else:
                actual_val = res.rows[0]["col_val"]
                if actual_val != expected_val:
                    failures.append(
                        PostconditionFailure(
                            pc,
                            (
                                f"Expected column {column_name} to equal {expected_val!r}, "
                                f"observed {actual_val!r}"
                            ),
                        )
                    )

        elif ptype == "table_exists":
            table_name = str(params.get("table") or params.get("name", ""))
            _validate_identifier(table_name)
            snap = get_snapshot()
            exists = any(t.name.lower() == table_name.lower() for t in snap.tables)
            if not exists:
                failures.append(
                    PostconditionFailure(pc, f"Table {table_name!r} does not exist in schema")
                )

        elif ptype == "table_absent":
            table_name = str(params.get("table") or params.get("name", ""))
            _validate_identifier(table_name)
            snap = get_snapshot()
            exists = any(t.name.lower() == table_name.lower() for t in snap.tables)
            if exists:
                failures.append(
                    PostconditionFailure(pc, f"Table {table_name!r} unexpectedly exists in schema")
                )

        elif ptype == "column_exists":
            table_name = str(params.get("table", ""))
            column_name = str(params.get("column", ""))
            _validate_identifier(table_name)
            _validate_identifier(column_name)
            snap = get_snapshot()
            tbl = next((t for t in snap.tables if t.name.lower() == table_name.lower()), None)
            if tbl is None:
                failures.append(
                    PostconditionFailure(
                        pc, f"Table {table_name!r} does not exist to check column {column_name!r}"
                    )
                )
            elif not any(c.name.lower() == column_name.lower() for c in tbl.columns):
                failures.append(
                    PostconditionFailure(
                        pc, f"Column {column_name!r} does not exist in table {table_name!r}"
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
        verified_count=len(postconditions),
    )
