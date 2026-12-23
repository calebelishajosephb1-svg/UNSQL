"""Unit tests for Phase 4 Packet 4.9: Redaction gate before first prompt (D-161).

Tests all supported provider credential shapes (OpenAI, Anthropic, OpenRouter,
NVIDIA, Gemini), bearer tokens, connection-string passwords under allowlisted keys,
nested structures, notification text, provider error messages, and prompt text.
"""

from __future__ import annotations

import pytest

from scripts.notify import notify
from tests.samples import sample, scheme
from unsql.domain.redaction import (
    REDACTED,
    Redactor,
    is_credential_shaped,
)

# ==============================================================================
# Sample Credentials for All Supported Provider Shapes
# ==============================================================================

PROVIDER_KEY_SAMPLES = {
    "openai": sample("project", 0),
    "anthropic": sample("anthropic", 3),
    "openrouter": sample("openrouter", 1),
    "nvidia": sample("nvidia", 5),
    "gemini": sample("google", 0),
    "bearer": sample("bearer"),
}

DSN_SAMPLES = {
    "dsn_postgres": f'postgres://unsql_user:{sample("punctuation", 7)}@db.internal:5432/prod_db',
    "dsn_mysql": f'mysql://root:{sample("password", 13)}@localhost:3306/main',
}

ALL_SAMPLES = {**PROVIDER_KEY_SAMPLES, **DSN_SAMPLES}


@pytest.mark.invariant("INV-15", "positive")
def test_all_provider_shapes_detected_as_credential_shaped() -> None:
    """Verify that every supported provider shape is detected as credential-shaped."""
    for provider, secret in PROVIDER_KEY_SAMPLES.items():
        assert is_credential_shaped(secret) is True, (
            f"Expected credential detection for provider shape '{provider}': {secret}"
        )


@pytest.mark.invariant("INV-15", "negative")
def test_allowlisted_keys_redact_all_provider_credential_shapes() -> None:
    """Allowlisted keys must redact provider credentials and DSN passwords."""
    redactor = Redactor()

    for provider, secret in ALL_SAMPLES.items():
        data = {
            "author": secret,
            "authority": secret,
            "authentication_method": secret,
        }
        redacted = redactor.redact(data)
        assert redacted["author"] == REDACTED, (
            f"Credential leaked under 'author' for provider '{provider}'"
        )
        assert redacted["authority"] == REDACTED, (
            f"Credential leaked under 'authority' for provider '{provider}'"
        )
        assert redacted["authentication_method"] == REDACTED, (
            f"Credential leaked under 'authentication_method' for provider '{provider}'"
        )


@pytest.mark.invariant("INV-15", "negative")
def test_nested_structures_with_provider_credentials_are_redacted() -> None:
    """Nested dicts, lists, and tuples containing provider keys or DSNs are redacted."""
    redactor = Redactor()

    nested_payload = {
        "status": "error",
        "errors": [
            {"detail": f"OpenAI auth failed: {PROVIDER_KEY_SAMPLES['openai']}"},
            {"detail": f"Gemini auth failed: {PROVIDER_KEY_SAMPLES['gemini']}"},
            {"conn": DSN_SAMPLES["dsn_postgres"]},
        ],
        "meta": (
            "header",
            {"key": PROVIDER_KEY_SAMPLES["anthropic"]},
        ),
    }

    redacted = redactor.redact(nested_payload)

    # Confirm none of the secrets appear anywhere in the stringified output
    for provider, secret in ALL_SAMPLES.items():
        assert secret not in str(redacted), (
            f"Secret '{secret}' for {provider} found in redacted output"
        )


@pytest.mark.invariant("INV-15", "negative")
def test_desktop_notifications_refuse_all_provider_credentials() -> None:
    """Desktop notifications must strictly refuse any title or message with provider credentials."""
    for provider, secret in PROVIDER_KEY_SAMPLES.items():
        res_title = notify(title=f"Notification: {secret}", message="Normal message")
        assert res_title["ok"] is False, f"Notification accepted credential in title for {provider}"
        assert res_title["method"] == "refused"

        res_msg = notify(title="Clean Title", message=f"Notification body with {secret}")
        assert res_msg["ok"] is False, f"Notification accepted credential in message for {provider}"
        assert res_msg["method"] == "refused"


@pytest.mark.invariant("INV-15", "negative")
def test_provider_error_messages_scrubbed_cleanly() -> None:
    """Error messages containing embedded provider keys or DSN passwords are scrubbed."""
    redactor = Redactor()

    err_openai = f"HTTP 401 Unauthorized: Invalid API key {PROVIDER_KEY_SAMPLES['openai']}"
    scrubbed_openai = redactor.scrub_string(err_openai)
    assert PROVIDER_KEY_SAMPLES["openai"] not in scrubbed_openai
    assert REDACTED in scrubbed_openai

    err_gemini = f"HTTP 400 Bad Request: API key {PROVIDER_KEY_SAMPLES['gemini']} not valid"
    scrubbed_gemini = redactor.scrub_string(err_gemini)
    assert PROVIDER_KEY_SAMPLES["gemini"] not in scrubbed_gemini
    assert REDACTED in scrubbed_gemini

    err_dsn = f"Connection failed to {DSN_SAMPLES['dsn_postgres']} after 30s"
    scrubbed_dsn = redactor.scrub_string(err_dsn)
    assert sample("punctuation", 7) not in scrubbed_dsn
    assert scheme("postgres") + "unsql_user:[REDACTED]@db.internal:5432/prod_db" in scrubbed_dsn


@pytest.mark.invariant("INV-15", "positive")
def test_negative_controls_ordinary_content_not_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ordinary bylines, non-credential messages, and DSNs without passwords are preserved."""
    redactor = Redactor()

    # Plain bylines and text
    clean_data = {
        "author": "Ada Lovelace",
        "authority": "Certificate Authority Root",
        "authentication_method": "oauth_pkce",
        "model": "nvidia/nemotron-3-ultra-550b-a55b",
        "dsn": scheme("postgres") + "unsql_user@db.internal:5432/prod_db",  # No password
    }
    redacted = redactor.redact(clean_data)
    assert redacted["author"] == "Ada Lovelace"
    assert redacted["authority"] == "Certificate Authority Root"
    assert redacted["authentication_method"] == "oauth_pkce"
    assert redacted["model"] == "nvidia/nemotron-3-ultra-550b-a55b"
    assert redacted["dsn"] == scheme("postgres") + "unsql_user@db.internal:5432/prod_db"

    # Verify the text delivered to the transport independently of the OS notifier.
    def send(title: str, message: str) -> tuple[str, bool, str]:
        assert title == "UNSQL Clean Title"
        assert message == "Everything is operational"
        return "test-notifier", True, ""

    monkeypatch.setattr("scripts.notify._try_os_notifier", send)
    res = notify(title="UNSQL Clean Title", message="Everything is operational")
    assert res["ok"] is True
    assert res["method"] == "test-notifier"
