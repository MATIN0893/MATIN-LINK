from __future__ import annotations

from pathlib import Path

import pytest

from matin_commander.remote import tunnel


def test_validate_endpoint_requires_https_off_loopback() -> None:
    assert tunnel._validate_endpoint(
        "http://127.0.0.1:8765/mcp/streamable"
    ) == "http://127.0.0.1:8765/mcp/streamable"
    assert tunnel._validate_endpoint(
        "https://mcp.example.test/mcp/streamable"
    ) == "https://mcp.example.test/mcp/streamable"
    with pytest.raises(ValueError, match="HTTPS"):
        tunnel._validate_endpoint("http://mcp.example.test/mcp/streamable")
    with pytest.raises(ValueError, match="/mcp/streamable"):
        tunnel._validate_endpoint("https://mcp.example.test/mcp")


def test_check_endpoint_verifies_auth_and_complete_mcp_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, dict, str | None]] = []
    tool_items = [{"name": f"tool_{number}"} for number in range(35)]

    def fake_request(endpoint: str, token: str, message: dict, *, protocol_version=None):
        assert endpoint == "https://mcp.example.test/mcp/streamable"
        seen.append((token, message, protocol_version))
        if message.get("id") == 0:
            return 401, None, "application/json"
        if message["method"] == "initialize":
            return 200, {"result": {"protocolVersion": "2025-11-25"}}, "application/json"
        if message["method"] == "notifications/initialized":
            return 202, None, ""
        if message["method"] == "tools/list":
            return 200, {"result": {"tools": tool_items}}, "application/json"
        return 200, {"result": {"isError": False}}, "application/json"

    monkeypatch.setattr(tunnel, "_request", fake_request)

    assert tunnel.check_endpoint(
        "https://mcp.example.test/mcp/streamable", "secret-token"
    ) == 35
    assert len(seen) == 5
    assert seen[0][0] != "secret-token"
    assert all(call[0] == "secret-token" for call in seen[1:])
    assert seen[2][2] == "2025-11-25"
    assert seen[3][1]["method"] == "tools/list"
    assert seen[4][1]["params"]["name"] == "computer_status"


def test_check_endpoint_fails_if_invalid_token_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def accept_any_token(endpoint, token, message, *, protocol_version=None):
        assert endpoint == "http://127.0.0.1:8765/mcp/streamable"
        assert token
        assert message["method"] == "initialize"
        return (
            200, {"result": {"protocolVersion": "2025-11-25"}}, "application/json"
        )

    monkeypatch.setattr(
        tunnel, "_request",
        accept_any_token,
    )

    with pytest.raises(RuntimeError, match="invalid Bearer token"):
        tunnel.check_endpoint(
            "http://127.0.0.1:8765/mcp/streamable", "secret-token"
        )


def test_tunnel_check_can_use_protected_local_token_without_printing_it(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    token = "protected-test-token"
    monkeypatch.setattr(tunnel, "read_local_api_token", lambda: token)
    monkeypatch.setattr(
        tunnel, "check_endpoint", lambda _endpoint, supplied: (
            35 if supplied == token else 0
        )
    )

    assert tunnel.main(["check", "--use-local-token"]) == 0
    assert token not in capsys.readouterr().out


def test_tunnel_process_start_status_and_stop_are_scoped_to_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = str(tmp_path / "cloudflared.exe")

    class ManagedProcess:
        running = True

        def exe(self) -> str:
            return executable

        def cmdline(self) -> list[str]:
            return [
                executable, "tunnel", "--url",
                "http://127.0.0.1:8765", "--no-autoupdate",
            ]

        def create_time(self) -> float:
            return 1234.5

        def is_running(self) -> bool:
            return self.running

        @property
        def pid(self) -> int:
            return 4321

        def terminate(self) -> None:
            self.running = False

        def wait(self, timeout: float) -> int:
            assert timeout == 5
            return 0

        def kill(self) -> None:
            self.running = False

    managed = ManagedProcess()

    class SpawnedProcess:
        pid = managed.pid
        returncode = None

        def poll(self):
            return None

    launched: list[tuple[list[str], dict]] = []

    def fake_popen(command: list[str], **kwargs):
        launched.append((command, kwargs))
        return SpawnedProcess()

    monkeypatch.setattr(tunnel.shutil, "which", lambda _name: executable)
    monkeypatch.setattr(tunnel.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(tunnel.psutil, "Process", lambda _pid: managed)
    monkeypatch.setattr(tunnel.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        tunnel, "_find_tunnel_url",
        lambda _path, _root, _offset: None,
    )

    started = tunnel.start_tunnel(tmp_path)
    assert started["pid"] == managed.pid
    command, options = launched[0]
    assert command[3] == "http://127.0.0.1:8765"
    assert options["shell"] is False
    assert options["stdin"] == tunnel.subprocess.DEVNULL
    assert tunnel.tunnel_status(tmp_path)["running"] is True
    assert tunnel.stop_tunnel(tmp_path) is True
    assert tunnel.tunnel_status(tmp_path)["running"] is False
    assert (tmp_path / tunnel.STATE_RELATIVE_PATH / "state.json").exists()
