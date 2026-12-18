from __future__ import annotations

import threading

from starlette.types import ASGIApp, Message, Receive, Scope, Send


MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024
MAX_SMALL_REQUEST_BODY_BYTES = 64 * 1024
MAX_MCP_MESSAGE_BYTES = MAX_REQUEST_BODY_BYTES

_SMALL_BODY_PATHS = {
    "/accounts",
    "/sessions",
    "/register",
    "/agent/pair",
    "/token",
    "/revoke",
    "/oauth/login",
    "/oauth/approve",
}


class _RequestBodyTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int = MAX_REQUEST_BODY_BYTES,
        small_body_bytes: int = MAX_SMALL_REQUEST_BODY_BYTES,
        max_concurrent_body_requests: int = 8,
    ) -> None:
        if (
            max_body_bytes <= 0
            or small_body_bytes <= 0
            or max_concurrent_body_requests <= 0
        ):
            raise ValueError("Request body limits must be positive")
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.small_body_bytes = small_body_bytes
        self._body_slots = threading.BoundedSemaphore(
            max_concurrent_body_requests
        )

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        limit = (
            self.small_body_bytes
            if path in _SMALL_BODY_PATHS
            else self.max_body_bytes
        )
        content_lengths = [
            value for name, value in scope.get("headers", [])
            if name.lower() == b"content-length"
        ]
        if len(content_lengths) > 1:
            await self._reject(send, 400, "Invalid Content-Length")
            return
        if content_lengths:
            raw_length = content_lengths[0]
            if not raw_length.isascii() or not raw_length.isdigit():
                await self._reject(send, 400, "Invalid Content-Length")
                return
            if int(raw_length) > limit:
                await self._reject(send, 413, "Request body is too large")
                return

        has_body = scope.get("method") in {"POST", "PUT", "PATCH", "DELETE"}
        acquired = has_body and self._body_slots.acquire(blocking=False)
        if has_body and not acquired:
            await self._reject(send, 503, "Request capacity is temporarily full")
            return

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _RequestBodyTooLarge
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            try:
                await self.app(scope, limited_receive, tracked_send)
            except _RequestBodyTooLarge:
                if response_started:
                    raise RuntimeError(
                        "Request body exceeded its limit after response started"
                    )
                await self._reject(send, 413, "Request body is too large")
        finally:
            if acquired:
                self._body_slots.release()

    @staticmethod
    async def _reject(send: Send, status: int, detail: str) -> None:
        body = ('{"detail":"' + detail + '"}').encode("ascii")
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"connection", b"close"),
            ],
        })
        await send({
            "type": "http.response.body",
            "body": body,
            "more_body": False,
        })
