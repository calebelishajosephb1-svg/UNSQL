"""Deterministic risk classification per PROMPT.md §7, D-78, D-80, and D-121.

Evaluates analyzed statement properties, schema snapshots, and key proofs
into standardized RiskClass and approval requirements.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from unsql.domain.contracts import AnalyzedStatement, RiskClass, SchemaSnapshot


@dataclass(frozen=True)
class RiskAssessment:
    """Deterministic risk classification and confirmation requirements."""

    risk_class: RiskClass
    is_bounded: bool
    requires_typed_confirmation: bool
    reasons: list[str] = field(default_factory=list)
    scope_evidence: dict[str, Any] | None = None


def classify_statement_risk(
    analyzed: AnalyzedStatement,
    schema_snapshot: SchemaSnapshot | None = None,
) -> RiskAssessment:
    """Deterministically classify the risk of an AnalyzedStatement.

    Enforces PROMPT.md §7, D-78, D-80, D-121, and INV-06:
    - Programmable classes stay 'unknown' until Phase 17.
    - Destructive structural and privileged operations require typed confirmation (D-82).
    - Introspected triggers on write targets escalate bounded writes to broad writes (D-121).
    """
    reasons: list[str] = list(analyzed.validation_findings)
    risk_class = analyzed.risk_class
    scope_evidence = analyzed.scope_evidence

    # Phase 3 constraint (ROADMAP 3.4): Programmable classes stay unknown until Phase 17
    if risk_class in ("programmable_definition", "programmable_execution"):
        risk_class = "unknown"
        reasons.append("Programmable definitions and executions are denied until Phase 17")

    # D-121: Verify write targets against snapshot triggers
    if schema_snapshot is not None and risk_class == "bounded_write":
        for target in analyzed.write_resources:
            triggers = [
                tr for tr in schema_snapshot.triggers if tr.table_name.lower() == target.lower()
            ]
            if triggers:
                risk_class = "broad_write"
                tr_names = ", ".join(t.name for t in triggers)
                msg = (
                    f"Target table '{target}' has introspected triggers ({tr_names}): "
                    "unverified write-set (D-121)"
                )
                reasons.append(msg)
                scope_evidence = None
                break

    is_bounded = risk_class == "bounded_write"

    # D-82: Typed confirmation requirements
    requires_typed = risk_class in ("destructive_structural", "privileged")

    return RiskAssessment(
        risk_class=risk_class,
        is_bounded=is_bounded,
        requires_typed_confirmation=requires_typed,
        reasons=reasons,
        scope_evidence=scope_evidence,
    )
