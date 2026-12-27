"""Check the private CASES corpus and isolate preflight observations from live verdicts.

Run this on the same checkout as the candidate. The corpus and session evidence
are operator data. Never put them, case prompts or driver messages in a package.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SUITES = {
    "sqlite": ("SQLite", "SL", 160),
    "postgresql": ("PostgreSQL", "PG", 2765),
    "mysql": ("MySQL", "MY", 467),
    "mariadb": ("MariaDB", "MA", 329),
    "oracle": ("Oracle", "OR", 352),
    "sql-server": ("SQL Server", "MS", 210),
    "db2": ("IBM Db2", "DB", 199),
    "access": ("Microsoft Access", "AC", 186),
    "snowflake": ("Snowflake", "SN", 1215),
    "aurora": ("Amazon Aurora", "AU", 3157),
}
BLOCK = re.compile(
    r"^### ([A-Z]+-\d+) · ([^\n]+)\n\n> ([^\n]+)\n\n\*\*Check\.\*\* ([^\n]+)$",
    re.MULTILINE,
)
ASSIGNMENT = re.compile(r"^\| (.*?) \| (.+?) \| (MB-\d+) \| ([A-Z]+-\d+) \|$", re.M)
SHARED = 1062
NATIVE = 100


@dataclass
class Case:
    code: str
    profile: str
    prompt: str
    oracle: str
    functions: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        fields = [self.code, self.profile, self.prompt, self.oracle, self.functions]
        return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()

    def batches(self):
        for start in range(0, len(self.functions), 8):
            yield self.functions[start : start + 8]


def load_suite(source: Path, prefix: str, count: int) -> dict[str, Case]:
    text = source.read_text(encoding="utf-8")
    triples = BLOCK.findall(text)
    expected = [f"{prefix}-{i:0{len(str(count))}d}" for i in range(1, count + 1)]
    if [row[0] for row in triples] != expected or text.count("\n### ") != count:
        raise ValueError(f"{source.name}: missing, reordered, duplicated or malformed case")
    result = {}
    for code, label, prompt, oracle in triples:
        target = label.split(" · ")[0] if prefix == "MB" else "native"
        if not prompt.strip() or not oracle.strip():
            raise ValueError(f"{code} needs both the request and its independent check")
        result[code] = Case(code, target, prompt, oracle)
    if prefix == "MB" and Counter(c.profile for c in result.values()) != dict.fromkeys(
        ("db1", "db2", "db3"), 354
    ):
        raise ValueError("The shared targets must have 354 requests each")
    return result


def inventory(root: Path) -> dict[str, dict[str, Case]]:
    shared = load_suite(root / "make_or_break.md", "MB", SHARED)
    sections = (root / "FUNCTION_COVERAGE.md").read_text(encoding="utf-8").split("\n### ")[1:]
    ledgers = {}
    for section in sections:
        name = section.splitlines()[0]
        if name in ledgers:
            raise ValueError("Duplicate engine roster")
        ledgers[name] = ASSIGNMENT.findall(section)
    if set(ledgers) != {spec[0] for spec in SUITES.values()}:
        raise ValueError("Function roster engine mismatch")
    for engine, (label, _prefix, total) in SUITES.items():
        if len({row[0] for row in ledgers[label]}) != total or len(ledgers[label]) != total:
            raise ValueError(f"Incomplete or duplicate {label} name inventory")
        for name, source, shared_id, _native_id in ledgers[label]:
            if shared_id not in shared:
                raise ValueError(f"Invalid shared assignment: {shared_id}")
            shared[shared_id].functions.append((engine, name, source))
    result = {}
    for engine, (label, prefix, _) in SUITES.items():
        native = load_suite(root / (engine + ".md"), prefix, NATIVE)
        for name, source, _, native_id in ledgers[label]:
            if native_id not in native:
                raise ValueError(f"Invalid native assignment: {native_id}")
            native[native_id].functions.append((engine, name, source))
        if sum(bool(c.functions) for c in native.values()) != 20:
            raise ValueError(f"Incomplete native function allocation for {engine}")
        result[engine] = shared | native
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Path to the private CASES checkout")
    parser.add_argument("--output", type=Path, required=True, help="New, local JSONL inventory")
    args = parser.parse_args()
    suites = inventory(args.directory)
    with args.output.open("x", encoding="utf-8") as out:
        for engine, cases in suites.items():
            for case in cases.values():
                print(
                    json.dumps(
                        {
                            "engine": engine,
                            "case": case.code,
                            "target": case.profile,
                            "case_sha256": case.fingerprint,
                            "functions": len(case.functions),
                            "batches": sum(1 for _ in case.batches()),
                            "status": "pending",
                        },
                        separators=(",", ":"),
                    ),
                    file=out,
                )
            print(engine, len(cases), "indexed, 0 execution claims")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
