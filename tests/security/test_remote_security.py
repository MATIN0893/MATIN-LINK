from __future__ import annotations

import asyncio
from pathlib import Path
import uuid

import pytest

from matin_commander.remote.agent import RemoteAgent, REMOTE_TERMINAL_TOOLS, REMOTE_WRITE_TOOLS
from matin_commander.remote.security import validate_relay_url, websocket_url


def test_remote_agent_exposes_read_only_tools_by_default(engine) -> None:
    agent = RemoteAgent(
        engine, "https://relay.example.test", str(uuid.uuid4()), "device-credential",
    )
    names = {tool["name"] for tool in agent._advertised_tools()}
    assert names
    assert names.isdisjoint(REMOTE_TERMINAL_TOOLS)
    assert names.isdisjoint(REMOTE_WRITE_TOOLS)
    assert "terminate_process" not in names


def test_remote_terminal_is_opt_in_but_process_termination_stays_blocked(engine) -> None:
    agent = RemoteAgent(
        engine, "https://relay.example.test", str(uuid.uuid4()), "device-credential",
        allow_terminal=True, allow_writes=True,
    )
    names = {tool["name"] for tool in agent._advertised_tools()}
    assert REMOTE_TERMINAL_TOOLS.issubset(names)
    assert REMOTE_WRITE_TOOLS.issubset(names)
    assert "terminate_process" not in names


def test_remote_overwrites_are_refused(engine, tmp_path: Path) -> None:
    existing = tmp_path / "existing.txt"
    existing.write_text("unchanged", encoding="utf-8")
    agent = RemoteAgent(
        engine, "https://relay.example.test", str(uuid.uuid4()), "device-credential",
        allow_writes=True,
    )
    assert agent._is_remote_overwrite(
        "write_file", {"path": str(existing), "overwrite": True},
    )
    assert agent._is_remote_overwrite(
        "copy_file", {"destination": str(existing)},
    )


def test_remote_write_cannot_overwrite_file_created_during_confirmation(
    engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "remote-target.txt"
    agent = RemoteAgent(
        engine, "https://relay.example.test", str(uuid.uuid4()), "device-credential",
        allow_writes=True,
    )
    results = []

    async def capture(payload: dict) -> None:
        results.append(payload["result"])

    def confirm(_operation: str) -> bool:
        destination.write_text("unapproved file", encoding="utf-8")
        return True

    monkeypatch.setattr(agent, "_send", capture)
    engine.security.confirmation = confirm
    asyncio.run(agent._invoke({
        "id": "request", "name": "write_file",
        "arguments": {"path": str(destination), "content": "replacement"},
    }))

    assert results[0]["ok"] is False
    assert destination.read_text(encoding="utf-8") == "unapproved file"
    record = engine.audit.recent(1)[0]
    assert record["allowed"] == 0
    assert record["confirmation"] == "approved"


@pytest.mark.parametrize("confirmation", [None, lambda _operation: False])
def test_remote_write_requires_local_confirmation(
    engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, confirmation
) -> None:
    destination = tmp_path / "remote-target.txt"
    agent = RemoteAgent(
        engine, "https://relay.example.test", str(uuid.uuid4()), "device-credential",
        allow_writes=True,
    )
    results = []

    async def capture(payload: dict) -> None:
        results.append(payload["result"])

    monkeypatch.setattr(agent, "_send", capture)
    engine.security.confirmation = confirmation
    asyncio.run(agent._invoke({
        "id": "request", "name": "write_file",
        "arguments": {"path": str(destination), "content": "replacement"},
    }))

    assert results[0]["ok"] is False
    assert not destination.exists()
    record = engine.audit.recent(1)[0]
    assert record["allowed"] == 0
    assert record["confirmation"] == "denied"


def test_relay_urls_require_tls_except_on_loopback() -> None:
    assert validate_relay_url("http://127.0.0.1:8787") == "http://127.0.0.1:8787"
    assert websocket_url("https://relay.example.test", str(uuid.uuid4())).startswith("wss://")
    with pytest.raises(ValueError, match="HTTPS"):
        validate_relay_url("http://relay.example.test")
    with pytest.raises(ValueError, match="scheme and host"):
        validate_relay_url("https://relay.example.test/api")
