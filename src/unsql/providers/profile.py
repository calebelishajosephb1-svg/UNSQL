"""OpenAI-compatible endpoints with origin-bound OS credentials and local model selection."""

from __future__ import annotations

import json
import re
import time
from contextlib import suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from unsql.config.connections import _native_vault
from unsql.config.local_state import read_local_json, write_local_json
from unsql.domain.redaction import is_credential_shaped
from unsql.providers.adapters import OpenAICompatibleAdapter

_ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}\Z")
_MODEL = re.compile(r"[A-Za-z0-9][a-zA-Z0-9_.:/+-]{0,255}\Z")
_REFERENCE = re.compile(r"[a-f0-9]{32}\Z")
MAX_BYTES = 2 * 1024 * 1024
MAX_ENDPOINT = 512
MAX_PORT = 65535
MAX_CATALOG_ROWS = 3000
MAX_CATALOG_CHARS = 200_000
MIN_KEY_LENGTH = 8


class SetupIssue(ValueError):
    """Fixed, displayable advice. Never use a server response as an exception."""


class ProviderOperation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, hide_input_in_errors=True)

    action: Literal["list", "fetch", "save", "use", "remove", "local"]
    alias: str = Field(default="", max_length=40)
    endpoint: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=256)
    api_key: SecretStr = Field(default=SecretStr(""), repr=False, max_length=2048)


def _safe_id(text: str, key: str = "") -> bool:
    return bool(_MODEL.fullmatch(text)) and not (
        is_credential_shaped(text)
        or (key and key in text)
        or text.lower().startswith(("sk-", "nvapi-", "npm_", "ghp_", "github_pat_"))
        or "://" in text
    )


def _base(value: str) -> str:
    value = value.strip().rstrip("/")
    try:
        parts = urlsplit(value)
        local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        valid = (
            value.isascii()
            and value.isprintable()
            and len(value) <= MAX_ENDPOINT
            and (parts.scheme == "https" or (local and parts.scheme == "http"))
            and bool(parts.hostname)
            and (parts.port is None or 1 <= parts.port <= MAX_PORT)
            and not any(c in value for c in "@?#%\\ \t")
            and re.fullmatch(r"[a-zA-Z0-9._:/\[\]-]+", value)
            and all(segment not in {".", ".."} for segment in parts.path.split("/"))
            and not is_credential_shaped(value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise SetupIssue(
            "Enter an HTTPS API base without a login, query or fragment. HTTP is for loopback only."
        )
    if parts.path.endswith(("/models", "/chat/completions")):
        raise SetupIssue("Enter the API root, such as /v1. Omit /models and /chat/completions.")
    return value


def fetch_models(endpoint: str, key: str, *, transport=None) -> list[str]:
    """Fetch a bounded catalog without redirects, proxies or raw error bodies."""
    url = _base(endpoint) + "/models"
    headers = {"Authorization": "Bearer " + key} if key else {}
    deadline = time.monotonic() + 12
    try:
        with httpx.Client(
            timeout=8, transport=transport, follow_redirects=False, trust_env=False
        ) as client:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code in {401, 403}:
                    raise SetupIssue("Access denied. Check the API key and model-list permission.")
                if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
                    raise SetupIssue("Rate limited. Wait before refreshing.")
                if response.status_code == httpx.codes.NOT_FOUND:
                    raise SetupIssue(
                        "No /models endpoint. Check the base URL or enter a model ID manually."
                    )
                if response.status_code != httpx.codes.OK:
                    raise SetupIssue(
                        f"Catalog returned HTTP {response.status_code}. Check the endpoint."
                    )
                buf = bytearray()
                for part in response.iter_bytes():
                    if len(buf) + len(part) > MAX_BYTES:
                        raise SetupIssue("Model list is too large. Enter a model ID manually.")
                    if time.monotonic() > deadline:
                        raise SetupIssue("The catalog took too long. Try again or type a model ID.")
                    buf.extend(part)
        data = json.loads(buf)
        entries = data.get("data") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise SetupIssue("Expected an OpenAI-compatible model list. Enter a model ID manually.")
    except SetupIssue:
        raise
    except (ValueError, RecursionError, UnicodeError):
        raise SetupIssue("Invalid model list. Check the API base and response format.") from None
    except (OSError, httpx.HTTPError):
        raise SetupIssue(
            "Model discovery failed. Check the connection, certificate and URL."
        ) from None
    return _catalog_ids(entries, key)


def _catalog_ids(entries: list, key: str) -> list[str]:
    ids = sorted(
        {
            row["id"]
            for row in entries
            if isinstance(row, dict) and isinstance(row.get("id"), str) and _safe_id(row["id"], key)
        }
    )
    if not ids:
        raise SetupIssue("No usable models were returned. Check access or type the model ID.")
    if len(ids) > MAX_CATALOG_ROWS or sum(map(len, ids)) > MAX_CATALOG_CHARS:
        raise SetupIssue("Catalog exceeds the display limit. Enter a model ID manually.")
    return ids


class ProviderStore:
    """Public metadata is separate from keys. A local metadata edit cannot redirect a stored key."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.path = directory / "tui-providers.json"
        self.selection = directory / "tui-model.json"
        self.service = f"UNSQL providers ({directory.resolve()})"

    def records(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        try:
            profiles = read_local_json(self.path)
            if not isinstance(profiles, dict):
                raise ValueError
            for name, entry in profiles.items():
                if not _ALIAS.fullmatch(name) or not isinstance(entry, dict):
                    raise ValueError
                if set(entry) != {"endpoint", "model", "ref"} or (
                    not all(isinstance(v, str) for v in entry.values())
                    or not _safe_id(entry["model"])
                    or _base(entry["endpoint"]) != entry["endpoint"]
                    or (entry["ref"] and not _REFERENCE.fullmatch(entry["ref"]))
                ):
                    raise ValueError
            return profiles
        except (OSError, ValueError, TypeError, AttributeError):
            raise SetupIssue(
                "Provider settings are unreadable. Check local file permissions."
            ) from None

    def selected(self) -> str:
        try:
            selection = read_local_json(self.selection)
        except (OSError, ValueError):
            return ""
        if not isinstance(selection, dict):
            return ""
        name = selection.get("profile")
        return name if isinstance(name, str) and _ALIAS.fullmatch(name) else ""

    def summary(self) -> dict:
        return {
            "profiles": [
                {
                    "alias": alias,
                    "model": item["model"],
                    "endpoint": item["endpoint"],
                    "protected": bool(item["ref"]),
                }
                for alias, item in sorted(self.records().items())
            ],
            "active": self.selected(),
        }

    def _read(self, record: dict, endpoint: str) -> str:
        if not record["ref"]:
            return ""
        if record["endpoint"] != endpoint:
            raise SetupIssue("Endpoint changed. Enter a new API key or use a new local profile.")
        try:
            item = json.loads(_native_vault().get_password(self.service, record["ref"]))
            if (
                item["endpoint"] != endpoint
                or not isinstance(item["value"], str)
                or not item["value"]
            ):
                raise ValueError
            return item["value"]
        except Exception:
            raise SetupIssue(
                "Unlock your OS credential store or re-enter the key for this address."
            ) from None

    def restore(self) -> OpenAICompatibleAdapter | None:
        alias = self.selected()
        if not alias:
            return None
        try:
            entry = self.records()[alias]
            return self._adapter(
                entry["endpoint"], entry["model"], self._read(entry, entry["endpoint"])
            )
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _adapter(endpoint: str, model: str, key: str) -> OpenAICompatibleAdapter:
        return OpenAICompatibleAdapter(
            provider_name="openai-compatible",
            model_name=model,
            base_url=endpoint,
            api_key=key,
        )

    def _remove(self, records: dict, name: str) -> dict:
        old = records[name]
        active = self.selected() == name
        if old["ref"]:
            try:
                _native_vault().delete_password(self.service, old["ref"])
            except Exception:
                raise SetupIssue("Unlock the OS keychain to delete this credential.") from None
        del records[name]
        write_local_json(self.path, records)
        if active:
            write_local_json(self.selection, "")
        return {"removed": True, "deactivated": active, **self.summary()}

    def operate(self, draft: ProviderOperation) -> tuple[dict, OpenAICompatibleAdapter | None]:
        if draft.action == "list":
            return self.summary(), None
        records = self.records()
        name = draft.alias.strip().lower()
        old = records.get(name)
        if draft.action in {"remove", "use"} and not old:
            raise SetupIssue("That provider profile is unavailable. Refresh the list.")
        if draft.action == "remove":
            return self._remove(records, name), None
        endpoint = _base(old["endpoint"] if draft.action == "use" and old else draft.endpoint)
        if draft.action == "use" and draft.api_key.get_secret_value():
            raise SetupIssue("Edit this profile to replace a credential.")
        key = draft.api_key.get_secret_value()
        if key and len(key) < MIN_KEY_LENGTH:
            raise SetupIssue("A provider key must have at least eight characters.")
        if key and (not key.isascii() or not all("!" <= c <= "~" for c in key)):
            raise SetupIssue(
                "The key contains spaces or control characters. Clear it and paste again."
            )
        if not key and old:
            key = self._read(old, endpoint)
        if key and (key in endpoint or key in name):
            raise SetupIssue("Keep the credential in the masked key field.")
        if not key and urlsplit(endpoint).hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise SetupIssue("Enter an API key for this hosted provider.")
        if draft.action == "fetch":
            return {"models": fetch_models(endpoint, key)}, None
        model = old["model"] if draft.action == "use" and old else draft.model.strip()
        if not _safe_id(model, key):
            raise SetupIssue("Choose a model or enter a printable model ID without credentials.")
        client = self._adapter(endpoint, model, key)
        if draft.action == "local":
            return {"selected": True, "message": "Using this model for this session."}, client
        if not _ALIAS.fullmatch(name) or is_credential_shaped(name) or not _safe_id(name, key):
            raise SetupIssue("Name your profile with 1-40 letters, digits, underscores or hyphens.")
        if draft.action == "save":
            self._save(records, name, endpoint, key, model, bool(draft.api_key.get_secret_value()))
        write_local_json(self.selection, {"profile": name})
        return {"selected": True, "message": "Saved model selection."}, client

    def _save(
        self, records: dict, name: str, endpoint: str, key: str, model: str, rotate: bool
    ) -> None:
        old = records.get(name)
        ref = old["ref"] if old else ""
        if rotate:
            ref = uuid4().hex
            try:
                _native_vault().set_password(
                    self.service, ref, json.dumps({"endpoint": endpoint, "value": key})
                )
            except Exception:
                raise SetupIssue(
                    "OS keychain unavailable. Unlock it or use F4 for this session."
                ) from None
        try:
            records[name] = {"endpoint": endpoint, "model": model, "ref": ref}
            write_local_json(self.path, records)
        except OSError:
            if ref and (not old or ref != old["ref"]):
                with suppress(Exception):
                    _native_vault().delete_password(self.service, ref)
            raise
        if old and old["ref"] and old["ref"] != ref:
            try:
                _native_vault().delete_password(self.service, old["ref"])
            except Exception:
                raise SetupIssue(
                    "Profile updated. Remove the retired credential in your OS keychain."
                ) from None
