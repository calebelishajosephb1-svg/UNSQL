"""Complete an interrupted upload without overwriting a published asset."""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from package_npm import OUT, PACKAGE, TARGETS, VERSION, sha

tag = "v" + VERSION
if os.environ["GITHUB_REF"] != "refs/tags/" + tag:
    raise SystemExit("Version tag must match the bundled app")


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def release():
    return json.loads(gh("release","view",tag,"--json","assets,isDraft,targetCommitish"))


def verify_assets():
    data = release()
    if data["targetCommitish"] != os.environ["GITHUB_SHA"]:
        raise RuntimeError("Existing release belongs to a different commit")
    assets = {a["name"]: a["digest"] for a in data["assets"]}
    if set(assets) != set(files):
        raise RuntimeError("Unexpected or missing release files")
    for name in files:
        if assets[name] != "sha256:" + sha(OUT / name):
            raise RuntimeError("Release digest mismatch: " + name)


repo = os.environ["GITHUB_REPOSITORY"]
if gh("api","repos/"+repo+"/commits/"+tag,"--jq",".sha") != os.environ["GITHUB_SHA"]:
    raise ValueError("Tag changed during the workflow")
files = [f"unsql-{VERSION}-{target}.tar.gz" for target in sorted(TARGETS)] + [PACKAGE, "SHA256SUMS"]
if tag not in gh("release","list","--limit","1000","--json","tagName","--jq",".[].tagName").splitlines():
    gh("release","create", tag, "--target",os.environ["GITHUB_SHA"],"--verify-tag",
       "--draft","--title","UNSQL "+VERSION,"--generate-notes")
if release()["isDraft"]:
    # A draft has no public consumer yet. A rerun can replace an incomplete set.
    gh("release","upload",tag,"--clobber",*(str(OUT/name) for name in files))
    verify_assets()
    gh("release","edit",tag,"--draft=false")
else:
    # Preserve original hashes on retries even if native build timestamps changed.
    with tempfile.TemporaryDirectory() as directory:
        gh("release","download",tag,"--dir",directory)
        for name in files:
            (OUT/name).write_bytes((Path(directory)/name).read_bytes())
verify_assets()
print(gh("release","view",tag,"--json","url","--jq",".url"))
