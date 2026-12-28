"""ACE SQL input for classification. Execution always receives the original text."""

from __future__ import annotations

import re
from typing import ClassVar

from sqlglot.dialects.tsql import TSQL
from sqlglot.errors import ParseError
from sqlglot.tokens import TokenType

# T-SQL builders reinterpret ACE argument positions and even synthesize
# functions absent from the original query. Retain each call and all arguments
# for the ordinary name, nesting, qualifier and side-effect checks.
_NATIVE_CALLS = {"DATEPART", "DATEDIFF", "STDEV", "FORMAT", "LOG", "ASC"}


class AccessSyntax(TSQL):
    class Parser(TSQL.Parser):
        FUNC_TOKENS = TSQL.Parser.FUNC_TOKENS | {TokenType.ASC}
        FUNCTIONS: ClassVar = {
            k: v for k, v in TSQL.Parser.FUNCTIONS.items() if k not in _NATIVE_CALLS
        }
        FUNCTION_PARSERS: ClassVar = {
            k: v for k, v in TSQL.Parser.FUNCTION_PARSERS.items() if k not in _NATIVE_CALLS
        }


# Never treat arbitrary text between hashes as data. A hash in a quoted
# value, identifier or comment is not a date delimiter.
_TOKEN = re.compile(
    r"""'(?:''|[^'])*'|"(?:""|[^"])*"|\[(?:\]\]|[^\]])*\]|--[^\r\n]*|/\*.*?\*/"""
    r"|(?P<index_option>(?i:\bWITH\s+(?:(?:DISALLOW|IGNORE)\s+NULL|PRIMARY)\b))"
    r"|(?P<date>#[0-9][0-9: ./-]{0,34}(?:[aApP][mM])?#)|(?P<invalid>#)|(?P<boundary>;)",
    re.S,
)


def analysis_input(sql: str) -> str:
    if "#" not in sql and "with" not in sql.casefold():
        return sql

    def literal(match: re.Match[str]) -> str:
        if match["invalid"]:
            raise ParseError("Expected a date or time enclosed in # delimiters.")
        if match["index_option"]:
            return " "
        if match["date"]:
            return "'" + match[0][1:-1] + "'"
        return match[0]

    return _TOKEN.sub(literal, sql)


def native_fragments(sql: str) -> list[str]:
    """Split only on unquoted ACE separators, retaining executable source text."""
    start = 0
    result = []
    for token in _TOKEN.finditer(sql):
        if token.lastgroup == "boundary":
            if fragment := sql[start:token.start()].strip():
                result.append(fragment)
            start = token.end()
    if fragment := sql[start:].strip():
        result.append(fragment)
    return result
