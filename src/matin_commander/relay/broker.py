from __future__ import annotations

import asyncio
import json
import math
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from starlette.websockets import WebSocket, WebSocketDisconnect

from matin_commander.relay.store import RelayStore

TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
MAX_AGENT_MESSAGE_BYTES = 32 * 1024 * 1024
MAX_CALL_TIMEOUT_SECONDS = 300


@dataclass
class DeviceConnection:
    device_id: str
    owner_id: str
    websocket: WebSocket
    tools: list[dict]
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: dict[str, asyncio.Future] = field(default_factory=dict)
    active_sessions: int = 0
    clients: dict[str, float] = field(default_factory=dict)


class RelayBroker:
    def __init__(self, store: RelayStore, *, call_timeout: float = 60) -> None:
        if (
            not isinstance(call_timeout, (int, float))
            or isinstance(call_timeout, bool)
            or not math.isfinite(call_timeout)
            or call_timeout <= 0
        ):
            raise ValueError("call_timeout must be a positive finite number")
        self.store = store
        self.call_timeout = min(float(call_timeout), MAX_CALL_TIMEOUT_SECONDS)
        self._connections: dict[str, DeviceConnection] = {}
        self._lock = asyncio.Lock()

    async def serve(self, websocket: WebSocket, device_id: str, owner_id: str) -> None:
        await websocket.accept()
        connection: DeviceConnection | None = None
        try:
            hello_text = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            if len(hello_text.encode("utf-8")) > MAX_AGENT_MESSAGE_BYTES:
                await websocket.close(code=1009, reason="Message too large")
                return
            hello = json.loads(hello_text)
            if (
                not isinstance(hello, dict)
                or hello.get("type") != "hello"
                or hello.get("device_id") != device_id
            ):
                await websocket.close(code=4400, reason="Invalid agent handshake")
                return
            tools = self._validate_tools(hello.get("tools"))
            connection = DeviceConnection(device_id, owner_id, websocket, tools)
            async with self._lock:
                previous = self._connections.get(device_id)
                self._connections[device_id] = connection
                self.store.update_device(device_id, tools)
            self.store.record_audit("device_connected", owner_id, device_id)
            if previous:
                await previous.websocket.close(code=4001, reason="Agent reconnected")
            await self._send(connection, {"type": "registered"})
            while True:
                message = await asyncio.wait_for(websocket.receive_text(), timeout=45)
                if len(message.encode("utf-8")) > MAX_AGENT_MESSAGE_BYTES:
                    await websocket.close(code=1009, reason="Message too large")
                    return
                payload = json.loads(message)
                if not isinstance(payload, dict):
                    raise ValueError("Invalid agent message")
                await self._handle_agent_message(connection, payload)
        except WebSocketDisconnect:
            pass
        except (asyncio.TimeoutError, json.JSONDecodeError, ValueError):
            try:
                await websocket.close(code=4400, reason="Invalid or inactive agent")
            except RuntimeError:
                pass
        finally:
            if connection:
                async with self._lock:
                    if self._connections.get(device_id) is connection:
                        self._connections.pop(device_id, None)
                        self.store.touch_device(device_id)
                        self.store.record_audit(
                            "device_disconnected", owner_id, device_id,
                        )
                for future in connection.pending.values():
                    if not future.done():
                        future.set_exception(ConnectionError("Device disconnected"))

    @staticmethod
    def _validate_tools(value: Any) -> list[dict]:
        if not isinstance(value, list) or len(value) > 128:
            raise ValueError("Invalid tool catalogue")
        tools = []
        seen: set[str] = set()
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("Invalid tool metadata")
            name, schema = item.get("name"), item.get("inputSchema")
            if not isinstance(name, str) or not TOOL_NAME.fullmatch(name) or name in seen:
                raise ValueError("Invalid tool name")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ValueError("Invalid tool input schema")
            seen.add(name)
            tools.append({
                "name": name,
                "description": str(item.get("description", ""))[:1000],
                "inputSchema": schema,
            })
        return tools

    async def _send(self, connection: DeviceConnection, message: dict) -> None:
        async with connection.send_lock:
            await connection.websocket.send_text(json.dumps(message, ensure_ascii=False))

    async def _handle_agent_message(self, connection: DeviceConnection, message: dict) -> None:
        self.store.touch_device(connection.device_id)
        if message.get("type") == "heartbeat":
            now = time.time()
            connection.clients = {
                client_id: seen for client_id, seen in connection.clients.items()
                if now - seen < 300
            }
            await self._send(connection, {
                "type": "status",
                "connected_ai_clients": len(connection.clients),
                "active_sessions": connection.active_sessions,
            })
        elif message.get("type") == "result":
            request_id = message.get("id")
            if not isinstance(request_id, str):
                raise ValueError("Invalid agent result id")
            future = connection.pending.get(request_id)
            if future and not future.done():
                future.set_result(message.get("result"))
        else:
            raise ValueError("Unknown agent message")

    async def is_connected(self, device_id: str) -> bool:
        async with self._lock:
            return device_id in self._connections

    async def tool_catalogue(self, device_id: str, owner_id: str) -> list[dict] | None:
        async with self._lock:
            connection = self._connections.get(device_id)
            if connection is None or connection.owner_id != owner_id:
                return None
            return list(connection.tools)

    async def invoke(
        self, device_id: str, owner_id: str, client_id: str,
        name: str, arguments: dict,
    ) -> dict:
        async with self._lock:
            connection = self._connections.get(device_id)
            if connection is None or connection.owner_id != owner_id:
                raise ConnectionError("Device is offline or unavailable")
            if name not in {tool["name"] for tool in connection.tools}:
                raise ValueError("Tool is not advertised by this device")
            request_id = str(uuid.uuid4())
            future = asyncio.get_running_loop().create_future()
            connection.pending[request_id] = future
            connection.active_sessions += 1
            connection.clients[client_id] = time.time()
        try:
            await self._send(connection, {
                "type": "invoke", "id": request_id,
                "name": name, "arguments": arguments,
            })
            result = await asyncio.wait_for(future, timeout=self.call_timeout)
            if not isinstance(result, dict):
                raise ValueError("Agent returned an invalid tool result")
            self.store.record_audit(
                "remote_tool_succeeded" if result.get("ok") else "remote_tool_failed",
                owner_id, device_id, name,
            )
            return result
        finally:
            async with self._lock:
                connection.pending.pop(request_id, None)
                connection.active_sessions = max(0, connection.active_sessions - 1)

    async def status(self, device_id: str, owner_id: str) -> dict | None:
        async with self._lock:
            connection = self._connections.get(device_id)
            if connection is None or connection.owner_id != owner_id:
                return None
            now = time.time()
            connection.clients = {
                client_id: seen for client_id, seen in connection.clients.items()
                if now - seen < 300
            }
            return {
                "connected": True,
                "connected_ai_clients": len(connection.clients),
                "active_sessions": connection.active_sessions,
                "tools": len(connection.tools),
            }

    async def disconnect(self, device_id: str) -> None:
        async with self._lock:
            connection = self._connections.pop(device_id, None)
        if connection:
            await connection.websocket.close(code=4000, reason="Device revoked")
