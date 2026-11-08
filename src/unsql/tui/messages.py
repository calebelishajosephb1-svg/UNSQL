"""Typed Textual messages for UI event propagation (D-100)."""

from __future__ import annotations

import queue
from typing import TYPE_CHECKING

from textual.message import Message

if TYPE_CHECKING:
    from unsql.domain.contracts import TurnResult
    from unsql.policy.broker import ApprovalRequest, ApprovalResponse
    from unsql.runtime.commands import CommandResult
    from unsql.runtime.gateway import ExecutionGatewayResponse
    from unsql.workflow.modes import TwoAxisStatus


class TurnStartedMessage(Message):
    """Fired when an AI conversation turn begins."""

    def __init__(self, user_prompt: str) -> None:
        super().__init__()
        self.user_prompt = user_prompt


class TurnCompletedMessage(Message):
    """Fired when an AI conversation turn completes successfully."""

    def __init__(self, result: TurnResult) -> None:
        super().__init__()
        self.result = result


class TurnFailedMessage(Message):
    """Fired when an AI conversation turn encounters an error."""

    def __init__(self, error_message: str) -> None:
        super().__init__()
        self.error_message = error_message


class TurnCancelledMessage(Message):
    """Fired when an active turn is cancelled by the operator."""


class CommandCompletedMessage(Message):
    """Fired when a slash or dot command completes."""

    def __init__(self, result: CommandResult) -> None:
        super().__init__()
        self.result = result


class StatementExecutedMessage(Message):
    """Fired when a direct SQL statement completes."""

    def __init__(self, response: ExecutionGatewayResponse) -> None:
        super().__init__()
        self.response = response


class ApprovalRequestedMessage(Message):
    """Fired when the execution gateway requires human confirmation."""

    def __init__(
        self,
        request: ApprovalRequest,
        response_queue: queue.Queue[ApprovalResponse],
    ) -> None:
        super().__init__()
        self.request = request
        self.response_queue = response_queue


class StatusChangedMessage(Message):
    """Fired when the two-axis status line changes."""

    def __init__(self, status: TwoAxisStatus) -> None:
        super().__init__()
        self.status = status
