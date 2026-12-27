"""Discover and reconnect to the repository's ephemeral loopback fixtures.

For public CI only. The launcher creates a single labelled test profile and
random credentials on its own hosted runner. No external DSN or user data.
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from pydantic import SecretStr

from unsql.cli import _create_default_adapter
from unsql.config.connections import ENGINES, ConnectionDraft, discover_local
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.local_connections import LocalConnections
from unsql.workflow.app_service import AppService

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {"core": ("postgres", "mysql", "mariadb"), "clickhouse": ("clickhouse",)}
NAMES = {"postgres": "POSTGRES", "mariadb": "MARIADB", "mysql": "MYSQL", "clickhouse": "CLICKHOUSE"}


def require(ok: bool, description: str) -> None:
    if not ok:
        raise RuntimeError(description)


def query(adapter, directory: Path) -> None:
    try:
        require(adapter.health_check().ok, "native health check")
        app = AppService(gateway=ExecutionGateway(adapter), user_data_dir=directory)
        turn = app.execute_turn("SELECT 86753 AS probe")
        require(turn.outcome == "Success", "read execution")
        rows = turn.step_results[-1].get("rows", [])
        require(len(rows) == 1 and list(rows[0].values()) == [86753], "independent value")
    finally:
        adapter.disconnect()


def verify(engine: str, directory: Path) -> None:
    port = 3307 if engine == 'mariadb' else ENGINES[engine].port
    found = next(row for row in discover_local() if row["engine"] == engine)
    require(found["installed"] and found["listener"], "driver and local service discovery")
    require(found["port"] == port, "fixture port")
    draft = ConnectionDraft(
        engine=engine, host="127.0.0.1", port=found["port"], database="unsql_test_db",
        user="unsql_admin", password=SecretStr(os.environ[NAMES[engine] + "_TEST_PASSWORD"]),
        alias="probe-" + engine,
    )
    store = LocalConnections(directory, _create_default_adapter)
    catalog = store.browse(draft)
    require(draft.database in catalog, "authenticated database list")
    adapter = store.connect(draft, save=True)
    require(adapter.context.engine == engine, "selected adapter")
    query(adapter, directory)
    store.remember(draft.alias)
    # A new service must recreate the adapter using the OS credential store.
    reopened = LocalConnections(directory, _create_default_adapter)
    require(reopened.startup_alias() == draft.alias, "startup preference")
    record = reopened.profile_factories()[reopened.startup_alias()]()
    require(record.context.engine == engine, "reconnected adapter")
    query(record, directory)
    print(engine, "driver, listener, catalog, keychain, reopen and query verified", flush=True)


def manage(action: str, *params: str) -> bool:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/dbs.py"), action, *params],
        cwd=ROOT, capture_output=True, timeout=390, check=False,
    ).returncode == 0


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("profile", choices=PROFILES)
    name = args.parse_args().profile
    required = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted", "RUNNER_OS": "Linux"}
    if (
        any(os.getenv(k) != v for k, v in required.items())
        or (ROOT / "tests/docker/.env").exists()
        or os.getenv("GITHUB_REPOSITORY", "").casefold() != "calebelishajosephb1-svg/unsql"
    ):
        raise SystemExit("Run only on a clean GitHub-hosted Linux job")
    # Keep credentials in this process tree for the lifetime of the isolated databases.
    for variable in NAMES.values():
        os.environ[variable + "_TEST_PASSWORD"] = secrets.token_hex(24)
    os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    os.environ["no_proxy"] = os.environ["NO_PROXY"]
    logging.disable(logging.CRITICAL)
    failed = []
    try:
        require(manage("up", name), "fixture startup")
        with tempfile.TemporaryDirectory(prefix="unsql-catalog-") as scratch:
            state = Path(scratch)
            os.environ["UNSQL_DATA_DIR"] = str(state)
            for engine in PROFILES[name]:
                for attempt in range(3):
                    try:
                        verify(engine, state / engine)
                        break
                    except Exception as exc:
                        if attempt == 2:
                            print(engine, "verification failed", type(exc).__name__)
                            failed.append(engine)
                        else:
                            time.sleep(2)
            for file in state.rglob("*"):
                if file.is_file():
                    content = file.read_bytes()
                    for variable in NAMES.values():
                        require(os.environ[variable + "_TEST_PASSWORD"].encode() not in content,
                                "credential in local state")
    finally:
        require(manage("down"), "labelled fixture cleanup")
    return int(bool(failed))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print("Connection verification stopped:", type(error).__name__, file=sys.stderr)
        sys.exit(1)
