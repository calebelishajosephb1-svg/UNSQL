"""Application service facade for TUI, CLI, and MCP callers (D-115, D-144).

Unifies turn orchestration, workflow modes (plan vs build), two-axis status,
and policy-gated execution across all UNSQL frontends without duplicating business logic.
"""

from __future__ import annotations

from typing import Any

from unsql.domain.contracts import Actor, TurnResult
from unsql.policy.managed import ManagedPolicy, load_managed_policy
from unsql.runtime.cancellation import CancellationToken
from unsql.runtime.commands import CommandResult
from unsql.runtime.gateway import ExecutionGateway, ExecutionGatewayResponse
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.modes import (
    TwoAxisStatus,
    WorkflowModeManager,
)


class AppService:
    """Core application facade serving TUI, headless CLI, and MCP transports."""

    def __init__(
        self,
        gateway: ExecutionGateway,
        orchestrator: SessionOrchestrator | None = None,
        mode_manager: WorkflowModeManager | None = None,
        managed_policy: ManagedPolicy | None = None,
        actor: Actor | None = None,
    ) -> None:
        self.gateway = gateway
        self.orchestrator = orchestrator or SessionOrchestrator(
            gateway=gateway,
            actor=actor,
        )
        self.managed_policy = (
            managed_policy
            if managed_policy is not None
            else getattr(gateway, "managed_policy", load_managed_policy())
        )
        self.mode_manager = mode_manager or WorkflowModeManager(
            initial_mode="plan",
            initial_policy_mode=gateway.mode,
            managed_policy=self.managed_policy,
        )
        self.actor = actor or getattr(
            self.orchestrator, "actor", Actor(kind="system", id="system_unsql")
        )

    def get_status(self) -> TwoAxisStatus:
        """Compute live two-axis status line facts (D-115)."""
        read_only_conn = bool(self.gateway.context.read_only)
        return self.mode_manager.compute_two_axis_status(
            read_only_connection=read_only_conn,
        )

    def execute_command(self, command_line: str) -> CommandResult:
        """Execute a slash or dot command through deterministic handlers."""
        parts = command_line.strip().split()
        if not parts:
            return CommandResult(success=True, output="", command_name="")

        cmd = parts[0].lower()
        args = parts[1:]

        if cmd == "/mode":
            if not args:
                status = self.get_status()
                return CommandResult(
                    success=True,
                    output=f"Current status: {status.summary()}",
                    command_name="/mode",
                )
            target_mode = args[0].lower()
            if target_mode in ("plan", "build"):
                self.mode_manager.set_workflow_mode(target_mode)  # type: ignore[arg-type]
                status = self.get_status()
                return CommandResult(
                    success=True,
                    output=f"Switched to {target_mode} mode ({status.summary()})",
                    command_name="/mode",
                )
            if target_mode in ("read-only", "ask-on-mutation", "ask-on-elevated-risk"):
                self.mode_manager.set_policy_mode(target_mode)  # type: ignore[arg-type]
                status = self.get_status()
                return CommandResult(
                    success=True,
                    output=f"Policy mode set to {target_mode} ({status.summary()})",
                    command_name="/mode",
                )
            return CommandResult(
                success=False,
                output=(
                    f"Unknown mode '{target_mode}'. Usage: /mode [plan | build | "
                    "read-only | ask-on-mutation | ask-on-elevated-risk]"
                ),
                command_name="/mode",
            )

        # Delegate to orchestrator command handler
        return self.orchestrator.command_handler.handle(
            command_line,
            adapter=self.gateway.adapter,
            grounding=None,
        )

    def run_statement(
        self,
        raw_sql: str,
        parameters: dict[str, Any] | None = None,
        *,
        purpose: str = "",
    ) -> ExecutionGatewayResponse:
        """Execute a single SQL statement respecting the active workflow mode."""
        effective_mode = self.mode_manager.get_effective_policy_mode()
        return self.gateway.execute(
            raw_sql,
            parameters=parameters,
            purpose=purpose,
            mode=effective_mode,
            actor=self.actor,
        )

    def execute_turn(
        self,
        user_prompt: str,
        *,
        cancellation_token: CancellationToken | None = None,
    ) -> TurnResult:
        """Execute a full conversational turn through the orchestrator under active mode."""
        effective_mode = self.mode_manager.get_effective_policy_mode()
        return self.orchestrator.execute_turn(
            user_prompt,
            mode=effective_mode,
            cancellation_token=cancellation_token,
        )
