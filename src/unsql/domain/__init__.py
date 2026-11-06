"""Domain contracts, IDs, error hierarchies, and result types (Rank 0)."""

from __future__ import annotations

from unsql.domain.errors import (
    AnalysisError,
    EngineError,
    ErrorCode,
    InternalError,
    PolicyError,
    ProviderError,
    UnsqlError,
    ValidationError,
)
from unsql.domain.ids import (
    ApprovalID,
    ConnectionID,
    EventID,
    IDType,
    PlanID,
    SessionID,
    StatementID,
    StepID,
    TurnID,
    crockford_decode,
    crockford_encode,
    generate_id,
    parse_id,
)
from unsql.domain.results import ExecutionOutcome, Failure, Result, Success

__all__ = [
    "AnalysisError",
    "ApprovalID",
    "ConnectionID",
    "EngineError",
    "ErrorCode",
    "EventID",
    "ExecutionOutcome",
    "Failure",
    "IDType",
    "InternalError",
    "PlanID",
    "PolicyError",
    "ProviderError",
    "Result",
    "SessionID",
    "StatementID",
    "StepID",
    "Success",
    "TurnID",
    "UnsqlError",
    "ValidationError",
    "crockford_decode",
    "crockford_encode",
    "generate_id",
    "parse_id",
]
