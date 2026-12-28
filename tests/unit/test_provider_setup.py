"""Provider profiles: real local HTTP, synthetic keys, and explicit failure modes."""

from __future__ import annotations

import io
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import httpx
import pytest
from pydantic import SecretStr

from unsql.cli import _create_default_adapter
from unsql.providers import profile
from unsql.providers.profile import ProviderOperation, ProviderStore, SetupIssue, fetch_models
from unsql.runtime.gateway import ExecutionGateway
from unsql.uiserver.protocol import MalformedFrameError, parse_client_frame
from unsql.uiserver.server import UIServer
from unsql.workflow.app_service import AppService


def test_vault_rotation_restart_and_removal(tmp_path, monkeypatch):
    vault = Mock()
    values = {}
    vault.get_password.side_effect = lambda service, ref: values[ref]
    vault.set_password.side_effect = lambda service, ref, value: values.update({ref: value})
    vault.delete_password.side_effect = lambda service, ref: values.pop(ref)
    monkeypatch.setattr(profile, "_native_vault", lambda: vault)
    store = ProviderStore(tmp_path)
    secret = secrets.token_urlsafe(32)
    endpoint = "https://example.invalid/v1"
    record = ProviderOperation(
        action="save",
        alias="work",
        endpoint=endpoint,
        model="cloud/large-1",
        api_key=SecretStr(secret),
    )
    assert secret not in repr(record)
    assert store.operate(record)[0]["selected"]
    assert ProviderStore(tmp_path).restore().api_key == secret
    assert secret not in json.dumps(store.summary())
    assert not any(secret in f.read_text() for f in tmp_path.rglob("*.json"))
    revision = ProviderOperation(
        action="save", alias="work", endpoint=endpoint, model="cloud/revised"
    )
    store.operate(revision)
    assert ProviderStore(tmp_path).restore().model_name == "cloud/revised"
    assert len(values) == 1
    oldref = next(iter(values))
    with pytest.raises(SetupIssue, match="Endpoint changed"):
        store.operate(revision.model_copy(update={"endpoint": "https://other.invalid/v1"}))
    # A malicious edit to public metadata does not move the stored key.
    initial = store.path.read_text()
    store.path.write_text(initial.replace("example.invalid", "other.invalid"))
    assert store.restore() is None
    store.path.write_text(initial)
    new = secrets.token_urlsafe(32)
    store.operate(revision.model_copy(update={"api_key": SecretStr(new)}))
    assert oldref not in values and store.restore().api_key == new
    assert store.operate(ProviderOperation(action="remove", alias="work"))[0]["deactivated"]
    assert not values and store.restore() is None


def test_keyless_local_profile_can_change_endpoint_and_restore(tmp_path):
    store = ProviderStore(tmp_path)
    initial = ProviderOperation(
        action="save", alias="local", endpoint="http://localhost:11434/v1", model="local-one"
    )
    store.operate(initial)
    revised = initial.model_copy(update={"endpoint": "http://127.0.0.1:1234/v1"})
    store.operate(revised)
    restored = ProviderStore(tmp_path).restore()
    assert restored.base_url == "http://127.0.0.1:1234/v1"
    assert restored.model_name == "local-one"
    assert restored.api_key == ""


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid/v1",
        "https://user@example.invalid/v1",
        "https://example.invalid/v1?query=1",
        "https://example.invalid/#frag",
        "file:///etc",
        "http://localhost.example.invalid/v1",
        "http://127.0.0.1@external.invalid",
        "https://example.invalid/v1/chat/completions",
        "https://example.invalid:71201/v1",
        "https://example.invalid/../v2",
    ],
)
def test_invalid_catalog_url_blocked_before_transport(url):
    forbidden = Mock(side_effect=AssertionError("Connection should not occur"))
    with pytest.raises(SetupIssue):
        fetch_models(url, "", transport=httpx.MockTransport(forbidden))
    forbidden.assert_not_called()


def test_http_catalog_never_follows_a_redirect_or_echoes_error_details():
    secret = secrets.token_urlsafe(32)
    for status in (301, 307, 401, 403, 404, 429, 500):

        def bad(request, code=status):
            assert request.url.host == "example.invalid"
            return httpx.Response(
                code, content=secret, headers={"Location": "https://other.invalid"}
            )

        with pytest.raises(SetupIssue) as error:
            fetch_models("https://example.invalid/v1", secret, transport=httpx.MockTransport(bad))
        assert secret not in str(error.value)


def test_local_provider_protocol_real_http_no_secret_in_any_reply(tmp_path):
    key = secrets.token_urlsafe(24)
    observations = []

    class Catalog(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            observations.append((self.path, self.headers.get("Authorization") == "Bearer " + key))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "data": [
                            {"id": "catalog/local-v2"},
                            {"id": "catalog/local-v2"},
                            {"id": "untrusted\nline"},
                            {"id": key},
                            {"id": "api/" + key},
                            {"id": "local-small:8b"},
                        ]
                    }
                ).encode()
            )

    listener = ThreadingHTTPServer(("127.0.0.1", 0), Catalog)
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    adapter = _create_default_adapter(":memory:")
    output = io.StringIO()
    svc = AppService(gateway=ExecutionGateway(adapter), user_data_dir=tmp_path)
    server = UIServer(svc, stdin=io.StringIO(), stdout=output, stderr=io.StringIO())
    endpoint = f"http://127.0.0.1:{listener.server_port}/v1"
    draft = dict(action="fetch", alias="demo", endpoint=endpoint, api_key=key)
    try:

        def submit():
            return parse_client_frame(
                json.dumps(
                    dict(
                        schema_version="1.0",
                        frame_id="frm_try",
                        type="provider_setup",
                        draft=draft,
                    )
                )
            )

        frame = submit()
        assert key not in repr(frame)
        server._provider_setup(frame)
        server._worker_thread.join(12)
        assert observations == [("/v1/models", True)]
        event = json.loads(output.getvalue().splitlines()[-1])
        assert event["payload"]["models"] == ["catalog/local-v2", "local-small:8b"]
        draft.update(action="local", model="catalog/local-v2")
        server._provider_setup(submit())
        server._worker_thread.join(5)
        assert svc.get_model() == "catalog/local-v2"
        assert svc.orchestrator.default_provider.base_url == endpoint
        assert key not in output.getvalue()
        assert not list(tmp_path.glob("tui*"))
        draft.update(api_key={"invalid": key})
        with pytest.raises(MalformedFrameError) as error:
            submit()
        assert key not in str(error.value)
    finally:
        listener.shutdown()
        listener.server_close()
        thread.join(3)
        adapter.disconnect()
