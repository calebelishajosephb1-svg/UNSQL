"""Compare approved literal expressions in disposable native ACE and app sessions.

Run on Windows with the matching Access ODBC provider and ADOX. Never evaluate
text from the corpus or execute macros, file, shell or external functions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from contextlib import closing
from pathlib import Path

import pyodbc

if __package__:
    from .check_engine_cases import inventory
    from .check_profile_scope import provision
else:
    from check_engine_cases import inventory
    from check_profile_scope import provision

from unsql.cli import _create_default_adapter
from unsql.engines.access import AccessConnectionConfig
from unsql.runtime.gateway import ExecutionGateway
from unsql.sql.analyzer import _load_function_lists, analyze_statement
from unsql.sql.parser import parse_statement
from unsql.workflow.app_service import AppService

# A fixed set of expressions. Only the explicit constants here can reach ACE.
SAMPLES = {
    "ABS": "Abs(-3)",
    "AND": "1=1 AND 2=2",
    "ASC": "Asc('a')",
    "ATN": "Atn(1)",
    "AVG": "Avg(Len(marker))",
    "CHOOSE": "Choose(2,3,4)",
    "CHR": "Chr(65)",
    "COS": "Cos(1)",
    "COUNT": "Count(*)",
    "CURRENT_DATE": "CURRENT_DATE",
    "CURRENT_TIMESTAMP": "CURRENT_TIMESTAMP",
    "DATE": "Date()",
    "DATEADD": "DateAdd('d',2,#2020-05-13#)",
    "DATEDIFF": "DateDiff('d',#2020-05-13#,#2020-05-15#)",
    "DATEPART": "DatePart('m',#2020-05-13#)",
    "DATESERIAL": "DateSerial(2020,5,13)",
    "DATEVALUE": "DateValue('2020-05-13')",
    "DAY": "Day(#2020-05-13#)",
    "EXP": "Exp(1)",
    "FIRST": "First(marker)",
    "FIX": "Fix(-1.9)",
    "FORMAT": "Format(12,'000')",
    "HOUR": "Hour(#12:04:05#)",
    "IIF": "IIf(2>1,3,4)",
    "INSTR": "InStr('abc','b')",
    "INSTRREV": "InStrRev('abc','c')",
    "INT": "Int(-1.9)",
    "ISDATE": "IsDate('2020-05-13')",
    "ISNULL": "IsNull(Null)",
    "ISNUMERIC": "IsNumeric('123')",
    "LAST": "Last(marker)",
    "LCASE": "LCase('Ab')",
    "LEFT": "Left('abc',2)",
    "LEN": "Len('abc')",
    "LOG": "Log(2)",
    "LTRIM": "LTrim('  ab')",
    "MAX": "Max(marker)",
    "MID": "Mid('abc',2,1)",
    "MIN": "Min(marker)",
    "MINUTE": "Minute(#12:04:05#)",
    "MONTH": "Month(#2020-05-13#)",
    "MONTHNAME": "MonthName(5)",
    "NOT": "NOT (1=2)",
    "NOW": "Now()",
    "OR": "1=0 OR 2=2",
    "REPLACE": "Replace('abc','c','d')",
    "RIGHT": "Right('abc',1)",
    "RND": "Rnd()",
    "ROUND": "Round(3.7)",
    "RTRIM": "RTrim('ab  ')",
    "SECOND": "Second(#12:04:05#)",
    "SGN": "Sgn(-4)",
    "SIN": "Sin(1)",
    "SPACE": "Space(3)",
    "SQR": "Sqr(9)",
    "STR": "Str(-4)",
    "STRING": "String(3,'x')",
    "STRREVERSE": "StrReverse('abc')",
    "SUM": "Sum(Len(marker))",
    "SWITCH": "Switch(1=1,3,1=0,4)",
    "TAN": "Tan(1)",
    "TIME": "Time()",
    "TIMESERIAL": "TimeSerial(12,4,5)",
    "TIMEVALUE": "TimeValue('12:04:05')",
    "TRIM": "Trim(' ab ')",
    "UCASE": "UCase('ab')",
    "VAL": "Val('42')",
    "WEEKDAY": "Weekday(#2020-05-13#)",
    "WEEKDAYNAME": "WeekdayName(2)",
    "YEAR": "Year(#2020-05-13#)",
}
for cast in ("CByte", "CCur", "CDate", "CDbl", "CInt", "CLng", "CSng", "CStr", "CVar"):
    SAMPLES[cast.upper()] = f"{cast}(1)"
for aggregate in ("StDev", "StDevP", "Var", "VarP"):
    SAMPLES[aggregate.upper()] = f"{aggregate}(Len(marker))"


def probe(name, native, app):
    row = {"function": name}
    if name not in SAMPLES:
        return row | {"disposition": "no-approved-probe"}
    sql = f"SELECT {SAMPLES[name]} AS observed FROM identity_probe"  # noqa: S608 - trusted constant lookup
    row["probe_sha256"] = hashlib.sha256(sql.encode()).hexdigest()
    try:
        with closing(native.cursor()) as cursor:
            expected = cursor.execute(sql).fetchall()
    except pyodbc.Error as exc:
        code = str(exc.args[0])
        return row | {
            "disposition": "driver-refused",
            "state": code if re.fullmatch(r"\w{5}", code) else "",
        }
    try:
        risk = analyze_statement(parse_statement(sql, "access"), dialect="access").risk_class
        if risk != "read":
            return row | {"disposition": "analyzer-refused", "risk": risk}
        reply = app.execute_turn(sql)
    except Exception as exc:
        return row | {"disposition": "application-error", "reason": type(exc).__name__}
    if reply.outcome != "Success" or not reply.step_results:
        return row | {"disposition": "query-rejected"}
    return compare(name, row, expected, reply.step_results[0].get("rows", []))


def compare(name, row, expected, rows):
    if len(rows) != 1 or len(expected) != 1 or len(rows[0]) != 1:
        return row | {"disposition": "shape-gap"}
    actual = next(iter(rows[0].values()))
    value = expected[0][0]
    row.update(ref_type=type(value).__name__, app_type=type(actual).__name__)
    if type(actual) is not type(value):
        return row | {"disposition": "type-gap"}
    if name in {"DATE", "TIME", "NOW", "CURRENT_DATE", "CURRENT_TIMESTAMP", "RND"}:
        return row | {"disposition": "non-deterministic-type-only"}
    return row | {"disposition": "one-signature-agrees" if value == actual else "value-gap"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    suite = inventory(args.cases)["access"]
    _, deny = _load_function_lists("access")
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp,
        args.output.open("x", encoding="utf-8") as out,
    ):
        root = Path(tmp)
        file = provision(root, "access")["db1"]
        reference = AccessConnectionConfig(database_path=str(file), read_only=True)
        with closing(
            pyodbc.connect(reference.to_odbc_connection_string(), autocommit=True)
        ) as native:
            adapter = _create_default_adapter("access://" + file.as_posix())
            try:
                app = AppService(gateway=ExecutionGateway(adapter), user_data_dir=root)
                for case in suite.values():
                    if case.profile != "native":
                        continue
                    for batch, group in enumerate(case.batches(), 1):
                        for _, name, _ in group:
                            if name.lower() in deny:
                                row = {"function": name, "disposition": "held-by-safety-policy"}
                            else:
                                row = probe(name, native, app)
                            row.update(case=case.code, batch=batch)
                            print(json.dumps(row), file=out, flush=True)
            finally:
                adapter.disconnect()


if __name__ == "__main__":
    main()
