from __future__ import annotations

from urllib.parse import urlsplit


def validate_relay_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise ValueError("Relay URL must use https:// (http:// is only allowed on loopback)")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        raise ValueError("Relay URL must contain only a scheme and host")
    host = parsed.hostname.lower()
    if parsed.scheme == "http" and host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Non-loopback relay connections require HTTPS")
    return value.strip().rstrip("/")


def websocket_url(relay_url: str, device_id: str) -> str:
    validated = validate_relay_url(relay_url)
    parsed = urlsplit(validated)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/agent/connect/{device_id}"
