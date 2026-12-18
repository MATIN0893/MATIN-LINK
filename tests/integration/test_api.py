from fastapi.testclient import TestClient

from matin_commander.api.app import create_app
from matin_commander.core.engine import CoreEngine
from matin_commander.security.request_limits import RequestBodyLimitMiddleware


def test_api_authorization_and_tools(engine: CoreEngine) -> None:
    client = TestClient(create_app(engine, engine.settings))

    assert client.get("/health").status_code == 200
    assert client.get("/tools").status_code == 401

    response = client.get(
        "/tools",
        headers={"Authorization": "Bearer test-token"},
    )
    assert response.status_code == 200
    assert "computer_status" in response.json()["tools"]
    assert len(response.json()["tools"]) == 35
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404

    invoked = client.post(
        "/tools/computer_status",
        json={"arguments": {}},
        headers={"Authorization": "Bearer test-token"},
    )
    assert invoked.status_code == 200
    assert invoked.json()["ok"] is True


def test_local_streamable_http_transport(engine: CoreEngine) -> None:
    client = TestClient(create_app(engine, engine.settings))
    headers = {
        "Authorization": "Bearer test-token",
        "Accept": "application/json, text/event-stream",
    }

    initialized = client.post(
        "/mcp/streamable",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        headers=headers,
    )
    assert initialized.status_code == 200
    assert initialized.headers["content-type"].startswith("application/json")
    assert initialized.json()["result"]["protocolVersion"] == "2025-11-25"

    tools = client.post(
        "/mcp/streamable",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        headers={**headers, "MCP-Protocol-Version": "2025-11-25"},
    )
    assert tools.status_code == 200
    assert len(tools.json()["result"]["tools"]) == 35
    read_file = next(
        tool for tool in tools.json()["result"]["tools"] if tool["name"] == "read_file"
    )
    assert read_file["inputSchema"]["properties"]["path"]["type"] == "string"
    assert read_file["inputSchema"]["required"] == ["path"]

    notification = client.post(
        "/mcp/streamable",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={**headers, "MCP-Protocol-Version": "2025-11-25"},
    )
    assert notification.status_code == 202
    assert notification.content == b""
    get_headers = {
        "Authorization": "Bearer test-token",
        "Origin": "http://testserver",
    }
    get_response = client.get("/mcp/streamable", headers=get_headers)
    assert get_response.status_code == 405
    assert get_response.headers["allow"] == "POST"


def test_streamable_http_tools_call_computer_and_file_operations(
    engine: CoreEngine,
    tmp_path,
) -> None:
    client = TestClient(create_app(engine, engine.settings))
    headers = {
        "Authorization": "Bearer test-token",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-11-25",
    }
    file = tmp_path / "streamable-read.txt"
    file.write_text("Streamable MCP read", encoding="utf-8")

    calls = (
        ("computer_status", {}),
        ("list_files", {"path": str(tmp_path)}),
        ("read_file", {"path": str(file)}),
    )
    for request_id, (name, arguments) in enumerate(calls, start=1):
        response = client.post(
            "/mcp/streamable",
            json={
                "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json()["result"]["isError"] is False
        text = response.json()["result"]["content"][0]["text"]
        if name == "list_files":
            assert "streamable-read.txt" in text
        elif name == "read_file":
            assert "Streamable MCP read" in text


def test_local_api_rejects_oversized_request_body(engine: CoreEngine) -> None:
    app = create_app(engine, engine.settings)
    limits = next(
        item for item in app.user_middleware
        if item.cls is RequestBodyLimitMiddleware
    )
    limits.kwargs["max_body_bytes"] = 8
    client = TestClient(app)

    response = client.post(
        "/mcp/streamable",
        content=b"x" * 9,
        headers={
            "Authorization": "Bearer test-token",
            "Accept": "application/json, text/event-stream",
        },
    )

    assert response.status_code == 413


def test_streamable_http_authentication_is_required_for_every_method(
    engine: CoreEngine,
) -> None:
    client = TestClient(create_app(engine, engine.settings))
    payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    assert client.post("/mcp/streamable", json=payload, headers=headers).status_code == 401
    assert client.post(
        "/mcp/streamable",
        json=payload,
        headers={**headers, "Authorization": "Bearer wrong-token"},
    ).status_code == 401
    assert client.get("/mcp/streamable").status_code == 401
    assert client.get(
        "/mcp/streamable",
        headers={"Authorization": "Bearer wrong-token"},
    ).status_code == 401
    assert client.post(
        "/mcp/streamable",
        json=payload,
        headers={**headers, "Authorization": "Bearer test-token"},
    ).status_code == 200


def test_streamable_http_validates_origin_and_supports_https_proxy_origin(
    engine: CoreEngine,
) -> None:
    engine.settings.mcp_allowed_origins = ["https://chatgpt.com"]
    client = TestClient(create_app(engine, engine.settings))
    headers = {
        "Authorization": "Bearer test-token",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    payload = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25"},
    }

    denied = client.post(
        "/mcp/streamable",
        json=payload,
        headers={**headers, "Origin": "https://attacker.example"},
    )
    assert denied.status_code == 403
    origin_audit = engine.audit.recent(1)[0]
    assert origin_audit["tool"] == "mcp_origin_validation"
    assert origin_audit["action"] == "authentication"
    assert "attacker.example" not in repr(origin_audit)

    proxied = client.post(
        "/mcp/streamable",
        json=payload,
        headers={**headers, "Origin": "https://chatgpt.com"},
    )
    assert proxied.status_code == 200
    assert proxied.json()["result"]["protocolVersion"] == "2025-11-25"

    legacy = client.post(
        "/mcp/streamable",
        json={
            "jsonrpc": "2.0", "id": 2, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        },
        headers=headers,
    )
    assert legacy.status_code == 200
    assert legacy.json()["result"]["protocolVersion"] == "2025-03-26"

    intermediate = client.post(
        "/mcp/streamable",
        json={
            "jsonrpc": "2.0", "id": 3, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        },
        headers=headers,
    )
    assert intermediate.status_code == 200
    assert intermediate.json()["result"]["protocolVersion"] == "2025-06-18"


def test_streamable_http_enforces_mcp_media_types_and_single_messages(
    engine: CoreEngine,
) -> None:
    client = TestClient(create_app(engine, engine.settings))
    headers = {
        "Authorization": "Bearer test-token",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}

    missing_content_type = client.post(
        "/mcp/streamable", content='{"jsonrpc":"2.0"}',
        headers={key: value for key, value in headers.items()
                 if key != "Content-Type"},
    )
    assert missing_content_type.status_code == 415

    missing_accept_type = client.post(
        "/mcp/streamable",
        json=payload,
        headers={**headers, "Accept": "application/json, text/event-stream;q=0"},
    )
    assert missing_accept_type.status_code == 406

    unsupported_version = client.post(
        "/mcp/streamable",
        json=payload,
        headers={**headers, "MCP-Protocol-Version": "2099-01-01"},
    )
    assert unsupported_version.status_code == 400

    batch = client.post("/mcp/streamable", json=[payload], headers=headers)
    assert batch.status_code == 400

    invalid_jsonrpc = client.post(
        "/mcp/streamable",
        json={"id": 4, "method": "tools/list", "params": {}},
        headers=headers,
    )
    assert invalid_jsonrpc.status_code == 400
    assert invalid_jsonrpc.json()["error"]["code"] == -32600

    response_message = client.post(
        "/mcp/streamable",
        json={"jsonrpc": "2.0", "id": 9, "result": {}},
        headers=headers,
    )
    assert response_message.status_code == 202
    assert response_message.content == b""


def test_streamable_http_tool_call_cannot_enable_unisolated_execution(
    engine: CoreEngine,
    monkeypatch,
) -> None:
    requested_operations: list[str] = []

    def reject_command(operation: str) -> bool:
        requested_operations.append(operation)
        return False

    engine.security.confirmation = reject_command
    invoked: list[bool] = []
    monkeypatch.setattr(
        engine, "_run",
        lambda *_args, **_kwargs: invoked.append(True),
    )
    client = TestClient(create_app(engine, engine.settings))
    response = client.post(
        "/mcp/streamable",
        json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "run_command",
                "arguments": {"executable": "python", "arguments": ["-c", "pass"]},
            },
        },
        headers={
            "Authorization": "Bearer test-token",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-11-25",
        },
    )

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["isError"] is True
    assert "disabled" in result["content"][0]["text"]
    assert requested_operations == []
    assert invoked == []
    audit = engine.audit.recent(1)[0]
    assert audit["action"] == "execution"
    assert audit["allowed"] == 0
    assert audit["confirmation"] == "not_requested"
    assert "pass" not in repr(audit)


def test_streamable_http_errors_do_not_echo_bearer_tokens(engine: CoreEngine) -> None:
    secret = "matin-private-token-value"
    engine.settings.api_token = secret
    client = TestClient(create_app(engine, engine.settings))
    response = client.post(
        "/mcp/streamable",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        headers={
            "Authorization": f"Bearer {secret}-wrong",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 401
    assert secret not in response.text
    assert f"{secret}-wrong" not in response.text
    audit = engine.audit.recent(1)[0]
    assert audit["action"] == "authentication"
    assert audit["result"] == "denied"
    assert secret not in repr(audit)
    assert f"{secret}-wrong" not in repr(audit)


def test_rest_file_changes_fail_closed_without_gui_confirmation(
    engine: CoreEngine,
    tmp_path,
) -> None:
    engine.security.confirmation = None
    destination = tmp_path / "api-created.txt"
    client = TestClient(create_app(engine, engine.settings))

    response = client.post(
        "/tools/write_file",
        headers={"Authorization": "Bearer test-token"},
        json={"arguments": {"path": str(destination), "content": "not written"}},
    )

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert not destination.exists()
    audit = engine.audit.recent(1)[0]
    assert audit["confirmation"] == "denied"
    assert audit["action"] == "write"
    assert "not written" not in repr(audit)
