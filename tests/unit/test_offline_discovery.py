"""Use disposable data files. Discovery is separate from authentication."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from unsql.cli import _create_default_adapter, run_cli
from unsql.config import discovery
from unsql.config.connections import ConnectionDraft, ConnectionSetupError, discover_local
from unsql.engines.mysql import parse_mysql_dsn
from unsql.runtime.local_connections import LocalConnections


def test_inventory_preserves_nonstandard_ports_without_confusing_driver_and_server(monkeypatch):
    monkeypatch.setattr(
        discovery, "_inventory", lambda: ({"postgres": {5439}, "mariadb": {3306}}, {"oracle"})
    )
    monkeypatch.setattr(discovery, "_listens", lambda port: port in {3306, 8123})
    monkeypatch.setattr(discovery, "_driver_status", lambda _engine, _driver: (True, ""))
    actual = {x["engine"]: x for x in discover_local()}
    assert actual["postgres"]["port"] == 5439 and actual["postgres"]["listener"]
    assert actual["mariadb"]["listener"] and not actual["mysql"]["listener"]
    assert actual["oracle"]["server_detected"] and not actual["oracle"]["listener"]
    assert actual["clickhouse"]["listener"] and not actual["clickhouse"]["server_detected"]
    assert actual["sqlite"]["installed"]


def test_odbc_bridge_alone_is_not_a_system_driver(monkeypatch):
    client = Mock()
    client.drivers.return_value = []
    monkeypatch.setattr(discovery.importlib, "import_module", lambda _: client)
    assert not discovery._driver_status("mssql", "pyodbc")[0]
    assert not discovery._driver_status("access", "pyodbc")[0]
    client.drivers.return_value = ["ODBC Driver 18 for SQL Server"]
    assert discovery._driver_status("mssql", "pyodbc")[0]
    assert not discovery._driver_status("access", "pyodbc")[0]


def test_saved_profile_reopens_and_missing_file_cannot_be_recreated(tmp_path: Path, monkeypatch):
    data = tmp_path / "runtime"
    monkeypatch.setenv("UNSQL_DATA_DIR", str(data))
    monkeypatch.delenv("UNSQL_DB", raising=False)
    monkeypatch.delenv("UNSQL_CONNECTION_PROFILES", raising=False)
    file = tmp_path / "inventory.sqlite"
    with sqlite3.connect(file) as database:
        database.execute("CREATE TABLE inventory (item TEXT)")
        database.execute("INSERT INTO inventory VALUES ('quantity probe')")
    database.close()
    local = LocalConnections(data, _create_default_adapter)
    local.connect(
        ConnectionDraft(engine="sqlite", database=str(file), alias="sample"), save=True
    ).disconnect()
    local.remember("sample")

    def launch():
        hello = {
            "schema_version": "1.0",
            "frame_id": "test",
            "type": "hello",
            "client_name": "tui",
            "client_version": "1.0.0",
        }
        result, output, _ = run_cli(
            ["ui-server"], stdin=__import__("io").StringIO(json.dumps(hello) + "\n")
        )
        assert result == 0
        return [json.loads(frame) for frame in output.splitlines()]

    frames = launch()
    assert frames[0]["database_name"] == file.name
    assert frames[-1]["engine"] == "sqlite"
    file.rename(tmp_path / "moved.sqlite")
    with pytest.raises(ConnectionSetupError):
        local.factory("sample")()
    assert launch()[-1]["database_name"] == "(none)"
    assert not file.exists()
    local.remember(None)
    assert not local.startup_alias()


def test_network_secret_in_file_record_cannot_run(tmp_path):
    opening = Mock()
    local = LocalConnections(tmp_path, opening)
    local.directory.mkdir()
    (local.directory / "profile-z.json").write_text(
        json.dumps({"engine": "postgres", "file": "postgres" + "ql://localhost/temporary"})
    )
    with pytest.raises(ConnectionSetupError):
        local.factory("z")()
    opening.assert_not_called()


@pytest.mark.parametrize("driver", ["mysql", "mariadb"])
def test_hosted_mysql_enforces_identity_verification(driver, monkeypatch):

    monkeypatch.setattr("unsql.config.connections._require_driver", lambda *_: None)
    locator = ConnectionDraft(
        engine=driver,
        host="example.invalid",
        user="reader",
        database="demo",
    ).locator()
    assert parse_mysql_dsn(locator).verify_tls
    with pytest.raises(ConnectionSetupError, match="host"):
        ConnectionDraft(
            engine=driver, host="example.invalid?tls=off", user="reader", database="demo"
        ).locator()


def test_postgres_ca_can_only_fill_the_root_cert_property(monkeypatch):

    monkeypatch.setattr("unsql.config.connections._require_driver", lambda *_: None)
    cert = "trusted directory/certificate&sslmode=disable"
    monkeypatch.setenv("PGSSLROOTCERT", cert)
    target = ConnectionDraft(
        engine="postgres",
        host="example.invalid",
        user="reader",
        database="demo",
    ).locator()
    options = parse_qs(urlsplit(target).query)
    assert options["sslmode"] == ["verify-full"]
    assert options["sslrootcert"] == [cert]

@pytest.mark.parametrize(
    ("engine", "names"),
    [
        ("sqlite", ["cool stock.sqlite", "report.DB", "unit.db3"]),
        ("duckdb", ["example.duckdb"]),
        ("access", ["test.accdb", "test.mdb"]),
    ],
)
def test_browse_local_databases_is_explicit_shallow_and_does_not_open_files(
    tmp_path, monkeypatch, engine, names,
):
    monkeypatch.chdir(tmp_path)
    nested = tmp_path / "nested.db"
    nested.mkdir()
    for file in ("cool stock.sqlite", "report.DB", "unit.db3", ".private.db", "example.duckdb",
                 "test.accdb", "test.mdb", "sql.txt", "nested.db/excluded.db"):
        (tmp_path / file).touch()
    open_adapter = Mock()
    local = LocalConnections(tmp_path, open_adapter)
    assert local.browse(ConnectionDraft(engine=engine)) == names
    open_adapter.assert_not_called()


def test_database_catalog_obeys_driver_casing_and_discards_unsafe_names(tmp_path, monkeypatch):
    monkeypatch.setattr("unsql.config.connections._require_driver", Mock())
    adapter = Mock()
    adapter.execute_unit.return_value = Mock(
        status="ok",
        columns=["DATABASE_NAME"],
        rows=[{"DATABASE_NAME": name} for name in ("demo", "sales 2026", "dev\x1b[2J", None)],
    )
    service = LocalConnections(tmp_path, lambda _: adapter)
    assert service.browse(ConnectionDraft(engine="postgres", user="analyst")) == ["demo", "sales 2026"]
    adapter.disconnect.assert_called_once()
