"""Tests for provider configuration and model persistence across restarts (Section 5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.samples import sample
from unsql.config.loader import load_active_model, save_active_model
from unsql.providers.adapters import AnthropicAdapter, OpenAICompatibleAdapter, resolve_provider_for_model


@pytest.mark.parametrize(
    ("env_vars", "model_spec", "expected_cls", "expected_provider", "expected_model"),
    [
        (
            {"ANTHROPIC_API_KEY": sample("anthropic", 0)},
            "anthropic/claude-3-7-sonnet-latest",
            AnthropicAdapter,
            "anthropic",
            "claude-3-7-sonnet-latest",
        ),
        (
            {"OPENAI_API_KEY": sample("project", 0)},
            "openai/gpt-4.1-mini",
            OpenAICompatibleAdapter,
            "openai",
            "gpt-4.1-mini",
        ),
        (
            {"OPENROUTER_API_KEY": sample("openrouter", 0)},
            "dots-studio/dots-3-note-preview:free",
            OpenAICompatibleAdapter,
            "openrouter",
            "dots-studio/dots-3-note-preview:free",
        ),
        (
            {"NVIDIA_API_KEY": sample("nvidia", 0)},
            "nvidia/nemotron-3-ultra-550b-a55b",
            OpenAICompatibleAdapter,
            "nvidia",
            "nvidia/nemotron-3-ultra-550b-a55b",
        ),
        (
            {"GEMINI_API_KEY": sample("google", 0)},
            "gemini/gemini-2.5-flash",
            OpenAICompatibleAdapter,
            "gemini",
            "gemini-2.5-flash",
        ),
        (
            {"UNSQL_CUSTOM_BASE_URL": "http://localhost:11434/v1", "UNSQL_CUSTOM_API_KEY": "ollama-local"},
            "custom/qwen2.5-coder:14b",
            OpenAICompatibleAdapter,
            "custom",
            "qwen2.5-coder:14b",
        ),
    ],
)
def test_resolve_provider_for_all_six_providers(
    monkeypatch: pytest.MonkeyPatch,
    env_vars: dict[str, str],
    model_spec: str,
    expected_cls: type,
    expected_provider: str,
    expected_model: str,
) -> None:
    for var in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "UNSQL_TEST_OPENROUTER_API_KEY",
        "NVIDIA_API_KEY",
        "UNSQL_TEST_NVIDIA_API_KEY",
        "UNSQL_PINNED_NVIDIA_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "UNSQL_CUSTOM_BASE_URL",
        "UNSQL_CUSTOM_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    for i in range(1, 11):
        monkeypatch.delenv(f"NVIDIA_API_KEY_{i}", raising=False)

    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)

    adapter = resolve_provider_for_model(model_spec)
    assert isinstance(adapter, expected_cls)
    assert adapter.provider_name == expected_provider
    assert adapter.model_name == expected_model


def test_model_persistence_across_restarts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from unsql.cli import _open_app_service
    from unsql.domain.contracts import Actor

    cfg_dir = tmp_path / "cfg"
    monkeypatch.delenv("UNSQL_MODEL", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", sample("nvidia", 1))
    monkeypatch.setattr("unsql.cli.get_default_user_data_dir", lambda: cfg_dir)
    monkeypatch.setattr("unsql.config.loader.get_default_user_config_dir", lambda: cfg_dir)

    save_active_model("nvidia/nemotron-3-ultra-550b-a55b", user_config_dir=cfg_dir)
    assert load_active_model(user_config_dir=cfg_dir) == "nvidia/nemotron-3-ultra-550b-a55b"

    # First session: switch model via AppService.set_model(remember_model=True) -> persists to tui-model.json
    actor = Actor(kind="operator", id="test:op")
    with _open_app_service(":memory:", "plan", actor, remember_model=True) as svc:
        assert svc.set_model("nvidia/nemotron-3-ultra-550b-a55b") is True
        assert svc.set_model("stepfun-ai/step-5-preview") is True

    # Second simulated restart: _open_app_service(remember_model=True) loads persisted model
    with _open_app_service(":memory:", "plan", actor, remember_model=True) as svc2:
        assert svc2.get_model() == "stepfun-ai/step-5-preview"
