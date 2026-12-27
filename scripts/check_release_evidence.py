"""Validate reviewed local evidence for a particular release tree. No database or network I/O.

Keep raw evidence, including terminal frames and SQL, outside the checkout. The
release maintainer must review the meaning of those observations independently.
Only a reviewed commit ID and a SHA-256 receipt belong in the Actions variables.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

if __package__:
    from .check_engine_cases import inventory
else:
    from check_engine_cases import inventory

SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
VERDICTS = ("intent", "engine_path", "sql_policy", "independent_check", "bad_proposals")
COMPATIBLE = ("aurora-mysql", "aurora-postgresql")


def artifact(folder: Path, digest: str) -> None:
    """Require a regular, non-empty, content-addressed evidence file."""
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("Expected a SHA-256 evidence reference")
    file = folder / digest
    if file.is_symlink() or not file.is_file() or not file.stat().st_size:
        raise ValueError("Missing or empty evidence file")
    with file.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("Evidence fingerprint mismatch")


def qualify(suites, manifest: Path, revision: str) -> str:  # noqa: PLR0912, PLR0915
    if not SHA.fullmatch(revision):
        raise ValueError("Use the exact candidate commit ID")
    folder = manifest.parent / "evidence"
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Missing private evidence directory")
    digest = hashlib.sha256()
    covered = set()
    proofs = set()
    tally = Counter()
    expected = {
        (engine, code, lane)
        for engine, cases in suites.items()
        for code in cases
        for lane in (COMPATIBLE if engine == "aurora" else (engine,))
    }
    with manifest.open("rb") as source:
        for index, line in enumerate(source, 1):
            digest.update(line)
            try:
                record = json.loads(line)
                if not isinstance(record, dict) or record.get("revision") != revision:
                    raise ValueError("Wrong or absent revision")
                engine, code, lane = record["engine"], record["case"], record["lane"]
                key = (engine, code, lane)
                if key not in expected or key in covered:
                    raise ValueError("Duplicate, simulated, or unexpected target")
                case = suites[engine][code]
                if record["case_sha256"] != case.fingerprint or record["target"] != case.profile:
                    raise ValueError("Stale or misrouted case")
                if any(record.get(v) != "pass" for v in VERDICTS):
                    raise ValueError("Missing or unsuccessful review check")
                if record.get("surface") != "engine-review":
                    raise ValueError("Require engine-specific natural-language review")
                batches = list(case.batches())
                if len(record["batches"]) != len(batches):
                    raise ValueError("Incomplete function batches")
                for batch, receipt in zip(batches, record["batches"], strict=True):
                    if (
                        receipt["functions"] != [row[1] for row in batch]
                        or receipt["result"] != "pass"
                    ):
                        raise ValueError("Incorrect function assignment or outcome")
                    artifact(folder, receipt["evidence"])
                evidence = record["evidence"]
                artifact(folder, evidence)
                if evidence in proofs:
                    raise ValueError("A single case receipt cannot count twice")
                proofs.add(evidence)
            except (KeyError, TypeError, ValueError, OSError) as exc:
                raise ValueError(
                    f"Evidence rejected on line {index}. Check revision, target and proof files."
                ) from exc
            covered.add(key)
            tally[lane] += 1
    missing = expected - covered
    if missing:
        raise ValueError(f"{len(missing)} missing engine assessments, starting with {min(missing)}")
    for lane in sorted(tally):
        for check in ("scan", "reconnect"):
            proof = folder / f"{lane}-{check}"
            artifact(folder, proof.read_text(encoding="ascii").strip())
            digest.update(proof.read_bytes())
    for check in ("provider", "terminal"):
        proof = folder / check
        artifact(folder, proof.read_text(encoding="ascii").strip())
        digest.update(proof.read_bytes())
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    result = qualify(inventory(args.directory), args.manifest, args.revision)
    print("All engine reviews and evidence hashes accounted for. Independent review required.")
    print(result)


if __name__ == "__main__":
    main()
