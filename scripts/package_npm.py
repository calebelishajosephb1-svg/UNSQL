"""Pack the dependency-free launcher from a closed file list."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"
TARGETS = {f"{osname}-{arch}" for osname in ("linux", "win32", "darwin") for arch in ("arm64", "x64")}
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
PACKAGE = f"unsql-tui-{VERSION}.tgz"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest(single=False):
    expected = {f"unsql-{VERSION}-{target}.tar.gz" for target in TARGETS}
    paths = sorted(OUT.glob("*.tar.gz"))
    if not paths or (not single and {p.name for p in paths} != expected):
        raise ValueError("Incomplete or unexpected platform matrix")
    result = {}
    for path in paths:
        value = sha(path)
        if path.name not in expected or path.with_name(path.name+".sha256").read_text().strip() != f"{value}  {path.name}":
            raise ValueError(f"Invalid build checksum: {path.name}")
        result[path.name] = value
    return result


def pack():
    checksums = manifest("--local" in sys.argv)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for filename in ("package.json","bin.cjs"):
            shutil.copyfile(ROOT / "npm" / filename, stage / filename)
        for filename in ("README.md","LICENSE"):
            shutil.copyfile(ROOT / filename, stage / filename)
        pkg = json.loads((stage/"package.json").read_text())
        # npm renders README outside the repository. Pin every relative link
        # to this version so an upgrade on main cannot invalidate old guides.
        readme = stage / "README.md"
        text = readme.read_text(encoding="utf-8")
        for relative in ("TUTORIAL.md", "NOVELTY.md", "LICENSE", "env.example", "scripts/demo.cjs",
                         ".github/workflows/verify.yml", ".github/workflows/release.yml"):
            text = text.replace("](" + relative, f"]({pkg['homepage']}/blob/v{VERSION}/{relative}")
        images = pkg["homepage"].replace("github.com", "raw.githubusercontent.com")
        text = text.replace("](docs/screenshots/", f"]({images}/v{VERSION}/docs/screenshots/")
        readme.write_text(text, encoding="utf-8")
        assert pkg["version"] == VERSION and pkg["name"] == "unsql-tui"
        if os.environ.get("GITHUB_REPOSITORY"):
            assert pkg["homepage"].lower() == "https://github.com/" + os.environ["GITHUB_REPOSITORY"].lower()
        (stage / "checksums.json").write_text(json.dumps(checksums, indent=2)+"\n",encoding="utf-8")
        (stage/"bin.cjs").chmod(0o755)
        subprocess.run(["npm.cmd" if os.name == "nt" else "npm", "pack", "--ignore-scripts",
                        "--pack-destination", str(OUT)], cwd=stage, check=True)
        with tarfile.open(OUT / PACKAGE) as archive:
            assert set(archive.getnames()) == {"package/"+f.name for f in stage.iterdir()}
            for f in stage.iterdir():
                assert archive.extractfile("package/"+f.name).read() == f.read_bytes()
    checksums[PACKAGE] = sha(OUT / PACKAGE)
    (OUT / "SHA256SUMS").write_text("".join(f"{value}  {name}\n" for name,value in checksums.items()),encoding="ascii")


if __name__ == "__main__":
    pack()
