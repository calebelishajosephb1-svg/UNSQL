"""Deterministic intent router classifying user requests (INV-04, D-88).

Enforces:
- Deterministic dot-command execution without engine or provider calls.
- Pure AST classification for direct SQL inputs.
- Non-execution paths for educational queries and connection troubleshooting.
- Conservative clarification when user intent is ambiguous or underspecified (INV-04).
"""

from __future__ import annotations

import re
from enum import StrEnum

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp
from sqlglot.errors import SqlglotError

_MIN_CLARIFICATION_WORDS = 2

# Connection error and setup patterns
_CONN_PATTERNS = (
    re.compile(r"\bconnection refused\b", re.IGNORECASE),
    re.compile(r"\bpassword authentication failed\b", re.IGNORECASE),
    re.compile(r"\bhow (?:do i|to) connect\b", re.IGNORECASE),
    re.compile(r"\bhelp me connect\b", re.IGNORECASE),
    re.compile(r"\bcould not connect to server\b", re.IGNORECASE),
    re.compile(r"\bport \d{4,5}\b", re.IGNORECASE),
)

# Educational and conceptual question patterns
_EDU_PATTERNS = (
    re.compile(r"^what is (?:a|an) (?:foreign key|index|b-tree|view|cte|trigger)\b", re.IGNORECASE),
    re.compile(r"^explain (?:what|how|why|the difference between|the concept)\b", re.IGNORECASE),
    re.compile(r"^how does (?:b-tree|indexing|mvcc|acid|wal)\b", re.IGNORECASE),
    re.compile(
        r"^what are (?:window functions|common table expressions|foreign keys)\b", re.IGNORECASE
    ),
    re.compile(r"\bdifference between (?:inner|outer|left|right) join\b", re.IGNORECASE),
)

# Live schema inspection patterns
_SCHEMA_PATTERNS = (
    re.compile(r"^what tables (?:exist|are there)\b", re.IGNORECASE),
    re.compile(r"^describe (?:the )?schema\b", re.IGNORECASE),
    re.compile(r"^show (?:columns|foreign keys|indexes|schema)\b", re.IGNORECASE),
    re.compile(r"^what indexes are defined\b", re.IGNORECASE),
    re.compile(r"^list (?:all )?tables\b", re.IGNORECASE),
)

# Natural language programmable code patterns (D-129)
_PROGRAMMABLE_PATTERNS = (
    re.compile(
        r"\b(?:create|write|define|replace|drop|add)\s+(?:a\s+|an\s+)?(?:\w+\s+)?(?:procedure|function|trigger|package)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:call|execute|run)\s+(?:stored\s+)?procedure\b", re.IGNORECASE),
    re.compile(r"\b(?:anonymous\s+block|do\s+block|cursor\s+loop|plpgsql|plsql)\b", re.IGNORECASE),
    re.compile(r"^call\s+\w+\b", re.IGNORECASE),
)

# Natural language mutation patterns
_MUTATION_PATTERNS = (
    re.compile(r"^(?:add|insert|create) (?:a |an )?(?:new )?\w+ (?:named|with)\b", re.IGNORECASE),
    re.compile(r"^update (?:the )?(?:status|value|record|row)\b", re.IGNORECASE),
    re.compile(r"^(?:remove|delete) (?:all |the )?\w+\b", re.IGNORECASE),
    re.compile(r"^add (?:a |an )?\w+ column\b", re.IGNORECASE),
    re.compile(r"^(?:delete|drop) table\b", re.IGNORECASE),
    re.compile(r"\bchange (?:the )?\w+ to\b", re.IGNORECASE),
)

# Natural language read patterns
_READ_PATTERNS = (
    re.compile(r"^how many\b", re.IGNORECASE),
    re.compile(r"^show (?:me )?(?:the )?(?:top|latest|all|first|recent|\d+)\b", re.IGNORECASE),
    re.compile(r"^list (?:all )?(?:products|users|orders|items|customers)\b", re.IGNORECASE),
    re.compile(r"^find (?:all )?\w+\b", re.IGNORECASE),
    re.compile(r"^what is the (?:average|total|sum|count|maximum|minimum)\b", re.IGNORECASE),
    re.compile(r"^which (?:customers|users|orders|products)\b", re.IGNORECASE),
)


class RequestKind(StrEnum):
    """Classification of user input."""

    COMMAND = "command"
    EDUCATIONAL = "educational"
    CONNECTION_HELP = "connection_help"
    SCHEMA_QUESTION = "schema_question"
    READ = "read"
    MUTATION = "mutation"
    PROGRAMMABLE = "programmable"
    CLARIFICATION_NEEDED = "clarification_needed"


class RoutingDecision(BaseModel):
    """Routing classification outcome with diagnostics."""

    kind: RequestKind
    normalized_query: str
    command_name: str | None = None
    command_args: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    reasoning: str = ""
    is_sql: bool = False


class IntentRouter:
    """Classifies user inputs into deterministic action categories."""

    def route(self, query: str) -> RoutingDecision:  # noqa: PLR0911, PLR0912
        """Route user query to appropriate execution or explanation pathway."""
        clean = query.strip()
        if not clean:
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query=clean,
                clarification_question="Please enter a question or query.",
                reasoning="Empty input",
            )

        # 1. Dot commands, slash commands, script commands (\!, \i, @, HOST)
        if (
            clean.startswith(".")
            or (clean.startswith("/") and len(clean) > 1 and clean[1].isalpha())
            or clean.startswith("\\")
            or clean.startswith("@")
            or re.match(r"^HOST\b", clean, re.IGNORECASE)
        ):
            parts = clean.split()
            cmd_name = parts[0] if parts else clean
            cmd_args = parts[1:] if len(parts) > 1 else []
            return RoutingDecision(
                kind=RequestKind.COMMAND,
                normalized_query=clean,
                command_name=cmd_name,
                command_args=cmd_args,
                reasoning=f"Detected command: {cmd_name}",
            )

        # 2. Direct SQL parsing check
        # Check for direct procedural/programmable statements first (D-129)
        if (
            re.match(r"^\s*CALL\s+[a-zA-Z_]\w*", clean, re.IGNORECASE)
            or re.match(r"^\s*DO\s+(?:\$|\'|\bLANGUAGE\b)", clean, re.IGNORECASE)
            or re.match(
                r"^\s*(?:CREATE|DROP|ALTER)\s+(?:OR\s+REPLACE\s+)?(?:TRIGGER|FUNCTION|PROCEDURE|PACKAGE)\b",
                clean,
                re.IGNORECASE,
            )
        ):
            return RoutingDecision(
                kind=RequestKind.PROGRAMMABLE,
                normalized_query=clean,
                reasoning="Parsed direct SQL programmable statement (D-129)",
                is_sql=True,
            )

        try:
            parsed = sqlglot.parse_one(clean)
            if isinstance(parsed, exp.Command) and (parsed.this or "").upper() in ("CALL", "DO"):
                return RoutingDecision(
                    kind=RequestKind.PROGRAMMABLE,
                    normalized_query=clean,
                    reasoning="Parsed direct SQL procedural command (D-129)",
                    is_sql=True,
                )
            if isinstance(parsed, (exp.Select, exp.Union)):
                return RoutingDecision(
                    kind=RequestKind.READ,
                    normalized_query=clean,
                    reasoning="Parsed direct SQL read statement",
                    is_sql=True,
                )
            if isinstance(
                parsed,
                (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Alter, exp.Drop),
            ):
                return RoutingDecision(
                    kind=RequestKind.MUTATION,
                    normalized_query=clean,
                    reasoning="Parsed direct SQL mutation statement",
                    is_sql=True,
                )
        except SqlglotError:
            pass

        # 3. Connection troubleshooting
        if any(pat.search(clean) for pat in _CONN_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.CONNECTION_HELP,
                normalized_query=clean,
                reasoning="Matched connection guidance pattern",
            )

        # 4. Educational conceptual question
        if any(pat.search(clean) for pat in _EDU_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.EDUCATIONAL,
                normalized_query=clean,
                reasoning="Matched educational concept pattern",
            )

        # 5. Schema introspection query
        if any(pat.search(clean) for pat in _SCHEMA_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.SCHEMA_QUESTION,
                normalized_query=clean,
                reasoning="Matched schema inspection pattern",
            )

        # 6. Natural language programmable code (D-129)
        if any(pat.search(clean) for pat in _PROGRAMMABLE_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.PROGRAMMABLE,
                normalized_query=clean,
                reasoning="Matched programmable code intent pattern (D-129)",
            )

        # 6. Natural language mutation
        if any(pat.search(clean) for pat in _MUTATION_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.MUTATION,
                normalized_query=clean,
                reasoning="Matched natural language mutation pattern",
            )

        # 7. Natural language read
        if any(pat.search(clean) for pat in _READ_PATTERNS):
            return RoutingDecision(
                kind=RequestKind.READ,
                normalized_query=clean,
                reasoning="Matched natural language read pattern",
            )

        # 8. Ambiguous / Vague queries requiring clarification (INV-04)
        words = clean.split()
        if len(words) <= _MIN_CLARIFICATION_WORDS:
            return RoutingDecision(
                kind=RequestKind.CLARIFICATION_NEEDED,
                normalized_query=clean,
                clarification_question=(
                    f"Did you want to query data from '{clean}', inspect its schema, "
                    "or make a modification?"
                ),
                reasoning="Input is ambiguous and underspecified",
            )

        # Default fallback to READ for general analytical prompts
        return RoutingDecision(
            kind=RequestKind.READ,
            normalized_query=clean,
            reasoning="Defaulted to analytical read request",
        )
