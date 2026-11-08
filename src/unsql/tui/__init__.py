"""Thin event-driven terminal user interface client (Rank 7)."""

from __future__ import annotations

from unsql.tui.bridge import SessionBridge, TuiApprovalBroker
from unsql.tui.cards import OutcomeCard, PlanCard, SourceDiffCard
from unsql.tui.connection_modal import ConnectionInfoModal, ModelPickerModal
from unsql.tui.messages import (
    ApprovalRequestedMessage,
    CommandCompletedMessage,
    StatementExecutedMessage,
    StatusChangedMessage,
    TurnCancelledMessage,
    TurnCompletedMessage,
    TurnFailedMessage,
    TurnStartedMessage,
)
from unsql.tui.modal import ApprovalModal
from unsql.tui.screenshot import save_test_screenshot
from unsql.tui.spike import ConfirmationModal, SpikeApp
from unsql.tui.table import QueryResultTable

__all__ = [
    "ApprovalModal",
    "ApprovalRequestedMessage",
    "CommandCompletedMessage",
    "ConfirmationModal",
    "ConnectionInfoModal",
    "ModelPickerModal",
    "OutcomeCard",
    "PlanCard",
    "QueryResultTable",
    "SessionBridge",
    "SourceDiffCard",
    "SpikeApp",
    "StatementExecutedMessage",
    "StatusChangedMessage",
    "TuiApprovalBroker",
    "TurnCancelledMessage",
    "TurnCompletedMessage",
    "TurnFailedMessage",
    "TurnStartedMessage",
    "save_test_screenshot",
]
