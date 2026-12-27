"""Reject stale, duplicate, simulated or incomplete data at the release gate."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.check_engine_cases import Case
from scripts.check_release_evidence import VERDICTS, qualify


def test_local_campaign_evidence_is_bound_to_case_revision_and_live_driver(tmp_path: Path):
    folder = tmp_path / "evidence"
    folder.mkdir()
    manifest = tmp_path / "test.jsonl"
    revision = "f" * 40
    item = Case(
        "SL-001", "native", "Test request", "Compare observations", [("sqlite", "abs", "local")]
    )
    suites = {"sqlite": {item.code: item}}

    def proof(label):
        value = hashlib.sha256(label.encode()).hexdigest()
        (folder / value).write_bytes(label.encode())
        return value

    for name in ("sqlite-scan", "sqlite-reconnect", "provider", "terminal"):
        (folder / name).write_text(proof(name), encoding="ascii")
    row = dict(
        engine="sqlite",
        lane="sqlite",
        target="native",
        case=item.code,
        case_sha256=item.fingerprint,

        surface="engine-review",
        revision=revision,
        evidence=proof("one"),
        batches=[{"functions": ["abs"], "result": "pass", "evidence": proof("batch")}],
        **dict.fromkeys(VERDICTS, "pass"),
    )
    for override in (
        {"revision": "d" * 40},
        {"lane": "static"},
        {"surface": "routing-only"},
        {"case_sha256": ""},
        {"target": "db2"},
        {"batches": []},
        {"intent": "pending"},
        {"evidence": "../private"},
    ):
        manifest.write_text(json.dumps(row | override), encoding="utf-8")
        with pytest.raises(ValueError, match="Evidence rejected on line"):
            qualify(suites, manifest, revision)
    line = json.dumps(row) + "\n"
    manifest.write_text(line * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="Evidence rejected on line"):
        qualify(suites, manifest, revision)
    manifest.write_text(line, encoding="utf-8")
    assert len(qualify(suites, manifest, revision)) == 64
    (folder / row["evidence"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Evidence rejected on line"):
        qualify(suites, manifest, revision)
