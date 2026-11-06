"""Unit tests for scripts/notify.py (D-52, D-149)."""

from __future__ import annotations

import io
import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

import scripts.notify as notify_mod


def test_clean_strips_control_characters_and_truncates() -> None:
    text = "Hello\x00\x08World\nThis   is   a   test"
    cleaned = notify_mod.clean(text, 20)
    assert "\x00" not in cleaned
    assert "   " not in cleaned
    assert len(cleaned) <= 20
    assert cleaned.endswith("…")


def test_clean_short_text() -> None:
    text = "Simple notification"
    assert notify_mod.clean(text, 50) == "Simple notification"


@patch("scripts.notify._try_os_notifier")
def test_notify_success(mock_try_os: MagicMock, tmp_path: pytest.TempPathFactory) -> None:
    mock_try_os.return_value = ("windows-toast", True, "")
    res = notify_mod.notify("Test Title", "Test Message", level="info")
    assert res["ok"] is True
    assert res["method"] == "windows-toast"
    assert res["title"] == "Test Title"
    assert res["level"] == "info"


@patch("scripts.notify._try_os_notifier")
@patch("scripts.notify._fallback")
def test_notify_failure_falls_back(mock_fallback: MagicMock, mock_try_os: MagicMock) -> None:
    mock_try_os.return_value = ("windows", False, "failed to send")
    mock_fallback.return_value = "terminal-fallback"

    res = notify_mod.notify("Fail Title", "Fail Message", level="warn")
    assert res["ok"] is False
    assert res["method"] == "terminal-fallback"
    mock_fallback.assert_called_once_with("Fail Title", "Fail Message")


def test_fallback_writes_to_stderr() -> None:
    stderr_capture = io.StringIO()
    with patch("sys.stderr", stderr_capture):
        method = notify_mod._fallback("Title", "Msg")
    assert method == "terminal-fallback"
    output = stderr_capture.getvalue()
    assert "\a" in output
    assert "[UNSQL NOTIFY] Title - Msg" in output


@patch("subprocess.run")
def test_run_subprocess_success(mock_sub: MagicMock) -> None:
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.stdout = "OK"
    mock_proc.stderr = ""
    mock_sub.return_value = mock_proc

    ok, detail = notify_mod._run(["cmd.exe", "/c", "echo", "test"])
    assert ok is True
    assert detail == "OK"


@patch("subprocess.run")
def test_run_subprocess_exception_handled(mock_sub: MagicMock) -> None:
    mock_sub.side_effect = subprocess.SubprocessError("Process failed")
    ok, detail = notify_mod._run(["nonexistent_cmd"])
    assert ok is False
    assert "SubprocessError: Process failed" in detail


@patch("scripts.notify.notify")
def test_main_cli_success(mock_notify: MagicMock) -> None:
    mock_notify.return_value = {
        "method": "windows-toast",
        "ok": True,
        "detail": "",
        "title": "Cli Title",
        "level": "info",
    }
    stdout_capture = io.StringIO()
    with patch("sys.stdout", stdout_capture):
        code = notify_mod.main(["--title", "Cli Title", "--message", "Cli Msg", "--level", "info"])
    assert code == 0
    data = json.loads(stdout_capture.getvalue())
    assert data["ok"] is True


@patch("scripts.notify.notify")
def test_main_cli_strict_fails_on_fallback(mock_notify: MagicMock) -> None:
    mock_notify.return_value = {
        "method": "terminal-fallback",
        "ok": False,
        "detail": "Failed",
        "title": "Strict Title",
        "level": "error",
    }
    stdout_capture = io.StringIO()
    with patch("sys.stdout", stdout_capture):
        code = notify_mod.main(
            ["--title", "Strict Title", "--message", "Msg", "--level", "error", "--strict"]
        )
    assert code == 1
