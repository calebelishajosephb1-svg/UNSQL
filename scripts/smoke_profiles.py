"""Discover and reconnect to the repository's ephemeral loopback fixtures.

For public CI only. The launcher creates a single labelled test profile and
random credentials on its own hosted runner. No external DSN or user data.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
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
PROFILES = {
    "core": ("postgres", "mysql", "mariadb"),
    "clickhouse": ("clickhouse",),
    "mssql": ("mssql",),
    "db2": ("db2",),
}
NAMES = {e: e.upper() for engines in PROFILES.values() for e in engines}
NAMES["postgres"] = "POSTGRES"
FIXTURE_USERS = {"db2": "unsqlqa", "mssql": "unsql_probe"}


class FixtureError(RuntimeError):
    """An operator-safe stage label. Never include a driver error or locator."""


def require(ok: bool, description: str) -> None:
    if not ok:
        raise FixtureError(description)


def query(adapter, directory: Path) -> None:
    try:
        require(adapter.health_check().ok, "native health check")
        app = AppService(gateway=ExecutionGateway(adapter), user_data_dir=directory)
        source = " FROM SYSIBM.SYSDUMMY1" if adapter.context.engine == "db2" else ""
        turn = app.execute_turn("SELECT 86753 AS probe" + source)
        require(turn.outcome == "Success", "read execution")
        rows = turn.step_results[-1].get("rows", [])
        require(len(rows) == 1 and list(rows[0].values()) == [86753], "independent value")
    finally:
        adapter.disconnect()


def verify(engine: str, directory: Path) -> None:
    port = 3307 if engine == "mariadb" else ENGINES[engine].port
    found = next(row for row in discover_local() if row["engine"] == engine)
    require(found["installed"] and found["listener"], "driver and local service discovery")
    require(found["port"] == port, "fixture port")
    draft = ConnectionDraft(
        engine=engine,
        host="127.0.0.1",
        port=found["port"],
        database="unsqldb" if engine == "db2" else "unsql_test_db",
        user=FIXTURE_USERS.get(engine, "unsql_admin"),
        password=SecretStr(os.environ[NAMES[engine] + "_PROBE_PASSWORD"]),
        alias="probe-" + engine,
    )
    store = LocalConnections(directory, _create_default_adapter)
    if ENGINES[engine].catalog:
        print(engine, "checking catalog", flush=True)
        catalog = store.browse(draft)
        require(draft.database in catalog, "authenticated database list")
    else:
        print(engine, "opens a named database directly; no server-wide directory", flush=True)
    print(engine, "opening profile", flush=True)
    adapter = store.connect(draft, save=True)
    require(adapter.context.engine == engine, "selected adapter")
    query(adapter, directory)
    store.remember(draft.alias)
    # A new service must recreate the adapter using the OS credential store.
    reopened = LocalConnections(directory, _create_default_adapter)
    require(reopened.startup_alias() == draft.alias, "startup preference")
    print(engine, "reopening profile", flush=True)
    record = reopened.profile_factories()[reopened.startup_alias()]()
    require(record.context.engine == engine, "reconnected adapter")
    query(record, directory)
    directory_check = "catalog" if ENGINES[engine].catalog else "named database"
    print(
        engine,
        "driver, listener,",
        directory_check,
        "keychain, reopen and query verified",
        flush=True,
    )


def isolate_fixture(name: str) -> str:
    """Return the immutable fixture ID only if it belongs to the expected test profile."""
    result = subprocess.run(
        [
            "docker",
            "ps",
            "--no-trunc",
            "--filter",
            "label=com.unsql.test=true",
            "--filter",
            "label=com.unsql.engine=" + name,
            "--filter",
            "label=com.unsql.profile=" + name,
            "--format",
            "{{.ID}}",
        ],
        capture_output=True,
        timeout=20,
        check=True,
        text=True,
    )
    ids = result.stdout.splitlines()
    require(
        len(ids) == 1 and len(ids[0]) == 64 and all(c in "0123456789abcdef" for c in ids[0]),
        "single labelled fixture",
    )
    return ids[0]


def fixture_command(cid, *args, stdin="", stage="provision login"):
    """Execute only owner-approved fixture setup. Keep SQL and credentials off argv."""
    result = subprocess.run(
        ["docker", "exec", "-i", cid, *args],
        input=stdin,
        capture_output=True,
        timeout=90,
        check=False,
        text=True,
    )
    if result.returncode:
        text = (result.stdout + result.stderr).lower()
        markers = ("sql0551n", "sql1060n", "sql1024n", "sql1013n", "sql1092n", "sql30082n",
                   "db21034e", "permission denied", "already exists", "command not found",
                   "authentication token manipulation error")
        issue = next((m for m in markers if m in text), "")
        if not issue:
            code = re.search(r"\b(?:sql|db2|cli)\d{4,5}[a-z]\b", text)
            issue = code.group() if code else "unclassified"
        raise FixtureError(f"{stage} (exit {result.returncode}, {issue})")


def safe_result(error: Exception) -> str:
    """Driver diagnostics can include a full locator. Emit only a category."""
    if isinstance(error, FixtureError):
        return str(error)
    codes = {
        "driver-load": ("im002", "im003", "can't open lib", "cannot open shared object file"),
        "certificate": ("certificate verify", "ssl provider", "certificate chain"),
        "login": ("28000", "18456", "sql30082n", "sql1060n"),
        "timeout": ("hyt00", "hyt01", "unable to complete login"),
        "network": ("08001", "sql30081n"),
        "catalog-read": ("permission was denied", "sql0551n", "42000"),
        "unsupported-operation": ("hyc00", "im001", "0a000"),
    }
    for failure in (error, error.__cause__):
        if failure is not None:
            detail = str(failure).casefold()
            for category, tags in codes.items():
                if any(code in detail for code in tags):
                    return category
    return type(error).__name__


def prepare_probe(name: str, scratch: Path) -> None:
    if name not in FIXTURE_USERS:
        return
    cid = isolate_fixture(name)
    login = FIXTURE_USERS[name]
    account_secret = os.environ[NAMES[name] + "_PROBE_PASSWORD"]
    if name == "db2":
        fixture_command(cid, "useradd", "-m", "-s", "/bin/bash", login, stage="create probe user")
        fixture_command(cid, "chpasswd", stage="activate probe user", stdin=f"{login}:{account_secret}\n")
        fixture_command(
            cid,
            "su",
            "-",
            "db2inst1",
            "-c",
            'file=$(mktemp); trap \'rm -f "$file"\' EXIT; '
            'cat > "$file" && db2 -tvf "$file"',
            stdin="CONNECT TO unsqldb;\nGRANT CONNECT ON DATABASE TO USER unsqlqa;\nCONNECT RESET;\n",
            stage="database CONNECT grant",
        )
        return

    # The image provides the licensed ODBC runtime already. Only use a
    # private, job-local registration. Do not modify any system driver store.
    private = scratch / "driver"
    private.mkdir(mode=0o700)
    subprocess.run(
        ["docker", "cp", cid + ":/opt/microsoft/msodbcsql18/.", str(private)],
        capture_output=True,
        timeout=60,
        check=True,
    )
    (library,) = (private / "lib64").glob("libmsodbcsql-*.so.*")
    config = scratch / "odbcinst.ini"
    config.write_text(
        "[ODBC Driver 18 for SQL Server]\nDriver=" + str(library) + "\n", encoding="utf-8"
    )
    os.environ["ODBCSYSINI"] = str(scratch)
    import ctypes
    # The image contains unixODBC, while the clean runner may not. Preload
    # its runtime from the same disposable image without installing a driver.
    for dependency in ("libltdl.so.7", "libodbcinst.so.2"):
        target = private / dependency
        subprocess.run(
            ["docker", "cp", "-L", cid + ":/usr/lib/x86_64-linux-gnu/" + dependency, str(target)],
            capture_output=True, timeout=30, check=True,
        )
        ctypes.CDLL(str(target), mode=ctypes.RTLD_GLOBAL)
    try:
        ctypes.CDLL(str(library))
    except OSError:
        dependencies = subprocess.run(
            ["ldd", str(library)], capture_output=True, text=True, check=False, timeout=20
        )
        missing = [
            line.strip().split(" ", 1)[0]
            for line in dependencies.stdout.splitlines()
            if "=> not found" in line
        ]
        allowed = {"libodbcinst.so.2", "libodbc.so.2", "libltdl.so.7", "libgssapi_krb5.so.2"}
        print("mssql missing dependencies:", ", ".join(x for x in missing if x in allowed) or "other",
              flush=True)
        raise
    print("mssql private ODBC runtime loaded", flush=True)
    fixture_command(
        cid,
        "bash",
        "-ec",
        'export SQLCMDPASSWORD="$MSSQL_SA_PASSWORD"; '
        "exec /opt/mssql-tools18/bin/sqlcmd -C -b -S localhost -U sa",
        stdin=(
            "CREATE DATABASE unsql_test_db;\nGO\n"
            f"CREATE LOGIN [{login}] WITH PASSWORD = '{account_secret}', DEFAULT_DATABASE=unsql_test_db;\nGO\n"
            f"USE unsql_test_db;\nCREATE USER [{login}] FOR LOGIN [{login}];\nGO\n"
        ),
    )


def manage(action: str, *params: str) -> bool:
    return (
        subprocess.run(
            [sys.executable, str(ROOT / "scripts/dbs.py"), action, *params],
            cwd=ROOT,
            capture_output=True,
            timeout=390,
            check=False,
        ).returncode
        == 0
    )


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("profile", choices=PROFILES)
    name = args.parse_args().profile
    required = {
        "GITHUB_ACTIONS": "true",
        "RUNNER_ENVIRONMENT": "github-hosted",
        "RUNNER_OS": "Linux",
    }
    if (
        any(os.getenv(k) != v for k, v in required.items())
        or (ROOT / "tests/docker/.env").exists()
        or os.getenv("GITHUB_REPOSITORY", "").casefold() != "calebelishajosephb1-svg/unsql"
    ):
        raise SystemExit("Run only on a clean GitHub-hosted Linux job")
    if name in FIXTURE_USERS:
        require(os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch", "manual licence acceptance")
        require(os.getenv("GITHUB_REF") == "refs/heads/main", "reviewed main only")
        require(
            os.getenv("GITHUB_ACTOR")
            and os.getenv("GITHUB_ACTOR") == os.getenv("GITHUB_REPOSITORY_OWNER"),
            "owner approval",
        )
        require(os.getenv("UNSQL_FIXTURE_TERMS") == name, "specific owner acceptance")
        os.environ["DB2_LICENSE" if name == "db2" else "MSSQL_ACCEPT_EULA"] = (
            "accept" if name == "db2" else "Y"
        )
    # Keep credentials in this process tree for the lifetime of the isolated databases.
    for variable in NAMES.values():
        seed = secrets.token_hex(18) + "Z9q"
        os.environ[variable + "_TEST_PASSWORD"] = seed
        os.environ[variable + "_PROBE_PASSWORD"] = (
            secrets.token_hex(12) + "Z9q" if variable in {"MSSQL", "DB2"} else seed
        )
    os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    os.environ["no_proxy"] = os.environ["NO_PROXY"]
    logging.disable(logging.CRITICAL)
    failed = []
    try:
        print(name, "starting labelled fixture", flush=True)
        require(manage("up", name), "fixture startup")
        with tempfile.TemporaryDirectory(prefix="unsql-catalog-") as scratch:
            state = Path(scratch)
            os.environ["UNSQL_DATA_DIR"] = str(state)
            prepare_probe(name, state)
            for engine in PROFILES[name]:
                for attempt in range(3):
                    try:
                        verify(engine, state / engine)
                        break
                    except Exception as exc:
                        if attempt == 2:
                            print(
                                engine,
                                "verification failed",
                                safe_result(exc),
                            )
                            failed.append(engine)
                        else:
                            time.sleep(2)
            for file in state.rglob("*"):
                if file.is_file() and not file.is_symlink():
                    content = file.read_bytes()
                    for variable in NAMES.values():
                        for suffix in ("_TEST_PASSWORD", "_PROBE_PASSWORD"):
                            require(
                                os.environ[variable + suffix].encode() not in content,
                                "credential in local state",
                            )
    finally:
        require(manage("down"), "labelled fixture cleanup")
    return int(bool(failed))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        step = safe_result(error)
        print("Connection verification stopped:", step, file=sys.stderr)
        sys.exit(1)
