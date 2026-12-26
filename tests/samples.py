"""Disposable inputs for parsing and redaction. Never contact a provider with these."""
from __future__ import annotations

import secrets
from functools import cache
from string import ascii_uppercase, digits


@cache
def sample(kind: str, case: int = 0) -> str:
    """Keep repeated assertions consistent within one test process only.

    Each case distinguishes independent inputs of the same shape. Never send
    these samples to a real provider or print them on a failing assertion.
    """
    if kind == "aws":
        return "AKIA" + "".join(secrets.choice(ascii_uppercase + digits) for _ in range(16))
    if kind == "google":
        return "AIza" + secrets.token_hex(18)[:35]
    if kind == "github":
        return "ghp_" + secrets.token_hex(18)
    if kind == "bearer":
        return "Bearer " + ".".join(secrets.token_hex(10) for _ in range(3))
    if kind == "password":
        return secrets.token_hex(10)
    if kind == "punctuation":
        return secrets.token_hex(5) + "@!" + secrets.token_hex(5)
    if kind == "short":
        return secrets.token_hex(3)
    prefixes = {
        "nvidia": "nvapi-",
        "openai": "sk-",
        "project": "sk-proj-",
        "openrouter": "sk-or-v1-",
        "anthropic": "sk-ant-",
    }
    return prefixes[kind] + secrets.token_hex(32)


def scheme(engine: str) -> str:
    """Construct connection locators in memory for parser tests."""
    return engine + "://"
