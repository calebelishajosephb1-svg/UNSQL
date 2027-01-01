"""Exercise the packed npm CLI from an isolated prefix and a separate npx cache."""
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from package_npm import OUT, PACKAGE, ROOT, VERSION

WIN = os.name == "nt"


def run(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8", timeout=240)


def terminal(launcher, *arguments):
    if WIN:
        from winpty import PtyProcess

        # cmd /c strips the first and last quotes when both the executable
        # and tarball contain spaces. A one-line batch file preserves each
        # argument under ConPTY (the launchers themselves are .cmd files).
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".cmd", encoding="utf-8", delete=False
        ) as wrapper:
            command = subprocess.list2cmdline([str(launcher), *arguments])
            wrapper.write("@echo off\n" + command + "\n")
        tty = PtyProcess.spawn(["cmd.exe", "/d", "/c", wrapper.name], dimensions=(32,118))
        chunks = queue.Queue()
        def consume():
            try:
                while data := tty.read(4096):
                    chunks.put(data)
            except (EOFError,OSError):
                pass
        threading.Thread(target=consume, daemon=True).start()
        def read():
            try:
                return chunks.get(timeout=.3)
            except queue.Empty:
                if not tty.isalive():
                    raise EOFError
                return ""
        def send(text):
            tty.write(text)
    else:
        import pexpect
        # pexpect tokenizes a command string when args is empty. Use argv even
        # for a bare launch, preserving spaces in the global npm prefix.
        tty = pexpect.spawn(
            "/usr/bin/env", [str(launcher), *arguments],
            dimensions=(32, 118), encoding="utf-8", timeout=1,
        )
        def read():
            try:
                return tty.read_nonblocking(4096,0.3)
            except pexpect.TIMEOUT:
                return ""
        def send(text):
            tty.send(text)

    def wait_for(phrase):
        deadline = time.monotonic() + 70
        data = ""
        while time.monotonic() < deadline:
            try:
                data += read()
            except Exception:
                if not tty.isalive():
                    break
                raise
            if phrase == "Session ready." and not re.search(
                r"\x1b\[[0-9;:]*38[;:]2[;:]+121[;:]175[;:]255(?:[;:]|m)", data
            ):
                continue
            if phrase in re.sub(r"\x1b\[[0-9;?<>:]*[ -/]*[@-~]","",data):
                return
            time.sleep(.035)
        raise RuntimeError(f"Missing terminal text or colour check for {phrase!r}")

    try:
        wait_for("Session ready.")
        send("SELECT 86753 AS bundled_result;")
        send("\r")
        wait_for("1 row")
        # Observe that the composer accepted the command before submitting it.
        # A PTY can coalesce the last row paint with the next keypress.
        send("/exit")
        wait_for("/exit")
        send("\r")
        deadline = time.monotonic()+18
        # Consume the final screen and terminal reset. macOS can block the
        # child writing the PTY if no reader remains while npx exits.
        while tty.isalive() and time.monotonic() < deadline:
            if WIN:
                time.sleep(.08)
            else:
                try:
                    read()
                except pexpect.EOF:
                    time.sleep(.06)
        assert not tty.isalive(), "TUI failed to exit"
        if not WIN:
            tty.close()
        assert tty.exitstatus == 0, tty.exitstatus
    finally:
        if tty.isalive():
            tty.close(force=True)
        if WIN:
            Path(wrapper.name).unlink(missing_ok=True)
        os.chdir(ROOT)


def smoke():
    npm = shutil.which("npm.cmd" if WIN else "npm")
    npx = shutil.which("npx.cmd" if WIN else "npx")
    assert npm and npx
    published = "--registry" in sys.argv
    package = f"unsql-tui@{VERSION}" if published else str(OUT/PACKAGE)
    assert run("node","-p","process.platform+'-'+process.arch").strip() == sys.argv[1]
    with tempfile.TemporaryDirectory(prefix="unsql app ",ignore_cleanup_errors=True) as directory:
        base = Path(directory)
        for key in list(os.environ):
            if key.upper().startswith(("UNSQL_","PYTHONPATH","PYTHONHOME","NVIDIA_","OPENAI_","OPENROUTER_")):
                del os.environ[key]
        os.environ.update(UNSQL_DATA_DIR=str(base/"data"), HOME=directory, USERPROFILE=directory,
                          TERM="xterm-256color", npm_config_cache=str(base/"npm-cache"), NO_COLOR="1")
        if not published:
            archive = OUT / f"unsql-{VERSION}-{sys.argv[1]}.tar.gz"
            os.environ["UNSQL_LOCAL_ARCHIVE"] = str(archive)
        prefix = base / "global"
        run(npm, "install","-g","--prefix",prefix,"--no-audit","--no-fund","--ignore-scripts",package)
        bindir = prefix if WIN else prefix/"bin"
        cli = bindir / ("unsql.cmd" if WIN else "unsql")
        os.environ["PATH"] = str(bindir) + os.pathsep + os.environ["PATH"]
        assert Path(shutil.which(cli.name)).resolve() == cli.resolve()
        assert VERSION in run(cli,"--version")
        import json

        doctor = json.loads(run(cli, "doctor", "--format", "json"))
        installed = {d["engine"]: bool(d.get("installed")) for d in doctor.get("drivers", [])}
        expected_engines = {"sqlite", "mysql"}
        if sys.argv[1] != "win32-arm64":
            expected_engines.add("postgres")
        if not sys.argv[1].startswith("darwin-"):
            expected_engines.add("mssql")
        if sys.argv[1] != "darwin-x64":
            expected_engines.add("oracle")
        if sys.argv[1] in {"win32-x64", "linux-x64", "darwin-arm64"}:
            expected_engines.add("db2")
        missing = sorted(e for e in expected_engines if not installed.get(e))
        assert not missing, f"Missing expected bundled drivers on {sys.argv[1]}: {missing} (doctor={installed})"
        print("PASS bundled driver import check:", sorted(expected_engines), flush=True)
        from live_tui_matrix import exercise_engine, make_spec

        live_db = base / "live_matrix.sqlite"
        live_db.touch()
        live_res = exercise_engine([str(cli), "ui-server"], make_spec("sqlite", database=str(live_db)))
        assert live_res["status"] == "pass", f"Packaged UI-server SQLite CRUD failed: {live_res}"
        print("PASS packaged UI-server SQLite CRUD+approval:", live_res["steps"], flush=True)
        result = run(cli,"run","--db",":memory:","SELECT 6 * 7 AS answer;")
        assert re.search(r"\b42\b",result), result
        print("PASS global install, runtime startup and SQLite result 42", flush=True)
        terminal(cli)
        print("PASS real PTY startup, SQLite and clean exit", flush=True)
        os.environ["PATH"] = os.environ["PATH"].split(os.pathsep,1)[1]
        os.environ["npm_config_cache"] = str(base/"npx-cache")
        os.environ["npm_config_update_notifier"] = "false"
        # A new runtime cache exercises verification and extraction through npx again.
        fresh = base / "npx-home"
        fresh.mkdir()
        os.environ.update(HOME=str(fresh), USERPROFILE=str(fresh), UNSQL_DATA_DIR=str(fresh/"data"))
        (base/"probe").mkdir()
        os.chdir(base/"probe")
        target = [package] if published else ["--package="+package,"unsql-tui"]
        answer = run(npx,"--yes",*target,"run","--db",":memory:","SELECT 9 * 13 AS probe;")
        assert re.search(r"\b117\b", answer), answer
        terminal(npx, "--yes", *target)
        print("PASS npx launch, RGB palette, SQLite and clean exit", flush=True)
        os.chdir(ROOT)


if __name__ == "__main__":
    smoke()
