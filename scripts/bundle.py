"""Build one self-contained runtime on its native release runner."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
PYTHON = "3.13.18"
ARCH = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}
TARGET = sys.platform + "-" + ARCH[platform.machine().lower()]
WINDOWS = sys.platform == "win32"
EXECUTABLE = "unsql-tui.exe" if WINDOWS else "unsql-tui"
RUNTIME = Path("python.exe" if WINDOWS else "bin/python3.13")


def run(*args: str | Path) -> None:
    subprocess.run(args, cwd=ROOT, check=True)


def remove_driver_diagnostics(vendor: Path) -> None:
    """Remove IBM build logs, login example, and leftover build-machine temp paths."""
    for suffix in ("sh", "bat"):
        example = vendor / "clidriver" / "scripts" / ("testconnection." + suffix)
        if example.is_file() and not example.is_symlink() and example.resolve().is_relative_to(vendor):
            example.unlink()
    for directory in ("db2", "db2dump"):
        log = vendor / "clidriver" / directory / "db2diag.log"
        if log.is_file() and not log.is_symlink() and log.resolve().is_relative_to(vendor):
            log.unlink()
    for child in list(vendor.iterdir()):
        if child.name.lower() in {"users", "tmp", "private", "home"} or child.name.lower().startswith("build-env-"):
            if child.is_dir() and not child.is_symlink() and child.resolve().is_relative_to(vendor):
                shutil.rmtree(child)
            elif child.is_file() and not child.is_symlink() and child.resolve().is_relative_to(vendor):
                child.unlink()


def expected_drivers(target: str) -> list[str]:
    """Return modules that must import inside the bundled runtime for `target`."""
    modules = ["sqlite3", "pymysql", "keyring"]
    if not target.startswith("darwin-"):
        modules += ["pyodbc"]
    if target != "win32-arm64":
        modules += ["psycopg", "psycopg_binary"]
    if target != "darwin-x64":
        modules += ["oracledb", "cryptography"]
    if target in {"win32-x64", "linux-x64", "darwin-x64", "darwin-arm64"}:
        modules += ["unsql.engines.db2"]
    return modules


def verify_bundled_imports(python: Path, vendor: Path, target: str) -> None:
    """Import every expected driver inside the isolated bundled Python runtime."""
    modules = expected_drivers(target)
    code = (
        "import importlib, sys; "
        f"sys.path.insert(0, {str(vendor)!r}); "
        f"mods = {modules!r}; "
        "errors = []\n"
        "for name in mods:\n"
        "    try:\n"
        "        m = importlib.import_module(name)\n"
        "        if name == 'unsql.engines.db2' and getattr(m, 'ibm_db', None) is None:\n"
        "            importlib.import_module('ibm_db')\n"
        "            raise ImportError('ibm_db imported standalone but is None inside unsql.engines.db2')\n"
        "        print('IMPORT OK', name)\n"
        "    except Exception as exc:\n"
        "        print(f'IMPORT FAIL {name}: {type(exc).__name__}: {exc}')\n"
        "        errors.append(name)\n"
        "if errors:\n"
        "    raise SystemExit(f'Failed bundled imports: {errors}')\n"
    )
    run(python, "-I", "-S", "-B", "-c", code)


def build(app: Path) -> None:
    from build_release import verify_release_go_version, verify_version_consistency

    assert verify_version_consistency() == VERSION
    if len(sys.argv) == 3 and sys.argv[1] == "--tui":
        binary = Path(sys.argv[2])
        report = subprocess.check_output(["go", "version", "-m", binary], text=True)
        if "go1.27.5" not in report or "unsql/tui" not in report:
            raise ValueError("Unexpected native compiler or application")
        shutil.copyfile(binary, app / EXECUTABLE)
    else:
        verify_release_go_version()
        run("go", "-C", "clients/tui", "build", "-trimpath", "-buildvcs=false",
            "-ldflags=-s -w", "-o", app / EXECUTABLE, ".")
    run(app / EXECUTABLE, "--version")
    staging = app.parent
    runtime = staging / "managed"
    run("uv", "python", "install", PYTHON, "--no-bin", "--install-dir", runtime)
    installs = [p for p in runtime.glob(f"cpython-{PYTHON}-*") if p.is_dir()]
    if len(installs) != 1:
        raise RuntimeError("Expected one standalone CPython distribution")
    shutil.copytree(installs[0], app / "runtime", symlinks=True)
    python = app / "runtime" / RUNTIME
    # The application runs isolated, without site-packages or pip.
    for site in (app / "runtime").rglob("site-packages"):
        if site.is_dir() and not site.is_symlink():
            shutil.rmtree(site)
    for path in (app / "runtime").rglob("ensurepip"):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
    extras = ["discovery", "xlsx", "mysql", "keyring", "mssql"]
    if TARGET != "win32-arm64":
        extras.append("postgres")
    if TARGET != "darwin-x64":
        extras.append("oracle")
    if TARGET in {"win32-x64", "linux-x64", "darwin-x64", "darwin-arm64"}:
        extras.append("db2")
    requirements = staging / "requirements.txt"
    run("uv", "export", "--locked", "--no-dev", "--no-emit-project", "--quiet",
        *(arg for name in extras for arg in ("--extra", name)), "-o", requirements)
    vendor = app / "vendor"
    run("uv", "pip", "install", "--python", python, "--target", vendor, "--only-binary", ":all:",
        "--require-hashes", "-r", requirements)
    # The pinned IBM CLI wheels ship build-machine diagnostics on three
    # platforms. Strip only those payloads immediately after installation.
    remove_driver_diagnostics(vendor)
    # A tracked source allowlist excludes local state, scratch files and fixtures.
    for rel in subprocess.check_output(["git", "ls-files", "src/unsql"], cwd=ROOT, text=True).splitlines():
        source = Path(rel)
        if source.suffix not in {".py", ".toml", ".json", ".typed"}:
            continue
        dest = vendor / source.relative_to("src")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / source, dest)
    shutil.copyfile(ROOT / "packaging/entry.py", app / "entry.py")
    shutil.copyfile(ROOT / "LICENSE", app / "LICENSE")
    for scripts in ("bin", "Scripts"):
        shutil.rmtree(vendor / scripts, ignore_errors=True)
    for cache in list(app.rglob("__pycache__")):
        if cache.exists():
            shutil.rmtree(cache)
    # Omit unused GUI toolkits, development stubs, and embedded userinfo examples
    # in vendor documentation. Preserve code, copyright and license notices.
    for path in (app / "runtime" / "tcl", *(app / "runtime" / "lib").glob("tcl*")):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
    for stub in vendor.rglob("*.pyi"):
        stub.unlink()
    userinfo = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/@:\s'\"`]+:[^/\s`'\"]{1,150}@")
    for filename in ("httpx/_urls.py", "pydantic/networks.py", "urllib3/util/url.py"):
        path = vendor / filename
        if path.is_file():
            old = path.read_text(encoding="utf-8")
            new = userinfo.sub(r"\1", old)
            compile(new, filename, "exec")
            path.write_text(new, encoding="utf-8")
    run(python, "-I", "-S", "-B", app / "entry.py", "--version")
    verify_bundled_imports(python, vendor, TARGET)
    forbidden_top = {"users", "tmp", "private", "home", "appdata", "temp", "runner", "runneradmin"}
    for child in vendor.iterdir():
        if child.name.lower() in forbidden_top or child.name.lower().startswith("build-env-"):
            raise ValueError(f"Leftover build-machine directory in vendor: {child.name}")
    for path in list(app.rglob("*")):
        rel_lower = path.relative_to(app).as_posix().lower()
        if "build-env-" in rel_lower or "runneradmin" in rel_lower or "/var/folders/" in rel_lower:
            raise ValueError(f"Leftover build-machine path in runtime: {path.relative_to(app)}")
        if path.is_symlink():
            if not path.resolve().is_relative_to(app) or os.path.isabs(os.readlink(path)):
                raise ValueError(f"Non-portable link: {path.relative_to(app)}")
        elif path.is_file() and (path.name.startswith(".env") or path.suffix.lower() in {
            ".log", ".sqlite", ".sqlite3", ".db", ".duckdb", ".key", ".pyc",
            ".pyo", ".pfx", ".accdb", ".mdb", ".bak", ".kdbx", ".dmp",
        } or path.name in {".npmrc", ".pypirc", "direct_url.json"}):
            raise ValueError(f"Forbidden file in runtime: {path.relative_to(app)}")


def main() -> None:
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    name = f"unsql-{VERSION}-{TARGET}.tar.gz"
    artifact = output / name
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp).resolve() / "app"
        app.mkdir()
        build(app)
        with tarfile.open(artifact, "w:gz", compresslevel=5) as archive:
            archive.add(app, arcname="app")
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    (output / (name + ".sha256")).write_text(f"{digest}  {name}\n", encoding="ascii")
    print(name, digest)


if __name__ == "__main__":
    main()
