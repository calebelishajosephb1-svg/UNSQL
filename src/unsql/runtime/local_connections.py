"""Open saved profiles or browse server catalogs through engine adapters."""
from __future__ import annotations

import os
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


_FILE_TYPES = {
    "sqlite": {".sqlite", ".sqlite3", ".db", ".db3"},
    "duckdb": {".duckdb", ".ddb"},
    "access": {".accdb", ".mdb"},
}
_CATALOG_LIMIT = 200


def _database_files(engine: str) -> list[str]:
    """Only enumerate names on explicit request. No traversal, file reads or auto-open."""
    found: list[str] = []
    try:
        with os.scandir() as folder:
            for item in folder:
                name = item.name
                if (
                    name.startswith((".", "~"))
                    or not name.isprintable()
                    or name != name.strip()
                    or Path(name).suffix.casefold() not in _FILE_TYPES[engine]
                    or not item.is_file(follow_symlinks=False)
                ):
                    continue
                found.append(name)
                if len(found) == _CATALOG_LIMIT:
                    break
    except OSError:
        raise ConnectionSetupError("Cannot read this folder. Enter a file path directly.") from None
    return sorted(found, key=str.casefold)


class LocalConnections:
    def __init__(self, directory: Path, open_adapter: Callable[[str], EngineAdapter]) -> None:
        self.directory = directory / "connections"
        self.open_adapter = open_adapter
        self.vault_service = f"{_VAULT_SERVICE} ({directory.resolve()})"

    def remember(self, alias: str | None) -> None:
        """Store an alias, never a credential or URL. Session-only connections opt out."""
        if alias and not _ALIAS.fullmatch(alias):
            raise ConnectionSetupError("Choose a valid saved database profile.")
        write_local_json(self.directory / "startup.json", alias or "")

    def startup_alias(self) -> str:
        try:
            alias = read_local_json(self.directory / "startup.json")
        except (OSError, ValueError):
            return ""
        return alias if isinstance(alias, str) and _ALIAS.fullmatch(alias) else ""

    def profile_factories(self) -> dict[str, Callable[[], EngineAdapter]]:
        names = (path.stem.removeprefix("profile-") for path in self.directory.glob("profile-*.json"))
        return {name: self.factory(name) for name in sorted(names) if _ALIAS.fullmatch(name)}

    def factory(self, alias: str) -> Callable[[], EngineAdapter]:
        def open_saved() -> EngineAdapter:
            try:
                record = read_local_json(self.directory / f"profile-{alias}.json")
                locator = record.get("file")
                if locator:
                    engine = record["engine"]
                    if engine not in {"sqlite", "duckdb", "access"}:
                        raise ValueError("Invalid file profile")
                    if locator == ":memory:" and engine == "sqlite":
                        return self.open_adapter(locator)
                    if not locator.startswith(engine + "://"):
                        raise ValueError("Invalid file profile type")
                    candidate = locator.partition("://")[2]
                    if candidate != ":memory:" and not Path(candidate).is_file():
                        raise ConnectionSetupError("Saved database moved. Reopen its file with /connect.")
                else:
                    credential = record.get("credential", "")
                    if not re.fullmatch(r"[0-9a-f]{32}", credential):
                        raise ValueError("Invalid local credential reference")
                    locator = _native_vault().get_password(self.vault_service, credential)
            except ConnectionSetupError:
                raise
            except Exception:
                raise ConnectionSetupError("Could not open the saved profile or its OS credential.") from None
            if not isinstance(locator, str) or not locator:
                raise ConnectionSetupError("Saved credential is unavailable. Add the connection again.")
            return self.open_adapter(locator)

        return open_saved

    def browse(self, draft: ConnectionDraft) -> list[str]:
        if draft.engine in _FILE_TYPES:
            return _database_files(draft.engine)
        adapter = self.open_adapter(draft.locator(for_catalog=True))
        try:
            result = adapter.execute_unit(
                ENGINES[draft.engine].catalog, read_only=True, timeout_ms=5000,
                raise_on_error=True, limits=ExecutionLimits(max_rows=200, max_cell_bytes=1024),
            )
            # Some native drivers uppercase unquoted labels. The catalog has
            # one known column, so use its position rather than guessing case.
            if result.status != "ok" or len(result.columns) != 1:
                raise ConnectionSetupError("Catalog unavailable. Enter the database name directly.")
            label = result.columns[0]
            names: list[str] = []
            for row in result.rows:
                name = row.get(label)
                if isinstance(name, str) and name and name.isprintable() and name == name.strip():
                    names.append(name)
            return names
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
