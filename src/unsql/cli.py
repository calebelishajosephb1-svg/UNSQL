"""Command line interface entrypoint for UNSQL (D-115, D-138, D-139).

Enforces:
- 'unsql run' defaults to ReadOnly / plan mode; requires --mode build to attempt writes.
- Headless execution with no approver fails closed on anything requiring approval.
- No bypass, yolo, auto-approve, or skip-permissions flags exist.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TextIO

from unsql.audit.purge import purge_audit_session
from unsql.config.loader import get_default_user_data_dir
from unsql.diagnostics.doctor import collect_doctor_report, format_doctor_report
from unsql.domain.contracts import (
    Actor,
    ConnectionCapabilities,
    ConnectionContext,
)
from unsql.domain.errors import PolicyError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.policy.managed import load_managed_policy
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.uiserver.runner import run_ui_server
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowMode, WorkflowModeManager
from unsql.workflow.sessions import (
    format_sessions_table,
    get_session_transcript,
    list_audit_sessions,
)

__version__ = "0.1.0"


def build_cli_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser for the UNSQL CLI."""
    parser = argparse.ArgumentParser(
        prog="unsql",
        description="Terminal-first, safety-first natural-language control layer for databases.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Terminal UI Client (D-168):\n"
            "  unsql ui                        Launch or show how to start the Go terminal UI\n"
            "  unsql-tui                       Direct executable command\n"
            "  go run ./clients/tui            Run terminal client from source\n\n"
            "UI Server (Core Protocol Stdio):\n"
            "  unsql ui-server                 Start local UI stdio protocol server\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    # 'ui' subcommand (Packet 10.12)
    subparsers.add_parser(
        "ui",
        help="Launch the interactive Go terminal UI client or print startup instructions.",
    )

    # 'run' subcommand
    run_parser = subparsers.add_parser(
        "run",
        help="Execute a statement, natural-language query, or command in headless mode.",
    )
    run_parser.add_argument(
        "prompt",
        nargs="?",
        default=None,
        help="Natural language prompt, SQL query, or slash command to execute.",
    )
    run_parser.add_argument(
        "--mode",
        choices=["plan", "build"],
        default="plan",
        help="Workflow execution mode. Defaults to 'plan' (ReadOnly).",
    )
    run_parser.add_argument(
        "--db",
        dest="database_path",
        default=None,
        help="Path to SQLite database file or engine DSN.",
    )
    run_parser.add_argument(
        "--connection",
        dest="connection_id",
        default=None,
        help="Configured connection name from configuration.",
    )
    run_parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output presentation format.",
    )

    # 'sessions' subcommand (D-139)
    sess_parser = subparsers.add_parser("sessions", help="List and inspect audit sessions.")
    sess_parser.add_argument("action", nargs="?", default="list", choices=["list", "show"])
    sess_parser.add_argument("session_id", nargs="?", default=None, help="Session ID to inspect.")

    # 'report' subcommand (D-138)
    rep_parser = subparsers.add_parser("report", help="Generate or inspect turn report.")
    rep_parser.add_argument("turn_id", nargs="?", default=None, help="Turn ID to report.")

    # 'ui-server' subcommand (D-168, Packet 10.4)
    ui_parser = subparsers.add_parser(
        "ui-server",
        help="Run out-of-process stdio UI protocol server for the Go terminal client.",
    )
    ui_parser.add_argument(
        "--db",
        dest="database_path",
        default=None,
        help="Path to SQLite database file or engine DSN.",
    )
    ui_parser.add_argument(
        "--mode",
        choices=["plan", "build"],
        default="plan",
        help="Initial workflow execution mode. Defaults to 'plan'.",
    )
    ui_parser.add_argument(
        "--session-id",
        dest="session_id",
        default=None,
        help="Optional session ID to resume or label.",
    )

    # 'mcp-server' subcommand (D-101, Packet 11.2)
    mcp_parser = subparsers.add_parser(
        "mcp-server",
        help="Run Model Context Protocol stdio server for external AI agents.",
    )
    mcp_parser.add_argument(
        "--db",
        dest="database_path",
        default=None,
        help="Path to SQLite database file or engine DSN.",
    )
    mcp_parser.add_argument(
        "--client-name",
        dest="client_name",
        default="default",
        help="MCP client identifier name. Defaults to 'default'.",
    )
    mcp_parser.add_argument(
        "--mode",
        choices=["plan", "build"],
        default="plan",
        help="Initial workflow execution mode. Defaults to 'plan'.",
    )

    # 'doctor' subcommand (D-107)
    doctor_parser = subparsers.add_parser(
        "doctor",
        help="Check system health, installed drivers, permissions, and operational metrics.",
    )
    doctor_parser.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output presentation format.",
    )

    # 'audit' subcommand (D-107, D-139)
    audit_parser = subparsers.add_parser(
        "audit",
        help="Audit retention governance and explicit purging.",
    )
    audit_subparsers = audit_parser.add_subparsers(dest="audit_action", help="Audit actions")
    purge_parser = audit_subparsers.add_parser(
        "purge",
        help="Purge a session audit log and record an append-only tombstone in _deleted.jsonl.",
    )
    purge_parser.add_argument("session_id", help="Session ID to purge.")
    purge_parser.add_argument(
        "--reason",
        default="Operator explicit purge",
        help="Audit log justification for purging.",
    )

    return parser


def _create_default_adapter(db_path: str | None) -> SqliteEngineAdapter:
    target_db = db_path or ":memory:"
    ctx = ConnectionContext(
        connection_id="con_01HZX000000000000000000001",
        engine="sqlite",
        server_version="3.45.0",
        database_name=target_db,
        schema_name="main",
        role_name="default",
        read_only=False,
        policy_set_id="pol_default",
        capabilities=ConnectionCapabilities(
            transactional_ddl=False,
            savepoints=True,
            cancellation=True,
            preview_rollback_safe=True,
            write_observation=True,
        ),
        secret_references={},
    )
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    return adapter


def _handle_run(  # noqa: PLR0911, PLR0912
    args: argparse.Namespace,
    stdout: io.TextIOBase,
    stderr: io.TextIOBase,
) -> int:
    prompt = args.prompt
    if not prompt:
        # Check stdin if not attached to a tty
        if not sys.stdin.isatty():
            prompt = sys.stdin.read().strip()
        else:
            stderr.write("Error: missing required prompt or query string for 'unsql run'.\n")
            return 1

    mode: WorkflowMode = args.mode
    adapter = _create_default_adapter(args.database_path)

    try:
        broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
        managed = load_managed_policy()
        gateway = ExecutionGateway(
            adapter,
            approval_broker=broker,
            managed_policy=managed,
        )
        actor = Actor(kind="system", id="headless:unsql_run")
        orchestrator = SessionOrchestrator(gateway=gateway, actor=actor)
        mode_manager = WorkflowModeManager(
            initial_mode=mode,
            managed_policy=managed,
        )
        app_service = AppService(
            gateway=gateway,
            orchestrator=orchestrator,
            mode_manager=mode_manager,
            actor=actor,
        )

        # Check if slash/dot command
        if prompt.startswith("/") or prompt.startswith("."):
            res = app_service.execute_command(prompt)
            if res.success:
                stdout.write(res.output + "\n")
                return 0
            stderr.write(f"Command error: {res.output}\n")
            return 1

        # Check if direct SQL
        clean_upper = prompt.strip().upper()
        sql_verbs = ("SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "EXPLAIN")
        if clean_upper.startswith(sql_verbs):
            try:
                gw_resp = app_service.run_statement(prompt)
                if gw_resp.status == "ok":
                    if gw_resp.rows:
                        # Tabular format
                        cols = gw_resp.columns or list(gw_resp.rows[0].keys())
                        header = " | ".join(cols)
                        divider = "-+-".join("-" * len(c) for c in cols)
                        stdout.write(header + "\n" + divider + "\n")
                        for r in gw_resp.rows:
                            stdout.write(" | ".join(str(r.get(c, "")) for c in cols) + "\n")
                        stdout.write(f"({len(gw_resp.rows)} rows)\n")
                    else:
                        stdout.write(f"OK (rows affected: {gw_resp.rows_affected})\n")
                    return 0
                stderr.write(f"Execution failed: {gw_resp.error_message}\n")
                return 1
            except PolicyError as pol_err:
                stderr.write(f"Policy denied: {pol_err.message}\n")
                return 2

        # Natural language turn execution
        turn_res = app_service.execute_turn(prompt)
        if turn_res.outcome == "Success":
            stdout.write(turn_res.summary + "\n")
            return 0
        stderr.write(f"Turn ended with outcome '{turn_res.outcome}': {turn_res.summary}\n")
        return 1

    finally:
        adapter.disconnect()


def _handle_report(
    parsed: argparse.Namespace,
    stdout: io.TextIOBase | TextIO,
    stderr: io.TextIOBase | TextIO,
) -> int:
    """Handle 'unsql report <turn_id>' subcommand (D-138)."""
    turn_id = getattr(parsed, "turn_id", None)
    if not turn_id:
        stderr.write("Usage: unsql report <turn_id>\n")
        return 1

    reports_dir = get_default_user_data_dir() / "reports"
    report_file = reports_dir / f"{turn_id}.md"

    if report_file.exists():
        stdout.write(report_file.read_text(encoding="utf-8"))
        return 0

    target_path = Path(turn_id)
    if target_path.exists() and target_path.is_file():
        stdout.write(target_path.read_text(encoding="utf-8"))
        return 0

    stderr.write(f"Turn report not found for '{turn_id}'\n")
    return 1


def _handle_sessions(
    parsed: argparse.Namespace,
    stdout: io.TextIOBase | TextIO,
    stderr: io.TextIOBase | TextIO,
) -> int:
    """Handle 'unsql sessions [list | show <id>]' subcommand (D-139, D-93)."""
    action = getattr(parsed, "action", "list") or "list"
    session_id = getattr(parsed, "session_id", None)

    if action == "list":
        sessions = list_audit_sessions()
        stdout.write(format_sessions_table(sessions) + "\n")
        return 0

    if action == "show":
        if not session_id:
            stderr.write("Usage: unsql sessions show <session_id>\n")
            return 1
        try:
            transcript = get_session_transcript(session_id)
            stdout.write(transcript + "\n")
            return 0
        except FileNotFoundError:
            stderr.write(f"Session '{session_id}' not found in audit logs.\n")
            return 1

    stderr.write(f"Unknown sessions action '{action}'. Usage: unsql sessions [list | show <id>]\n")
    return 1


def _handle_ui_server(
    parsed: argparse.Namespace,
    stdin: io.TextIOBase | TextIO,
    stdout: io.TextIOBase | TextIO,
    stderr: io.TextIOBase | TextIO,
) -> int:
    """Handle 'unsql ui-server' subcommand (D-168, Packet 10.4)."""
    adapter = _create_default_adapter(parsed.database_path)
    try:
        broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
        managed = load_managed_policy()
        gateway = ExecutionGateway(
            adapter,
            approval_broker=broker,
            managed_policy=managed,
        )
        actor = Actor(kind="operator", id="ui:operator")
        orchestrator = SessionOrchestrator(gateway=gateway, actor=actor)
        mode_manager = WorkflowModeManager(
            initial_mode=parsed.mode,
            managed_policy=managed,
        )
        app_service = AppService(
            gateway=gateway,
            orchestrator=orchestrator,
            mode_manager=mode_manager,
            actor=actor,
        )
        return run_ui_server(
            app_service,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            session_id=parsed.session_id,
        )
    finally:
        adapter.disconnect()


def _handle_ui(
    _parsed: argparse.Namespace,
    out: io.TextIOBase,
    _err: io.TextIOBase,
) -> int:
    """Print instructions on how to start the Go terminal UI client (D-168, Packet 10.12)."""
    out.write(
        "UNSQL Terminal UI is a native Go client communicating over local stdio (D-168).\n\n"
        "To start the client:\n"
        "  1. Installed binary:   unsql-tui\n"
        "  2. Run from source:    go run ./clients/tui\n"
        "  3. Custom core binary: UNSQL_CORE=unsql unsql-tui\n\n"
        "To start the core UI server directly:\n"
        "  unsql ui-server\n"
    )
    return 0


def _handle_mcp_server(
    parsed: argparse.Namespace,
    _in: io.TextIOBase | TextIO,
    _out: io.TextIOBase | TextIO,
    _err: io.TextIOBase | TextIO,
) -> int:
    """Handle 'unsql mcp-server' subcommand over stdio (D-101, Packet 11.2)."""
    try:
        from unsql.mcp.server import run_mcp_server  # noqa: PLC0415
    except ImportError:
        _err.write(
            "MCP server extra is not installed. Install with: pip install 'unsql[mcp]'\n"
        )
        return 1

    adapter = _create_default_adapter(parsed.database_path)
    try:
        broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
        managed = load_managed_policy()
        gateway = ExecutionGateway(
            adapter,
            approval_broker=broker,
            managed_policy=managed,
        )
        client_name = getattr(parsed, "client_name", "default")
        actor = Actor(kind="mcp", id=f"mcp:{client_name}")
        orchestrator = SessionOrchestrator(gateway=gateway, actor=actor)
        mode_manager = WorkflowModeManager(
            initial_mode=parsed.mode,
            managed_policy=managed,
        )
        app_service = AppService(
            gateway=gateway,
            orchestrator=orchestrator,
            mode_manager=mode_manager,
            actor=actor,
        )
        run_mcp_server(app_service, client_name=client_name)
        return 0
    finally:
        adapter.disconnect()


def _handle_doctor(
    parsed: argparse.Namespace,
    stdout: io.TextIOBase | TextIO,
    _stderr: io.TextIOBase | TextIO,
) -> int:
    """Handle 'unsql doctor' diagnostics and system health reporting (D-107)."""
    fmt = getattr(parsed, "format", "text") or "text"
    report = collect_doctor_report()
    if fmt == "json":
        stdout.write(json.dumps(asdict(report), indent=2) + "\n")
    else:
        stdout.write(format_doctor_report(report) + "\n")
    return 0 if report.ready else 1


def _handle_audit(
    parsed: argparse.Namespace,
    stdout: io.TextIOBase | TextIO,
    stderr: io.TextIOBase | TextIO,
) -> int:
    """Handle 'unsql audit purge <session_id>' retention management (D-107)."""
    action = getattr(parsed, "audit_action", None)
    if action == "purge":
        session_id = getattr(parsed, "session_id", None)
        if not session_id:
            stderr.write("Usage: unsql audit purge <session_id> [--reason <reason>]\n")
            return 1
        reason = getattr(parsed, "reason", "Operator explicit purge") or "Operator explicit purge"
        user_data = get_default_user_data_dir()
        audit_dir = user_data / "audit"
        actor = Actor(kind="operator", id="cli:audit_purge")
        res = purge_audit_session(session_id, audit_dir=audit_dir, reason=reason, actor=actor)
        if res.deleted:
            stdout.write(f"OK: {res.details}\nTombstone: {res.tombstone_hash}\n")
            return 0
        stderr.write(f"Purge failed: {res.details}\n")
        return 1

    stderr.write("Usage: unsql audit purge <session_id> [--reason <reason>]\n")
    return 1


def run_cli(
    args: Sequence[str] | None = None,
    *,
    stdin: io.TextIOBase | None = None,
    stdout: io.TextIOBase | None = None,
    stderr: io.TextIOBase | None = None,
) -> tuple[int, str, str]:
    """In-process execution of CLI commands returning (exit_code, stdout_str, stderr_str)."""
    parser = build_cli_parser()
    raw_args = list(args) if args is not None else sys.argv[1:]

    out_buf = stdout if stdout is not None else io.StringIO()
    err_buf = stderr if stderr is not None else io.StringIO()
    in_buf = stdin if stdin is not None else io.StringIO()

    try:
        parsed = parser.parse_args(raw_args)
    except SystemExit as sys_exit:
        exit_val = 0 if sys_exit.code is None else int(sys_exit.code)
        out_str = out_buf.getvalue() if isinstance(out_buf, io.StringIO) else ""
        err_str = err_buf.getvalue() if isinstance(err_buf, io.StringIO) else ""
        return exit_val, out_str, err_str

    code = 0
    if not parsed.subcommand:
        parser.print_help(out_buf)
    elif parsed.subcommand == "run":
        code = _handle_run(parsed, out_buf, err_buf)
    elif parsed.subcommand == "report":
        code = _handle_report(parsed, out_buf, err_buf)
    elif parsed.subcommand == "sessions":
        code = _handle_sessions(parsed, out_buf, err_buf)
    elif parsed.subcommand == "ui-server":
        code = _handle_ui_server(parsed, in_buf, out_buf, err_buf)
    elif parsed.subcommand == "ui":
        code = _handle_ui(parsed, out_buf, err_buf)
    elif parsed.subcommand == "doctor":
        code = _handle_doctor(parsed, out_buf, err_buf)
    elif parsed.subcommand == "audit":
        code = _handle_audit(parsed, out_buf, err_buf)
    elif parsed.subcommand == "mcp-server":
        code = _handle_mcp_server(parsed, in_buf, out_buf, err_buf)
    else:
        out_buf.write(
            f"Subcommand '{parsed.subcommand}' will be available in later workflow packets.\n"
        )

    out_str = out_buf.getvalue() if isinstance(out_buf, io.StringIO) else ""
    err_str = err_buf.getvalue() if isinstance(err_buf, io.StringIO) else ""
    return code, out_str, err_str


def main(argv: Sequence[str] | None = None) -> int:
    """Standard console script entry point."""
    raw_args = list(argv) if argv is not None else sys.argv[1:]
    if raw_args and raw_args[0] == "ui-server":
        parser = build_cli_parser()
        parsed = parser.parse_args(raw_args)
        return _handle_ui_server(parsed, sys.stdin, sys.stdout, sys.stderr)
    if raw_args and raw_args[0] == "mcp-server":
        parser = build_cli_parser()
        parsed = parser.parse_args(raw_args)
        return _handle_mcp_server(parsed, sys.stdin, sys.stdout, sys.stderr)

    code, out, err = run_cli(argv)
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return code
