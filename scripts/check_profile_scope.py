"""Route the unmodified shared prompts against three scratch files without provider calls.

This check covers profile selection, status and a fresh identity query only.
It never awards a CASES pass or submits a campaign write.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from check_engine_cases import inventory

from unsql.cli import _create_default_adapter
from unsql.runtime.gateway import ExecutionGateway
from unsql.uiserver.server import UIServer
from unsql.workflow.app_service import AppService


def provision(directory: Path, engine: str):
    """The test oracle owns synthetic identity markers. Never open operator files."""
    if engine == "access" and sys.platform != "win32":
        raise RuntimeError("Use the native Windows ACE provider for Access.")
    ext = {"access": ".accdb", "sqlite": ".sqlite", "duckdb": ".duckdb"}[engine]
    targets = {name: directory / (name + ext) for name in ("db1", "db2", "db3")}
    for alias, path in targets.items():
        if path.exists():
            raise FileExistsError
        if engine == "access":
            # ADOX provisions only the disposable Access fixture. No VBA or Office automation.
            script = """
$ErrorActionPreference="Stop"
$catalog=New-Object -ComObject ADOX.Catalog
$null=$catalog.Create("Provider=Microsoft.ACE.OLEDB.12.0;Data Source=$env:UNSQL_ACE_FIXTURE;")
$link=$catalog.ActiveConnection
try {
    $null=$link.Execute("CREATE TABLE identity_probe (marker TEXT(8) NOT NULL);")
    $null=$link.Execute("INSERT INTO identity_probe (marker) VALUES ('$env:UNSQL_PROBE_ALIAS');")
} finally {
    $link.Close()
}
"""
            powershell = (
                Path(os.environ["SYSTEMROOT"])
                / "System32"
                / "WindowsPowerShell"
                / "v1.0"
                / "powershell.exe"
            )
            subprocess.run(  # noqa: S603 - absolute system path, constant script, no prompt content
                [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                timeout=40,
                capture_output=True,
                check=True,
                env=dict(os.environ, UNSQL_ACE_FIXTURE=str(path), UNSQL_PROBE_ALIAS=alias),
            )
        else:
            if engine == "duckdb":
                import duckdb  # noqa: PLC0415 - optional native engine

                connect = duckdb.connect
            else:
                connect = sqlite3.connect
            with closing(connect(str(path))) as conn:
                conn.execute("CREATE TABLE identity_probe (marker TEXT NOT NULL)")
                conn.execute("INSERT INTO identity_probe VALUES (?)", (alias,))
                conn.commit()
    return targets


def verify(cases, folder, output, engine="sqlite"):
    profiles = provision(folder, engine)
    gateway = ExecutionGateway(_create_default_adapter(":memory:"))
    service = AppService(gateway=gateway, user_data_dir=folder)
    ui = UIServer(service, stdin=io.StringIO(), stdout=io.StringIO(), stderr=io.StringIO())
    service.connection_profiles = {
        name: (lambda p=file: _create_default_adapter(f"{engine}://{p.as_posix()}"))
        for name, file in profiles.items()
    }
    prepared = []

    def intercept(text: str, _tid: str) -> None:
        prepared.append(text)

    ui._clarify_intent = intercept
    mismatches = 0
    try:
        for case in cases.values():
            if case.profile == "native":
                continue
            prior = service.active_profile
            capture = io.StringIO()
            ui.stdout = capture
            # Observe the input delivered to clarification, without selecting a model or answering.
            prepared.clear()
            ui._prepare_request(case.prompt, case.code)
            label = service.active_profile
            blocked = not prepared
            frames = [json.loads(line) for line in capture.getvalue().splitlines()]
            # The sole intentional pause is the third database setup. Every
            # other request must reach the expected target and identity read.
            if blocked:
                good = (
                    case.code == "MB-0003"
                    and label == prior
                    and bool(ui._last_prepare_message)
                    and any(
                        f.get("event_type") == "profile_result"
                        and f["payload"]["success"] is False
                        and f["payload"].get("open_setup") is True
                        and f["payload"].get("alias") == case.profile
                        for f in frames
                    )
                )
            else:
                status = service.get_connection_info(include_tables=False)
                proof = service.execute_turn("SELECT marker FROM identity_probe")
                found = [
                    list(row.values())
                    for step in proof.step_results
                    for row in step.get("rows", [])
                ]
                good = (
                    case.code != "MB-0003"
                    and proof.outcome == "Success"
                    and found == [[case.profile]]
                    and case.profile == label
                    and status["database"] == profiles[case.profile].name
                    and status["engine"] == engine
                )
                if prior != label:
                    good &= any(
                        f.get("type") == "status"
                        and f.get("database_name") == status["database"]
                        and f.get("connection_id") == gateway.connection_id
                        for f in frames
                    )
            mismatches += int(not good)
            print(
                json.dumps(
                    {
                        "case": case.code,
                        "lane": "profile-routing",
                        "engine": engine,
                        "expected": case.profile,
                        "active": label,
                        "stopped_before_planning": blocked,
                        "verified": good,
                    }
                ),
                file=output,
                flush=True,
            )
            if not good:
                raise RuntimeError(f"Target identity or routing mismatch: {case.code}")
    finally:
        gateway.adapter.disconnect()
    return mismatches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine", choices=("sqlite", "access", "duckdb"), default="sqlite")
    args = parser.parse_args()
    logging.getLogger("sqlglot").setLevel(logging.ERROR)
    index = inventory(args.directory)
    with tempfile.TemporaryDirectory() as name, args.output.open("x", encoding="utf-8") as output:
        failures = verify(index["sqlite"], Path(name), output, args.engine)
    print("Profile probe completed; no model calls, no case verdicts.")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
