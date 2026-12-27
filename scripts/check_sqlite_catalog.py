"""Probe the native SQLite inventory in a fresh in-memory application session.

No queries supplied by a provider or the operator are executed. Only literal
expressions and operator-independent, validated identifiers are used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from check_engine_cases import inventory

from unsql.cli import _create_default_adapter
from unsql.runtime.gateway import ExecutionGateway
from unsql.sql.analyzer import analyze_statement
from unsql.sql.parser import parse_statement
from unsql.workflow.app_service import AppService

# No shell, file access, logging, compiler interfaces, callbacks or extension loading.
DENY = {
    "EDIT", "FTS3_TOKENIZER", "LOAD_EXTENSION", "READFILE", "WRITEFILE",
    "SQLITE_LOG", "RAISE", "RTREECHECK", "RTREENODE", "RTREEDEPTH",
}
ZERO = {
    "CHANGES", "CURRENT_DATE", "CURRENT_TIME", "CURRENT_TIMESTAMP", "LAST_INSERT_ROWID",
    "PI", "RANDOM", "SQLITE_SOURCE_ID", "SQLITE_VERSION", "TOTAL_CHANGES",
}
TWO = {
    "ATAN2", "COALESCE", "CONCAT_WS", "GLOB", "IFNULL", "INSTR", "LIKE", "MOD",
    "NULLIF", "POW", "POWER", "REPLACE", "STRING_AGG", "SUBSTR", "SUBSTRING", "TIMEDIFF",
    "JSON_EXTRACT", "JSON_GROUP_OBJECT", "JSON_OBJECT", "JSON_PATCH", "JSONB_OBJECT",
    "JSONB_EXTRACT", "JSONB_GROUP_OBJECT", "JSONB_PATCH",
}
THREE = {"IF","IIF","JSON_INSERT","JSON_REPLACE","JSON_SET","JSONB_INSERT","JSONB_REPLACE","JSONB_SET","REPLACE"}
WINDOWS = {
    "RANK": "", "DENSE_RANK": "", "ROW_NUMBER": "", "CUME_DIST": "", "PERCENT_RANK": "",
    "NTILE":"1", "FIRST_VALUE":"x", "LAST_VALUE":"x", "LEAD":"x", "LAG":"x", "NTH_VALUE":"x,1",
}
SQL = {
    "JSON":"json('[1]')",
    "JSONB":"jsonb('[1]')",
    "JSON_ARRAY_LENGTH":"json_array_length('[1]')",
    "JSON_TYPE":"json_type('[1]')",
    "JSON_PATCH":"json_patch('{}', '{}')",
    "JSONB_PATCH":"jsonb_patch('{}', '{}')",
    "JSON_ARRAY_INSERT":"json_array_insert('[]', '$[0]', 3)",
    "JSON_REMOVE":"json_remove('[0]', '$[0]')",
    "JSONB_REMOVE":"jsonb_remove('[0]', '$[0]')",
    "JSON_ERROR_POSITION":"json_error_position('[]')",
    "JSON_PRETTY":"json_pretty('{}')",
    "JSON_EXTRACT":"json_extract('[4]', '$[0]')",
    "LIKELIHOOD":"likelihood(x,0.25)",
    "JSONB_EXTRACT":"jsonb_extract('[4]', '$[0]')",
    "STRFTIME":"strftime('%Y', '2012-03-04')",
    "JSON_OBJECT":"json_object('k',x)",
    "JSONB_OBJECT":"jsonb_object('k',x)",
    "TIMEDIFF":"timediff('2020-01-02','2020-01-01')",
    "SQLITE_COMPILEOPTION_GET":"sqlite_compileoption_get(0)",
    "SQLITE_COMPILEOPTION_USED":"sqlite_compileoption_used('THREADSAFE')",
    "JSON_GROUP_OBJECT":"json_group_object('k',x)",
    "JSONB_GROUP_OBJECT":"jsonb_group_object('k',x)",
}


def expression(name: str) -> str:
    if not re.fullmatch("[A-Z][A-Z0-9_]*",name) or name in DENY:
        raise ValueError("Unapproved scratch expression")
    if name.startswith("CURRENT_"):
        return name
    if name in SQL:
        return SQL[name]
    if name in WINDOWS:
        return f"{name}({WINDOWS[name]}) OVER (ORDER BY x)"
    if name.startswith(("JSON_SET","JSON_INSERT","JSON_REPLACE","JSONB_SET","JSONB_INSERT","JSONB_REPLACE")):
        return name+"('{}', '$.a', x)"
    arg = "" if name in ZERO else "x,1,0" if name in THREE else "x,1" if name in TWO else "x"
    return f"{name}({arg})"


def lookup(db):
    found = {}
    for name,builtin,kind,encoding,arity,_flags in db.execute("PRAGMA function_list"):
        if builtin:
            found.setdefault(name.upper(),set()).add((kind,encoding,arity))
    return found


# Module-supplied helpers are absent from the built-in function inventory.
# Exercise them only on a disposable virtual table in a private memory database.
_FTS = {
    "BM25": "bm25(documents)",
    "HIGHLIGHT": "highlight(documents,0,'[',']')",
    "SNIPPET": "snippet(documents,0,'[',']','...',5)",
    "FTS5_INSTTOKEN": "fts5_insttoken('apple*')",
    "FTS5_SOURCE_ID": "fts5_source_id()",
    "MATCH": "documents MATCH 'apple'",
}


def prepare_fts(db):
    if not db.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]:
        return False
    db.execute("CREATE VIRTUAL TABLE documents USING fts5(body)")
    db.execute("INSERT INTO documents VALUES ('apple pear')")
    db.commit()
    return True


def probe(name, catalog, reference, app):
    row = {"function":name,"catalog": sorted(catalog.get(name,()))}
    if name in DENY:
        return row | {"disposition":"held-by-safety-policy"}
    if name in {"JSON_EACH", "JSON_TREE", "JSONB_EACH", "JSONB_TREE"}:
        sql = f"SELECT value AS observed FROM {name}('[1]') WHERE type='integer'"
    elif name in _FTS:
        expr = _FTS[name]
        if name == "MATCH":
            sql = "SELECT 1 AS observed FROM documents WHERE " + expr
        else:
            sql = f"SELECT {expr} AS observed FROM documents WHERE documents MATCH 'apple'"
    elif name not in catalog:
        return row | {"disposition":"not-in-builtin-catalog"}
    else:
        sql = "SELECT "+expression(name)+" AS observed FROM (SELECT 1 AS x)"
    row["probe_sha256"] = hashlib.sha256(sql.encode()).hexdigest()
    try:
        native = reference.execute(sql).fetchall()
    except sqlite3.Error as exc:
        if "no such table" in str(exc).lower():
            return row | {"disposition":"table-module-unavailable"}
        return row | {"disposition":"signature-review","reason":type(exc).__name__}
    try:
        result = analyze_statement(parse_statement(sql, "sqlite"),dialect="sqlite")
        if result.risk_class != "read":
            return row | {"disposition":"analyzer-refused","risk":result.risk_class}
        response=app.execute_turn(sql)
    except Exception as exc:
        return row | {"disposition":"application-error","reason":type(exc).__name__}
    if response.outcome != "Success" or not response.step_results:
        return row | {"disposition":"query-rejected"}
    rows=response.step_results[0].get("rows",[])
    if not rows or "observed" not in rows[0] or len(rows)!=len(native):
        return row | {"disposition":"result-shape"}
    actual = rows[0]["observed"]
    expected = native[0][0]
    row["ref_type"] = type(expected).__name__
    row["app_type"] = type(actual).__name__
    if name in {"RANDOM","RANDOMBLOB","CURRENT_TIME","CURRENT_TIMESTAMP"}:
        if type(actual) is not type(expected):
            return row | {"disposition": "type-or-value-gap"}
        return row | {"disposition":"non-deterministic-type-only"}
    if type(actual) is not type(expected) or actual!=expected:
        return row | {"disposition":"type-or-value-gap"}
    return row | {"disposition":"one-signature-agrees"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args=parser.parse_args()
    suites=inventory(args.cases)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch, closing(
        sqlite3.connect(":memory:")
    ) as ref, args.output.open("x", encoding="utf-8") as out:
        has_fts = prepare_fts(ref)
        ref.execute("PRAGMA query_only=ON")
        catalog=lookup(ref)
        adapter=_create_default_adapter(":memory:")
        try:
            if has_fts:
                if not prepare_fts(adapter.raw_connection):
                    raise RuntimeError("SQLite runtimes disagree about full-text search")
            app=AppService(gateway=ExecutionGateway(adapter),user_data_dir=Path(scratch))
            for case in suites["sqlite"].values():
                if case.profile!="native":
                    continue
                for i,batch in enumerate(case.batches(),1):
                    for _engine,name,_scope in batch:
                        info = probe(name,catalog,ref,app)
                        info.update(case=case.code,batch=i,engine_version=sqlite3.sqlite_version)
                        print(json.dumps(info),file=out,flush=True)
        finally:
            adapter.disconnect()


if __name__=="__main__":
    main()
