from __future__ import annotations

import json
import sys
from typing import Any

from matin_commander.config import Settings
from matin_commander.core.engine import CoreEngine
from matin_commander.core.schema import tool_input_schema
from matin_commander.security.manager import SecurityManager
from matin_commander.security.request_limits import MAX_MCP_MESSAGE_BYTES
from matin_commander.storage.audit import AuditStore

SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")


def build_engine() -> CoreEngine:
    settings = Settings()
    settings.allowed_roots = [settings.data_dir, __import__("pathlib").Path.cwd()]
    security = SecurityManager(settings.allowed_roots)
    audit = AuditStore(settings.database_path)
    return CoreEngine(settings, security, audit)


def jsonrpc_response(request_id: Any, result: dict | None = None,
                     error: dict | None = None) -> dict:
    response: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
    if error is not None:
        response["error"] = error
    else:
        response["result"] = result or {}
    return response


def handle_message(engine: CoreEngine, message: dict) -> dict | None:
    if message.get("jsonrpc") != "2.0":
        return jsonrpc_response(message.get("id"), error={
            "code": -32600, "message": "Invalid Request"
        })
    request_id = message.get("id")
    method = message.get("method")
    has_id = "id" in message

    if not isinstance(method, str):
        return jsonrpc_response(request_id, error={
            "code": -32600, "message": "Invalid Request"
        })
    params = message.get("params", {})
    if not isinstance(params, dict):
        return jsonrpc_response(request_id, error={
            "code": -32602, "message": "Invalid params"
        })
    if not has_id:
        return None
    if request_id is None or isinstance(request_id, (dict, list, bool)):
        return jsonrpc_response(None, error={
            "code": -32600, "message": "Invalid Request"
        })

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        protocol_version = (
            requested_version if requested_version in SUPPORTED_PROTOCOL_VERSIONS
            else SUPPORTED_PROTOCOL_VERSIONS[0]
        )
        return jsonrpc_response(request_id, {
            "protocolVersion": protocol_version,
            "serverInfo": {"name": "matin-desktop-commander", "version": "0.1.0"},
            "capabilities": {"tools": {"listChanged": False}},
        })
    if method == "tools/list":
        tools = [{"name": name, "description": f"MATIN Core tool: {name}",
                  "inputSchema": tool_input_schema(function)}
                 for name, function in sorted(engine.tools.items())]
        return jsonrpc_response(request_id, {"tools": tools})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return jsonrpc_response(request_id, error={
                "code": -32602, "message": "Invalid params"
            })
        result = engine.invoke(name, arguments)
        return jsonrpc_response(request_id, {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "isError": not result["ok"],
        })
    return jsonrpc_response(request_id, error={
        "code": -32601, "message": f"Method not found: {method}"
    })


def handle_streamable_message(engine: CoreEngine, message: dict) -> dict | None:
    return handle_message(engine, message)


def main() -> None:
    engine = build_engine()
    while True:
        raw_line = sys.stdin.buffer.readline(MAX_MCP_MESSAGE_BYTES + 1)
        if not raw_line:
            break
        if len(raw_line) > MAX_MCP_MESSAGE_BYTES:
            response = jsonrpc_response(None, error={
                "code": -32700, "message": "Request line exceeds size limit"
            })
            sys.stdout.buffer.write(
                (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
            )
            sys.stdout.buffer.flush()
            return
        try:
            line = raw_line.decode("utf-8").strip()
            if not line:
                continue
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError("MCP message must be an object")
            response = handle_message(engine, message)
        except Exception as exc:
            response = jsonrpc_response(None, error={
                "code": -32700, "message": str(exc)
            })
        if response is None:
            continue
        sys.stdout.buffer.write(
            (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
        )
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
