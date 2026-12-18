from __future__ import annotations

import base64
from collections import OrderedDict, deque
import hashlib
import html
import json
import math
import re
import threading
import time
import uuid
import secrets
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from matin_commander.relay.broker import RelayBroker
from matin_commander.relay.store import RelayConflict, RelayStore
from matin_commander.security.request_limits import RequestBodyLimitMiddleware

USERNAME = re.compile(r"^[a-z0-9][a-z0-9_.@+-]{2,63}$")
PKCE_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
PKCE_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")


class _LoginAttemptLimiter:
    def __init__(
        self,
        *,
        max_attempts: int = 5,
        window_seconds: int = 60,
        max_addresses: int = 4096,
        max_global_attempts: int = 600,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_addresses = max_addresses
        self.max_global_attempts = max_global_attempts
        self._attempts: OrderedDict[str, deque[float]] = OrderedDict()
        self._global_attempts: deque[float] = deque()
        self._rate_limit_audit_until: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _discard_expired(attempts: deque[float], now: float, window: int) -> None:
        while attempts and now - attempts[0] >= window:
            attempts.popleft()

    def retry_after(
        self, address: str, *, consume: bool = True
    ) -> int | None:
        now = time.monotonic()
        with self._lock:
            self._discard_expired(
                self._global_attempts, now, self.window_seconds
            )
            if len(self._global_attempts) >= self.max_global_attempts:
                return max(
                    1,
                    math.ceil(
                        self.window_seconds - (now - self._global_attempts[0])
                    ),
                )

            attempts = self._attempts.get(address)
            if attempts is not None:
                self._discard_expired(attempts, now, self.window_seconds)
            if attempts and len(attempts) >= self.max_attempts:
                return max(
                    1,
                    math.ceil(self.window_seconds - (now - attempts[0])),
                )

            if consume:
                self._global_attempts.append(now)
                if attempts is None:
                    if len(self._attempts) >= self.max_addresses:
                        self._attempts.popitem(last=False)
                    attempts = deque()
                    self._attempts[address] = attempts
                self._attempts.move_to_end(address)
                attempts.append(now)
            return None

    def should_log_rate_limit(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            expires_at = self._rate_limit_audit_until.get(key, 0)
            if expires_at > now:
                return False
            self._rate_limit_audit_until[key] = now + self.window_seconds
            self._rate_limit_audit_until.move_to_end(key)
            while len(self._rate_limit_audit_until) > self.max_addresses:
                self._rate_limit_audit_until.popitem(last=False)
            return True


def _bearer(value: str | None) -> str | None:
    if not value:
        return None
    scheme, separator, token = value.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _private_json(payload: dict) -> JSONResponse:
    return JSONResponse(
        payload,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _redirect_allowed(uri: str) -> bool:
    try:
        parsed = urlsplit(uri)
        if parsed.scheme == "https":
            return bool(parsed.hostname) and not parsed.username and not parsed.password and not parsed.fragment
        if parsed.scheme == "http":
            return parsed.hostname in {"localhost", "127.0.0.1", "::1"} and not parsed.fragment
    except ValueError:
        return False
    return False


def _append_query(uri: str, values: dict[str, str]) -> str:
    parsed = urlsplit(uri)
    existing = parse_qs(parsed.query, keep_blank_values=True)
    existing.update({key: [value] for key, value in values.items()})
    return urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path,
        urlencode(existing, doseq=True), parsed.fragment,
    ))


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _validate_device_id(device_id: str) -> str:
    try:
        canonical = str(uuid.UUID(device_id))
    except ValueError as exc:
        raise HTTPException(404, "Device not found") from exc
    if canonical != device_id:
        raise HTTPException(404, "Device not found")
    return canonical


async def _form(request: Request) -> dict[str, str]:
    try:
        body = await request.body()
        if len(body) > 64 * 1024:
            raise HTTPException(413, "Form body is too large")
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "Invalid form encoding") from exc
    return {key: values[-1] for key, values in parsed.items()}


def create_relay_app(
    store: RelayStore,
    *,
    public_url: str = "http://127.0.0.1:8787",
    allowed_origins: set[str] | None = None,
    call_timeout: float = 60,
) -> FastAPI:
    parsed_public = urlsplit(public_url.rstrip("/"))
    if parsed_public.scheme not in {"https", "http"} or not parsed_public.hostname:
        raise ValueError("Relay public URL must be a valid HTTPS URL")
    if parsed_public.username or parsed_public.password or parsed_public.query or parsed_public.fragment:
        raise ValueError("Relay public URL must not contain credentials, query, or fragment")
    if parsed_public.path not in {"", "/"}:
        raise ValueError("Relay public URL must be an origin without a path")
    if parsed_public.scheme == "http" and parsed_public.hostname not in {
        "localhost", "127.0.0.1", "::1",
    }:
        raise ValueError("Non-loopback MATIN Relay requires HTTPS")
    public_url = public_url.rstrip("/")
    origins = allowed_origins or set()
    broker = RelayBroker(store, call_timeout=call_timeout)
    app = FastAPI(title="MATIN Relay", version="0.1.0")
    app.add_middleware(RequestBodyLimitMiddleware)
    app.state.store = store
    app.state.broker = broker
    login_limiter = _LoginAttemptLimiter()

    def client_address(request: Request | WebSocket) -> str:
        return request.client.host if request.client else "unknown"

    def record_rate_limited() -> None:
        if login_limiter.should_log_rate_limit("global-authentication-rate-limit"):
            store.record_audit("authentication_rate_limited")

    def limit_authentication_attempts(request: Request) -> None:
        retry_after = login_limiter.retry_after(client_address(request))
        if retry_after is not None:
            record_rate_limited()
            raise HTTPException(
                429,
                "Too many authentication attempts",
                headers={"Retry-After": str(retry_after)},
            )

    def reject_if_authentication_rate_limited(request: Request) -> None:
        retry_after = login_limiter.retry_after(
            client_address(request), consume=False
        )
        if retry_after is not None:
            record_rate_limited()
            raise HTTPException(
                429,
                "Too many authentication attempts",
                headers={"Retry-After": str(retry_after)},
            )

    def record_authentication_failure(
        address: str,
        action: str | None,
        *,
        device_id: str | None = None,
    ) -> int | None:
        retry_after = login_limiter.retry_after(address)
        if retry_after is not None:
            record_rate_limited()
            return retry_after
        if action is not None:
            store.record_audit(action, device_id=device_id)
        return None

    def owner_from_authorization(
        authorization: str | None, request: Request
    ) -> str:
        owner_id = store.owner_from_session(_bearer(authorization))
        if not owner_id:
            retry_after = record_authentication_failure(
                client_address(request), "owner_authentication_failed"
            )
            if retry_after is not None:
                raise HTTPException(
                    429,
                    "Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            raise HTTPException(401, "Unauthorized")
        return owner_id

    def device_owner_from_authorization(
        device_id: str, authorization: str | None, request: Request
    ) -> str:
        owner_id = store.authenticate_device(device_id, _bearer(authorization))
        if not owner_id:
            retry_after = record_authentication_failure(
                client_address(request),
                "device_authentication_failed",
                device_id=device_id,
            )
            if retry_after is not None:
                raise HTTPException(
                    429,
                    "Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            raise HTTPException(401, "Unauthorized")
        return owner_id

    async def dispatch_mcp(owner_id: str, client_id: str, device_id: str,
                           message: dict) -> dict | None:
        request_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {})
        if not isinstance(params, dict):
            return {
                "jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32602, "message": "Invalid params"},
            }
        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0", "id": request_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "serverInfo": {"name": "matin-relay", "version": "0.1.0"},
                    "capabilities": {"tools": {"listChanged": True}},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            device = store.get_device(device_id)
            if not device or device["owner_id"] != owner_id:
                raise HTTPException(404, "Device not found")
            return {
                "jsonrpc": "2.0", "id": request_id,
                "result": {"tools": device["tools"]},
            }
        if method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                return {
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": "Invalid tool call arguments"},
                }
            try:
                result = await broker.invoke(device_id, owner_id, client_id, name, arguments)
            except ConnectionError as exc:
                raise HTTPException(503, "Paired device is offline") from exc
            except ValueError as exc:
                return {
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": str(exc)},
                }
            return {
                "jsonrpc": "2.0", "id": request_id,
                "result": {
                    "content": [{
                        "type": "text",
                        "text": json.dumps(result, ensure_ascii=False),
                    }],
                    "isError": not bool(result.get("ok")),
                },
            }
        return {
            "jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "matin-relay"}

    @app.post("/accounts")
    def create_account(payload: dict, request: Request) -> dict:
        limit_authentication_attempts(request)
        username = payload.get("username")
        password = payload.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            raise HTTPException(422, "username and password are required")
        try:
            owner_id = store.create_account(username, password)
        except RelayConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return _private_json({
            "access_token": store.create_owner_session(owner_id),
            "token_type": "Bearer", "expires_in": 43200,
        })

    @app.post("/sessions")
    def login(payload: dict, request: Request) -> dict:
        reject_if_authentication_rate_limited(request)
        username, password = payload.get("username"), payload.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            raise HTTPException(422, "username and password are required")
        owner_id = store.authenticate_account(username, password)
        if not owner_id:
            retry_after = record_authentication_failure(
                client_address(request), None
            )
            if retry_after is not None:
                raise HTTPException(
                    429,
                    "Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            raise HTTPException(401, "Invalid username or password")
        return _private_json({
            "access_token": store.create_owner_session(owner_id),
            "token_type": "Bearer", "expires_in": 43200,
        })

    @app.post("/api/pairings")
    def create_pairing(
        request: Request, authorization: str | None = Header(default=None)
    ) -> dict:
        owner_id = owner_from_authorization(authorization, request)
        return _private_json({"pairing_code": store.create_pairing(owner_id), "expires_in": 300})

    @app.post("/agent/pair")
    def pair_agent(payload: dict, request: Request) -> dict:
        code = payload.get("pairing_code")
        name = payload.get("device_name", "MATIN Desktop Commander")
        if not isinstance(code, str) or not isinstance(name, str):
            raise HTTPException(422, "pairing_code and device_name are required")
        paired = store.pair_device(code, name)
        if not paired:
            retry_after = record_authentication_failure(
                client_address(request), "pairing_rejected"
            )
            if retry_after is not None:
                raise HTTPException(
                    429,
                    "Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            raise HTTPException(401, "Pairing code is invalid, expired, or already used")
        device_id, token, _owner_id = paired
        return _private_json({"device_id": device_id, "device_token": token})

    @app.get("/api/devices")
    async def list_devices(
        request: Request, authorization: str | None = Header(default=None)
    ) -> dict:
        owner_id = owner_from_authorization(authorization, request)
        devices = store.list_devices(owner_id)
        for device in devices:
            status = await broker.status(device["id"], owner_id)
            device["connected"] = bool(status)
            device["connected_ai_clients"] = status["connected_ai_clients"] if status else 0
            device["active_sessions"] = status["active_sessions"] if status else 0
        return {"devices": devices}

    @app.get("/api/audit")
    def relay_audit(request: Request,
                    limit: int = 100,
                    authorization: str | None = Header(default=None)) -> dict:
        owner_id = owner_from_authorization(authorization, request)
        return {"events": store.recent_audit(owner_id, limit)}

    @app.delete("/api/devices/{device_id}")
    async def revoke_device(device_id: str,
                            request: Request,
                            authorization: str | None = Header(default=None)) -> dict:
        owner_id = owner_from_authorization(authorization, request)
        if not store.revoke_device(owner_id, device_id):
            raise HTTPException(404, "Device not found")
        await broker.disconnect(device_id)
        return {"revoked": True}

    @app.get("/agent/status/{device_id}")
    async def agent_status(device_id: str,
                           request: Request,
                           authorization: str | None = Header(default=None)) -> dict:
        device_owner_from_authorization(device_id, authorization, request)
        return await broker.status(device_id, store.device_owner(device_id)) or {
            "connected": False, "connected_ai_clients": 0, "active_sessions": 0,
        }

    @app.post("/agent/unpair/{device_id}")
    async def unpair_agent(device_id: str,
                           request: Request,
                           authorization: str | None = Header(default=None)) -> dict:
        device_owner_from_authorization(device_id, authorization, request)
        store.revoke_self_device(device_id)
        await broker.disconnect(device_id)
        return {"revoked": True}

    @app.websocket("/agent/connect/{device_id}")
    async def agent_connection(websocket: WebSocket, device_id: str) -> None:
        origin = websocket.headers.get("origin")
        if origin and origin not in origins:
            if login_limiter.should_log_rate_limit("global-origin-rejections"):
                store.record_audit(
                    "websocket_origin_rejected", device_id=device_id
                )
            await websocket.close(code=4403, reason="Origin not allowed")
            return
        owner_id = store.authenticate_device(
            device_id, _bearer(websocket.headers.get("authorization")),
        )
        if not owner_id:
            retry_after = record_authentication_failure(
                client_address(websocket),
                "device_authentication_failed",
                device_id=device_id,
            )
            await websocket.close(
                code=4429 if retry_after is not None else 4401,
                reason=(
                    "Too many authentication attempts"
                    if retry_after is not None else "Unauthorized"
                ),
            )
            return
        await broker.serve(websocket, device_id, owner_id)

    @app.get("/.well-known/oauth-authorization-server")
    def oauth_metadata() -> dict:
        return {
            "issuer": public_url,
            "authorization_endpoint": f"{public_url}/authorize",
            "token_endpoint": f"{public_url}/token",
            "registration_endpoint": f"{public_url}/register",
            "revocation_endpoint": f"{public_url}/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
        }

    def protected_resource(resource: str) -> dict:
        return {
            "resource": resource,
            "authorization_servers": [public_url],
            "scopes_supported": ["mcp"],
            "bearer_methods_supported": ["header"],
        }

    @app.get("/.well-known/oauth-protected-resource")
    def root_protected_resource() -> dict:
        return protected_resource(public_url)

    @app.get("/.well-known/oauth-protected-resource/mcp/{device_id}")
    def device_protected_resource(device_id: str) -> dict:
        device_id = _validate_device_id(device_id)
        return protected_resource(f"{public_url}/mcp/{device_id}")

    @app.post("/register")
    def register_client(payload: dict) -> dict:
        redirects = payload.get("redirect_uris")
        name = payload.get("client_name", "MCP client")
        if not isinstance(name, str) or not isinstance(redirects, list) or not redirects:
            raise HTTPException(400, "client_name and redirect_uris are required")
        if len(redirects) > 20 or not all(
            isinstance(uri, str) and _redirect_allowed(uri) for uri in redirects
        ):
            raise HTTPException(400, "Unsupported redirect URI")
        client_id = store.register_client(name, redirects)
        return {
            "client_id": client_id,
            "client_name": name[:100],
            "redirect_uris": redirects,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }

    @app.get("/authorize")
    def authorize(request: Request) -> Response:
        query = request.query_params
        client_id, redirect_uri = query.get("client_id", ""), query.get("redirect_uri", "")
        client = store.get_client(client_id)
        challenge = query.get("code_challenge", "")
        if (query.get("response_type") != "code" or not client
                or redirect_uri not in client["redirect_uris"]
                or query.get("code_challenge_method") != "S256"
                or not PKCE_CHALLENGE.fullmatch(challenge)):
            raise HTTPException(400, "Invalid OAuth authorization request")
        session = store.browser_session(request.cookies.get("matin_relay_session"))
        relative_url = request.url.path + "?" + request.url.query
        if not session:
            return HTMLResponse(
                "<!doctype html><title>MATIN Relay sign in</title>"
                "<h1>Sign in to MATIN Relay</h1>"
                "<form method='post' action='/oauth/login'>"
                f"<input type='hidden' name='return_to' value='{html.escape(relative_url, quote=True)}'>"
                "<label>Username <input name='username' autocomplete='username' required></label>"
                "<label>Password <input type='password' name='password' autocomplete='current-password' required></label>"
                "<button type='submit'>Sign in</button></form>"
                "<p>Create the account using the documented POST /accounts endpoint.</p>"
            )
        return HTMLResponse(
            "<!doctype html><title>Authorize MCP client</title>"
            f"<h1>Authorize {html.escape(client['name'])}</h1>"
            "<p>This client requests remote access to one paired device.</p>"
            "<form method='post' action='/oauth/approve'>"
            f"<input type='hidden' name='csrf' value='{html.escape(session['csrf'], quote=True)}'>"
            f"<input type='hidden' name='client_id' value='{html.escape(client_id, quote=True)}'>"
            f"<input type='hidden' name='redirect_uri' value='{html.escape(redirect_uri, quote=True)}'>"
            f"<input type='hidden' name='challenge' value='{html.escape(challenge, quote=True)}'>"
            f"<input type='hidden' name='state' value='{html.escape(query.get('state', ''), quote=True)}'>"
            "<button name='approve' value='yes'>Allow</button>"
            "<button name='approve' value='no'>Deny</button></form>"
        )

    @app.post("/oauth/login")
    async def oauth_login(request: Request) -> Response:
        reject_if_authentication_rate_limited(request)
        data = await _form(request)
        return_to = data.get("return_to", "")
        target = urlsplit(return_to)
        if target.scheme or target.netloc or target.path != "/authorize":
            raise HTTPException(400, "Invalid authorization return URL")
        owner_id = store.authenticate_account(data.get("username", ""), data.get("password", ""))
        if not owner_id:
            retry_after = record_authentication_failure(
                client_address(request), None
            )
            if retry_after is not None:
                raise HTTPException(
                    429,
                    "Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            raise HTTPException(401, "Invalid username or password")
        token, _csrf = store.create_browser_session(owner_id)
        response = RedirectResponse(return_to, status_code=303)
        response.set_cookie(
            "matin_relay_session", token, httponly=True, secure=parsed_public.scheme == "https",
            samesite="lax", max_age=43200, path="/",
        )
        return response

    @app.post("/oauth/approve")
    async def oauth_approve(request: Request) -> Response:
        data = await _form(request)
        session = store.browser_session(request.cookies.get("matin_relay_session"))
        if not session or not secrets.compare_digest(session["csrf"], data.get("csrf", "")):
            raise HTTPException(403, "Invalid authorization session")
        client = store.get_client(data.get("client_id", ""))
        redirect_uri, challenge = data.get("redirect_uri", ""), data.get("challenge", "")
        state = data.get("state", "")
        if (not client or redirect_uri not in client["redirect_uris"]
                or not PKCE_CHALLENGE.fullmatch(challenge)):
            raise HTTPException(400, "Invalid authorization request")
        if data.get("approve") != "yes":
            return RedirectResponse(
                _append_query(redirect_uri, {"error": "access_denied", "state": state}),
                status_code=303,
            )
        code = secrets.token_urlsafe(32)
        store.create_oauth_code(
            code, client["client_id"], session["owner_id"], redirect_uri, challenge, state,
        )
        response = RedirectResponse(
            _append_query(redirect_uri, {"code": code, "state": state}),
            status_code=303,
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.post("/token")
    async def token_endpoint(request: Request) -> dict:
        data = await _form(request)
        client_id = data.get("client_id", "")
        if not store.get_client(client_id):
            raise HTTPException(400, "invalid_client")
        if data.get("grant_type") == "authorization_code":
            verifier = data.get("code_verifier", "")
            if not PKCE_VERIFIER.fullmatch(verifier):
                raise HTTPException(400, "invalid_grant")
            tokens = store.exchange_oauth_code(
                data.get("code", ""), client_id, data.get("redirect_uri", ""),
                _pkce_challenge(verifier),
            )
        elif data.get("grant_type") == "refresh_token":
            tokens = store.refresh_oauth_token(data.get("refresh_token", ""), client_id)
        else:
            raise HTTPException(400, "unsupported_grant_type")
        if not tokens:
            retry_after = record_authentication_failure(
                client_address(request), "oauth_exchange_rejected"
            )
            if retry_after is not None:
                raise HTTPException(
                    429,
                    "Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            raise HTTPException(400, "invalid_grant")
        access, refresh, expires = tokens
        return _private_json({
            "access_token": access, "token_type": "Bearer",
            "expires_in": expires, "refresh_token": refresh, "scope": "mcp",
        })

    @app.post("/revoke")
    async def revoke_token(request: Request) -> Response:
        data = await _form(request)
        token = data.get("token", "")
        if token:
            store.revoke_oauth_token(token)
        return Response(status_code=200)

    @app.post("/mcp/{device_id}")
    async def remote_mcp(device_id: str, request: Request) -> Response:
        device_id = _validate_device_id(device_id)
        origin = request.headers.get("origin")
        if origin and origin not in origins:
            if login_limiter.should_log_rate_limit("global-origin-rejections"):
                store.record_audit("mcp_origin_rejected", device_id=device_id)
            raise HTTPException(403, "Origin not allowed")
        accept = request.headers.get("accept", "")
        accepted = {part.split(";", 1)[0].strip() for part in accept.split(",")}
        if not {"application/json", "text/event-stream"}.issubset(accepted):
            raise HTTPException(406, "MCP clients must accept JSON and event streams")
        identity = store.oauth_owner(_bearer(request.headers.get("authorization")))
        if not identity:
            retry_after = record_authentication_failure(
                client_address(request),
                "oauth_authentication_failed",
                device_id=device_id,
            )
            if retry_after is not None:
                raise HTTPException(
                    429,
                    "Too many authentication attempts",
                    headers={"Retry-After": str(retry_after)},
                )
            metadata_url = (
                f"{public_url}/.well-known/oauth-protected-resource/mcp/{device_id}"
            )
            raise HTTPException(
                401, "Unauthorized",
                headers={"WWW-Authenticate": f'Bearer resource_metadata="{metadata_url}"'},
            )
        owner_id, client_id = identity
        device = store.get_device(device_id)
        if not device or device["owner_id"] != owner_id:
            raise HTTPException(404, "Device not found")
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(400, "Invalid JSON-RPC body") from exc
        batch = isinstance(payload, list)
        messages = payload if batch else [payload]
        if not messages or any(not isinstance(message, dict) for message in messages):
            raise HTTPException(400, "Invalid JSON-RPC message")
        responses = []
        for message in messages:
            if message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
                responses.append({
                    "jsonrpc": "2.0", "id": message.get("id"),
                    "error": {"code": -32600, "message": "Invalid Request"},
                })
                continue
            response = await dispatch_mcp(owner_id, client_id, device_id, message)
            if response is not None:
                responses.append(response)
        if not responses:
            return Response(status_code=202)
        return JSONResponse(responses if batch else responses[0])

    @app.get("/mcp/{device_id}")
    def remote_mcp_get(device_id: str) -> Response:
        return Response(status_code=405, headers={"Allow": "POST"})

    @app.delete("/mcp/{device_id}")
    def remote_mcp_delete(device_id: str) -> Response:
        return Response(status_code=405, headers={"Allow": "POST"})

    return app
