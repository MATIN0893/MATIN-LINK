from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Generator

import pytest

from matin_commander import launcher


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self.payload = json.dumps(payload).encode("utf-8")
        self.status = status

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self, _limit: int) -> bytes:
        return self.payload


@contextmanager
def unlocked_startup() -> Generator[bool, None, None]:
    yield True


def test_banner_has_large_blue_ascii_logo() -> None:
    banner = launcher.render_banner(color=True)

    assert "\033[94m" in banner
    assert "LOCAL AI TOOLS GATEWAY" in banner
    assert len(launcher.render_logo().splitlines()) == 5
    assert all(len(line) > 60 for line in launcher.render_logo().splitlines())


def test_batch_launcher_selects_python_312_and_module_entrypoint() -> None:
    batch = (launcher.WORKSPACE_ROOT / "MATIN-LAUNCHER.bat").read_text(encoding="utf-8")

    assert 'pushd "%~dp0"' in batch
    assert 'set "MATIN_DIR=%CD%"' in batch
    assert "py -3.12" in batch
    assert "python -c" in batch
    assert "-m matin_commander.launcher" in batch
    assert "%LOCALAPPDATA%\\Programs\\MATIN Desktop Commander" in batch
    assert "Local\\MATINDesktopCommanderLauncher" in batch
    assert re.search(r"\b[A-Z]:[\\/]", batch, flags=re.IGNORECASE) is None
    assert "Set-ExecutionPolicy" not in batch


def _copy_source_launcher(relocated: Path) -> Path:
    source_package = relocated / "src" / "matin_commander"
    source_package.parent.mkdir(parents=True)
    shutil.copy2(launcher.WORKSPACE_ROOT / "MATIN-LAUNCHER.bat", relocated)
    shutil.copytree(
        launcher.WORKSPACE_ROOT / "src" / "matin_commander",
        source_package,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    return relocated / "MATIN-LAUNCHER.bat"


def test_batch_launches_from_relocated_folder_with_spaces(tmp_path: Path) -> None:
    relocated = tmp_path / "MATIN Project With Spaces"
    batch = _copy_source_launcher(relocated)

    result = subprocess.run(
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", "call", str(batch)],
        capture_output=True,
        check=False,
        cwd=relocated,
        encoding="utf-8",
        errors="replace",
        input="5\n",
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "Start Desktop Commander" in result.stdout
    assert "MATIN DESKTOP - Goodbye." in result.stdout


def test_powershell_command_launches_from_relocated_folder_with_spaces(
    tmp_path: Path,
) -> None:
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell 5.1 is unavailable")
    relocated = tmp_path / "MATIN PowerShell Folder With Spaces"
    _copy_source_launcher(relocated)
    command = (
        "$launcher = Join-Path (Get-Location) 'MATIN-LAUNCHER.bat'; "
        "if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { exit 2 }; "
        "'5' | & $launcher; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }"
    )

    result = subprocess.run(
        [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        check=False,
        cwd=relocated,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "Start Desktop Commander" in result.stdout
    assert "MATIN DESKTOP - Goodbye." in result.stdout


def test_public_power_shell_docs_keep_launcher_and_mcp_distinct() -> None:
    powershell = (launcher.WORKSPACE_ROOT / "MATIN-POWERSHELL.txt").read_text(encoding="utf-8")
    guide = (launcher.WORKSPACE_ROOT / "MATIN-START-HERE-RU-EN.txt").read_text(encoding="utf-8")

    assert "Join-Path (Get-Location) 'MATIN-LAUNCHER.bat'" in powershell
    assert "python -m matin_commander.mcp_server" in powershell
    assert "not an MCP stdio connection command" in powershell
    assert "35 MATIN MCP" in guide
    assert "ExecutionPolicy" in powershell
    assert re.search(r"\b[A-Z]:[\\/]", powershell, flags=re.IGNORECASE) is None


def test_health_check_reports_loopback_api(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(url: str, timeout: float) -> FakeResponse:
        assert url == "http://127.0.0.1:8765/health"
        assert timeout == 1.25
        return FakeResponse({"status": "ok", "loopback": True, "version": "0.1.0"})

    monkeypatch.setattr(launcher, "urlopen", fake_urlopen)

    status = launcher.check_api_health(timeout=1.25)

    assert status.available is True
    assert status.version == "0.1.0"


def test_mcp_check_uses_local_token_without_disclosing_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "local-test-token-never-print"
    settings_dir = tmp_path / launcher.CONFIG_DIR_NAME
    settings_dir.mkdir()
    (settings_dir / "settings.json").write_text(
        json.dumps({"api_token": token}),
        encoding="utf-8",
    )
    tools = [{"name": f"tool_{index}"} for index in range(launcher.EXPECTED_MCP_TOOLS)]

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        assert isinstance(request, launcher.Request)
        assert request.full_url == launcher.MCP_URL
        assert request.get_header("Authorization") == f"Bearer {token}"
        assert request.get_header("Accept") == "application/json, text/event-stream"
        assert timeout == launcher.REQUEST_TIMEOUT_SECONDS
        return FakeResponse({"result": {"tools": tools}})

    monkeypatch.setattr(launcher, "check_api_health", lambda: launcher.ApiStatus(True, "healthy"))
    monkeypatch.setattr(launcher, "urlopen", fake_urlopen)

    status = launcher.check_mcp_status(tmp_path)

    assert status.available is True
    assert status.tool_count == 35
    assert token not in repr(status)


def test_settings_symlink_cannot_escape_local_appdata(tmp_path: Path) -> None:
    local_appdata = tmp_path / "profile"
    settings_dir = local_appdata / launcher.CONFIG_DIR_NAME
    settings_dir.mkdir(parents=True)
    outside_settings = tmp_path / "outside-settings.json"
    outside_settings.write_text('{"api_token":"not-read"}', encoding="utf-8")
    settings_link = settings_dir / "settings.json"
    try:
        settings_link.symlink_to(outside_settings)
    except OSError:
        pytest.skip("Creating symlinks is not permitted in this Windows environment")

    with pytest.raises(ValueError, match="outside"):
        launcher.settings_file(local_appdata)


def test_open_configuration_opens_only_the_settings_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings_dir = tmp_path / launcher.CONFIG_DIR_NAME
    settings_dir.mkdir()
    opened: list[str] = []
    monkeypatch.setattr(launcher.os, "startfile", opened.append, raising=False)

    success, detail = launcher.open_configuration(tmp_path)

    assert success is True
    assert opened == [str(settings_dir)]
    assert "api_token" not in detail


def test_application_detection_matches_only_desktop_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Process:
        def __init__(self, name: str, command: list[str]) -> None:
            self.info = {"name": name, "cmdline": command}

    process = Process("python.exe", ["python.exe", "-m", "matin_commander"])
    monkeypatch.setattr(launcher.psutil, "process_iter", lambda _attrs: [process])

    assert launcher.application_running() is True

    process.info["cmdline"] = ["python.exe", "-m", "matin_commander.mcp_server"]
    assert launcher.application_running() is False


def test_start_does_not_launch_duplicate_when_api_is_healthy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(launcher, "_startup_mutex", unlocked_startup)
    monkeypatch.setattr(
        launcher,
        "check_api_health",
        lambda **_kwargs: launcher.ApiStatus(True, "healthy"),
    )
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: pytest.fail("A second application must not be started"),
    )

    result = launcher.start_desktop_commander(tmp_path, tmp_path)

    assert result.already_running is True
    assert result.started is False


def test_start_does_not_duplicate_stuck_application_process(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(launcher, "_startup_mutex", unlocked_startup)
    monkeypatch.setattr(launcher, "STARTUP_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(
        launcher,
        "check_api_health",
        lambda **_kwargs: launcher.ApiStatus(False, "offline"),
    )
    monkeypatch.setattr(launcher, "application_running", lambda: True)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_args, **_kwargs: pytest.fail("A running process must not be duplicated"),
    )

    result = launcher.start_desktop_commander(tmp_path, tmp_path)

    assert result.already_running is True
    assert "no duplicate" in result.detail


def test_start_launches_existing_executable_and_waits_for_health(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    executable = tmp_path / launcher.APP_EXE_NAME
    executable.touch()
    health_results = iter((
        launcher.ApiStatus(False, "offline"),
        launcher.ApiStatus(True, "healthy"),
    ))
    launches: list[tuple[list[str], str]] = []

    monkeypatch.setattr(launcher, "_startup_mutex", unlocked_startup)
    monkeypatch.setattr(launcher, "check_api_health", lambda **_kwargs: next(health_results))
    monkeypatch.setattr(launcher, "application_running", lambda: False)
    monkeypatch.setattr(launcher, "find_application_executable", lambda *_args: executable)
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda command, cwd, close_fds: launches.append((command, cwd)),
    )

    result = launcher.start_desktop_commander(tmp_path, tmp_path)

    assert result.started is True
    assert launches == [([str(executable)], str(tmp_path))]


def test_menu_displays_all_requested_actions_and_exits(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(launcher, "_supports_ansi", lambda _stream: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "5")

    assert launcher.run_menu() == 0
    output = capsys.readouterr().out
    for action in (
        "Start Desktop Commander",
        "System Status",
        "MCP Status",
        "Open Configuration",
        "Exit",
    ):
        assert action in output
    assert "\033[94m" in output
