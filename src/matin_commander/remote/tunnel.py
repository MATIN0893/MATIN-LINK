from __future__ import annotations

import argparse
import getpass
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import psutil

from matin_commander.launcher import read_local_api_token

MCP_PROTOCOL_VERSION = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS = {
    MCP_PROTOCOL_VERSION, "2025-06-18", "2025-03-26",
}
MCP_ACCEPT = "application/json, text/event-stream"
DEFAULT_ENDPOINT = "http://127.0.0.1:8765/mcp/streamable"
MAX_RESPONSE_BYTES = 1_048_576
REQUEST_TIMEOUT_SECONDS = 8
STATE_RELATIVE_PATH = Path("build") / "remote-mcp-tunnel"
TUNNEL_URL_PATTERN = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, request, response, code, message, headers, new_url
    ):
        _ = request, response, code, message, headers, new_url
        return None


def _validate_endpoint(value: str) -> str:
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as exc:
        raise ValueError("MCP endpoint URL is invalid") from exc

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path.rstrip("/") != "/mcp/streamable"
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("MCP endpoint must end in /mcp/streamable")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("MCP endpoint port is invalid")
    if parsed.scheme == "http":
        host = parsed.hostname.lower()
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = host == "localhost"
        if not is_loopback:
            raise ValueError("Remote MCP endpoints must use HTTPS")
    return value.strip().rstrip("/")


def _request(
    endpoint: str,
    token: str,
    message: dict,
    *,
    protocol_version: str | None = None,
) -> tuple[int, dict | None, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": MCP_ACCEPT,
        "Content-Type": "application/json",
    }
    if protocol_version is not None:
        headers["MCP-Protocol-Version"] = protocol_version
    request = Request(
        endpoint,
        data=json.dumps(message, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    opener = build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            status = response.status
            content_type = response.headers.get("Content-Type", "")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        status = exc.code
        content_type = exc.headers.get("Content-Type", "")
        exc.close()
        return status, None, content_type
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(
            f"MCP endpoint is unavailable ({type(exc).__name__})"
        ) from None

    if len(body) > MAX_RESPONSE_BYTES:
        raise RuntimeError("MCP endpoint response exceeds the size limit")
    if status == 202 and not body:
        return status, None, content_type
    if not content_type.lower().startswith("application/json"):
        raise RuntimeError("MCP endpoint returned an unexpected content type")
    try:
        payload = json.loads(body)
    except (UnicodeError, json.JSONDecodeError):
        raise RuntimeError("MCP endpoint returned invalid JSON") from None
    if not isinstance(payload, dict):
        raise RuntimeError("MCP endpoint returned an invalid response")
    return status, payload, content_type


def check_endpoint(endpoint: str, token: str) -> int:
    endpoint = _validate_endpoint(endpoint)
    if not token:
        raise ValueError("Bearer token is required")

    probe_token = secrets.token_urlsafe(24)
    status, _, _ = _request(endpoint, probe_token, {
        "jsonrpc": "2.0", "id": 0, "method": "initialize",
        "params": {"protocolVersion": MCP_PROTOCOL_VERSION},
    })
    if status != 401:
        raise RuntimeError("MCP endpoint did not reject an invalid Bearer token")

    status, initialized, _ = _request(endpoint, token, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "matin-tunnel-check", "version": "0.1.0"},
        },
    })
    result = initialized.get("result") if initialized else None
    if (
        status != 200
        or not isinstance(result, dict)
        or result.get("protocolVersion") not in SUPPORTED_PROTOCOL_VERSIONS
    ):
        raise RuntimeError("MCP initialize check failed")

    status, _, _ = _request(
        endpoint, token,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        protocol_version=result["protocolVersion"],
    )
    if status != 202:
        raise RuntimeError("MCP initialized notification check failed")

    status, listed, _ = _request(
        endpoint, token,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        protocol_version=result["protocolVersion"],
    )
    tools_result = listed.get("result") if listed else None
    tools = tools_result.get("tools") if isinstance(tools_result, dict) else None
    if status != 200 or not isinstance(tools, list) or not tools:
        raise RuntimeError("MCP tools/list check failed")

    status, called, _ = _request(
        endpoint, token,
        {
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "computer_status", "arguments": {}},
        },
        protocol_version=result["protocolVersion"],
    )
    call_result = called.get("result") if called else None
    if (
        status != 200
        or not isinstance(call_result, dict)
        or call_result.get("isError") is not False
    ):
        raise RuntimeError("MCP tools/call check failed")
    return len(tools)


def _project_root() -> Path:
    for candidate in (Path.cwd(), *Path.cwd().parents):
        if (
            (candidate / "pyproject.toml").is_file()
            and (candidate / "src" / "matin_commander").is_dir()
        ):
            return candidate.resolve()
    raise RuntimeError("Run this command from the MATIN COMMANDER project")


def _state_paths(project_root: Path) -> tuple[Path, Path]:
    root = project_root.resolve()
    directory = (root / STATE_RELATIVE_PATH).resolve(strict=False)
    if not directory.is_relative_to(root):
        raise RuntimeError("Tunnel state path escapes the project workspace")
    return directory / "state.json", directory / "cloudflared.log"


def _assert_workspace_file(path: Path, project_root: Path) -> None:
    root = project_root.resolve()
    if path.is_symlink() or not path.resolve(strict=False).is_relative_to(root):
        raise RuntimeError("Tunnel state files must remain inside the project workspace")
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink > 1:
        raise RuntimeError("Tunnel state files must be regular, unlinked files")


def _read_state(path: Path, project_root: Path) -> dict | None:
    _assert_workspace_file(path, project_root)
    if not path.exists():
        return None
    try:
        if path.stat().st_size > 4096:
            raise RuntimeError("Tunnel state file exceeds the size limit")
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise RuntimeError("Tunnel state file is invalid; inspect it before continuing") from None
    if not isinstance(state, dict):
        raise RuntimeError("Tunnel state file is invalid; inspect it before continuing")
    return state


def _managed_process(state: dict) -> psutil.Process | None:
    try:
        pid = state["pid"]
        port = state["port"]
        created_at = state["created_at"]
        executable = Path(state["executable"]).resolve()
        if not isinstance(pid, int) or not isinstance(port, int):
            return None
        process = psutil.Process(pid)
        if not process.is_running():
            return None
        actual_executable = Path(process.exe()).resolve()
        command = process.cmdline()
        target = f"http://127.0.0.1:{port}"
        if (
            os.path.normcase(str(actual_executable))
            != os.path.normcase(str(executable))
            or abs(process.create_time() - float(created_at)) > 0.02
            or len(command) < 5
            or command[1:] != ["tunnel", "--url", target, "--no-autoupdate"]
        ):
            return None
        return process
    except (KeyError, TypeError, ValueError, OSError, psutil.Error):
        return None


def _save_state(path: Path, state: dict, project_root: Path) -> None:
    temporary_path = path.with_suffix(".tmp")
    _assert_workspace_file(path, project_root)
    _assert_workspace_file(temporary_path, project_root)
    temporary_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    temporary_path.replace(path)


def _find_tunnel_url(
    log_path: Path,
    project_root: Path,
    start_offset: int,
    timeout: float = 15,
) -> str | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _assert_workspace_file(log_path, project_root)
        try:
            with log_path.open("rb") as log_file:
                log_file.seek(max(start_offset, log_path.stat().st_size - 65_536))
                log = log_file.read(65_536).decode("utf-8", errors="replace")
        except OSError:
            return None
        match = TUNNEL_URL_PATTERN.search(log)
        if match:
            return match.group(0)
        time.sleep(0.25)
    return None


def start_tunnel(project_root: Path, port: int = 8765) -> dict:
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Local server port must be between 1 and 65535")
    executable = shutil.which("cloudflared")
    if not executable:
        raise RuntimeError("cloudflared is not installed or is not on PATH")

    state_path, log_path = _state_paths(project_root)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    _assert_workspace_file(log_path, project_root)
    log_start_offset = log_path.stat().st_size if log_path.exists() else 0
    existing = _read_state(state_path, project_root)
    if existing is not None and _managed_process(existing) is not None:
        raise RuntimeError("A managed HTTPS tunnel is already running")

    command = [
        executable, "tunnel", "--url", f"http://127.0.0.1:{port}",
        "--no-autoupdate",
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with log_path.open("ab") as log_file:
        process = subprocess.Popen(
            command,
            cwd=project_root,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=creation_flags,
            shell=False,
        )
    time.sleep(0.25)
    if process.poll() is not None:
        raise RuntimeError(
            f"cloudflared exited during startup (exit code {process.returncode}); "
            f"inspect {log_path}"
        )
    try:
        process_created_at = psutil.Process(process.pid).create_time()
        _save_state(state_path, {
            "pid": process.pid,
            "created_at": process_created_at,
            "executable": str(Path(executable).resolve()),
            "port": port,
        }, project_root)
    except (OSError, psutil.Error, RuntimeError) as exc:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        raise RuntimeError("Could not safely register the cloudflared process") from exc
    try:
        tunnel_url = _find_tunnel_url(
            log_path, project_root, log_start_offset
        )
    except RuntimeError:
        stop_tunnel(project_root)
        raise
    return {"pid": process.pid, "url": tunnel_url, "log_path": log_path}


def tunnel_status(project_root: Path) -> dict:
    state_path, log_path = _state_paths(project_root)
    _assert_workspace_file(log_path, project_root)
    state = _read_state(state_path, project_root)
    process = _managed_process(state) if state is not None else None
    return {
        "running": process is not None,
        "pid": process.pid if process is not None else None,
        "log_path": log_path,
    }


def stop_tunnel(project_root: Path) -> bool:
    state_path, _ = _state_paths(project_root)
    state = _read_state(state_path, project_root)
    process = _managed_process(state) if state is not None else None
    if process is None:
        return False
    process.terminate()
    try:
        process.wait(timeout=5)
    except psutil.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Explicitly manage and verify a local MATIN HTTPS tunnel"
    )
    subparsers = parser.add_subparsers(dest="action", required=True)
    check_parser = subparsers.add_parser("check", help="verify MCP and Bearer authentication")
    check_parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    check_parser.add_argument(
        "--use-local-token",
        action="store_true",
        help="decrypt the local API token for the current Windows user",
    )
    start_parser = subparsers.add_parser("start", help="start an opt-in Cloudflare quick tunnel")
    start_parser.add_argument("--port", type=int, default=8765)
    start_parser.add_argument(
        "--use-local-token",
        action="store_true",
        help="decrypt the local API token for the current Windows user",
    )
    subparsers.add_parser("status", help="check the managed tunnel process")
    subparsers.add_parser("stop", help="stop only the managed cloudflared process")
    args = parser.parse_args(argv)

    try:
        if args.action == "check":
            token = (
                read_local_api_token()
                if args.use_local_token
                else getpass.getpass("MATIN Bearer token (input hidden): ")
            )
            tools = check_endpoint(
                args.endpoint, token
            )
            print(f"MCP and authentication checks passed ({tools} tools available).")
            return 0

        root = _project_root()
        if args.action == "start":
            endpoint = f"http://127.0.0.1:{args.port}/mcp/streamable"
            token = (
                read_local_api_token()
                if args.use_local_token
                else getpass.getpass("MATIN Bearer token (input hidden): ")
            )
            tools = check_endpoint(endpoint, token)
            tunnel = start_tunnel(root, args.port)
            if not tunnel["url"]:
                stop_tunnel(root)
                raise RuntimeError(
                    "cloudflared did not report an HTTPS address; the tunnel was stopped"
                )
            remote_endpoint = f"{tunnel['url']}/mcp/streamable"
            try:
                remote_tools = check_endpoint(remote_endpoint, token)
            except (OSError, RuntimeError, ValueError):
                stop_tunnel(root)
                raise RuntimeError(
                    "The HTTPS MCP check failed; the tunnel was stopped"
                ) from None
            if remote_tools != tools:
                stop_tunnel(root)
                raise RuntimeError(
                    "The tunneled tool list differs from local; the tunnel was stopped"
                )
            print(f"HTTPS tunnel started (PID {tunnel['pid']}); verified {tools} tools.")
            print(f"Remote MCP endpoint: {remote_endpoint}")
            print(f"Log: {tunnel['log_path']}")
            return 0
        if args.action == "status":
            status = tunnel_status(root)
            if status["running"]:
                print(f"Tunnel running (PID {status['pid']}). Log: {status['log_path']}")
            else:
                print(f"No managed tunnel is running. Log: {status['log_path']}")
            return 0
        stopped = stop_tunnel(root)
        print("Managed tunnel stopped." if stopped else "No managed tunnel is running.")
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
