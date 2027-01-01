"""Regression coverage for the local database setup path."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import quote

import pytest

from tests.samples import sample
from unsql import __version__
from unsql.cli import _create_default_adapter, run_cli
from unsql.config.connections import ConnectionDraft, ConnectionSetupError
from unsql.providers.adapters import OpenAICompatibleAdapter
from unsql.runtime.local_connections import LocalConnections
from unsql.uiserver.protocol import MalformedFrameError, parse_client_frame


def test_model_choice_survives_a_fresh_tui_core(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("UNSQL_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("UNSQL_MODEL", raising=False)
    adapter = OpenAICompatibleAdapter(
        model_name="test/local-model", api_key=sample("password", 30),
        base_url="http://127.0.0.1:1/v1",
    )

    def resolve(model: str):
        return adapter if model == adapter.model_name else None

    monkeypatch.setattr("unsql.providers.adapters.resolve_provider_for_model", resolve)
    monkeypatch.setattr("unsql.workflow.app_service.resolve_provider_for_model", resolve)

    def run_core(*messages):
        hello = dict(type="hello", client_name="tui", client_version="1.0.0")
        stream = io.StringIO("".join(
            json.dumps(dict(frame_id=f"f{i}", schema_version="1.0", **message)) + "\n"
            for i, message in enumerate((hello, *messages))
        ))
        code, output, _ = run_cli(["ui-server"], stdin=stream)
        assert code == 0
        return [json.loads(line) for line in output.splitlines()]

    run_core(
        dict(type="switch_model", provider="test", model=adapter.model_name),
        dict(type="switch_model", provider="test", model="not-configured"),
    )
    assert json.loads((tmp_path / "tui-model.json").read_text()) == adapter.model_name
    assert sample("password", 30) not in (tmp_path / "tui-model.json").read_text()
    fresh = run_core()
    assert fresh[0]["server_version"] == __version__
    assert fresh[-1]["active_model"] == adapter.model_name


def test_save_and_reopen_a_sqlite_profile(tmp_path: Path) -> None:
    database = tmp_path / "shipment archive.sqlite"
    conn = sqlite3.connect(database)
    conn.execute("CREATE TABLE shipment (id INTEGER)")
    conn.close()
    LocalConnections(tmp_path, _create_default_adapter).connect(
        ConnectionDraft(engine="sqlite", database=str(database), alias="shipping"),
        save=True,
    ).disconnect()
    factories = LocalConnections(tmp_path, _create_default_adapter).profile_factories()
    assert list(factories) == ["shipping"]
    adapter = factories["shipping"]()
    try:
        assert [table.name for table in adapter.introspect().tables] == ["shipment"]
    finally:
        adapter.disconnect()


def test_network_profile_metadata_contains_no_credentials(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("unsql.config.connections._require_driver", Mock())
    vault = Mock()
    monkeypatch.setattr("unsql.runtime.local_connections._native_vault", lambda: vault)
    open_adapter = Mock()
    draft = ConnectionDraft.model_validate(dict(
        engine="postgres", port=5432, user="analyst", database="Sales East", alias="sales",
        password=sample("punctuation", 2),
    ))
    store = LocalConnections(tmp_path, open_adapter)
    store.connect(draft, save=True)
    locator = vault.set_password.call_args.args[2]
    assert locator == f'postgres://analyst:{quote(sample("punctuation", 2), safe="")}@127.0.0.1:5432/Sales%20East?connect_timeout=5'
    profile = (tmp_path / "connections" / "profile-sales.json").read_text()
    assert json.loads(profile) == {
        "engine": "postgres", "credential": vault.set_password.call_args.args[1],
    }
    vault.get_password.return_value = locator
    store.profile_factories()["sales"]()
    open_adapter.assert_called_with(locator)

    vault.set_password.side_effect = RuntimeError("storage unavailable")
    with pytest.raises(ConnectionSetupError, match="Could not save"):
        store.connect(draft.model_copy(update={"alias": "unsaved"}), save=True)
    open_adapter.return_value.disconnect.assert_called_once()
    assert "unsaved" not in store.profile_factories()


def test_invalid_connection_frame_does_not_echo_password() -> None:
    frame = dict(
        schema_version="1.0", frame_id="test", type="connection_setup", action="browse",
        draft={"engine": "postgres", "port": -1, "password": sample("password", 3)},
    )
    with pytest.raises(MalformedFrameError) as info:
        parse_client_frame(json.dumps(frame))
    assert sample("password", 3) not in str(info.value)


def test_model_resolution_ignores_project_dotenv(tmp_path, monkeypatch):
    from os import environ

    from unsql.providers.adapters import resolve_provider_for_model

    work = tmp_path / "project"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.delenv("UNSQL_PROJECT_CANARY", raising=False)
    (tmp_path / ".env").write_text("UNSQL_PROJECT_CANARY=parent")
    (work / ".env.test").write_text("UNSQL_PROJECT_CANARY=child")
    resolve_provider_for_model("test/local-model")
    assert "UNSQL_PROJECT_CANARY" not in environ


def test_credentials_are_not_model_names(monkeypatch):
    from unsql.providers.adapters import resolve_provider_for_model

    monkeypatch.setenv("OPENAI_API_KEY", sample("password", 30))
    assert resolve_provider_for_model("test/local-model") is not None
    assert resolve_provider_for_model("sk-" + "x" * 40) is None
    assert resolve_provider_for_model("db://user@localhost") is None


def test_oracle_privileged_user_and_driver_errors_are_specific_and_redacted(monkeypatch) -> None:
    from unsql.domain.errors import EngineError, ErrorCode
    from unsql.domain.redaction import Redactor
    from unsql.engines.oracle import parse_oracle_dsn
    from unsql.uiserver.server import _format_connection_error

    monkeypatch.setattr("unsql.config.connections._require_driver", lambda *_args: None)
    secret = sample("password", 24)
    draft = ConnectionDraft(
        engine="oracle",
        host="localhost",
        port=1521,
        user="system",
        database="FREEPDB1",
        password=secret,
    )
    locator = draft.locator()
    assert locator.endswith("/FREEPDB1")

    sys_cfg = parse_oracle_dsn(locator)
    assert sys_cfg["user"] == "system"
    assert sys_cfg["service_name"] == "FREEPDB1"
    assert sys_cfg["auth_mode"] == "normal"

    policy_exc = EngineError(
        message="Connection refused by session policy for user 'system'",
        error_code=ErrorCode.POLICY_DENIED,
    )
    redactor = Redactor()
    redactor.add_secret(secret)
    formatted_policy = _format_connection_error(policy_exc, redactor)
    assert "ERR_POLICY_DENIED" in formatted_policy
    assert "system" in formatted_policy
    assert secret not in formatted_policy

    ora_exc = EngineError(
        message=(
            f"Oracle connection failed: ORA-01017: invalid credential for "
            f"oracle://app_user:{secret}@localhost:1521/FREEPDB1\nTraceback: internal"
        ),
        error_code=ErrorCode.ENGINE_CONNECT_FAILED,
    )
    formatted_ora = _format_connection_error(ora_exc, redactor)
    assert formatted_ora.startswith("ERR_ENGINE_CONNECT_FAILED (ORA-01017):")
    assert secret not in formatted_ora
    assert "Traceback" not in formatted_ora
    assert "oracle://[REDACTED]@localhost:1521/FREEPDB1" in formatted_ora

    app_draft = ConnectionDraft(
        engine="oracle",
        host="localhost",
        port=1521,
        user="app_user",
        database="FREEPDB1",
        password=secret,
    )
    cfg = parse_oracle_dsn(app_draft.locator())
    assert cfg == {
        "user": "app_user",
        "password": secret,
        "host": "localhost",
        "port": 1521,
        "service_name": "FREEPDB1",
        "auth_mode": "normal",
    }
