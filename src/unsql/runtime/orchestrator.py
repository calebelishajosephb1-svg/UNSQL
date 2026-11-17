"""Application turn orchestrator and lifecycle event wiring (INV-02, INV-10, D-14, D-31).

Coordinates:
- Turn lifecycle state transitions (TurnStateMachine) from RECEIVED to terminal states.
- EventBus dispatch of typed domain events at each phase transition.
- Live database grounding and schema snapshot binding (INV-05).
- Single-step planning and structured SQL proposal generation.
- Policy-enforced execution through the central ExecutionGateway.
- Comprehensive audit event emission and TurnResult aggregation.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from unsql.domain.contracts import (
    Actor,
    Plan,
    StatementProposal,
    TurnResult,
)
from unsql.domain.errors import ErrorCode, UnsqlError
from unsql.domain.ids import TurnID
from unsql.domain.redaction import Redactor
from unsql.engines.guidance import generate_connection_guidance
from unsql.events.bus import Event, EventBus
from unsql.policy.modes import ExecutionMode
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import ChatMessage, GenerationRequest, MessageRole
from unsql.runtime.cancellation import CancellationToken
from unsql.runtime.commands import CommandHandler
from unsql.runtime.dag import PlanDAG, resolve_parameter_references
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.grounding import GroundingManager, GroundingSnapshot
from unsql.runtime.plan_validator import PlanValidator
from unsql.runtime.planner import SingleStepPlanner
from unsql.runtime.repair import RepairBudgetExceededError, RepairBudgetTracker
from unsql.runtime.router import IntentRouter, RequestKind
from unsql.runtime.state_machine import (
    StepState,
    StepStateMachine,
    TurnState,
    TurnStateMachine,
)

_REPAIRABLE_READ_ERRORS = frozenset(
    {ErrorCode.ANALYSIS_UNPARSEABLE, ErrorCode.ANALYSIS_AMBIGUOUS_TARGET}
)


class SessionOrchestrator:
    """Orchestrates turn lifecycle, routing, planning, and policy-gated execution."""

    def __init__(  # noqa: PLR0913
        self,
        gateway: ExecutionGateway,
        *,
        grounding_manager: GroundingManager | None = None,
        router: IntentRouter | None = None,
        planner: SingleStepPlanner | None = None,
        plan_validator: PlanValidator | None = None,
        event_bus: EventBus | None = None,
        session_id: str = "ses_00000000000000000000000000",
        default_provider: ProviderAdapter | None = None,
        provider: ProviderAdapter | None = None,
        actor: Actor | None = None,
        command_handler: CommandHandler | None = None,
    ) -> None:
        self.gateway = gateway
        self.grounding_manager = grounding_manager or GroundingManager()
        self.router = router or IntentRouter()
        self.planner = planner or SingleStepPlanner()
        self.plan_validator = plan_validator or PlanValidator()
        self.event_bus = event_bus or gateway.event_bus
        self.session_id = session_id
        self.default_provider = default_provider or provider
        self.actor = actor or Actor(kind="system", id="system_unsql")
        self.command_handler = command_handler or CommandHandler()

    def _emit_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        turn_id: str | None = None,
        plan_id: str | None = None,
        step_id: str | None = None,
    ) -> None:
        """Publish a typed domain event onto the EventBus if configured."""
        audit = self.gateway.audit_writer
        if audit is not None and event_type in {"plan.proposed", "turn.completed"}:
            fields = ("outcome",) if event_type == "turn.completed" else ("step_count",)
            audit.append(
                event_type,
                {field: payload[field] for field in fields if field in payload},
                correlation_id=turn_id or self.session_id,
                actor=self.actor,
                turn_id=turn_id,
                plan_id=plan_id,
            )
        if self.event_bus is None:
            return
        evt = Event(
            event_type=event_type,
            payload=payload,
            correlation_id=turn_id or self.session_id,
            session_id=self.session_id,
            actor=self.actor,
            turn_id=turn_id,
            plan_id=plan_id,
            step_id=step_id,
        )
        self.event_bus.publish(evt)

    def execute_turn(  # noqa: PLR0911, PLR0912, PLR0915
        self,
        user_prompt: str,
        *,
        provider: ProviderAdapter | None = None,
        mode: ExecutionMode | None = None,
        turn_id: str | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> TurnResult:
        """Execute a complete single-step turn through the full safe lifecycle."""
        tid = turn_id or TurnID.generate().value
        start_time = time.perf_counter()
        turn_sm = TurnStateMachine(turn_id=tid, initial_state=TurnState.RECEIVED)
        redactor = Redactor()

        def planning_failure(error: UnsqlError) -> TurnResult:
            summary = redactor.scrub_string(error.message)
            turn_sm.transition_to(TurnState.TURN_FAILED, reason=summary)
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Failed",
                step_results=[],
                duration_ms=round((time.perf_counter() - start_time) * 1000.0, 2),
            )

        if cancellation_token is not None and cancellation_token.is_cancelled:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.CANCELLED, reason="Cancelled before turn start")
            summary = "Turn cancelled before start at safe boundary."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Cancelled", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Cancelled",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # 1. Routing (RECEIVED -> ROUTED)
        dialect = self.gateway.context.engine
        decision = self.router.route(user_prompt, dialect=dialect)
        self._emit_event(
            "turn.received",
            {"turn_id": tid, "user_prompt": redactor.scrub_string(decision.normalized_query)},
            turn_id=tid,
        )
        turn_sm.transition_to(TurnState.ROUTED, reason=f"Routed as {decision.kind}")
        self._emit_event(
            "turn.routed",
            {"kind": decision.kind.value, "is_sql": decision.is_sql},
            turn_id=tid,
        )

        # Handle early clarification exit
        if decision.kind == RequestKind.CLARIFICATION_NEEDED:
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Clarification needed")
            dur = (time.perf_counter() - start_time) * 1000.0
            summary = decision.clarification_question or "Please clarify your request."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Failed",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # Handle dot-commands and slash-commands (RequestKind.COMMAND) without planning or mutations
        if decision.kind == RequestKind.COMMAND:
            cmd = decision.command_name or ""
            try:
                cmd_result = self.command_handler.handle(
                    decision.normalized_query,
                    adapter=self.gateway.adapter,
                    grounding=None,
                )
                dur = (time.perf_counter() - start_time) * 1000.0
                outcome: Literal["Success", "Failed"] = (
                    "Success" if cmd_result.success else "Failed"
                )
                turn_sm.transition_to(
                    TurnState.TURN_SUCCEEDED if cmd_result.success else TurnState.TURN_FAILED,
                    reason=f"Command {cmd} completed with {outcome}",
                )
                self._emit_event(
                    "turn.completed",
                    {"turn_id": tid, "outcome": outcome, "summary": cmd_result.output},
                    turn_id=tid,
                )
                return TurnResult(
                    turn_id=tid,
                    session_id=self.session_id,
                    summary=cmd_result.output,
                    plan_id=None,
                    outcome=outcome,
                    step_results=[],
                    duration_ms=round(dur, 2),
                )
            except Exception as ex:
                dur = (time.perf_counter() - start_time) * 1000.0
                turn_sm.transition_to(TurnState.TURN_FAILED, reason=f"Command {cmd} failed: {ex}")
                err_msg = str(ex)
                self._emit_event(
                    "turn.completed",
                    {"turn_id": tid, "outcome": "Failed", "summary": err_msg},
                    turn_id=tid,
                )
                return TurnResult(
                    turn_id=tid,
                    session_id=self.session_id,
                    summary=err_msg,
                    plan_id=None,
                    outcome="Failed",
                    step_results=[],
                    duration_ms=round(dur, 2),
                )

        # Handle connection help without database execution (INV-15, D-15, D-161)
        if decision.kind == RequestKind.CONNECTION_HELP:
            turn_sm.transition_to(TurnState.TURN_SUCCEEDED, reason="Handled connection guidance")
            dur = (time.perf_counter() - start_time) * 1000.0
            ctx = self.gateway.context
            guidance = generate_connection_guidance(ctx)
            lines = [f"Recommended native client command: {guidance.command_line}"]
            if guidance.environment_variables:
                env_strs = [f"{k}={v}" for k, v in sorted(guidance.environment_variables.items())]
                lines.append(f"Environment: {', '.join(env_strs)}")
            if guidance.shell_notes:
                lines.extend(guidance.shell_notes)
            summary = "\n".join(lines)
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Success", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Success",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # Handle educational conceptual question without database execution (INV-01)
        if decision.kind == RequestKind.EDUCATIONAL:
            active_provider = provider or self.default_provider
            dur = (time.perf_counter() - start_time) * 1000.0
            if active_provider is not None:
                system_prompt = (
                    "You are an educational SQL and database tutor. Explain the user's conceptual "
                    "question clearly and concisely. Do NOT propose executable SQL statements for "
                    "this session; provide clear explanatory concepts and illustrative examples."
                )
                req = GenerationRequest(
                    messages=[
                        ChatMessage(role=MessageRole.SYSTEM, content=system_prompt),
                        ChatMessage(role=MessageRole.USER, content=user_prompt),
                    ],
                    temperature=0.2,
                    max_tokens=1000,
                )
                try:
                    resp = active_provider.generate_complete(req)
                except UnsqlError as exc:
                    return planning_failure(exc)
                summary = resp.content.strip()
            else:
                summary = f"Educational explanation for: {user_prompt}"

            turn_sm.transition_to(TurnState.TURN_SUCCEEDED, reason="Educational response generated")
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Success", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Success",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        # 2. Live Grounding (ROUTED -> GROUNDED)
        try:
            grounding = self.grounding_manager.capture(self.gateway.adapter)
        except UnsqlError as exc:
            return planning_failure(exc)
        self.gateway.set_baseline_snapshot(grounding.raw_schema)
        turn_sm.transition_to(
            TurnState.GROUNDED,
            reason=f"Fingerprint {grounding.schema_fingerprint[:8]}",
        )
        self._emit_event(
            "turn.grounded",
            {"schema_fingerprint": grounding.schema_fingerprint},
            turn_id=tid,
        )

        # 3. Plan Proposal & Execution (GROUNDED -> PLANNED -> PLAN_VALIDATED -> STEPS)
        active_provider = provider or self.default_provider
        if decision.is_sql:
            try:
                plan = self.planner.propose_plan_from_sql(
                    decision.normalized_query,
                    grounding,
                    dialect=dialect,
                )
            except UnsqlError as exc:
                return planning_failure(exc)
            step_sql_map = {plan.steps[0].step_id: decision.normalized_query}
            return self.execute_plan(
                plan,
                grounding=grounding,
                step_sql_map=step_sql_map,
                provider=active_provider,
                mode=mode,
                turn_id=tid,
                cancellation_token=cancellation_token,
            )

        if cancellation_token is not None and cancellation_token.is_cancelled:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.CANCELLED, reason="Cancelled before model call")
            summary = "Turn cancelled before model call."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Cancelled", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Cancelled",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        if active_provider is None:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Missing active provider")
            summary = (
                "An active AIProvider is required for natural language planning. "
                "Please configure an API key (e.g. set NVIDIA_API_KEY or "
                "OPENROUTER_API_KEY in your environment) "
                "or use /model to select an available provider."
            )
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "summary": summary},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=None,
                outcome="Failed",
                step_results=[],
                duration_ms=round(dur, 2),
            )
        try:
            plan = self.planner.propose_plan(
                user_prompt,
                grounding,
                active_provider,
                route=decision.kind,
            )
        except UnsqlError as exc:
            return planning_failure(exc)
        return self.execute_plan(
            plan,
            grounding=grounding,
            provider=active_provider,
            mode=mode,
            turn_id=tid,
            cancellation_token=cancellation_token,
            user_request=decision.normalized_query,
        )

    def execute_plan(  # noqa: PLR0912, PLR0913, PLR0915
        self,
        plan: Plan,
        *,
        grounding: GroundingSnapshot | None = None,
        step_sql_map: dict[str, str] | None = None,
        step_proposals: dict[str, StatementProposal] | None = None,
        provider: ProviderAdapter | None = None,
        mode: ExecutionMode | None = None,
        turn_id: str | None = None,
        cancellation_token: CancellationToken | None = None,
        user_request: str | None = None,
    ) -> TurnResult:
        """Execute a validated multi-step plan advancing through ready-step topological order."""
        tid = turn_id or TurnID.generate().value
        start_time = time.perf_counter()
        turn_sm = TurnStateMachine(turn_id=tid, initial_state=TurnState.RECEIVED)

        if cancellation_token is not None and cancellation_token.is_cancelled:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.CANCELLED, reason="Cancelled before plan execution")
            cancelled_results: list[dict[str, Any]] = [
                {
                    "step_id": s.step_id,
                    "status": "cancelled",
                    "rows_affected": 0,
                    "error": "Cancelled before start",
                }
                for s in plan.steps
            ]
            summary = f"Plan {plan.plan_id} cancelled before start."
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Cancelled", "summary": summary},
                turn_id=tid,
                plan_id=plan.plan_id,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=summary,
                plan_id=plan.plan_id,
                outcome="Cancelled",
                step_results=cancelled_results,
                duration_ms=round(dur, 2),
            )

        self._emit_event(
            "turn.received",
            {"turn_id": tid, "user_prompt": f"Execute plan {plan.plan_id}"},
            turn_id=tid,
        )

        turn_sm.transition_to(TurnState.ROUTED, reason="Plan provided directly")
        self._emit_event(
            "turn.routed",
            {"kind": "plan_execution", "is_sql": False},
            turn_id=tid,
        )

        # 1. Live Grounding (ROUTED -> GROUNDED)
        active_grounding = grounding or self.grounding_manager.capture(self.gateway._adapter)
        self.gateway.set_baseline_snapshot(active_grounding.raw_schema)
        turn_sm.transition_to(
            TurnState.GROUNDED,
            reason=f"Fingerprint {active_grounding.schema_fingerprint[:8]}",
        )
        self._emit_event(
            "turn.grounded",
            {"schema_fingerprint": active_grounding.schema_fingerprint},
            turn_id=tid,
        )

        # 2. Plan Validation (GROUNDED -> PLANNED -> PLAN_VALIDATED)
        turn_sm.transition_to(TurnState.PLANNED, reason=f"Plan {plan.plan_id}")
        self._emit_event(
            "plan.proposed",
            {"plan_id": plan.plan_id, "step_count": len(plan.steps)},
            turn_id=tid,
            plan_id=plan.plan_id,
        )

        try:
            self.plan_validator.validate(plan, active_grounding)
        except Exception as exc:
            dur = (time.perf_counter() - start_time) * 1000.0
            turn_sm.transition_to(TurnState.TURN_FAILED, reason=str(exc))
            self._emit_event(
                "turn.completed",
                {"turn_id": tid, "outcome": "Failed", "error": str(exc)},
                turn_id=tid,
            )
            return TurnResult(
                turn_id=tid,
                session_id=self.session_id,
                summary=f"Plan validation failed: {exc}",
                plan_id=plan.plan_id,
                outcome="Failed",
                step_results=[],
                duration_ms=round(dur, 2),
            )

        turn_sm.transition_to(TurnState.PLAN_VALIDATED, reason="Plan constraints validated")
        self._emit_event(
            "plan.validated",
            {"plan_id": plan.plan_id},
            turn_id=tid,
            plan_id=plan.plan_id,
        )

        # 3. Ready-Step Topological Execution Loop (PLAN_VALIDATED -> STEPS_IN_PROGRESS)
        turn_sm.transition_to(TurnState.STEPS_IN_PROGRESS, reason="Executing plan steps")
        dag = PlanDAG(plan)
        completed_ids: set[str] = set()
        failed_ids: set[str] = set()
        step_results: list[dict[str, Any]] = []
        step_results_map: dict[str, Any] = {}
        prior_step_sqls: dict[str, str] = {}
        repair_budget = RepairBudgetTracker()
        dialect = self.gateway._adapter.context.engine
        active_provider = provider or self.default_provider

        while True:
            if cancellation_token is not None and cancellation_token.is_cancelled:
                break
            ready_ids = dag.get_ready_step_ids(completed=completed_ids, failed=failed_ids)
            if not ready_ids:
                break

            for sid in ready_ids:
                if cancellation_token is not None and cancellation_token.is_cancelled:
                    break
                step = dag.step_map[sid]
                step_sm = StepStateMachine(step_id=step.step_id, initial_state=StepState.STEP_READY)
                self._emit_event(
                    "step.ready",
                    {"step_id": step.step_id},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                # Proposal & Parameter Resolution
                generated = False
                existing_src: str | None = None
                plan_context_str: str | None = None

                def record_repair(step_id: str = step.step_id) -> None:
                    if cancellation_token is not None and cancellation_token.is_cancelled:
                        raise RepairBudgetExceededError("Turn cancelled before statement repair")
                    repair_budget.record_repair_attempt(step_id)

                try:
                    if step_proposals and step.step_id in step_proposals:
                        proposal = step_proposals[step.step_id]
                        if step.consumes_prior_results:
                            resolved_params = resolve_parameter_references(
                                proposal.parameters, step_results_map
                            )
                            proposal = proposal.model_copy(update={"parameters": resolved_params})
                        proposal, analyzed = self.planner.propose_statement_from_sql(
                            proposal.sql,
                            parameters=proposal.parameters,
                            step=step,
                            grounding=active_grounding,
                            dialect=dialect,
                        )
                        prior_step_sqls[step.step_id] = proposal.sql
                    elif step_sql_map and step.step_id in step_sql_map:
                        raw_sql = step_sql_map[step.step_id]
                        proposal, analyzed = self.planner.propose_statement_from_sql(
                            raw_sql,
                            parameters=None,
                            step=step,
                            grounding=active_grounding,
                            dialect=dialect,
                        )
                        prior_step_sqls[step.step_id] = proposal.sql
                    else:
                        if active_provider is None:
                            msg = f"An active AIProvider is required for step {step.step_id}."
                            raise ValueError(msg)
                        generated = True
                        if prior_step_sqls:
                            existing_src = "\n\n".join(
                                f"-- Prior Step Statement ({psid}):\n{psql}"
                                for psid, psql in prior_step_sqls.items()
                            )
                        plan_context_str = "\n".join(plan.assumptions) if plan.assumptions else None
                        proposal, analyzed = self.planner.propose_statement(
                            step=step,
                            grounding=active_grounding,
                            provider=active_provider,
                            dialect=dialect,
                            existing_source=existing_src,
                            plan_context=plan_context_str,
                            before_repair=record_repair,
                            user_request=user_request,
                        )
                    prior_step_sqls[step.step_id] = proposal.sql
                except Exception as exc:
                    err_str = str(exc)
                    step_sm.transition_to(StepState.STEP_FAILED, reason=err_str)
                    failed_ids.add(step.step_id)
                    res_err = {
                        "step_id": step.step_id,
                        "status": "error",
                        "error": err_str,
                        "sql": None,
                    }

                    step_results.append(res_err)
                    step_results_map[step.step_id] = res_err
                    self._emit_event(
                        "step.failed",
                        {"step_id": step.step_id, "error": err_str},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    if plan.failure_policy == "stop_on_first_error":
                        break
                    continue

                step_sm.transition_to(StepState.SQL_PROPOSED)
                self._emit_event(
                    "step.sql_proposed",
                    {"sql": proposal.sql},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                step_sm.transition_to(StepState.SQL_ANALYZED)
                self._emit_event(
                    "step.sql_analyzed",
                    {"risk_class": analyzed.risk_class},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                step_sm.transition_to(StepState.POLICY_DECIDED)
                step_sm.transition_to(StepState.EXECUTING)
                self._emit_event(
                    "step.executing",
                    {"step_id": step.step_id},
                    turn_id=tid,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                )

                try:
                    while True:
                        gw_resp = self.gateway.execute(
                            proposal.sql,
                            parameters=proposal.parameters,
                            step_id=step.step_id,
                            turn_id=tid,
                            actor=self.actor,
                            plan_id=plan.plan_id,
                            purpose=step.purpose,
                            mode=mode,
                            postconditions=step.postconditions,
                            declared_write_set=step.declared_write_set,
                            require_verification=generated,
                        )
                        if (
                            not generated
                            or active_provider is None
                            or step.category != "read"
                            or gw_resp.analyzed.risk_class != "read"
                            or gw_resp.status != "error"
                            or gw_resp.error_code not in _REPAIRABLE_READ_ERRORS
                        ):
                            break
                        try:
                            record_repair()
                        except RepairBudgetExceededError:
                            break
                        proposal, analyzed = self.planner.propose_statement(
                            step,
                            active_grounding,
                            active_provider,
                            dialect,
                            existing_source=existing_src,
                            plan_context=plan_context_str,
                            native_feedback=(proposal.sql, gw_resp.error_message or "Invalid SQL"),
                            before_repair=record_repair,
                            user_request=user_request,
                        )
                        prior_step_sqls[step.step_id] = proposal.sql
                        self._emit_event(
                            "step.sql_repaired",
                            {"sql": proposal.sql, "previous_error_code": gw_resp.error_code},
                            turn_id=tid,
                            plan_id=plan.plan_id,
                            step_id=step.step_id,
                        )
                        if cancellation_token is not None and cancellation_token.is_cancelled:
                            break
                except Exception as exc:
                    err_str = str(exc)
                    failed_ids.add(step.step_id)
                    self.command_handler.error_tracker.record_error(
                        err_str,
                        sql=proposal.sql,
                    )
                    step_sm.transition_to(StepState.STEP_FAILED, reason=err_str)
                    res_err = {
                        "step_id": step.step_id,
                        "status": "error",
                        "error": err_str,
                        "sql": proposal.sql,
                        "explanation": proposal.explanation,
                    }
                    step_results.append(res_err)
                    step_results_map[step.step_id] = res_err
                    self._emit_event(
                        "step.failed",
                        {"step_id": step.step_id, "error": err_str},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    if plan.failure_policy == "stop_on_first_error":
                        break
                    continue

                if gw_resp.status == "ok":
                    completed_ids.add(step.step_id)
                    step_sm.transition_to(StepState.VERIFYING)
                    step_sm.transition_to(StepState.STEP_SUCCEEDED)
                    if gw_resp.rows is not None and gw_resp.columns:
                        seq_rows = [[r.get(c) for c in gw_resp.columns] for r in gw_resp.rows]
                        self.command_handler.paging.start_session(
                            query=proposal.sql,
                            columns=gw_resp.columns,
                            rows=seq_rows,
                        )
                    res_entry = {
                        "step_id": step.step_id,
                        "status": "ok",
                        "sql": proposal.sql,
                        "explanation": proposal.explanation,
                        "rows_affected": gw_resp.rows_affected,
                        "rows": gw_resp.rows,
                        "columns": gw_resp.columns,
                        "truncated": gw_resp.result.truncated,
                        "transaction_outcome": gw_resp.result.transaction_outcome,
                    }
                    step_results.append(res_entry)
                    step_results_map[step.step_id] = res_entry
                    self._emit_event(
                        "step.succeeded",
                        {"step_id": step.step_id, "rows_affected": gw_resp.rows_affected},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    # Refresh grounding drift baseline (D-92)
                    active_grounding = self.grounding_manager.capture(self.gateway._adapter)
                    self.gateway.set_baseline_snapshot(active_grounding.raw_schema)
                else:
                    failed_ids.add(step.step_id)
                    err_msg = (
                        (gw_resp.result.error_message if gw_resp.result else None)
                        or gw_resp.error_code
                        or "Execution failed"
                    )
                    self.command_handler.error_tracker.record_error(
                        err_msg,
                        sql=proposal.sql,
                        error_code=gw_resp.error_code,
                    )
                    step_sm.transition_to(
                        StepState.OUTCOME_UNKNOWN
                        if gw_resp.status == "outcome_unknown"
                        else StepState.STEP_FAILED,
                        reason=err_msg,
                    )
                    res_fail = {
                        "step_id": step.step_id,
                        "status": gw_resp.status,
                        "sql": proposal.sql,
                        "error": err_msg,
                        "error_code": gw_resp.error_code,
                        "transaction_outcome": gw_resp.result.transaction_outcome,
                    }
                    step_results.append(res_fail)
                    step_results_map[step.step_id] = res_fail
                    self._emit_event(
                        "step.failed",
                        {"step_id": step.step_id, "error": err_msg},
                        turn_id=tid,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                    )
                    if (
                        gw_resp.status == "outcome_unknown"
                        or plan.failure_policy == "stop_on_first_error"
                    ):
                        break

            if any(result["status"] == "outcome_unknown" for result in step_results):
                break
            if plan.failure_policy == "stop_on_first_error" and failed_ids:
                break

        # Invalidate / mark remaining unexecuted steps
        was_cancelled = cancellation_token is not None and cancellation_token.is_cancelled
        blocked_ids = dag.get_blocked_step_ids(failed_ids)
        for step in plan.steps:
            if step.step_id not in completed_ids and step.step_id not in failed_ids:
                if was_cancelled:
                    status = "cancelled"
                elif step.step_id in blocked_ids:
                    status = "blocked_by_failure"
                else:
                    status = "skipped"
                step_results.append(
                    {
                        "step_id": step.step_id,
                        "status": status,
                        "rows_affected": 0,
                        "error": f"Step was {status}",
                    }
                )

        dur = (time.perf_counter() - start_time) * 1000.0
        has_unknown = any(r.get("status") == "outcome_unknown" for r in step_results)
        if has_unknown:
            turn_sm.transition_to(
                TurnState.OUTCOME_UNKNOWN, reason="One or more steps had outcome unknown"
            )
            outcome: Literal["Success", "Partial", "Failed", "Cancelled", "Unknown"] = "Unknown"
            summary = f"Plan {plan.plan_id} ended with unknown outcome."
        elif was_cancelled:
            turn_sm.transition_to(TurnState.CANCELLED, reason="Turn was cancelled")
            outcome = "Cancelled"
            count_done = len(completed_ids)
            total_steps = len(plan.steps)
            summary = f"Plan {plan.plan_id} cancelled ({count_done}/{total_steps} steps completed)."
        elif len(completed_ids) == len(plan.steps):
            turn_sm.transition_to(TurnState.TURN_SUCCEEDED, reason="All plan steps executed")
            outcome = "Success"
            summary = f"Successfully executed plan {plan.plan_id} ({len(plan.steps)} steps)."
        elif completed_ids:
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Some steps failed")
            outcome = "Partial"
            count_done = len(completed_ids)
            total_steps = len(plan.steps)
            summary = f"Plan {plan.plan_id} partially completed ({count_done}/{total_steps} steps)."
        else:
            turn_sm.transition_to(TurnState.TURN_FAILED, reason="Plan execution failed")
            outcome = "Failed"
            first_err = next((r.get("error") for r in step_results if r.get("error")), "")
            err_suffix = f": {first_err}" if first_err else "."
            summary = f"Plan {plan.plan_id} execution failed{err_suffix}"

        self._emit_event(
            "turn.completed",
            {"turn_id": tid, "outcome": outcome, "summary": summary},
            turn_id=tid,
            plan_id=plan.plan_id,
        )

        return TurnResult(
            turn_id=tid,
            session_id=self.session_id,
            summary=summary,
            plan_id=plan.plan_id,
            outcome=outcome,
            step_results=step_results,
            duration_ms=round(dur, 2),
        )
