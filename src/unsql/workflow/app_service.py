"""Application service facade for TUI, CLI, and MCP callers (D-115, D-144).

Unifies turn orchestration, workflow modes (plan vs build), two-axis status,
and policy-gated execution across all UNSQL frontends without duplicating business logic.
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import Actor, Plan, TurnResult
from unsql.policy.managed import ManagedPolicy, load_managed_policy
from unsql.runtime.cancellation import CancellationToken
from unsql.runtime.commands import CommandResult
from unsql.runtime.gateway import ExecutionGateway, ExecutionGatewayResponse
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.modes import (
    TwoAxisStatus,
    WorkflowModeManager,
)
from unsql.workflow.plan_files import (
    load_plan_from_file,
    render_plan_markdown,
    verify_plan_fingerprint,
    write_plan_files,
)
from unsql.workflow.reports import generate_and_save_turn_report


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
        clean = command_line.strip()
        if not clean:
            return CommandResult(success=True, output="", command_name="")

        try:
            parts = shlex.split(clean)
        except ValueError:
            parts = clean.split()

        if not parts:
            return CommandResult(success=True, output="", command_name="")

        cmd = parts[0].lower()
        args = parts[1:]

        if cmd == "/mode":
            return self._handle_mode_command(args)
        if cmd == "/plan":
            return self._handle_plan_command(args)
        if cmd == "/report":
            return self._handle_report_command(args)

        # Delegate to orchestrator command handler
        return self.orchestrator.command_handler.handle(
            command_line,
            adapter=self.gateway.adapter,
            grounding=None,
        )

    def _handle_mode_command(self, args: list[str]) -> CommandResult:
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

    def _handle_plan_command(self, args: list[str]) -> CommandResult:
        if not args:
            return CommandResult(
                success=True,
                output="Plan commands: /plan show <plan_id> | /plan list",
                command_name="/plan",
            )
        subcmd = args[0].lower()
        if subcmd == "show":
            return self._handle_plan_show(args[1:])
        if subcmd == "list":
            return self._handle_plan_list()
        return CommandResult(
            success=False,
            output=f"Unknown plan subcommand '{subcmd}'. Usage: /plan show <id> | /plan list",
            command_name="/plan",
        )

    def _handle_plan_show(self, args: list[str]) -> CommandResult:
        if not args:
            return CommandResult(
                success=False,
                output="Usage: /plan show <plan_id>",
                command_name="/plan",
            )
        try:
            plan = self.load_plan(args[0])
            return CommandResult(
                success=True,
                output=render_plan_markdown(plan),
                command_name="/plan",
            )
        except FileNotFoundError:
            return CommandResult(
                success=False,
                output=f"Plan '{args[0]}' not found.",
                command_name="/plan",
            )

    def _handle_plan_list(self) -> CommandResult:
        plans_dir = get_default_user_data_dir() / "plans"
        if not plans_dir.exists():
            return CommandResult(
                success=True,
                output="No plans found.",
                command_name="/plan",
            )
        plan_files = sorted(plans_dir.glob("*.json"))
        if not plan_files:
            return CommandResult(
                success=True,
                output="No plans found.",
                command_name="/plan",
            )
        listing = "\n".join(f"- {p.stem}" for p in plan_files)
        return CommandResult(
            success=True,
            output=f"Stored plans:\n{listing}",
            command_name="/plan",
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

    def save_plan(
        self,
        plan: Plan,
        data_dir: Path | str | None = None,
    ) -> tuple[Path, Path]:
        """Save a plan to deterministic .md and .json files (D-137)."""
        return write_plan_files(plan, data_dir=data_dir)

    def load_plan(
        self,
        path_or_id: str | Path,
        data_dir: Path | str | None = None,
    ) -> Plan:
        """Load a plan from a .json file path or plan ID (D-137)."""
        return load_plan_from_file(path_or_id, data_dir=data_dir)

    def verify_plan_fingerprint(
        self,
        plan: Plan,
        current_fingerprint: str,
    ) -> tuple[bool, str | None]:
        """Verify that a plan's schema fingerprint matches the live database schema (D-137)."""
        return verify_plan_fingerprint(plan, current_fingerprint)

    def _handle_report_command(self, args: list[str]) -> CommandResult:
        if not args:
            return CommandResult(
                success=False,
                output="Usage: /report <turn_id | path_to_report.md>",
                command_name="/report",
            )
        target = args[0]
        target_path = Path(target)
        if target_path.exists() and target_path.is_file():
            content = target_path.read_text(encoding="utf-8")
            return CommandResult(success=True, output=content, command_name="/report")

        reports_dir = get_default_user_data_dir() / "reports"
        candidate = reports_dir / f"{target}.md"
        if candidate.exists():
            content = candidate.read_text(encoding="utf-8")
            return CommandResult(success=True, output=content, command_name="/report")

        return CommandResult(
            success=False,
            output=f"Report not found for '{target}'.",
            command_name="/report",
        )

    def generate_turn_report(
        self,
        turn_id: str,
        session_id: str,
        data_dir: Path | str | None = None,
    ) -> Path:
        """Generate and save turn report markdown from audit events (D-138)."""
        return generate_and_save_turn_report(
            turn_id=turn_id,
            session_id=session_id,
            data_dir=data_dir,
        )
