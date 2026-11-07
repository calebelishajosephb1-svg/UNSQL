"""Deterministic risk classification, policy rules, and approval broker (Rank 3)."""

from __future__ import annotations

from unsql.policy.batching import (
    MAX_BATCH_SIZE,
    ApprovalBatcher,
    BatchApprovalError,
    BatchApprovalRequest,
    BatchApprovalResponse,
)
from unsql.policy.broker import (
    ApprovalBroker,
    ApprovalBrokerProtocol,
    ApprovalRecord,
    ApprovalRequest,
    ApprovalResponse,
    HeadlessDenyApprovalBroker,
    InjectableApprovalBroker,
    TrustedSessionManager,
)
from unsql.policy.classifier import RiskAssessment, classify_statement_risk
from unsql.policy.evaluator import EvaluationContext, PolicyRule, evaluate_policy
from unsql.policy.modes import ExecutionMode, evaluate_mode_policy
from unsql.policy.trust_function import PinnedFunction, TrustFunctionManager

__all__ = [
    "MAX_BATCH_SIZE",
    "ApprovalBatcher",
    "ApprovalBroker",
    "ApprovalBrokerProtocol",
    "ApprovalRecord",
    "ApprovalRequest",
    "ApprovalResponse",
    "BatchApprovalError",
    "BatchApprovalRequest",
    "BatchApprovalResponse",
    "EvaluationContext",
    "ExecutionMode",
    "HeadlessDenyApprovalBroker",
    "InjectableApprovalBroker",
    "PinnedFunction",
    "PolicyRule",
    "RiskAssessment",
    "TrustFunctionManager",
    "TrustedSessionManager",
    "classify_statement_risk",
    "evaluate_mode_policy",
    "evaluate_policy",
]
