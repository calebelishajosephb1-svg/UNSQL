"""Live end-to-end UI-server CRUD & approval matrix for UNSQL.

Drives the real `unsql ui-server` subprocess over newline-delimited JSON
(the exact protocol the Go TUI speaks):
  1. Connect and save a profile (`connection_setup` action=save)
  2. Spawn a fresh `ui-server` and reconnect via the saved profile
  3. List tables (`/tables`)
  4. Switch to Build workflow (`/workflow build`)
  5. CREATE, INSERT, SELECT, UPDATE, DELETE, DROP a uniquely named test table
     answering every real `approval_request` challenge (including typed confirmation)
  6. Disconnect and clean up the disposable profile

Never prints, logs, or stores passwords.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class EngineSpec:
    engine: str
    host: str
    port: int
    user: str
    password: str
    database: str
    create_sql: str
    insert_sql: str
    select_sql: str
    update_sql: str
    verify_update_sql: str
    delete_sql: str
    drop_sql: str
    table_name: str
    alias: str


def make_spec(
    engine: str,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    user: str = "",
    password: str = "",
    database: str = "",
) -> EngineSpec:
    table = f"unsql_t101_{secrets.token_hex(4)}"
    if engine == "oracle":
        create_sql = f"CREATE TABLE {table} (id NUMBER PRIMARY KEY, label VARCHAR2(64))"
    elif engine == "access":
        create_sql = f"CREATE TABLE [{table}] (id INTEGER PRIMARY KEY, label TEXT(64))"
    elif engine == "mssql":
        create_sql = f"CREATE TABLE {table} (id INT PRIMARY KEY, label NVARCHAR(64))"
    elif engine == "db2":
        create_sql = f"CREATE TABLE {table} (id INT NOT NULL PRIMARY KEY, label VARCHAR(64))"
    else:
        create_sql = f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, label VARCHAR(64))"

    t = f"[{table}]" if engine == "access" else table
    return EngineSpec(
        engine=engine,
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        create_sql=create_sql,
        insert_sql=f"INSERT INTO {t} (id, label) VALUES (1, 'initial')",
        select_sql=f"SELECT id, label FROM {t}",
        update_sql=f"UPDATE {t} SET label = 'updated' WHERE id = 1",
        verify_update_sql=f"SELECT label FROM {t} WHERE id = 1",
        delete_sql=f"DELETE FROM {t} WHERE id = 1",
        drop_sql=f"DROP TABLE {t}",
        table_name=table,
        alias=f"live-{engine}-{secrets.token_hex(2)}",
    )


class UiServerClient:
    def __init__(self, cmd: list[str], env: dict[str, str]) -> None:
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
        )
        self._seq = 0
        self._frames: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._eof = False
        self._stderr: list[str] = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue
            with self._cv:
                self._frames.append(frame)
                self._cv.notify_all()
        with self._cv:
            self._eof = True
            self._cv.notify_all()

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr.append(line.rstrip())

    def send(self, payload: dict[str, Any]) -> str:
        self._seq += 1
        fid = f"f{self._seq}"
        frame = {"schema_version": "1.0", "frame_id": fid, **payload}
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(frame) + "\n")
        self.proc.stdin.flush()
        return fid

    def wait_for(self, predicate, timeout: float = 45.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        with self._cv:
            while True:
                for i, frame in enumerate(self._frames):
                    if predicate(frame):
                        return self._frames.pop(i)
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._eof:
                    stderr_tail = "\n".join(self._stderr[-15:])
                    raise TimeoutError(
                        f"Timed out waiting for UI server frame. "
                        f"Recent frames={self._frames[-5:]} stderr={stderr_tail!r}"
                    )
                self._cv.wait(timeout=min(remaining, 0.25))

    def hello(self) -> dict[str, Any]:
        self.send({"type": "hello", "client_name": "live-matrix", "client_version": "1.0.1"})
        return self.wait_for(lambda f: f.get("type") == "hello_ack")

    def run_turn(self, prompt: str, *, approve: bool = True, timeout: float = 45.0) -> dict[str, Any]:
        rid = f"req-{self._seq + 1}"
        self.send({"type": "submit_request", "request_id": rid, "prompt": prompt})
        deadline = time.monotonic() + timeout
        approvals = 0
        rows: list[dict[str, Any]] = []
        last_event: dict[str, Any] = {}
        while time.monotonic() < deadline:
            frame = self.wait_for(
                lambda f: (
                    f.get("type") in {"approval_request", "error", "event"}
                ),
                timeout=max(0.5, deadline - time.monotonic()),
            )
            ftype = frame.get("type")
            if ftype == "approval_request":
                approvals += 1
                resp: dict[str, Any] = {
                    "type": "approval_response",
                    "request_id": rid,
                    "challenge_id": frame["challenge_id"],
                    "approved": approve,
                }
                if frame.get("requires_typed_confirmation"):
                    resp["typed_confirmation"] = frame.get("expected_confirmation_text")
                self.send(resp)
            elif ftype == "error":
                raise RuntimeError(f"UI server error for {prompt!r}: {frame}")
            elif ftype == "event":
                last_event = frame
                ev_type = frame.get("event_type")
                payload = frame.get("payload") or {}
                if ev_type == "query_result" and isinstance(payload.get("rows"), list):
                    rows = payload["rows"]
                elif ev_type == "turn_result":
                    outcome = str(payload.get("outcome", ""))
                    if outcome != "Success":
                        raise RuntimeError(f"Turn {outcome} for {prompt!r}: {payload}")
                    self.wait_for(
                        lambda f: f.get("type") == "status" and f.get("active_turn_id") is None,
                        timeout=10.0,
                    )
                    time.sleep(0.1)
                    return {"approvals": approvals, "rows": rows, "payload": payload, "event": last_event}
        raise TimeoutError(f"Turn timed out for {prompt!r}")

    def run_command(self, name: str, args: str = "", timeout: float = 30.0) -> dict[str, Any]:
        line = f"/{name} {args}".strip()
        self.send({"type": "command", "command_line": line})
        return self.wait_for(
            lambda f: f.get("type") == "error"
            or (f.get("type") == "event" and f.get("event_type") == "command_result"),
            timeout=timeout,
        )

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def exercise_engine(cmd: list[str], spec: EngineSpec) -> dict[str, Any]:
    result: dict[str, Any] = {
        "engine": spec.engine,
        "status": "fail",
        "steps": [],
        "error": "",
    }
    with tempfile.TemporaryDirectory(prefix=f"unsql-live-{spec.engine}-") as data_dir:
        env = dict(os.environ)
        env["UNSQL_DATA_DIR"] = data_dir
        env.pop("UNSQL_MODEL", None)

        # Session 1: connect and save profile
        client = UiServerClient(cmd, env)
        try:
            ack = client.hello()
            result["server_version"] = ack.get("server_version")
            draft: dict[str, Any] = {
                "engine": spec.engine,
                "database": spec.database,
                "alias": spec.alias,
            }
            if spec.engine not in {"sqlite", "access"}:
                draft.update(
                    host=spec.host,
                    port=spec.port,
                    user=spec.user,
                    password=spec.password,
                )
            fid = client.send({"type": "connection_setup", "action": "save", "draft": draft})
            resp = client.wait_for(
                lambda f: f.get("type") == "event"
                and f.get("event_type") == "connection_setup_result"
                and (f.get("payload") or {}).get("request") == fid,
                timeout=45.0,
            )
            payload = resp.get("payload") or {}
            if not payload.get("connected"):
                raise RuntimeError(f"connect/save failed: {payload.get('message')}")
            result["steps"].append("connect_save")
        finally:
            client.close()

        # Session 2: fresh ui-server, verify reconnect via saved profile + full CRUD with approvals
        client2 = UiServerClient(cmd, env)
        try:
            client2.hello()
            status = client2.wait_for(lambda f: f.get("type") == "status", timeout=15.0)
            if status.get("engine") != spec.engine or spec.alias not in str(status.get("connection_id", "")):
                client2.send({"type": "switch_connection", "connection_id": spec.alias})
                client2.wait_for(
                    lambda f: f.get("type") == "event" and f.get("event_type") == "command_result",
                    timeout=30.0,
                )
                status = client2.wait_for(
                    lambda f: f.get("type") == "status" and f.get("engine") == spec.engine,
                    timeout=15.0,
                )
            result["steps"].append("reconnect")

            client2.run_command("tables")
            result["steps"].append("list_tables")

            client2.run_command("workflow", "build")
            client2.run_command("mode", "ask-on-mutation")
            result["steps"].append("workflow_build_ask_on_mutation")

            create_res = client2.run_turn(spec.create_sql, approve=True)
            result["steps"].append(f"create(approvals={create_res['approvals']})")
            try:
                ins_res = client2.run_turn(spec.insert_sql, approve=True)
                result["steps"].append(f"insert(approvals={ins_res['approvals']})")

                sel_res = client2.run_turn(spec.select_sql, approve=True)
                if not any(
                    "initial" in str(v)
                    for r in sel_res["rows"]
                    for v in (r.values() if isinstance(r, dict) else r)
                ):
                    raise RuntimeError(f"SELECT did not return 'initial': {sel_res['rows']}")
                result["steps"].append("select")

                upd_res = client2.run_turn(spec.update_sql, approve=True)
                result["steps"].append(f"update(approvals={upd_res['approvals']})")

                ver_res = client2.run_turn(spec.verify_update_sql, approve=True)
                if not any(
                    "updated" in str(v)
                    for r in ver_res["rows"]
                    for v in (r.values() if isinstance(r, dict) else r)
                ):
                    raise RuntimeError(f"UPDATE verify did not return 'updated': {ver_res['rows']}")
                result["steps"].append("verify_update")

                del_res = client2.run_turn(spec.delete_sql, approve=True)
                result["steps"].append(f"delete(approvals={del_res['approvals']})")
            finally:
                drop_res = client2.run_turn(spec.drop_sql, approve=True)
                result["steps"].append(f"drop(approvals={drop_res['approvals']})")

            result["status"] = "pass"
        except Exception as exc:
            result["error"] = str(exc)
        finally:
            client2.close()
    return result


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Live UI-server CRUD + approval matrix")
    parser.add_argument("--engine", default="", help="sqlite|postgres|mysql|mariadb|mssql|oracle|db2|access")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--user", default="")
    parser.add_argument("--database", default="")
    parser.add_argument("--cli", default="", help="Path to installed unsql launcher")
    parser.add_argument("--sqlite", action="store_true", help="Run disposable SQLite file test")
    args = parser.parse_args()

    if args.cli:
        cmd = [args.cli, "ui-server"]
    else:
        cmd = [sys.executable, "-c", "import sys; sys.argv=['unsql','ui-server']; from unsql.cli import main; main()"]

    engine = "sqlite" if args.sqlite else args.engine
    if not engine:
        parser.print_help()
        return 0
    if engine == "sqlite":
        with tempfile.TemporaryDirectory(prefix="unsql-sqlite-file-") as td:
            db = Path(td) / "live_test.sqlite"
            db.touch()
            spec = make_spec("sqlite", database=str(db))
            res = exercise_engine(cmd, spec)
    else:
        pw = os.environ.get("UNSQL_LIVE_PASSWORD", "")
        spec = make_spec(
            engine,
            host=args.host,
            port=args.port,
            user=args.user,
            password=pw,
            database=args.database,
        )
        res = exercise_engine(cmd, spec)
    print(json.dumps(res, indent=2), flush=True)
    return 0 if res["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
