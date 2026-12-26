"""Review vendor-format constants without exempting files from offline inspection."""

from __future__ import annotations

import secrets

import pytest

from scripts.secret_gate import audit

VENDOR = "app/vendor/cryptography/hazmat/primitives/serialization/ssh.py"


def test_protocol_identifiers_and_parser_delimiters_are_not_credentials() -> None:
    shape = b"sk-" + b"ecdsa-sha2-nistp256"
    header = b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----"
    public_format = b'_SK_SSH_ECDSA_NISTP256 = b"' + shape + b'@openssh.com"\n'
    empty_header = b'_SK_START = b"' + header + b'"\n'
    audit(VENDOR, public_format + empty_header)
    with pytest.raises(ValueError, match="private key"):
        audit(VENDOR, public_format + header + b"\n")
    with pytest.raises(ValueError, match="provider token"):
        audit("unrelated.py", public_format)
    with pytest.raises(ValueError, match="provider token"):
        audit(VENDOR, public_format + b"sk-" + secrets.token_hex(16).encode())
