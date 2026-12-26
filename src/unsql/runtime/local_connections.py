"""Open saved profiles or browse server catalogs through engine adapters."""
from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from unsql.config.connections import (
    _ALIAS,
    _VAULT_SERVICE,
    ENGINES,
    ConnectionDraft,
    ConnectionSetupError,
    _native_vault,
)
from unsql.config.local_state import read_local_json, write_local_json
from unsql.engines.base import EngineAdapter
from unsql.engines.execution import ExecutionLimits


class LocalConnections:
    def __init__(self, directory: Path, open_adapter: Callable[[str], EngineAdapter]) -> None:
        self.directory = directory / "connections"
        self.open_adapter = open_adapter
        self.vault_service = f"{_VAULT_SERVICE} ({directory.resolve()})"

    def profile_factories(self) -> dict[str, Callable[[], EngineAdapter]]:
        names = (path.stem.removeprefix("profile-") for path in self.directory.glob("profile-*.json"))
        return {name: self.factory(name) for name in sorted(names) if _ALIAS.fullmatch(name)}

    def factory(self, alias: str) -> Callable[[], EngineAdapter]:
        def open_saved() -> EngineAdapter:
            try:
                record = read_local_json(self.directory / f"profile-{alias}.json")
                locator = record.get("file")
                if not locator:
                    credential = record.get("credential", "")
                    if not re.fullmatch(r"[0-9a-f]{32}", credential):
                        raise ValueError("Invalid local credential reference")
                    locator = _native_vault().get_password(self.vault_service, credential)
            except Exception:
                raise ConnectionSetupError("Could not open the saved profile or its OS credential.") from None
            if not isinstance(locator, str) or not locator:
                raise ConnectionSetupError("Saved credential is unavailable. Add the connection again.")
            return self.open_adapter(locator)

        return open_saved

    def browse(self, draft: ConnectionDraft) -> list[str]:
        adapter = self.open_adapter(draft.locator(for_catalog=True))
        try:
            result = adapter.execute_unit(
                ENGINES[draft.engine].catalog, read_only=True, timeout_ms=5000,
                raise_on_error=True, limits=ExecutionLimits(max_rows=200, max_cell_bytes=1024),
            )
            return [str(row["database_name"]) for row in result.rows if row.get("database_name")]
        finally:
            adapter.disconnect()

    def connect(self, draft: ConnectionDraft, *, save: bool) -> EngineAdapter:
        locator = draft.locator()
        alias = draft.alias.strip().lower()
        if save and not _ALIAS.fullmatch(alias):
            raise ConnectionSetupError("Use a profile name with 1–40 letters, digits, hyphens or underscores.")
        adapter = self.open_adapter(locator)
        if not save:
            return adapter
        path = self.directory / f"profile-{alias}.json"
        previous = None
        try:
            previous = read_local_json(path).get("credential")
        except (OSError, ValueError, AttributeError):
            pass
        vault = None
        credential = None
        try:
            record = {"engine": draft.engine}
            if ENGINES[draft.engine].port:
                vault = _native_vault()
                credential = uuid4().hex
                vault.set_password(self.vault_service, credential, locator)
                record["credential"] = credential
            else:
                record["file"] = locator
            write_local_json(path, record)
        except Exception:
            adapter.disconnect()
            if vault is not None and credential is not None:
                with suppress(Exception):
                    vault.delete_password(self.vault_service, credential)
            raise ConnectionSetupError(
                "Could not save the profile in the OS credential store or local settings. Use Connect once to continue."
            ) from None
        if isinstance(previous, str) and re.fullmatch(r"[0-9a-f]{32}", previous):
            with suppress(Exception):
                (vault or _native_vault()).delete_password(self.vault_service, previous)
        return adapter
