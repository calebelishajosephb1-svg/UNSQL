"""Only known upstream IBM logs may be stripped during assembly."""

from scripts.bundle import remove_driver_diagnostics


def test_diagnostic_cleanup_is_limited_to_driver_payload(tmp_path):
    for path in ("clidriver/db2", "clidriver/db2dump", "unrelated"):
        folder = tmp_path / path
        folder.mkdir(parents=True)
        (folder / "db2diag.log").touch()
        (folder / "LICENSE").touch()
    (tmp_path / "clidriver/db2/other.log").touch()
    remove_driver_diagnostics(tmp_path)
    assert not list((tmp_path / "clidriver").rglob("db2diag.log"))
    assert (tmp_path / "unrelated/db2diag.log").is_file()
    assert (tmp_path / "clidriver/db2/other.log").is_file()
    assert len(list(tmp_path.rglob("LICENSE"))) == 3


def test_strip_db2_sample_logins_keep_the_runtime_and_notices(tmp_path):
    scripts = tmp_path / "clidriver" / "scripts"
    scripts.mkdir(parents=True)
    for name in ("testconnection.bat", "testconnection.sh", "setenv.bat", "NOTICE"):
        (scripts / name).touch()
    remove_driver_diagnostics(tmp_path)
    assert {item.name for item in scripts.iterdir()} == {"NOTICE", "setenv.bat"}
