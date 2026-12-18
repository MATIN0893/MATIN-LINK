from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Generator, TextIO
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import psutil

from matin_commander.security.secret_storage import unprotect_secret


API_BASE_URL = "http://127.0.0.1:8765"
HEALTH_URL = f"{API_BASE_URL}/health"
MCP_URL = f"{API_BASE_URL}/mcp"
APP_EXE_NAME = "MATIN Desktop Commander.exe"
CONFIG_DIR_NAME = "MATIN DESKTOP COMMANDER"
EXPECTED_MCP_TOOLS = 35
REQUEST_TIMEOUT_SECONDS = 2
STARTUP_TIMEOUT_SECONDS = 20
WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
ANSI_RESET = "\033[0m"
ANSI_BLUE = "\033[94m"
ANSI_CYAN = "\033[96m"
ANSI_GREEN = "\033[92m"
ANSI_YELLOW = "\033[93m"
ANSI_RED = "\033[91m"

_FONT = {
    "A": (" ### ", "#   #", "#####", "#   #", "#   #"),
    "D": ("#### ", "#   #", "#   #", "#   #", "#### "),
    "E": ("#####", "#    ", "#### ", "#    ", "#####"),
    "I": ("#####", "  #  ", "  #  ", "  #  ", "#####"),
    "K": ("#   #", "#  # ", "###  ", "#  # ", "#   #"),
    "M": ("#   #", "## ##", "# # #", "#   #", "#   #"),
    "N": ("#   #", "##  #", "# # #", "#  ##", "#   #"),
    "O": (" ### ", "#   #", "#   #", "#   #", " ### "),
    "P": ("#### ", "#   #", "#### ", "#    ", "#    "),
    "S": (" ####", "#    ", " ### ", "    #", "#### "),
    "T": ("#####", "  #  ", "  #  ", "  #  ", "  #  "),
}
_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080
_WAIT_TIMEOUT = 0x00000102


@dataclass(frozen=True)
class ApiStatus:
    available: bool
    detail: str
    version: str | None = None


@dataclass(frozen=True)
class McpStatus:
    available: bool
    tool_count: int
    detail: str


@dataclass(frozen=True)
class StartResult:
    started: bool
    already_running: bool
    detail: str


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def settings_directory(local_appdata: Path | None = None) -> Path:
    base = local_appdata or Path(
        os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    )
    base = base.resolve(strict=False)
    directory = base / CONFIG_DIR_NAME
    resolved_directory = directory.resolve(strict=False)
    if not _is_relative_to(resolved_directory, base):
        raise ValueError("MATIN configuration directory resolves outside Local AppData")
    return directory


def settings_file(local_appdata: Path | None = None) -> Path:
    directory = settings_directory(local_appdata)
    path = directory / "settings.json"
    if not _is_relative_to(path.resolve(strict=False), directory.resolve(strict=False)):
        raise ValueError("MATIN settings file resolves outside its configuration directory")
    return path


def check_api_health(timeout: float = REQUEST_TIMEOUT_SECONDS) -> ApiStatus:
    try:
        with urlopen(HEALTH_URL, timeout=timeout) as response:
            payload = json.loads(response.read(4096))
    except (HTTPError, URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        return ApiStatus(False, f"API unreachable ({type(exc).__name__})")

    if response.status != 200 or not isinstance(payload, dict):
        return ApiStatus(False, "Unexpected API health response")
    if payload.get("status") != "ok" or payload.get("loopback") is not True:
        return ApiStatus(False, "API is not healthy on loopback")
    version = payload.get("version")
    return ApiStatus(True, "API healthy on 127.0.0.1", str(version) if version else None)


def _read_api_token(path: Path) -> tuple[str | None, str]:
    try:
        safe_path = path.resolve(strict=False)
        safe_root = path.parent.resolve(strict=False)
        if not _is_relative_to(safe_path, safe_root):
            return None, "Settings file resolves outside its configuration directory"
        if path.stat().st_size > 65_536:
            return None, "Settings file exceeds the 64 KiB limit"
        with path.open("r", encoding="utf-8") as settings_file_handle:
            contents = settings_file_handle.read(65_537)
    except FileNotFoundError:
        return None, "Settings file not found; start Desktop Commander first"
    except (OSError, UnicodeError):
        return None, "Settings file is unavailable"

    if len(contents) > 65_536:
        return None, "Settings file exceeds the 64 KiB limit"
    try:
        settings = json.loads(contents)
    except json.JSONDecodeError:
        return None, "Settings file is not valid JSON"
    if not isinstance(settings, dict):
        return None, "Settings file has an invalid structure"
    protected_token = settings.get("api_token_protected")
    if protected_token is not None:
        if not isinstance(protected_token, str) or not protected_token:
            return None, "Protected API token is invalid"
        try:
            token = unprotect_secret(protected_token)
        except (OSError, TypeError, ValueError):
            return None, "API token could not be decrypted for this Windows user"
    else:
        token = settings.get("api_token")
    if not isinstance(token, str) or not token:
        return None, "API token is missing from settings"
    return token, "API token loaded"


def read_local_api_token(local_appdata: Path | None = None) -> str:
    token, detail = _read_api_token(settings_file(local_appdata))
    if token is None:
        raise RuntimeError(detail)
    return token


def check_mcp_status(local_appdata: Path | None = None) -> McpStatus:
    health = check_api_health()
    if not health.available:
        return McpStatus(False, 0, "Local API is unavailable")

    try:
        token, detail = _read_api_token(settings_file(local_appdata))
    except (OSError, ValueError) as exc:
        return McpStatus(False, 0, f"Configuration unavailable ({type(exc).__name__})")
    if token is None:
        return McpStatus(False, 0, detail)

    request = Request(
        MCP_URL,
        data=json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list",
            "params": {},
        }).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read(262_144))
    except HTTPError as exc:
        return McpStatus(False, 0, f"MCP request rejected (HTTP {exc.code})")
    except (URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        return McpStatus(False, 0, f"MCP unavailable ({type(exc).__name__})")

    result = payload.get("result") if isinstance(payload, dict) else None
    tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(tools, list):
        return McpStatus(False, 0, "MCP returned an invalid tools/list response")
    if len(tools) != EXPECTED_MCP_TOOLS:
        return McpStatus(
            False,
            len(tools),
            f"Expected {EXPECTED_MCP_TOOLS} tools, received {len(tools)}",
        )
    return McpStatus(True, len(tools), "MCP connected")


def application_running() -> bool:
    for process in psutil.process_iter(["name", "cmdline"]):
        try:
            info = process.info
            name = str(info.get("name") or "").casefold()
            if name in {APP_EXE_NAME.casefold(), "matin-commander.exe"}:
                return True
            command = info.get("cmdline") or []
            if any(
                argument == "-m" and index + 1 < len(command)
                and command[index + 1] == "matin_commander"
                for index, argument in enumerate(command)
            ):
                return True
        except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
            continue
    return False


def _resolve_candidate(candidate: Path, allowed_root: Path) -> Path | None:
    resolved = candidate.resolve(strict=False)
    root = allowed_root.resolve(strict=False)
    if not _is_relative_to(resolved, root):
        raise ValueError("Application executable resolves outside its approved folder")
    if resolved.is_file():
        return resolved
    return None


def find_application_executable(
    workspace_root: Path = WORKSPACE_ROOT,
    local_appdata: Path | None = None,
) -> Path | None:
    candidates: list[tuple[Path, Path]] = []
    if local_appdata is not None or os.environ.get("LOCALAPPDATA"):
        local_root = (local_appdata or Path(os.environ["LOCALAPPDATA"])).resolve(strict=False)
        install_root = local_root / "Programs"
        candidates.append((
            install_root / "MATIN Desktop Commander" / APP_EXE_NAME,
            local_root,
        ))

    dist_root = workspace_root / "dist"
    candidates.extend((
        (
            dist_root / "MATIN-Desktop-Commander-Portable" / APP_EXE_NAME,
            workspace_root,
        ),
        (dist_root / APP_EXE_NAME, workspace_root),
    ))
    for candidate, allowed_root in candidates:
        resolved = _resolve_candidate(candidate, allowed_root)
        if resolved is not None:
            return resolved
    return None


@contextmanager
def _startup_mutex() -> Generator[bool, None, None]:
    if os.name != "nt":
        yield True
        return

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (
        wintypes.LPVOID,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    )
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    handle = kernel32.CreateMutexW(None, False, "Local\\MATINDesktopCommanderLauncher")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    result = kernel32.WaitForSingleObject(handle, 0)
    acquired = result in (_WAIT_OBJECT_0, _WAIT_ABANDONED)
    try:
        if result not in (_WAIT_OBJECT_0, _WAIT_ABANDONED, _WAIT_TIMEOUT):
            raise ctypes.WinError(ctypes.get_last_error())
        yield acquired
    finally:
        if acquired:
            kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)


def start_desktop_commander(
    workspace_root: Path = WORKSPACE_ROOT,
    local_appdata: Path | None = None,
) -> StartResult:
    with _startup_mutex() as lock_acquired:
        if not lock_acquired:
            return StartResult(False, True, "Another launcher is already starting the application")

        health = check_api_health(timeout=1)
        if health.available:
            return StartResult(False, True, "Desktop Commander is already running")

        if application_running():
            deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                time.sleep(0.5)
                health = check_api_health(timeout=1)
                if health.available:
                    return StartResult(False, True, "Existing application is now responding")
            return StartResult(
                False,
                True,
                "Application process exists but the API did not respond; no duplicate was started",
            )

        executable = find_application_executable(workspace_root, local_appdata)
        if executable is None:
            command = [sys.executable, "-m", "matin_commander"]
            working_directory = workspace_root
        else:
            command = [str(executable)]
            working_directory = executable.parent

        try:
            subprocess.Popen(command, cwd=str(working_directory), close_fds=True)
        except OSError as exc:
            return StartResult(False, False, f"Application could not be started ({type(exc).__name__})")

        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            time.sleep(0.5)
            health = check_api_health(timeout=1)
            if health.available:
                return StartResult(True, False, "Desktop Commander started; local API is healthy")
        return StartResult(
            True,
            False,
            "Application was started but the local API did not respond before timeout",
        )


def open_configuration(local_appdata: Path | None = None) -> tuple[bool, str]:
    try:
        directory = settings_directory(local_appdata)
    except (OSError, ValueError) as exc:
        return False, f"Configuration path is invalid ({type(exc).__name__})"
    if not directory.is_dir():
        return False, "Configuration folder does not exist; start Desktop Commander first"
    if os.name != "nt" or not hasattr(os, "startfile"):
        return False, "Opening the configuration folder is only supported on Windows"
    try:
        os.startfile(str(directory))
    except OSError as exc:
        return False, f"Configuration folder could not be opened ({type(exc).__name__})"
    return True, f"Opened configuration folder: {directory}"


def _supports_ansi(stream: TextIO) -> bool:
    if not stream.isatty():
        return False
    if os.name != "nt":
        return True

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.argtypes = (wintypes.DWORD,)
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetConsoleMode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    handle = kernel32.GetStdHandle(wintypes.DWORD(-11).value)
    mode = wintypes.DWORD()
    if not handle or not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))


def _color(text: str, code: str, enabled: bool) -> str:
    return f"{code}{text}{ANSI_RESET}" if enabled else text


def render_logo() -> str:
    rows = []
    for row in range(5):
        first = " ".join(_FONT[letter][row] for letter in "MATIN")
        second = " ".join(_FONT[letter][row] for letter in "DESKTOP")
        rows.append(f"  {first}    {second}")
    return "\n".join(rows)


def render_banner(color: bool = True) -> str:
    logo = _color(render_logo(), ANSI_BLUE, color)
    subtitle = _color("  LOCAL AI TOOLS GATEWAY", ANSI_CYAN, color)
    return f"\n{logo}\n\n{subtitle}\n"


def _print_status(label: str, ok: bool, detail: str, color: bool) -> None:
    marker = _color("[ONLINE]", ANSI_GREEN, color) if ok else _color("[OFFLINE]", ANSI_RED, color)
    print(f"{marker} {label}: {detail}")


def run_menu() -> int:
    color = _supports_ansi(sys.stdout)
    print(render_banner(color))
    while True:
        print(_color("  1", ANSI_CYAN, color) + "  Start Desktop Commander")
        print(_color("  2", ANSI_CYAN, color) + "  System Status")
        print(_color("  3", ANSI_CYAN, color) + "  MCP Status")
        print(_color("  4", ANSI_CYAN, color) + "  Open Configuration")
        print(_color("  5", ANSI_CYAN, color) + "  Exit")
        try:
            choice = input("\nSelect an option [1-5]: ").strip()
        except EOFError:
            print("MATIN launcher closed.")
            return 0

        if choice == "1":
            result = start_desktop_commander()
            _print_status("Desktop Commander", result.started or result.already_running, result.detail, color)
        elif choice == "2":
            health = check_api_health()
            _print_status("Local API", health.available, health.detail, color)
            running = application_running()
            _print_status(
                "Application process",
                running,
                "running" if running else "not detected",
                color,
            )
        elif choice == "3":
            status = check_mcp_status()
            _print_status(
                "MCP",
                status.available,
                f"{status.detail} ({status.tool_count} tools)" if status.tool_count else status.detail,
                color,
            )
        elif choice == "4":
            opened, detail = open_configuration()
            _print_status("Configuration", opened, detail, color)
        elif choice == "5":
            print(_color("MATIN DESKTOP - Goodbye.", ANSI_BLUE, color))
            return 0
        else:
            print(_color("Choose an option from 1 to 5.", ANSI_YELLOW, color))
        print()


def main() -> int:
    return run_menu()


if __name__ == "__main__":
    raise SystemExit(main())
