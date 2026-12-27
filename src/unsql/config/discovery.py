"""Read-only discovery of database candidates. No network credentials or project scripts."""

from __future__ import annotations

import importlib
import ipaddress
import re
import shutil
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress

# Match basenames exactly. Never execute a binary found via PATH.
MARIADB_ALT = 3307
DYNAMIC_PORT_MINIMUM = 49152
MYSQL_CLASSIC = 3306
SERVER_NAMES = {
    "postgres": ("postgres", "postmaster"),
    "mysql": ("mysqld",),
    "mariadb": ("mariadbd",),
    "mssql": ("sqlservr",),
    "oracle": ("tnslsnr",),
    "db2": ("db2sysc", "db2syscs"),
    "clickhouse": ("clickhouse-server", "clickhouse"),
}
SERVICES = {
    "oracle": r"oracle.+tnslistener.*|oracleservice.+",
    "mssql": r"mssqlserver|mssql[$].+",
    "postgres": r"postgresql(?:-.*)?",
    "mysql": r"mysql\d*",
    "mariadb": r"mariadb\d*",
    "db2": r"db2(?:[-_ ].+)?",
    "clickhouse": r"clickhouse-server",
}


def _is_local_listener(address: str) -> bool:
    try:
        here = ipaddress.ip_address(address.split("%", maxsplit=1)[0])
    except ValueError:
        return False
    return here.is_loopback or here.is_unspecified


def _inventory() -> tuple[dict[str, set[int]], set[str]]:
    """Read port ownership without elevation. Ignore inaccessible and stale OS records."""
    by_port: dict[str, set[int]] = {name: set() for name in SERVER_NAMES}
    installed = {
        key for key, names in SERVER_NAMES.items() if any(shutil.which(binary) for binary in names)
    }
    try:
        import psutil  # noqa: PLC0415
    except ImportError:
        return by_port, installed

    process_map: dict[int, str] = {}
    with suppress(OSError, psutil.Error):
        for proc in psutil.process_iter(["pid", "name"]):
            name = (proc.info.get("name") or "").casefold().removesuffix(".exe")
            for engine, names in SERVER_NAMES.items():
                if name in names:
                    installed.add(engine)
                    process_map[proc.pid] = engine
    if sys.platform == "win32":
        with suppress(OSError, psutil.Error):
            for service in psutil.win_service_iter():
                for engine, pattern in SERVICES.items():
                    if re.fullmatch(pattern, service.name(), re.I):
                        installed.add(engine)
                        with suppress(OSError, psutil.Error):
                            if service.pid() and not (
                                engine == "oracle" and "listener" not in service.name().lower()
                            ):
                                process_map[service.pid()] = engine

    with suppress(OSError, psutil.Error):
        for link in psutil.net_connections(kind="tcp"):
            if (
                link.status == psutil.CONN_LISTEN
                and link.pid in process_map
                and link.laddr
                and _is_local_listener(link.laddr.ip)
            ):
                by_port[process_map[link.pid]].add(link.laddr.port)
    return by_port, installed


def _listens(port: int) -> bool:
    for address in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((address, port), timeout=0.12):
                return True
        except OSError:
            continue
    return False


def _driver_status(engine: str, driver: str) -> tuple[bool, str]:
    try:
        if engine == "db2":
            client = importlib.import_module("unsql.engines.db2")
            if getattr(client, "ibm_db", None) is None:
                return False, "Db2 CLI runtime unavailable"
        else:
            client = importlib.import_module(driver)
        if engine in {"access", "mssql"}:
            name = (
                "Microsoft Access Driver (*.mdb, *.accdb)"
                if engine == "access"
                else "ODBC Driver 18 for SQL Server"
            )
            if name not in client.drivers():
                return False, "Requires " + name
    except (ImportError, AttributeError, OSError, RuntimeError):
        return False, "Database client unavailable on this platform"
    return True, ""


def inspect_local(options, standard_ports) -> list[dict]:
    """Keep listening socket, service installation and adapter health distinct."""
    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="unsql-loopback") as pool:
        ports = {p: pool.submit(_listens, p) for p in standard_ports}
        by_engine, services = _inventory()
        listening = {p for p, probe in ports.items() if probe.result()}
    entries = []
    for engine, choice in options.items():
        if engine == "access" and sys.platform != "win32":
            continue
        default = MARIADB_ALT if engine == "mariadb" and MARIADB_ALT in listening else choice.port
        preferred = sorted(by_engine.get(engine, ()))
        # A process can also own admin and metrics endpoints. Keep an observed
        # default first, and preserve manual entry for every other candidate.
        if engine == "oracle":
            # oracle.exe listens on ephemeral IPC and process ports as well as
            # the TNS endpoint. Only an actual listener process identifies TNS.
            preferred = [p for p in preferred if p == default or p < DYNAMIC_PORT_MINIMUM]
        if engine == "mysql" and MYSQL_CLASSIC not in preferred:
            # The X protocol and administration ports cannot handle a classic PyMySQL handshake.
            preferred = [p for p in preferred if p not in {33060, 33062}]
        port = default if not preferred or default in preferred else preferred[0]
        if engine == "mysql" and port in by_engine.get("mariadb", set()):
            inferred = False
        elif engine == "mariadb" and port in by_engine.get("mysql", set()):
            inferred = False
        else:
            inferred = port in listening
        installed, issue = _driver_status(engine, choice.driver)
        entries.append(
            {
                "engine": engine,
                "label": choice.label,
                "port": port,
                "installed": installed,
                "issue": issue,
                "listener": bool(preferred) or inferred,
                "server_detected": engine in services,
                "observed_ports": preferred,
                "can_browse": bool(choice.catalog) or not choice.port,
                "initial_database": choice.initial_database,
            }
        )
    return entries
