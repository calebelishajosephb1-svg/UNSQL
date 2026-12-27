"""Review vendor-format constants without exempting files from offline inspection."""

from __future__ import annotations

import hashlib
import secrets

import pytest

from scripts import secret_gate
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


def test_vendor_binary_requires_both_exact_digest_and_isolated_delimiter(monkeypatch):
    marker = b"-----BEGIN " + b"PRIVATE KEY-----"
    path = "app/vendor/example/parser.dll"
    delimiter = bytes(1) + marker + bytes(1)
    body = b"fixture" + delimiter
    text = b"fixture" + marker + bytes(1)
    payload = bytes(1) + marker + b"\\n" + secrets.token_bytes(40)
    digests = tuple(hashlib.sha256(d).hexdigest() for d in (body, text, payload))
    monkeypatch.setitem(secret_gate._IBM_PARSER_BINARIES, path, digests)
    audit(path, body)
    for file, data in ((path, body + b"!"), ("other.dll", body), (path, text), (path, payload)):
        with pytest.raises(ValueError, match="private key"):
            audit(file, data)
