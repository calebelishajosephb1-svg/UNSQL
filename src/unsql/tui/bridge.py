"""Session bridge and worker orchestrator connecting TUI to AppService (D-100)."""

from __future__ import annotations

import queue
import time
from typing import TYPE_CHECKING, Any

from textual.app import App

from unsql.domain.contracts import TurnResult
from unsql.domain.ids import PlanID, SessionID, TurnID
from unsql.policy.broker import ApprovalBrokerProtocol, ApprovalRequest, ApprovalResponse
from unsql.runtime.cancellation import CancellationToken
from unsql.runtime.commands import CommandResult
from unsql.tui.messages import (
    ApprovalRequestedMessage,
    CommandCompletedMessage,
    StatementExecutedMessage,
    TurnCancelledMessage,
    TurnCompletedMessage,
    TurnFailedMessage,
    TurnStartedMessage,
)

if TYPE_CHECKING:
    from unsql.workflow.app_service import AppService


class TuiApprovalBroker(ApprovalBrokerProtocol):
    """Approval broker bridging ExecutionGateway to the Textual event loop."""

    def __init__(self, app: App[Any] | None = None) -> None:
        self.app = app

    def request_approval(self, request: ApprovalRequest) -> ApprovalResponse:
        """Pause worker thread and request interactive approval via Textual modal."""
        app = self.app
        if app is None:
            return ApprovalResponse(
                approved=False,
                approval_id=request.approval_id,
                rejection_reason="No interactive TUI application attached (fail closed)",
            )

        response_queue: queue.Queue[ApprovalResponse] = queue.Queue()

        def _post() -> None:
            app.post_message(ApprovalRequestedMessage(request, response_queue))

        app.call_from_thread(_post)

        # Worker thread pauses cleanly on thread-safe queue
        decision = response_queue.get()
        return decision

    async def request_approval_async(self, request: ApprovalRequest) -> ApprovalResponse:
        """Async implementation delegates to synchronous queue bridge."""
        return self.request_approval(request)


class SessionBridge:
    """Async worker bridge managing turns, commands, and cancellations over AppService."""

    def __init__(self, app: App[Any], app_service: AppService) -> None:
        self.app = app
        self.app_service = app_service
        self.current_cancellation_token: CancellationToken | None = None

    def submit_prompt(self, user_prompt: str) -> None:
        """Execute a conversational AI turn in a dedicated worker thread."""

        def _worker() -> None:
            token = CancellationToken()
            self.current_cancellation_token = token
            self.app.call_from_thread(self.app.post_message, TurnStartedMessage(user_prompt))

            try:
                turn_result = self.app_service.execute_turn(
                    user_prompt,
                    cancellation_token=token,
                )
                if token.is_cancelled:
                    self.app.call_from_thread(self.app.post_message, TurnCancelledMessage())
                else:
                    self.app.call_from_thread(
                        self.app.post_message, TurnCompletedMessage(turn_result)
                    )
            except Exception as exc:
                if token.is_cancelled:
                    self.app.call_from_thread(self.app.post_message, TurnCancelledMessage())
                else:
                    self.app.call_from_thread(self.app.post_message, TurnFailedMessage(str(exc)))
            finally:
                self.current_cancellation_token = None

        self.app.run_worker(_worker, thread=True, exclusive=True, description="submit_prompt")

    def submit_command(self, command_line: str) -> None:
        """Execute a slash or dot command in a dedicated worker thread."""

        def _worker() -> None:
            try:
                cmd_result = self.app_service.execute_command(command_line)
                self.app.call_from_thread(
                    self.app.post_message, CommandCompletedMessage(cmd_result)
                )
            except Exception as exc:
                res = CommandResult(
                    success=False,
                    output=f"Command execution error: {exc}",
                    command_name=command_line,
                )
                self.app.call_from_thread(self.app.post_message, CommandCompletedMessage(res))

        self.app.run_worker(_worker, thread=True, exclusive=True, description="submit_command")

    def submit_sql(self, raw_sql: str, parameters: dict[str, Any] | None = None) -> None:
        """Execute a direct SQL query through the gateway."""

        def _worker() -> None:
            self.app.call_from_thread(self.app.post_message, TurnStartedMessage(raw_sql))
            try:
                res = self.app_service.run_statement(raw_sql, parameters=parameters)
                self.app.call_from_thread(self.app.post_message, StatementExecutedMessage(res))

                turn_res = TurnResult(
                    turn_id=TurnID.generate().value,
                    session_id=getattr(self.app_service, "session_id", SessionID.generate().value),
                    summary=f"Query executed: {raw_sql[:40]}",
                    plan_id=PlanID.generate().value,
                    outcome="Success",
                    step_results=[],
                    duration_ms=0,
                )
                self.app.call_from_thread(self.app.post_message, TurnCompletedMessage(turn_res))
            except Exception as exc:
                self.app.call_from_thread(self.app.post_message, TurnFailedMessage(str(exc)))

        self.app.run_worker(_worker, thread=True, exclusive=True, description="submit_sql")

    def submit_long_task_for_testing(self) -> None:
        """Simulate long-running execution for responsive cancellation testing."""

        def _worker() -> None:
            token = CancellationToken()
            self.current_cancellation_token = token
            self.app.call_from_thread(
                self.app.post_message, TurnStartedMessage("Simulated long task")
            )

            try:
                for _ in range(100):
                    if token.is_cancelled:
                        self.app.call_from_thread(self.app.post_message, TurnCancelledMessage())
                        return
                    time.sleep(0.05)

                turn_res = TurnResult(
                    turn_id=TurnID.generate().value,
                    session_id=getattr(self.app_service, "session_id", SessionID.generate().value),
                    summary="Long task completed",
                    plan_id=PlanID.generate().value,
                    outcome="Success",
                    step_results=[],
                    duration_ms=0,
                )
                self.app.call_from_thread(self.app.post_message, TurnCompletedMessage(turn_res))
            finally:
                self.current_cancellation_token = None

        self.app.run_worker(
            _worker, thread=True, exclusive=True, description="submit_long_task_for_testing"
        )

    def cancel_active(self) -> None:
        """Signal cancellation to the actively running turn."""
        if self.current_cancellation_token is not None:
            self.current_cancellation_token.cancel()
