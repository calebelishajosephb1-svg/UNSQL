"""Execution gateway, transaction lifecycle, state machine, and verification (Rank 5)."""

from __future__ import annotations

from unsql.runtime.gateway import ExecutionGateway, ExecutionGatewayResponse
from unsql.runtime.grounding import GroundingManager, GroundingSnapshot
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.planner import (
    RawStatementProposalPayload,
    SingleStepPlanner,
    SingleStepPlanProposal,
)
from unsql.runtime.router import IntentRouter, RequestKind, RoutingDecision
from unsql.runtime.state_machine import (
    STEP_TERMINAL_STATES,
    STEP_TRANSITIONS,
    TURN_TERMINAL_STATES,
    TURN_TRANSITIONS,
    IllegalStateTransitionError,
    StepState,
    StepStateMachine,
    TurnState,
    TurnStateMachine,
    aggregate_turn_outcome,
)
from unsql.runtime.verifier import (
    PostconditionFailure,
    VerificationReport,
    verify_postconditions,
)

__all__ = [
    "STEP_TERMINAL_STATES",
    "STEP_TRANSITIONS",
    "TURN_TERMINAL_STATES",
    "TURN_TRANSITIONS",
    "ExecutionGateway",
    "ExecutionGatewayResponse",
    "GroundingManager",
    "GroundingSnapshot",
    "IllegalStateTransitionError",
    "IntentRouter",
    "PostconditionFailure",
    "RawStatementProposalPayload",
    "RequestKind",
    "RoutingDecision",
    "SessionOrchestrator",
    "SingleStepPlanProposal",
    "SingleStepPlanner",
    "StepState",
    "StepStateMachine",
    "TurnState",
    "TurnStateMachine",
    "VerificationReport",
    "aggregate_turn_outcome",
    "verify_postconditions",
]
