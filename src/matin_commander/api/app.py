from __future__ import annotations

import hmac
import math
import os
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from matin_commander.config import Settings
from matin_commander.core.engine import CoreEngine
from matin_commander.security.request_limits import RequestBodyLimitMiddleware

SUPPORTED_PROTOCOL_VERSIONS = {"2025-11-25", "2025-06-18", "2025-03-26"}


class InvokeRequest(BaseModel):
    arguments: dict = {}


def _origin_key(value: str) -> tuple[str, str, int | None] | None:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            return None
        port = parsed.port
    except ValueError:
        return None

    scheme = parsed.scheme.lower()
    if port == (80 if scheme == "http" else 443):
        port = None
    return scheme, parsed.hostname.rstrip(".").lower(), port


def create_app(
    engine: CoreEngine,
    settings: Settings,
) -> FastAPI:
    app = FastAPI(
        title="MATIN Desktop Commander",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(RequestBodyLimitMiddleware)

    def authorize(authorization: str | None) -> None:
        expected = f"Bearer {settings.api_token}"
        if (
            not settings.api_token
            or not settings.api_token.isascii()
            or not authorization
            or not authorization.isascii()
            or not hmac.compare_digest(authorization, expected)
        ):
            engine.audit.record(
                "api_authentication",
                False,
                False,
                "Unauthorized request",
                action="authentication",
                working_directory=os.getcwd(),
                result="denied",
                confirmation="not_requested",
            )
            raise HTTPException(status_code=401, detail="Unauthorized")

    def validate_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is None:
            return
        supplied = _origin_key(origin)
        request_origin = _origin_key(
            f"{request.url.scheme}://{request.url.netloc}"
        )
        configured = {
            key for value in settings.mcp_allowed_origins
            if (key := _origin_key(value)) is not None
        }
        if supplied is None or (
            supplied != request_origin and supplied not in configured
        ):
            engine.audit.record(
                "mcp_origin_validation",
                False,
                False,
                "Origin not allowed",
                action="authentication",
                working_directory=os.getcwd(),
                result="denied",
                confirmation="not_requested",
            )
            raise HTTPException(403, "Origin not allowed")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "loopback": settings.server_host == "127.0.0.1",
                "version": "0.1.0"}

    @app.get("/tools")
    def tools(authorization: str | None = Header(default=None)) -> dict:
        authorize(authorization)
        return {"tools": sorted(engine.tools)}

    @app.post("/tools/{name}")
    def invoke(name: str, request: InvokeRequest,
               authorization: str | None = Header(default=None)) -> dict:
        authorize(authorization)
        return engine.invoke(name, request.arguments)

    @app.get("/activity")
    def activity(limit: int = 100,
                 authorization: str | None = Header(default=None)) -> dict:
        authorize(authorization)
        return {"operations": engine.audit.recent(limit)}

    @app.post("/mcp")
    def mcp(message: dict,
            authorization: str | None = Header(default=None)) -> dict:
        authorize(authorization)
        from matin_commander.mcp_server import handle_message
        return handle_message(engine, message)

    @app.post("/mcp/streamable")
    async def streamable_mcp(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> Response:
        authorize(authorization)
        validate_origin(request)

        content_type = request.headers.get("content-type", "")
        if content_type.split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPException(415, "MCP requests must use application/json")

        accepted: dict[str, float] = {}
        for item in request.headers.get("accept", "").split(","):
            pieces = [piece.strip() for piece in item.split(";")]
            media_type = pieces[0].lower()
            quality = 1.0
            for parameter in pieces[1:]:
                key, separator, value = parameter.partition("=")
                if key.strip().lower() == "q" and separator:
                    try:
                        quality = float(value.strip())
                    except ValueError:
                        quality = 0.0
                if not math.isfinite(quality) or not 0 <= quality <= 1:
                    quality = 0.0
            accepted[media_type] = max(accepted.get(media_type, 0), quality)
        if any(accepted.get(media_type, 0) <= 0 for media_type in (
            "application/json", "text/event-stream"
        )):
            raise HTTPException(406, "MCP clients must accept JSON and event streams")
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(400, "Invalid JSON-RPC body") from exc
        if not isinstance(payload, dict):
            raise HTTPException(400, "Invalid JSON-RPC message")
        if payload.get("jsonrpc") != "2.0":
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {"code": -32600, "message": "Invalid Request"},
            }, status_code=400)

        method = payload.get("method")
        protocol_version = request.headers.get("mcp-protocol-version")
        if (
            protocol_version is not None
            and protocol_version not in SUPPORTED_PROTOCOL_VERSIONS
        ):
            raise HTTPException(400, "Unsupported MCP protocol version")
        if method != "initialize" and protocol_version is None:
            protocol_version = "2025-03-26"

        if method is None:
            if "id" in payload and (
                "result" in payload or "error" in payload
            ):
                return Response(status_code=202)
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {"code": -32600, "message": "Invalid Request"},
            }, status_code=400)
        if not isinstance(method, str):
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {"code": -32600, "message": "Invalid Request"},
            }, status_code=400)
        if not isinstance(payload.get("params", {}), dict):
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {"code": -32602, "message": "Invalid params"},
            }, status_code=400)

        from matin_commander.mcp_server import handle_streamable_message
        response = handle_streamable_message(engine, payload)
        if response is None:
            return Response(status_code=202)
        return JSONResponse(response)

    @app.get("/mcp/streamable")
    def streamable_mcp_get(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> Response:
        authorize(authorization)
        validate_origin(request)
        return Response(status_code=405, headers={"Allow": "POST"})

    return app
