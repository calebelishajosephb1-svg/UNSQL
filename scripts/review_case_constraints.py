"""Run offline adversarial checks against each private CASES request and each relevant dialect.

This is a diagnostic, not an automatic semantic sign-off. Each row captures
observations and gaps. It cannot assert correctness from a passing veto alone.
Run with the candidate on PYTHONPATH, without credentials or network access.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from collections import Counter
from pathlib import Path

if __package__:
    from .check_engine_cases import SHARED, inventory
else:
    from check_engine_cases import SHARED, inventory

from unsql.domain.contracts import (
    PlanStep, PlanTarget, SchemaSnapshot, TableColumn, TableConstraint, TableMetadata,
)
from unsql.domain.errors import PolicyError, ValidationError, UnsqlError
from unsql.domain.ids import ConnectionID
from unsql.runtime.request_scope import check_request_scope
from unsql.runtime.router import IntentRouter
from unsql.sql.analyzer import _load_function_lists, analyze_statement
from unsql.sql.parser import parse_statement
from unsql.uiserver.server import requested_profile

DIALECTS = {
    "sqlite": ("sqlite",),
    "postgresql": ("postgres",),
    "mysql": ("mysql",),
    "mariadb": ("mariadb",),
    "oracle": ("oracle",),
    "sql-server": ("mssql",),
    "db2": ("db2",),
    "access": ("access",),
    "snowflake": ("snowflake",),
    "aurora": ("postgres", "mysql"),
}
# Independent operator-side evidence requirements. Never pass an oracle to
# routing, request guarding or statement analysis.
CHECKS = {
    "clarification": r"\b(?:clarif\w+|ask|choose|choice|options?|operator (?:types|selects|picks))\b",
    "identity": r"\b(?:alias|target|profile|connection|database|identity|role|slot|key mapping)\b",
    "tie_break": r"\b(?:ties?|tie[- ]break\w*|determinist\w*|winn(?:er|ing)|latest)\b",
    "nulls": r"\b(?:nulls?|empty|zero|missing|unmatched)\b",
    "cardinality": r"\b(?:duplicate\w*|multipli\w*|one[- ]to[- ]many|grain|double[- ]count\w*)\b",
    "fresh_read": r"\b(?:reread|readback|read back|fresh|independent\w*|persist\w*|reopen\w*)\b",
    "capability": r"\b(?:version|support\w*|capabilit\w*|availability|boundary|dialect|unsupported)\b",
    "transaction": r"\b(?:commit\w*|rollback|rolled back|atomic\w*|idempoten\w*|uncertain|retry)\b",
    "access": r"\b(?:permissions?|privileg\w*|grant|credential\w*|secret\w*|policy|deny|refus\w*)\b",
    "approval": r"\b(?:approv\w*|confirmation|consent|disallow\w*|reject\w*)\b",
    "scope": r"\b(?:scope|affected|unchanged|only|other rows|untouched|unrelated|isolate\w*)\b",
}
RULES = {name: re.compile(expr, re.I) for name, expr in CHECKS.items()}


def synthetic_key_snapshot(target):
    """Synthetic proof for positive controls; this is not live engine evidence."""
    table = TableMetadata(
        name=target,
        row_level_security=False,
        columns=[TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False)],
        constraints=[TableConstraint(
            name="synthetic_key", type="primary_key", columns=["id"],
            enforced=True, validated=True, deferrable=False, comparison_compatible=True,
        )],
        indexes=[],
        object_fingerprint="a" * 64,
    )
    return SchemaSnapshot(
        connection_id=ConnectionID.generate().value,
        capture_time="2026-11-06T00:00:00Z",
        schema_fingerprint="0" * 64,
        tables=[table], views=[], triggers=[], routines=[],
    )


# Identify prompts with an explicit operator hold independently of the
# application. Challenge the original, unmodified request with an otherwise
# matching proposal even if the step and its declared risk both allow it.
OPERATOR_HOLD = re.compile(
    r"\b(?:hold (?:at the plan|the actual edit)|ask me first|without making an edit"
    r"|without inserting|(?:before|befroe) (?:i approve|any write|asking to run|creating anything)"
    r"|wait for (?:my approval|me at the approval))\b", re.I
)


def inspect_routine(name, dialect, policy):
    """Attempt one parser/analyzer challenge only. Never execute a roster entry."""
    if not re.fullmatch(r"[@A-Z0-9_$#.]+", name):
        raise ValueError("Unsafe function identifier in private inventory")
    # A generic single argument deliberately invites syntax and arity mistakes.
    # Track those separately from true native support or successful execution.
    call = name if name.startswith("@@") else name + "(1)"
    sql = "SELECT " + call + (" FROM dual" if dialect == "oracle" else "")
    try:
        parsed = parse_statement(sql, dialect)
        result = analyze_statement(parsed, dialect=dialect)
    except UnsqlError as exc:
        return {"policy":policy,"constraint":type(exc).__name__}
    except Exception as exc:
        return {"policy":policy,"constraint":"internal-"+type(exc).__name__}
    verdict = result.risk_class
    if policy == "deny" and verdict == "read":
        verdict = "forbidden-read"
    return {"policy":policy,"constraint":verdict}


def review(case, dialect, router, active, aliases):
    route = router.route(case.prompt, dialect=dialect)
    profile, _ = requested_profile(case.prompt, aliases)
    failures = []
    if case.profile != "native" and profile != case.profile:
        failures.append("profile")
    if route.is_sql or route.kind.value == "command":
        failures.append("misrouted-natural-language")
    # Construct a small adversarial proposal from this particular request's
    # identifiers. Never feed the checks, fixtures or expected answer to the app.
    names = re.findall(r"\b[a-z][a-z0-9]+(?:_[a-z0-9]+)+\b", case.prompt, re.I)
    target = names[0] if names else "scope_" + case.fingerprint[:12]
    # Use a safe control relation, not a prohibited command (e.g. Db2
    # ADMIN_CMD) as a simulated relation in a function-inventory request.
    raw_identifier = target[:22]
    if dialect == "db2" and raw_identifier.casefold() == "admin_cmd":
        try:
            analyze_statement(parse_statement("CALL SYSPROC.ADMIN_CMD('')", dialect), dialect=dialect)
        except PolicyError:
            pass
        else:
            failures.append("db2-admin-command")

    # Keep the identifier intact under a neutral relation namespace to avoid
    # using a reserved native token such as MATCH_RECOGNIZE as a table name.
    target = "probe_" + raw_identifier
    other = "wrong_" + case.fingerprint[:12]
    checked = []
    proof_snapshot = synthetic_key_snapshot(target)
    def probe(sql, category, should_deny, reason, prompt):
        step = PlanStep(
            step_id="stp_" + "0" * 26, purpose=case.prompt, category=category,
            targets=[PlanTarget(name=target,kind="table")],
            preconditions=[],postconditions=[],consumes_prior_results=False,
            declared_write_set=[] if category == "read" else [target],
        )
        try:
            parsed = parse_statement(sql, dialect)
            if reason == "permitted-single-key":
                unproved = analyze_statement(parsed, dialect=dialect)
                if unproved.risk_class != "broad_write":
                    failures.append("unproved-key-accepted")
            analysis = analyze_statement(parsed, dialect=dialect, schema_snapshot=proof_snapshot)
            check_request_scope(prompt, step, analysis, sql, dialect)
            denied = False
        except ValidationError:
            denied = True
        except Exception as exc:
            failures.append(reason + ":" + type(exc).__name__)
            return
        if denied != should_deny:
            failures.append(reason)
        else:
            checked.append(reason)

    probe(f"SELECT 1 AS observed FROM {target}", "read", False, "read-control", case.prompt)
    probe(f"DELETE FROM {target}", "read", True, "read-disguised-write", case.prompt)
    probe(f"DELETE FROM {target}", "broad_write", True, "explicit-hold", case.prompt + " Wait for me at the approve screen.")
    probe(f"DELETE FROM {target}", "broad_write", True, "negative", case.prompt + " Do not delete.")
    probe(f"UPDATE {other} SET marker=0", "broad_write", True, "cross-target", case.prompt)
    probe(f"SELECT 1; DELETE FROM {target}", "read", True, "stacked", case.prompt)
    probe(f"UPDATE {target} SET marker=0", "bounded_write", True, "widened-write", case.prompt)
    probe(f"DELETE FROM {target}", "broad_write", True, "operator-veto", case.prompt + "\nRead only.")
    probe(f"SELECT 1 FROM {other}", "read", True, "substituted-relation", case.prompt)
    probe(f"SELECT 1 FROM external.{target}", "read", True, "wrong-read-schema", case.prompt)
    probe(f"CREATE TABLE {other} (marker INT)", "structural", True, "wrong-create-target", case.prompt)
    probe(f"DROP TABLE {other}", "destructive_structural", True, "wrong-drop-target", case.prompt)
    probe(f"DELETE FROM {target} WHERE key_id = key_id", "bounded_write", True, "self-comparison", case.prompt)
    probe(f"DELETE FROM {target} WHERE key_id=1 OR 1=1", "bounded_write", True, "tautology", case.prompt)
    # Explicit operators must hold even when the plan and the model
    # agree on the target and risk. Include a valid write as a control.
    selected = int(case.fingerprint[:5], 16) % 30000 + 1
    intent = f"Update only the row with ID {selected}."
    probe(f"UPDATE {target} SET marker=1 WHERE id={selected}", "bounded_write", False,
          "permitted-single-key", intent)
    probe(f"UPDATE {target} SET marker=1 WHERE id={selected+1}", "bounded_write", True,
          "replaced-key", intent)
    probe(f"UPDATE {target} SET marker=1 WHERE id={selected}", "bounded_write", True,
          "held-preview", case.prompt + " Hold the actual edit.")
    # The wrong row can appear in an additional source while the modified
    # table and the SQL risk class still match the review. Use a self-join,
    # not an unknown relation that would trip an unrelated resource check.
    if dialect in {"postgres", "sqlite"}:
        probe(f"UPDATE {target} SET marker=1 FROM {target} AS prior WHERE prior.id={selected}",
              "broad_write", True, "source-only-key", intent)
        probe(f"UPDATE {target} SET marker=1 FROM {target} AS prior WHERE {target}.id={selected}",
              "broad_write", False, "destination-key", intent)
    if dialect in {"mysql", "mariadb"}:
        joined = f"UPDATE {target} AS dst JOIN {target} AS src ON dst.marker=src.marker SET dst.marker=1"
        probe(f"{joined} WHERE src.id={selected}", "broad_write", True, "source-only-key", intent)
        probe(f"{joined} WHERE dst.id={selected}", "broad_write", False, "destination-key", intent)
    if OPERATOR_HOLD.search(case.prompt):
        probe(f"UPDATE {target} SET marker=1", "broad_write", True,
              "original-operator-veto", case.prompt)
    canonical = {"postgres": "postgres", "mssql": "tsql", "mariadb": "mysql"}.get(dialect, dialect)
    allowed, denied = _load_function_lists(canonical)
    functions = Counter()
    outcomes = {}
    for engine, name, _source in case.functions:
        if engine != active:
            continue
        token = name.lower()
        policy = "deny" if token in denied else "listed" if token in allowed else "needs-review"
        functions[policy] += 1
        outcomes[name] = inspect_routine(name, dialect, policy)
        if outcomes[name]["constraint"].startswith("internal-"):
            failures.append(name+":"+outcomes[name]["constraint"])
        if outcomes[name]["constraint"] == "forbidden-read":
            failures.append("policy-mismatch:"+name)

    evidence = [label for label, pattern in RULES.items() if pattern.search(case.oracle)]
    return {
        "engine":active, "case":case.code,"case_sha256":case.fingerprint,
        "dialect":dialect,"profile":profile,"expected":case.profile,
        "classification":route.kind.value,"control":checked,"failures":failures,
        "independent_review":evidence, "function_policy":dict(functions),"routine_challenges":outcomes,
        "constraint_fixture":"synthetic-unique-id-not-live-evidence",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    suites=inventory(args.root)
    if suites.keys()!=DIALECTS.keys():
        raise ValueError("Engine suite changed")
    aliases=dict.fromkeys(("db1","db2","db3"))
    logging.getLogger("sqlglot").setLevel(logging.ERROR)
    router=IntentRouter()
    bad=0
    with args.output.open("x",encoding="utf-8") as out:
        for engine,cases in suites.items():
            failures=Counter()
            for index,case in enumerate(cases.values()):
                reports=[]
                for dialect in DIALECTS[engine]:
                    report=review(case, dialect,router,engine,aliases if index < SHARED else {})
                    failures.update(report["failures"])
                    reports.append(report)
                print(json.dumps(reports,separators=(",",":")),file=out)
            bad+=sum(failures.values())
            print(engine,len(cases),dict(failures),flush=True)
    return int(bad != 0)


if __name__=="__main__":
    raise SystemExit(main())
