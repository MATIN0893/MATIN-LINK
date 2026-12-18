from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from pathlib import Path
import uuid
from urllib.parse import parse_qs, urlencode

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import matin_commander.relay.broker as broker_module
from matin_commander.relay.app import create_relay_app
from matin_commander.relay.broker import RelayBroker
from matin_commander.relay.store import RelayStore

ACCEPT = "application/json, text/event-stream"


def build_relay(tmp_path: Path):
    store = RelayStore(tmp_path / "relay.db")
    app = create_relay_app(store)
    return store, TestClient(app)


def create_owner(client: TestClient, username: str) -> str:
    response = client.post("/accounts", json={
        "username": username, "password": "correct horse battery",
    })
    assert response.status_code == 200
    return response.json()["access_token"]


def pair_device(client: TestClient, owner_token: str, name: str = "Test device") -> tuple[str, str]:
    pairing = client.post(
        "/api/pairings", headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert pairing.status_code == 200
    response = client.post("/agent/pair", json={
        "pairing_code": pairing.json()["pairing_code"],
        "device_name": name,
    })
    assert response.status_code == 200
    data = response.json()
    return data["device_id"], data["device_token"]


def oauth_token(client: TestClient, username: str) -> tuple[str, str]:
    client.cookies.clear()
    registered = client.post("/register", json={
        "client_name": "Test MCP client",
        "redirect_uris": ["http://127.0.0.1:53682/callback"],
    })
    assert registered.status_code == 200
    client_id = registered.json()["client_id"]
    verifier = "A" * 43
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    state = "test-state"
    params = {
        "response_type": "code", "client_id": client_id,
        "redirect_uri": "http://127.0.0.1:53682/callback",
        "code_challenge": challenge, "code_challenge_method": "S256",
        "state": state,
    }
    initial = client.get("/authorize", params=params)
    assert "Sign in to MATIN Relay" in initial.text
    return_to = "/authorize?" + urlencode(params)
    signed_in = client.post("/oauth/login", data={
        "username": username, "password": "correct horse battery",
        "return_to": return_to,
    }, follow_redirects=False)
    assert signed_in.status_code == 303
    authorize = client.get("/authorize", params=params)
    assert authorize.status_code == 200
    csrf_match = re.search(r"name='csrf' value='([^']+)'", authorize.text)
    assert csrf_match
    approved = client.post("/oauth/approve", data={
        "csrf": csrf_match.group(1), "client_id": client_id,
        "redirect_uri": params["redirect_uri"], "challenge": challenge,
        "state": state, "approve": "yes",
    }, follow_redirects=False)
    assert approved.status_code == 303
    callback = parse_qs(approved.headers["location"].split("?", 1)[1])
    assert callback["state"] == [state]
    exchanged = client.post("/token", data={
        "grant_type": "authorization_code", "client_id": client_id,
        "redirect_uri": params["redirect_uri"], "code": callback["code"][0],
        "code_verifier": verifier,
    })
    assert exchanged.status_code == 200
    return exchanged.json()["access_token"], client_id


def test_pairing_is_one_time_and_devices_are_owner_isolated(tmp_path: Path) -> None:
    store, client = build_relay(tmp_path)
    owner_a = create_owner(client, "alice")
    owner_b = create_owner(client, "bobby")
    device_id, _device_token = pair_device(client, owner_a)

    devices_a = client.get("/api/devices", headers={
        "Authorization": f"Bearer {owner_a}",
    })
    devices_b = client.get("/api/devices", headers={
        "Authorization": f"Bearer {owner_b}",
    })
    assert [item["id"] for item in devices_a.json()["devices"]] == [device_id]
    assert devices_b.json()["devices"] == []

    assert client.delete(
        f"/api/devices/{device_id}",
        headers={"Authorization": f"Bearer {owner_b}"},
    ).status_code == 404

    pairing = client.post(
        "/api/pairings", headers={"Authorization": f"Bearer {owner_a}"},
    ).json()["pairing_code"]
    first = client.post("/agent/pair", json={"pairing_code": pairing})
    second = client.post("/agent/pair", json={"pairing_code": pairing})
    assert first.status_code == 200
    assert second.status_code == 401
    assert store.device_owner(first.json()["device_id"]) == store.owner_from_session(owner_a)


def test_oauth_pkce_and_remote_streamable_http_routes_tools(tmp_path: Path) -> None:
    _store, client = build_relay(tmp_path)
    owner_token = create_owner(client, "charlie")
    create_owner(client, "dana")
    device_id, _device_token = pair_device(client, owner_token)
    access_token, _client_id = oauth_token(client, "charlie")
    other_access_token, _other_client_id = oauth_token(client, "dana")

    assert client.get("/.well-known/oauth-authorization-server").json()[
        "code_challenge_methods_supported"
    ] == ["S256"]
    assert client.get(
        f"/mcp/{device_id}",
        headers={"Authorization": f"Bearer {access_token}"},
    ).status_code == 405
    streamable = client.post(
        f"/mcp/{device_id}",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={"Authorization": f"Bearer {access_token}", "Accept": ACCEPT},
    )
    assert streamable.status_code == 200
    assert streamable.json()["result"]["tools"] == []
    invalid_params = client.post(
        f"/mcp/{device_id}",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": []},
        headers={"Authorization": f"Bearer {access_token}", "Accept": ACCEPT},
    )
    assert invalid_params.status_code == 200
    assert invalid_params.json()["error"]["code"] == -32602
    cross_owner = client.post(
        f"/mcp/{device_id}",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        headers={"Authorization": f"Bearer {other_access_token}", "Accept": ACCEPT},
    )
    assert cross_owner.status_code == 404
    unauthorized = client.post(
        f"/mcp/{device_id}",
        json={"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {}},
        headers={"Accept": ACCEPT},
    )
    assert unauthorized.status_code == 401
    assert "resource_metadata=" in unauthorized.headers["www-authenticate"]
    assert client.get(
        f"/.well-known/oauth-protected-resource/mcp/{device_id}"
    ).json()["resource"].endswith(f"/mcp/{device_id}")
    assert client.post("/revoke", data={"token": access_token}).status_code == 200
    revoked = client.post(
        f"/mcp/{device_id}",
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        headers={"Authorization": f"Bearer {access_token}", "Accept": ACCEPT},
    )
    assert revoked.status_code == 401


def test_agent_websocket_and_remote_mcp_command_routing(tmp_path: Path) -> None:
    store, client = build_relay(tmp_path)
    owner_token = create_owner(client, "dana")
    device_id, device_token = pair_device(client, owner_token)
    access_token, _client_id = oauth_token(client, "dana")
    auth = {"Authorization": f"Bearer {access_token}", "Accept": ACCEPT}

    with client.websocket_connect(
        f"/agent/connect/{device_id}",
        headers={"Authorization": f"Bearer {device_token}"},
    ) as websocket:
        websocket.send_json({
            "type": "hello", "device_id": device_id,
            "tools": [{
                "name": "computer_status",
                "description": "Computer status",
                "inputSchema": {"type": "object", "additionalProperties": True},
            }],
        })
        assert websocket.receive_json()["type"] == "registered"

        listing = client.post(
            f"/mcp/{device_id}",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers=auth,
        )
        assert listing.status_code == 200
        assert listing.json()["result"]["tools"][0]["name"] == "computer_status"

        status = client.get(
            f"/agent/status/{device_id}",
            headers={"Authorization": f"Bearer {device_token}"},
        )
        assert status.json()["connected"] is True


class FakeWebSocket:
    def __init__(self) -> None:
        self.incoming: asyncio.Queue[str | None] = asyncio.Queue()
        self.outgoing: asyncio.Queue[str] = asyncio.Queue()
        self.close_codes: list[int] = []

    async def accept(self) -> None:
        pass

    async def receive_text(self) -> str:
        message = await self.incoming.get()
        if message is None:
            raise WebSocketDisconnect(1000)
        return message

    async def send_text(self, message: str) -> None:
        await self.outgoing.put(message)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.close_codes.append(code)
        await self.incoming.put(None)


def test_broker_forwards_tool_call_and_tracks_active_session(tmp_path: Path) -> None:
    store = RelayStore(tmp_path / "broker.db")
    owner = store.create_account("owner", "correct horse battery")
    device_id, token, paired_owner = store.pair_device(
        store.create_pairing(owner), "Test device",
    )
    assert token and paired_owner == owner

    async def exercise() -> None:
        broker = RelayBroker(store)
        websocket = FakeWebSocket()
        serve = asyncio.create_task(broker.serve(websocket, device_id, owner))
        await websocket.incoming.put(json.dumps({
            "type": "hello", "device_id": device_id,
            "tools": [{
                "name": "computer_status",
                "inputSchema": {"type": "object"},
            }],
        }))
        assert json.loads(await asyncio.wait_for(websocket.outgoing.get(), 1))["type"] == "registered"

        call = asyncio.create_task(
            broker.invoke(device_id, owner, "oauth-client", "computer_status", {})
        )
        invoke = json.loads(await asyncio.wait_for(websocket.outgoing.get(), 1))
        assert invoke["type"] == "invoke"
        active = await broker.status(device_id, owner)
        assert active and active["active_sessions"] == 1
        await websocket.incoming.put(json.dumps({
            "type": "result", "id": invoke["id"],
            "result": {"ok": True, "data": {"online": True}, "error": None},
        }))
        assert await asyncio.wait_for(call, 1) == {
            "ok": True, "data": {"online": True}, "error": None,
        }
        await websocket.incoming.put(None)
        await asyncio.wait_for(serve, 1)

    asyncio.run(exercise())


def test_broker_rejects_oversized_agent_websocket_message(
    tmp_path: Path,
    monkeypatch,
) -> None:
    store = RelayStore(tmp_path / "oversized.db")
    broker = RelayBroker(store)
    websocket = FakeWebSocket()
    monkeypatch.setattr(broker_module, "MAX_AGENT_MESSAGE_BYTES", 8)

    async def exercise() -> None:
        await websocket.incoming.put("123456789")
        await broker.serve(websocket, str(uuid.uuid4()), "owner-id")

    asyncio.run(exercise())

    assert websocket.close_codes == [1009]


def test_relay_requires_https_for_non_loopback_and_rejects_bad_redirect(tmp_path: Path) -> None:
    store = RelayStore(tmp_path / "relay.db")
    try:
        create_relay_app(store, public_url="http://relay.example.com")
    except ValueError as exc:
        assert "HTTPS" in str(exc)
    else:
        raise AssertionError("Non-loopback HTTP relay URL was accepted")

    _store, client = build_relay(tmp_path / "other")
    response = client.post("/register", json={
        "client_name": "bad", "redirect_uris": ["https://attacker.example/"],
    })
    assert response.status_code == 200
    # Registration is valid; authorization must still reject an unregistered redirect.
    denied = client.get("/authorize", params={
        "response_type": "code",
        "client_id": response.json()["client_id"],
        "redirect_uri": "https://evil.example/callback",
        "code_challenge": "A" * 43,
        "code_challenge_method": "S256",
    })
    assert denied.status_code == 400
    insecure_redirect = client.post("/register", json={
        "client_name": "insecure",
        "redirect_uris": ["http://attacker.example/callback"],
    })
    assert insecure_redirect.status_code == 400


def test_oauth_pkce_rejects_wrong_verifier_and_rotates_refresh_token(tmp_path: Path) -> None:
    store, client = build_relay(tmp_path)
    owner_session = create_owner(client, "refresh-user")
    owner_id = store.owner_from_session(owner_session)
    assert owner_id
    registered = client.post("/register", json={
        "client_name": "PKCE client",
        "redirect_uris": ["http://localhost/callback"],
    })
    client_id = registered.json()["client_id"]
    verifier = "C" * 43
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    store.create_oauth_code(
        "one-use-code", client_id, owner_id,
        "http://localhost/callback", challenge, "state",
    )

    bad = client.post("/token", data={
        "grant_type": "authorization_code", "client_id": client_id,
        "redirect_uri": "http://localhost/callback", "code": "one-use-code",
        "code_verifier": "D" * 43,
    })
    assert bad.status_code == 400
    exchanged = client.post("/token", data={
        "grant_type": "authorization_code", "client_id": client_id,
        "redirect_uri": "http://localhost/callback", "code": "one-use-code",
        "code_verifier": verifier,
    })
    assert exchanged.status_code == 200
    old_refresh = exchanged.json()["refresh_token"]

    refreshed = client.post("/token", data={
        "grant_type": "refresh_token", "client_id": client_id,
        "refresh_token": old_refresh,
    })
    assert refreshed.status_code == 200
    reused = client.post("/token", data={
        "grant_type": "refresh_token", "client_id": client_id,
        "refresh_token": old_refresh,
    })
    assert reused.status_code == 400
    assert store.oauth_owner(refreshed.json()["access_token"]) == (owner_id, client_id)


def test_expired_oauth_refresh_token_is_rejected(tmp_path: Path) -> None:
    store = RelayStore(tmp_path / "relay.db")
    owner_id = store.create_account("expiry-test", "a sufficiently long password")
    redirect_uri = "http://127.0.0.1/callback"
    client_id = store.register_client("expiry test", [redirect_uri])
    challenge = "a" * 43
    store.create_oauth_code(
        "expired-code", client_id, owner_id, redirect_uri, challenge, "state",
    )
    tokens = store.exchange_oauth_code(
        "expired-code", client_id, redirect_uri, challenge,
    )
    assert tokens is not None
    refresh_token = tokens[1]
    with store._connect() as connection:
        connection.execute(
            "UPDATE oauth_tokens SET expires_at=0 WHERE refresh_hash=?",
            (store._hash(refresh_token),),
        )

    assert store.refresh_oauth_token(refresh_token, client_id) is None


def test_relay_limits_login_attempts_across_authentication_routes(
    tmp_path: Path,
) -> None:
    store, client = build_relay(tmp_path)

    for _ in range(5):
        response = client.post("/sessions", json={
            "username": "missing-user", "password": "not-a-valid-password",
        })
        assert response.status_code == 401

    for _ in range(3):
        limited = client.post("/oauth/login", data={
            "username": "missing-user",
            "password": "not-a-valid-password",
            "return_to": "/authorize",
        })
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) > 0

    with store._connect() as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM relay_audit "
            "WHERE action='authentication_rate_limited'"
        ).fetchone()[0]
    assert count == 1


def test_relay_rejects_oversized_authentication_payload_before_parsing(
    tmp_path: Path,
) -> None:
    _store, client = build_relay(tmp_path)
    response = client.post(
        "/sessions",
        content=b"x" * (64 * 1024 + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json() == {"detail": "Request body is too large"}


def test_relay_authentication_failures_are_audited_without_credentials(
    tmp_path: Path,
) -> None:
    store, client = build_relay(tmp_path)
    rejected_token = "do-not-store-this-bearer-token"

    response = client.get(
        "/api/devices",
        headers={"Authorization": f"Bearer {rejected_token}"},
    )

    assert response.status_code == 401
    with store._connect() as connection:
        event = connection.execute(
            "SELECT action, detail FROM relay_audit ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert event["action"] == "owner_authentication_failed"
    assert rejected_token not in repr(dict(event))
