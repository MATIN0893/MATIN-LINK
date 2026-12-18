from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable

from websockets.asyncio.client import connect

from matin_commander.core.engine import CoreEngine
from matin_commander.core.schema import tool_input_schema
from matin_commander.remote.security import validate_relay_url, websocket_url
from matin_commander.relay.broker import MAX_AGENT_MESSAGE_BYTES

logger = logging.getLogger(__name__)

REMOTE_TERMINAL_TOOLS = {
    "run_powershell", "run_cmd", "run_python", "run_command",
    "run_pytest", "run_python_tests", "run_project_tests",
}
REMOTE_WRITE_TOOLS = {
    "write_file", "create_directory", "copy_file", "move_file", "create_project",
}


def pair_with_relay(relay_url: str, pairing_code: str, device_name: str) -> tuple[str, str]:
    base = validate_relay_url(relay_url)
    body = json.dumps({
        "pairing_code": pairing_code.strip(),
        "device_name": device_name.strip() or "MATIN Desktop Commander",
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{base}/agent/pair", data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.loads(response.read(64 * 1024))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError("Could not pair with MATIN Relay") from exc
    device_id, token = data.get("device_id"), data.get("device_token")
    if not isinstance(device_id, str) or not isinstance(token, str):
        raise RuntimeError("Relay returned an invalid pairing response")
    return device_id, token


class RemoteAgent:
    def __init__(
        self,
        engine: CoreEngine,
        relay_url: str,
        device_id: str,
        device_token: str,
        *,
        allow_terminal: bool = False,
        allow_writes: bool = False,
        on_state: Callable[[dict], None] | None = None,
    ) -> None:
        self.engine = engine
        self.relay_url = validate_relay_url(relay_url)
        self.device_id = str(uuid.UUID(device_id))
        self.device_token = device_token
        self.allow_terminal = allow_terminal
        self.allow_writes = allow_writes
        self.on_state = on_state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._socket = None
        self._socket_lock: asyncio.Lock | None = None
        self._status_lock = threading.Lock()
        self.status = {
            "connected": False, "device_id": self.device_id,
            "connected_ai_clients": 0, "active_sessions": 0,
            "last_error": None,
        }

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._thread_main, name="MATIN Remote Agent", daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        loop, socket = self._loop, self._socket
        if loop and socket and loop.is_running():
            asyncio.run_coroutine_threadsafe(socket.close(), loop)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        self._set_state(connected=False)

    def _set_state(self, **changes) -> None:
        with self._status_lock:
            self.status.update(changes)
            snapshot = dict(self.status)
        if self.on_state:
            try:
                self.on_state(snapshot)
            except Exception:
                logger.exception("Remote Agent state callback failed")

    def get_status(self) -> dict:
        with self._status_lock:
            return dict(self.status)

    def _thread_main(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._run_reconnect_loop())
        finally:
            self._loop.close()
            self._loop = None

    async def _run_reconnect_loop(self) -> None:
        delay = 1.0
        endpoint = websocket_url(self.relay_url, self.device_id)
        while not self._stop.is_set():
            try:
                async with connect(
                    endpoint,
                    additional_headers={"Authorization": f"Bearer {self.device_token}"},
                    open_timeout=10,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=MAX_AGENT_MESSAGE_BYTES,
                    proxy=None,
                ) as socket:
                    self._socket = socket
                    self._socket_lock = asyncio.Lock()
                    await self._send({
                        "type": "hello", "device_id": self.device_id,
                        "tools": self._advertised_tools(),
                    })
                    self._set_state(connected=True, last_error=None)
                    delay = 1.0
                    receive = asyncio.create_task(self._receive_messages())
                    heartbeat = asyncio.create_task(self._send_heartbeats())
                    done, pending = await asyncio.wait(
                        (receive, heartbeat), return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    for task in done:
                        exception = task.exception()
                        if exception:
                            raise exception
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._set_state(connected=False, last_error=type(exc).__name__)
                logger.info("Remote Agent disconnected; retry scheduled")
            finally:
                self._socket = None
                self._socket_lock = None
            if self._stop.is_set():
                break
            await asyncio.to_thread(self._stop.wait, delay)
            delay = min(delay * 2, 30)
        self._set_state(connected=False)

    def _advertised_tools(self) -> list[dict]:
        definitions = []
        for name in sorted(self.engine.tools):
            if not self.allow_terminal and name in REMOTE_TERMINAL_TOOLS:
                continue
            if not self.allow_writes and name in REMOTE_WRITE_TOOLS:
                continue
            if name == "terminate_process":
                continue
            definitions.append({
                "name": name,
                "description": f"MATIN Core tool: {name}",
                "inputSchema": tool_input_schema(self.engine.tools[name]),
            })
        return definitions

    async def _send(self, payload: dict) -> None:
        if self._socket is None:
            raise ConnectionError("Relay connection is not active")
        encoded = json.dumps(payload, ensure_ascii=False)
        if self._socket_lock is None:
            await self._socket.send(encoded)
        else:
            async with self._socket_lock:
                await self._socket.send(encoded)

    async def _send_heartbeats(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(10)
            await self._send({"type": "heartbeat", "timestamp": time.time()})

    async def _receive_messages(self) -> None:
        async for message in self._socket:
            payload = json.loads(message)
            if payload.get("type") == "invoke":
                asyncio.create_task(self._invoke(payload))
            elif payload.get("type") == "status":
                self._set_state(
                    connected=True,
                    connected_ai_clients=int(payload.get("connected_ai_clients", 0)),
                    active_sessions=int(payload.get("active_sessions", 0)),
                )
            elif payload.get("type") == "revoke":
                self._stop.set()
                return

    async def _invoke(self, payload: dict) -> None:
        request_id = payload.get("id")
        name = payload.get("name")
        arguments = payload.get("arguments") or {}
        if not isinstance(request_id, str) or not isinstance(arguments, dict):
            return
        if not self.allow_terminal and name in REMOTE_TERMINAL_TOOLS:
            self.engine.audit.record(
                name, False, False, "Remote execution disabled by local policy",
                action="execution", working_directory=os.getcwd(),
                result="denied", confirmation="not_requested",
            )
            result = {"ok": False, "data": None, "error": "Remote execution is disabled by local security policy"}
        elif not self.allow_writes and name in REMOTE_WRITE_TOOLS:
            self.engine.audit.record(
                name, False, False, "Remote file changes disabled by local policy",
                action="write", working_directory=os.getcwd(),
                result="denied", confirmation="not_requested",
            )
            result = {"ok": False, "data": None, "error": "Remote file changes are disabled by local security policy"}
        elif name == "terminate_process":
            self.engine.audit.record(
                name, False, False, "Remote process termination is disabled",
                action="process_control", working_directory=os.getcwd(),
                result="denied", confirmation="not_requested",
            )
            result = {"ok": False, "data": None, "error": "Remote process termination is not available"}
        elif self._is_remote_overwrite(name, arguments):
            self.engine.audit.record(
                name, False, False, "Remote overwrite is not permitted",
                action="write", working_directory=os.getcwd(),
                result="denied", confirmation="not_requested",
            )
            result = {"ok": False, "data": None, "error": "Remote overwrites are not permitted"}
        else:
            result = await asyncio.to_thread(self.engine.invoke, name, arguments)
        try:
            await self._send({"type": "result", "id": request_id, "result": result})
        except Exception:
            logger.info("Could not return remote tool result because the relay disconnected")

    def _is_remote_overwrite(self, name: str, arguments: dict) -> bool:
        if name == "write_file" and arguments.get("overwrite"):
            return True
        if name not in {"copy_file", "move_file"}:
            return False
        destination = arguments.get("destination")
        if not isinstance(destination, str):
            return False
        try:
            validated = self.engine.security.validate_path(destination, write=True)
            return validated.exists()
        except (OSError, ValueError, PermissionError):
            return False
