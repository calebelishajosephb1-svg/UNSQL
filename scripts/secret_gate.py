"""Scan immutable Git snapshots and unpacked release assets. Never stream scanner data to CI."""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = {
    ".env", ".npmrc", ".pypirc", ".netrc", ".pgpass", ".unsql-local", "credentials.json",
    "connections.json", "tui-model.json", "tui-providers.json", "conversation_export.md", ".git", "private_key",
    "id_ed25519", "id_rsa", ".npm", ".ssh", ".aws", ".config.local", "node_modules",
}
PRIVATE_EXT = {
    ".db", ".sqlite", ".sqlite3", ".duckdb", ".pem.key", ".key", ".pfx", ".p12",
    ".db-wal", ".db-shm", ".pgpass", ".bak", ".mdb", ".accdb", ".log", ".cast",
}
# Additional application-specific shapes, including low-entropy test strings and
# database URL userinfo. No detector verification or network requests.
RULES = {
    "provider token": re.compile(
        rb"(?<![A-Za-z0-9])(?:nvapi-|sk-or-v1-|sk-ant-|sk-proj-|sk-|ghp_|github_pat_|"
        rb"AIza|xox[baprs]-|hf_|glpat-)[A-Za-z0-9_-]{15,}|\bnpm_[A-Za-z0-9]{36}\b"
    ),
    "cloud access identifier": re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "database login": re.compile(
        rb"(?i)\b(?:postgres(?:ql)?|mysql|mariadb|mssql|clickhouse|db2|oracle|"
        rb"mongodb(?:\+srv)?|redis|amqp)://[^\s@/:{}]{1,72}:[^\s/@{}]{2,160}@"
    ),
    "private key": re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"),
    "authorization header": re.compile(rb"(?i)\bBearer [A-Za-z0-9_./=+-]{17,}"),
}


def run(*cmd: str, cwd: Path = ROOT, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(cmd, input=stdin, cwd=cwd, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"{Path(cmd[0]).stem} {cmd[1]} failed (exit {result.returncode})")
    return result.stdout


def openssh_syntax(path: Path, match: re.Match[bytes]) -> bool:
    """Recognize the SSH security-key algorithm and the parser's empty PEM header.

    Only a complete upstream syntax line qualifies. Keep scanning the rest of
    this file, and always run both independent scanners on all original bytes.
    """
    if path.as_posix() != "app/vendor/cryptography/hazmat/primitives/serialization/ssh.py":
        return False
    algorithm = b"sk-" + b"ecdsa-sha2-nistp256"
    start = match.string.rfind(b"\n", 0, match.start()) + 1
    line = match.string[start:match.end()+64].partition(b"\n")[0].strip()
    if match[0] == algorithm:
        return line.split() in (
            [b"_SK_SSH_ECDSA_NISTP256", b"=", b'b"' + algorithm + b'@openssh.com"'],
            [b"The", b"format", b"of", b"a", algorithm + b"@openssh.com", b"public", b"key", b"is:"],
            [b"string", b'"' + algorithm + b'@openssh.com"'],
            [b'"' + algorithm, b"private", b"keys", b"cannot", b'be', b'loaded"'],
        )
    header = b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----"
    return match[0] == header and line == b'_SK_START = b"' + header + b'"'


def audit(path: str, data: bytes) -> None:
    name = Path(path)
    if {n.lower() for n in name.parts} & FORBIDDEN or name.suffix.lower() in PRIVATE_EXT or (
        name.name.startswith((".env.", "CONVERSATION_EXPORT", "profile-")) and name.suffix != ".py"
    ):
        raise ValueError(f"Forbidden path in distribution: {name.name}")
    for label, pattern in RULES.items():
        for match in pattern.finditer(data):
            if openssh_syntax(name, match):
                continue
            line = data.count(b"\n", 0, match.start()) + 1
            raise ValueError(f"{label} detected in {path}, line {line}. No value printed.")


def source_objects(staged: bool) -> None:
    if staged:
        lines = run("git", "ls-files", "--stage", "-z").decode().strip("\0").split("\0")
        entries = [(row.split()[1], row.split("\t", 1)[1]) for row in lines if row]
    else:
        if run("git", "rev-parse", "--is-shallow-repository").strip() != b"false":
            raise RuntimeError("History scan requires a full clone")
        entries = [row.partition(" ")[::2] for row in run("git", "rev-list", "--objects", "--all").decode().splitlines()]
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as worker:
        assert worker.stdin and worker.stdout
        for oid, path in entries:
            worker.stdin.write((oid + "\n").encode())
            worker.stdin.flush()
            meta = worker.stdout.readline().split()
            data = worker.stdout.read(int(meta[2]))
            if worker.stdout.read(1) != b"\n":
                raise RuntimeError("Incomplete Git object")
            if meta[1] != b"tree":
                audit(path or "commit message", data)
        worker.stdin.close()
        if worker.wait():
            raise RuntimeError("Git inspection failed")
    print(f"Checked {len(entries)} Git objects", flush=True)


def scan_tree(folder: Path) -> None:
    run("gitleaks","dir","--no-banner","--redact=100",str(folder))
    run("trufflehog","filesystem",str(folder),"--no-update","--no-verification","--fail","--json")
    print("Gitleaks and TruffleHog passed on extracted files", flush=True)


def safe_unpack(archive: Path, path: Path) -> None:
    with tarfile.open(archive, "r:*") as handle:
        contents = handle.getmembers()
        for member in contents:
            if not member.isfile() and not member.isdir() and not member.issym() and not member.islnk():
                raise ValueError("Unexpected archive member")
            if member.isfile():
                audit(member.name, handle.extractfile(member).read())
        handle.extractall(path=path, members=contents, filter="data")
    scan_tree(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group(required=True)
    flags.add_argument("--staged",action="store_true")
    flags.add_argument("--history",action="store_true")
    flags.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if not shutil.which("gitleaks") or not shutil.which("trufflehog"):
        raise RuntimeError("Install Gitleaks and TruffleHog before scanning.")
    with tempfile.TemporaryDirectory(prefix="unsql-audit-") as tmp:
        if args.artifacts:
            files = sorted([*args.artifacts.glob("*.tgz"),*args.artifacts.glob("*.tar.gz")])
            if not files:
                raise RuntimeError("No release archives to audit")
            for archive in files:
                print("Inspecting",archive.name,flush=True)
                with tempfile.TemporaryDirectory(dir=tmp) as target:
                    safe_unpack(archive, Path(target))
            return
        source_objects(args.staged)
        tree = run("git","write-tree").decode().strip() if args.staged else "HEAD"
        if args.history:
            run("gitleaks","git","--log-opts=--all","--no-banner","--redact=100",".")
            local = ROOT.resolve().as_uri()
            if sys.platform == "win32":
                local = "file://" + ROOT.resolve().as_posix()
            run("trufflehog","git",local,"--no-update","--no-verification","--fail","--json")
        # Use the Git index or commit, so the scanner never reads ignored user state.
        tar = Path(tmp) / "source.tar"
        run("git", "archive", "--format=tar", "--output", str(tar), tree)
        safe_unpack(tar, Path(tmp) / "tree")
    print("Credential gate passed", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as error:
        print(f"Release blocked: {error}", file=sys.stderr)
        raise SystemExit(1) from None
