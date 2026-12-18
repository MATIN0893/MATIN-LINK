from __future__ import annotations

import base64
import asyncio
import hashlib
import json
import socket
import threading
import time
import urllib.request
from pathlib import Path

import uvicorn

from matin_commander.core.engine import CoreEngine
from matin_commander.relay.app import create_relay_app
from matin_commander.relay.store import RelayStore
from matin_commander.remote.agent import RemoteAgent, pair_with_relay


def _start_server(app, port: int = 0):
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    listener.listen()
    actual_port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=actual_port, log_config=None,
        access_log=False, timeout_graceful_shutdown=1,
    ))
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(sockets=[listener])),
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started
    return server, thread, actual_port


def _stop_server(server, thread) -> None:
    server.should_exit = True
    thread.join(timeout=5)
    assert not thread.is_alive()


def _call_mcp(base_url: str, device_id: str, token: str, message: dict) -> dict:
    request = urllib.request.Request(
        f"{base_url}/mcp/{device_id}",
        data=json.dumps(message).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def test_agent_connects_routes_calls_and_reconnects(engine: CoreEngine, tmp_path: Path) -> None:
    store = RelayStore(tmp_path / "relay.db")
    owner = store.create_account("relay-owner", "correct horse battery")
    pairing_code = store.create_pairing(owner)
    app = create_relay_app(store)
    server, thread, port = _start_server(app)
    base_url = f"http://127.0.0.1:{port}"
    device_id, device_token = pair_with_relay(
        base_url, pairing_code, "Integration device",
    )

    client_id = store.register_client("integration", ["http://localhost/callback"])
    owner_id = store.owner_from_session(store.create_owner_session(owner))
    verifier = "b" * 43
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    store.create_oauth_code("authorization-code", client_id, owner_id,
                            "http://localhost/callback", challenge, "state")
    tokens = store.exchange_oauth_code(
        "authorization-code", client_id, "http://localhost/callback", challenge,
    )
    assert tokens
    access_token = tokens[0]

    agent = RemoteAgent(engine, base_url, device_id, device_token)
    try:
        agent.start()
        deadline = time.monotonic() + 8
        while not agent.get_status()["connected"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert agent.get_status()["connected"]

        listed = _call_mcp(base_url, device_id, access_token, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
        })
        names = {tool["name"] for tool in listed["result"]["tools"]}
        assert "computer_status" in names
        assert "run_powershell" not in names
        assert "write_file" not in names

        called = _call_mcp(base_url, device_id, access_token, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "computer_status", "arguments": {}},
        })
        assert called["result"]["isError"] is False

        _stop_server(server, thread)
        deadline = time.monotonic() + 5
        while agent.get_status()["connected"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not agent.get_status()["connected"]

        server, thread, restarted_port = _start_server(app, port)
        assert restarted_port == port
        deadline = time.monotonic() + 8
        while not agent.get_status()["connected"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert agent.get_status()["connected"]
    finally:
        agent.stop()
        if thread.is_alive():
            _stop_server(server, thread)
