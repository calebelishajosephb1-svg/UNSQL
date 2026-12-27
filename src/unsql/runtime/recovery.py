"""Startup crash recovery and audit reconciliation (Packet 14.3, D-106).

Features:
- Scans local audit session logs on startup.
- Detects sessions where the final audited event was an execution intent (`exec.intent`)
  without a corresponding completion outcome (`exec.outcome`).
- In the new session, emits a `recovery.reconciled` event detailing the interrupted session,
  leaving the old audit log completely immutable and untouched.
- Enforces strict no-blind-replay invariant: never automatically replays writes
  with unknown outcomes.
- Emits explicit human-operator guidance.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from unsql.config.loader import get_default_user_data_dir
from unsql.config.local_state import write_local_json
from unsql.domain.contracts import Actor, ConnectionContext, Plan
from unsql.domain.redaction import Redactor
from unsql.events.audit import AuditReader, AuditWriter


@dataclass(frozen=True)
class ReconciliationReport:
    """Report of a session reconciled on startup."""

    interrupted_session_id: str
    unresolved_event_id: str
    unresolved_event_type: str
    unresolved_intent: dict[str, Any]
    guidance: str
    reconciled_in_session_id: str


class StartupReconciler:
    """Scans audit sessions on startup and reconciles unobserved turns per D-106."""

    def __init__(self, audit_dir: Path | str) -> None:
        self.audit_dir = Path(audit_dir)

    def scan_and_reconcile(
        self,
        new_session_writer: AuditWriter,
        actor: Actor,
    ) -> list[ReconciliationReport]:
        """Scan past audit sessions, identify interrupted intents, and log recovery.reconciled."""
        if not self.audit_dir.exists():
            return []

        reports: list[ReconciliationReport] = []
        current_session = new_session_writer.session_id

        # Scan all .jsonl session files except the currently active one
        for log_file in sorted(self.audit_dir.glob("*.jsonl")):
            session_id = log_file.stem
            if session_id == current_session or session_id.startswith("_"):
                continue

            reader = AuditReader(session_id=session_id, base_dir=self.audit_dir)
            events = reader.read_all()
            if not events:
                continue

            last_event = events[-1]
            # Check if session ended on an intent without an outcome
            if last_event.event_type == "exec.intent":
                guidance_msg = (
                    f"Session {session_id} terminated unexpectedly after intent "
                    f"'{last_event.event_id}' without an observed outcome. "
                    "Per D-106 and INV-04, no automatic write replay was performed. "
                    "Operator must inspect target database state manually."
                )

                # Record recovery.reconciled in the NEW session log
                new_session_writer.append(
                    event_type="recovery.reconciled",
                    payload={
                        "interrupted_session_id": session_id,
                        "unresolved_event_id": last_event.event_id,
                        "unresolved_intent": last_event.payload,
                        "guidance": guidance_msg,
                        "reconciled_in_session_id": current_session,
                    },
                    correlation_id=last_event.correlation_id,
                    actor=actor,
                )

                reports.append(
                    ReconciliationReport(
                        interrupted_session_id=session_id,
                        unresolved_event_id=last_event.event_id,
                        unresolved_event_type=last_event.event_type,
                        unresolved_intent=last_event.payload,
                        guidance=guidance_msg,
                        reconciled_in_session_id=current_session,
                    )
                )

        return reports


def workflow_scope(context: ConnectionContext) -> str:
    """Allow file recovery on the same database. A server name alone is not an identity."""
    identity = context.connection_id
    if (
        context.engine in {"sqlite", "duckdb"}
        and context.database_name not in ("", ":memory:")
        and not context.database_name.startswith("file:")
    ):
        db = Path(context.database_name).resolve()
        try:
            meta = db.stat()
        except OSError:
            pass
        else:
            if db.is_file() and meta.st_ino:
                identity = f"{db}:{meta.st_dev}:{meta.st_ino}"
    fields = [
        context.engine, identity, context.schema_name, context.role_name,
        context.read_only, context.policy_set_id,
    ]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def write_active_workflow(
    *,
    plan: Plan,
    step_results: list[dict[str, Any]],
    outcome: str,
    user_request: str | None = None,
    engine: str | None = None,
    target_scope: str,
    connection_id: str | None = None,
    step_sql_map: dict[str, str] | None = None,
    data_dir: Path | str | None = None,
) -> Path:
    """Persist durable active workflow state for crash/timeout recovery across restarts."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    wf_dir = base_dir / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    redactor = Redactor()
    safe_plan = redactor.redact(plan.model_dump(mode="json"))
    # A validated SHA-256 field is public schema metadata, not a credential.
    safe_plan["schema_fingerprint"] = plan.schema_fingerprint
    payload = {
        "updated_at": datetime.now(UTC).isoformat(),
        "user_request": redactor.scrub_string(user_request or ""),
        "engine": engine or "",
        "target_scope": target_scope,
        "connection_id": connection_id or "",
        "outcome": outcome,
        "plan": safe_plan,
        "step_sql_map": {k: redactor.scrub_string(v) for k, v in (step_sql_map or {}).items()},
        "step_results": redactor.redact(step_results),
    }
    wf_path = wf_dir / "active_workflow.json"
    write_local_json(wf_path, payload)
    return wf_path


def load_active_workflow(data_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Load persisted active workflow state if present and valid."""
    base_dir = Path(data_dir) if data_dir is not None else get_default_user_data_dir()
    wf_path = base_dir / "workflows" / "active_workflow.json"
    if not wf_path.is_file():
        return None
    try:
        data = json.loads(wf_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "plan" in data:
            return data
    except Exception:
        pass
    return None
