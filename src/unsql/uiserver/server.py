"""Core UI Protocol Server (Phase 10, Packet 10.4, D-168).

Implements:
- Stdio-only protocol session for Go terminal client.
- Strict stdout discipline (only newline-delimited protocol JSON frames reach stdout).
- Single-use challenge IDs with mandatory typed confirmation checks for destructive mutations.
- Streaming runtime events via EventBus subscription.
- Cancellation responsiveness and EOF handling under unknown-outcome invariants.
- No concrete engine adapter imports (Rank 7 uiserver layer).
"""

from __future__ import annotations

import io
import sys
import threading
from dataclasses import dataclass
from typing import TextIO

from unsql.domain.contracts import AuditEvent, TurnResult
from unsql.domain.ids import TurnID, generate_id
from unsql.domain.redaction import Redactor
from unsql.events.bus import Event
from unsql.policy.broker import ApprovalRequest, ApprovalResponse, InjectableApprovalBroker
from unsql.runtime.cancellation import CancellationToken
from unsql.uiserver.protocol import (
    MAX_FRAME_SIZE,
    ApprovalRequestFrame,
    ApprovalResponseFrame,
    CancelFrame,
    ClarificationResponseFrame,
    ClientFrame,
    ClientHelloFrame,
    CommandFrame,
    CoreFrame,
    CoreHelloAckFrame,
    ErrorFrame,
    EventFrame,
    ProtocolError,
    StatusFrame,
    SubmitRequestFrame,
    SwitchConnectionFrame,
    SwitchModelFrame,
    parse_client_frame,
    serialize_frame,
)
from unsql.workflow.app_service import AppService


@dataclass
class _PendingChallenge:
    challenge_id: str
    request: ApprovalRequest
    event: threading.Event
    response: ApprovalResponse | None = None


class UIServer:
    """Stdio protocol server adapter over AppService."""

    def __init__(  # noqa: PLR0913
        self,
        app_service: AppService,
        *,
        stdin: io.TextIOBase | TextIO | None = None,
        stdout: io.TextIOBase | TextIO | None = None,
        stderr: io.TextIOBase | TextIO | None = None,
        session_id: str | None = None,
        server_version: str = "0.1.0",
    ) -> None:
        self.app_service = app_service
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr
        self.session_id = session_id or generate_id("sess_ui_")
        self.server_version = server_version

        self._stdout_lock = threading.Lock()
        self._pending_challenge: _PendingChallenge | None = None
        self._active_cancellation_token: CancellationToken | None = None
        self._active_turn_id: str | None = None
        self._worker_thread: threading.Thread | None = None
        self._running = False
        bus = self.app_service.orchestrator.event_bus
        self._redactor = bus.redactor if bus is not None else Redactor()
        self._handshake_completed = False

        # Configure approval callback on gateway's broker
        self._setup_approval_broker()

        # Subscribe to runtime event bus for streaming events
        self._subscribe_event_bus()

    def _setup_approval_broker(self) -> None:
        """Inject an interactive approval callback into the gateway's approval broker."""
        broker = getattr(self.app_service.gateway, "approval_broker", None)
        if broker is not None:
            # Wire our challenge-response handler
            broker.provider = InjectableApprovalBroker(callback=self._handle_approval_request)

    def _subscribe_event_bus(self) -> None:
        """Subscribe to all events emitted during turns to stream to UI."""
        bus = getattr(self.app_service.orchestrator, "event_bus", None)
        if bus is not None and hasattr(bus, "subscribe"):
            bus.subscribe(self._on_event, event_type="*", critical=False)

    def _send_frame(self, frame: CoreFrame) -> None:
        """Scrub sensitive values and write a single protocol frame to stdout."""
        payload = frame.model_dump(mode="json")
        line = serialize_frame(
            type(frame).model_validate(self._scrub_frame_values(payload))
        )
        with self._stdout_lock:
            self.stdout.write(line)
            self.stdout.flush()

    def _scrub_frame_values(self, value: object) -> object:
        if isinstance(value, str):
            return self._redactor.redact(value)
        if isinstance(value, dict):
            return {key: self._scrub_frame_values(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._scrub_frame_values(item) for item in value]
        return value

    def _send_error(self, code: str, message: str, *, recoverable: bool = False) -> None:
        """Emit an error frame."""
        frame = ErrorFrame(
            frame_id=generate_id("frm_"),
            code=code,
            message=message,
            recoverable=recoverable,
        )
        self._send_frame(frame)

    def _send_query_results(self, turn_result: TurnResult) -> None:
        """Send each result set in the shape the terminal client renders."""
        for step in turn_result.model_dump(mode="json")["step_results"]:
            columns = step.get("columns")
            if step.get("status") != "ok" or not columns:
                continue
            rows = [self._redactor.redact(row) for row in step.get("rows", [])]
            frame = EventFrame(
                frame_id=generate_id("frm_"),
                event_type="query_result",
                payload={
                    "turn_id": turn_result.turn_id,
                    "step_id": step["step_id"],
                    "columns": self._redactor.redact(columns),
                    "rows": [[row.get(column) for column in columns] for row in rows],
                    "truncated": step.get("truncated", False),
                },
            )
            if len(serialize_frame(frame).encode("utf-8")) > MAX_FRAME_SIZE:
                self._send_error(
                    "result_too_large",
                    "Result is too large to display. Narrow the query.",
                    recoverable=True,
                )
                continue
            self._send_frame(frame)

    def _send_status(self, *, step_summary: str | None = None) -> None:
        """Emit current status frame."""
        two_axis = self.app_service.get_status()
        conn_info = self.app_service.get_connection_info()

        frame = StatusFrame(
            frame_id=generate_id("frm_"),
            mode=two_axis.workflow_mode,
            access_level=f"{two_axis.access} ({two_axis.access_enforced_by})",
            connection_id=conn_info.get("connection_id", "con_default"),
            database_name=conn_info.get("database", "default"),
            active_model=self.app_service.get_model(),
            active_turn_id=self._active_turn_id,
            step_summary=step_summary,
        )
        self._send_frame(frame)

    def _on_event(self, event: Event | AuditEvent) -> None:
        """Handle event from EventBus and stream as EventFrame."""
        event_type = getattr(event, "event_type", "audit_event")
        payload = dict(getattr(event, "payload", {}))
        turn_id = getattr(event, "turn_id", self._active_turn_id)
        step_id = getattr(event, "step_id", None)

        frame = EventFrame(
            frame_id=generate_id("frm_"),
            event_type=event_type,
            payload={
                "turn_id": turn_id,
                "step_id": step_id,
                **payload,
            },
        )
        self._send_frame(frame)

    def _handle_approval_request(self, req: ApprovalRequest) -> ApprovalResponse:
        """Called by ExecutionGateway when an action requires human operator approval."""
        challenge_id = generate_id("chl_")
        requires_typed = req.required_approval_type == "typed_confirmation"

        pending = _PendingChallenge(
            challenge_id=challenge_id,
            request=req,
            event=threading.Event(),
        )
        self._pending_challenge = pending

        # Determine undo availability
        undo_available = req.risk_class != "destructive"
        undo_reason = None if undo_available else "Destructive operations cannot be rolled back"
        verification_plan = f"Verify state of {', '.join(req.target_resources)}"
        if req.target_row_count is not None:
            verification_plan += f". Target preview: {req.target_row_count:,} rows visible before approval"

        # Emit ApprovalRequestFrame to client
        frame = ApprovalRequestFrame(
            frame_id=generate_id("frm_"),
            challenge_id=challenge_id,
            turn_id=self._active_turn_id or "turn_unknown",
            step_id=req.step_id,
            statement_fingerprint=req.statement_fingerprint,
            statement_sql=req.display_sql,
            risk_class=req.risk_class,
            targets=list(req.target_resources),
            masked_parameters=dict(req.masked_parameters),
            undo_available=undo_available,
            undo_reason=undo_reason,
            verification_plan=verification_plan,
            requires_typed_confirmation=requires_typed,
            expected_confirmation_text=req.expected_confirmation_token,
        )
        self._send_frame(frame)

        # Block until client responds or session is cancelled
        pending.event.wait()

        if pending.response is not None:
            return pending.response

        return ApprovalResponse(
            approved=False,
            approval_id=req.approval_id,
            rejection_reason="Approval request cancelled or timed out",
        )

    def handle_client_frame(self, frame: ClientFrame) -> None:
        """Dispatch a single validated client frame."""
        if isinstance(frame, ClientHelloFrame):
            self._handle_hello(frame)
            return

        if not self._handshake_completed:
            self._send_error(
                "handshake_required",
                "Client must send 'hello' frame before any other frame",
                recoverable=False,
            )
            self._running = False
            return

        if isinstance(frame, SubmitRequestFrame):
            self._handle_submit_request(frame)
        elif isinstance(frame, ApprovalResponseFrame):
            self._handle_approval_response(frame)
        elif isinstance(frame, ClarificationResponseFrame):
            self._handle_clarification_response(frame)
        elif isinstance(frame, CancelFrame):
            self._handle_cancel(frame)
        elif isinstance(frame, CommandFrame):
            self._handle_command(frame)
        elif isinstance(frame, SwitchModelFrame):
            self._handle_switch_model(frame)
        elif isinstance(frame, SwitchConnectionFrame):
            self._handle_switch_connection(frame)
        else:
            self._send_error("unknown_frame", f"Unhandled frame type: {frame.type}")

    def _handle_hello(self, frame: ClientHelloFrame) -> None:
        """Handle client handshake."""
        two_axis = self.app_service.get_status()
        conn_info = self.app_service.get_connection_info()

        ack = CoreHelloAckFrame(
            frame_id=generate_id("frm_"),
            server_version=self.server_version,
            session_id=self.session_id,
            connection_id=conn_info.get("connection_id", "con_default"),
            database_name=conn_info.get("database", "default"),
            mode=two_axis.workflow_mode,
            access_level=f"{two_axis.access} ({two_axis.access_enforced_by})",
        )
        self._handshake_completed = True
        self._send_frame(ack)
        self._send_status(step_summary="Session established")

    def _handle_submit_request(self, frame: SubmitRequestFrame) -> None:
        """Handle client prompt or direct query submission."""
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._send_error(
                "busy",
                "A turn or command is already in progress",
                recoverable=True,
            )
            return

        token = CancellationToken()
        self._active_cancellation_token = token
        turn_id = TurnID.generate().value
        self._active_turn_id = turn_id

        self._send_status(step_summary=f"Executing: {frame.prompt}")

        def _worker() -> None:
            outcome = "Success"
            summary = ""
            try:
                clean = frame.prompt.strip()
                if clean.startswith(("/", ".")):
                    cmd_res = self.app_service.execute_command(clean)
                    outcome = "Success" if cmd_res.success else "Failed"
                    summary = cmd_res.output
                else:
                    turn_res = self.app_service.execute_turn(
                        clean, cancellation_token=token, turn_id=turn_id
                    )
                    outcome = turn_res.outcome
                    summary = turn_res.summary
                    self._send_query_results(turn_res)
            except Exception as exc:
                outcome = "Failed"
                summary = str(exc)
                self._send_error("execution_error", summary, recoverable=True)
            finally:
                self._active_turn_id = None
                self._active_cancellation_token = None
                self._send_status(step_summary=f"Turn finished ({outcome}): {summary}")

        self._worker_thread = threading.Thread(
            target=_worker,
            name=f"ui_turn_{turn_id}",
            daemon=True,
        )
        self._worker_thread.start()

    def _handle_approval_response(self, frame: ApprovalResponseFrame) -> None:
        """Handle client response to an approval challenge (INV-07, D-168)."""
        pending = self._pending_challenge
        if pending is None:
            self._send_error(
                "unexpected_approval",
                "No approval challenge is currently pending",
                recoverable=True,
            )
            return

        # Challenge ID check: must match exactly
        if frame.challenge_id != pending.challenge_id:
            # Forged challenge ID fails closed immediately!
            self._pending_challenge = None
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason="Challenge ID mismatch (fail closed)",
            )
            pending.event.set()
            self._send_error(
                "invalid_challenge",
                "Challenge ID mismatch; approval rejected",
                recoverable=True,
            )
            return

        # Invalidate pending challenge immediately (single-use invariant)
        self._pending_challenge = None

        if not frame.approved:
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason="Operator rejected approval in UI",
            )
            pending.event.set()
            return

        # Check typed confirmation if required for destructive action
        if pending.request.required_approval_type == "typed_confirmation":
            expected = pending.request.expected_confirmation_token
            received = (frame.typed_confirmation or "").strip()
            if received != expected:
                pending.response = ApprovalResponse(
                    approved=False,
                    approval_id=pending.request.approval_id,
                    rejection_reason=(
                        f"Typed confirmation mismatch (expected '{expected}', got '{received}')"
                    ),
                )
                pending.event.set()
                self._send_error(
                    "confirmation_mismatch",
                    f"Typed confirmation mismatch: expected '{expected}'",
                    recoverable=True,
                )
                return

        # Approval granted with valid verification
        pending.response = ApprovalResponse(
            approved=True,
            approval_id=pending.request.approval_id,
            typed_token=frame.typed_confirmation,
        )
        pending.event.set()

    def _handle_clarification_response(self, frame: ClarificationResponseFrame) -> None:
        """Handle clarification answer."""
        self._send_status(step_summary=f"Received clarification for {frame.question_id}")

    def _handle_cancel(self, frame: CancelFrame) -> None:
        """Handle client cancellation request."""
        if self._active_cancellation_token is not None:
            self._active_cancellation_token.cancel()

        if self._pending_challenge is not None:
            pending = self._pending_challenge
            self._pending_challenge = None
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason="Turn cancelled by client",
            )
            pending.event.set()

        self._send_status(step_summary=f"Cancelled request {frame.request_id}")

    def _handle_command(self, frame: CommandFrame) -> None:
        """Execute slash or dot command."""
        res = self.app_service.execute_command(frame.command_line)
        event_frame = EventFrame(
            frame_id=generate_id("frm_"),
            event_type="command_result",
            payload={
                "command": frame.command_line,
                "success": res.success,
                "output": res.output,
            },
        )
        self._send_frame(event_frame)
        self._send_status(step_summary=f"Command executed: {frame.command_line}")

    def _handle_switch_model(self, frame: SwitchModelFrame) -> None:
        """Handle AI model switch preserving state."""
        if not self.app_service.set_model(frame.model):
            self._send_error(
                "model_unconfigured", "The selected model has no configured provider credentials.",
                recoverable=True,
            )
            self._send_status()
            return
        self._send_status(step_summary=f"Switched model to {frame.model}")

    def _handle_switch_connection(self, frame: SwitchConnectionFrame) -> None:
        """Handle connection switch."""
        self._send_status(step_summary=f"Switched connection to {frame.connection_id}")

    def run(self) -> int:
        """Run the blocking stdio event loop until EOF or unrecoverable error."""
        self._running = True

        while self._running:
            try:
                line = self.stdin.readline()
            except Exception as e:
                self._send_error("io_error", f"Error reading from stdin: {e}")
                break

            if not line:
                # Client closed stdin (EOF) -> client disconnected or died
                self._on_client_disconnect()
                break

            stripped = line.strip()
            if not stripped:
                continue

            try:
                frame = parse_client_frame(line)
            except ProtocolError as pe:
                self._send_error(pe.code, pe.message, recoverable=False)
                self._running = False
                break
            except Exception as e:
                self._send_error("unexpected_error", f"Protocol error: {e}", recoverable=False)
                self._running = False
                break

            try:
                self.handle_client_frame(frame)
            except Exception as e:
                self._send_error("handler_error", f"Handler exception: {e}", recoverable=True)

        return 0

    def _on_client_disconnect(self) -> None:
        """Handle client EOF under unknown-outcome invariants (D-168)."""
        if self._active_cancellation_token is not None:
            self._active_cancellation_token.cancel()

        if self._pending_challenge is not None:
            pending = self._pending_challenge
            self._pending_challenge = None
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason="Client disconnected (EOF)",
            )
            pending.event.set()

        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)
