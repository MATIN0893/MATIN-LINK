from __future__ import annotations

from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import asdict, dataclass
import hashlib
import importlib.metadata
import heapq
import io
import json
import locale
import math
import os
from pathlib import Path
import stat
import threading
from typing import Any, Callable
import platform
import shutil
import subprocess
import time

import psutil

from matin_commander.config import Settings
from matin_commander.security.manager import SecurityError, SecurityManager
from matin_commander.storage.audit import AuditStore

MAX_COMMAND_TIMEOUT_SECONDS = 300
MAX_CAPTURED_OUTPUT_BYTES = 1_000_000


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class _InvocationAudit:
    action: str
    working_directory: str
    confirmation: str = "not_requested"
    allowed: bool = True


class CoreEngine:
    ARBITRARY_EXECUTION_ENABLED = False
    EXECUTION_DISABLED_ERROR = (
        "Arbitrary command and test execution is disabled until OS-level "
        "isolation is implemented"
    )
    EXECUTION_TOOLS = {
        "run_powershell", "run_cmd", "run_python", "run_command",
        "run_pytest", "run_python_tests", "run_project_tests",
    }
    WRITE_TOOLS = {
        "write_file", "create_directory", "copy_file", "move_file",
        "create_project",
    }

    def __init__(
        self,
        settings: Settings,
        security: SecurityManager,
        audit: AuditStore,
        confirmation: Callable[[str], bool] | None = None,
    ) -> None:
        self.settings = settings
        self.security = security
        self.audit = audit
        self.confirmation = confirmation
        self._invocation_audit: ContextVar[_InvocationAudit | None] = ContextVar(
            f"matin_audit_{id(self)}", default=None
        )
        self.tools: dict[str, Callable[..., ToolResult]] = {
            "computer_status": self.computer_status,
            "system_info": self.system_info,
            "disk_usage": self.disk_usage,
            "memory_usage": self.memory_usage,
            "process_list": self.process_list,
            "list_files": self.list_files,
            "read_file": self.read_file,
            "write_file": self.write_file,
            "create_directory": self.create_directory,
            "search_files": self.search_files,
            "search_in_files": self.search_in_files,
            "get_file_info": self.get_file_info,
            "copy_file": self.copy_file,
            "move_file": self.move_file,
            "run_powershell": self.run_powershell,
            "run_cmd": self.run_cmd,
            "run_python": self.run_python,
            "run_command": self.run_command,
            "git_status": self.git_status,
            "git_diff": self.git_diff,
            "git_log": self.git_log,
            "git_branch_list": self.git_branch_list,
            "git_show": self.git_show,
            "python_version": self.python_version,
            "pip_list": self.pip_list,
            "run_pytest": self.run_pytest,
            "run_python_tests": self.run_python_tests,
            "inspect_python_project": self.inspect_python_project,
            "list_processes": self.list_processes,
            "process_info": self.process_info,
            "terminate_process": self.terminate_process,
            "create_project": self.create_project,
            "inspect_project": self.inspect_project,
            "read_project_structure": self.read_project_structure,
            "run_project_tests": self.run_project_tests,
        }

    def invoke(self, name: str, arguments: dict[str, Any] | None = None) -> dict:
        if arguments is None:
            arguments = {}
        elif not isinstance(arguments, dict):
            self.audit.record(
                name,
                False,
                False,
                "Arguments must be an object",
                action=self._action_type(name),
                working_directory=os.getcwd(),
                result="failed",
                confirmation="not_requested",
            )
            return ToolResult(False, error="Arguments must be an object").to_dict()
        action = self._action_type(name)
        working_directory = arguments.get("cwd")
        if not isinstance(working_directory, str) or not working_directory:
            working_directory = os.getcwd()
        context = _InvocationAudit(action, working_directory)
        token = self._invocation_audit.set(context)
        started = time.monotonic()
        try:
            if name not in self.tools:
                context.allowed = False
                result = ToolResult(False, error=f"Unknown tool: {name}")
            else:
                result = self.tools[name](**arguments)
        except TypeError as exc:
            context.allowed = False
            result = ToolResult(False, error=f"Invalid arguments: {exc}")
        except SecurityError as exc:
            context.allowed = False
            result = ToolResult(False, error=str(exc))
        except (ValueError, FileNotFoundError) as exc:
            context.allowed = False
            result = ToolResult(False, error=str(exc))
        except Exception as exc:
            context.allowed = False
            result = ToolResult(False, error=f"{type(exc).__name__}: {exc}")
        elapsed = time.monotonic() - started
        data = result.data if isinstance(result.data, dict) else {}
        duration = data.get("duration_seconds", elapsed)
        if not isinstance(duration, (int, float)) or duration <= 0:
            duration = elapsed
        exit_code = data.get("exit_code")
        if not isinstance(exit_code, int):
            exit_code = None
        try:
            self.audit.record(
                name,
                context.allowed,
                result.ok,
                "Completed" if result.ok else "Operation failed",
                action=context.action,
                working_directory=context.working_directory,
                result="succeeded" if result.ok else "failed",
                exit_code=exit_code,
                duration_seconds=duration,
                confirmation=context.confirmation,
            )
        finally:
            self._invocation_audit.reset(token)
        return result.to_dict()

    def _action_type(self, name: str) -> str:
        if name in self.EXECUTION_TOOLS:
            return "execution"
        if name in self.WRITE_TOOLS:
            return "write"
        if name in {"terminate_process"}:
            return "process_control"
        return "read" if name in self.tools else "unknown"

    def _require_confirmation(self, operation: str) -> None:
        context = self._invocation_audit.get()
        if context is not None:
            context.confirmation = "requested"
        try:
            self.security.require_confirmation(operation)
        except SecurityError:
            if context is not None:
                context.confirmation = "denied"
                context.allowed = False
            raise
        except Exception:
            if context is not None:
                context.confirmation = "error"
                context.allowed = False
            raise
        if context is not None:
            context.confirmation = "approved"

    def _execution_disabled(self) -> ToolResult:
        context = self._invocation_audit.get()
        if context is not None:
            context.allowed = False
        return ToolResult(False, error=self.EXECUTION_DISABLED_ERROR)

    def _run(
        self,
        executable: str,
        arguments: list[str],
        *,
        cwd: str | None = None,
        timeout: int | None = None,
        env: dict[str, str] | None = None,
    ) -> ToolResult:
        if cwd:
            cwd_path = self.security.validate_existing_path(cwd)
            cwd = str(cwd_path)
        timeout_seconds = (
            self.settings.command_timeout_seconds if timeout is None else timeout
        )
        if (
            not isinstance(timeout_seconds, (int, float))
            or isinstance(timeout_seconds, bool)
            or not math.isfinite(timeout_seconds)
        ):
            raise ValueError("timeout must be a finite number")
        if timeout_seconds <= 0:
            raise ValueError("timeout must be positive")
        timeout_seconds = min(float(timeout_seconds), MAX_COMMAND_TIMEOUT_SECONDS)

        if (
            not isinstance(self.settings.max_output_chars, int)
            or isinstance(self.settings.max_output_chars, bool)
        ):
            raise ValueError("max_output_chars must be an integer")
        limit = min(
            max(0, self.settings.max_output_chars),
            MAX_CAPTURED_OUTPUT_BYTES,
        )
        captured = 0
        truncated = False
        lock = threading.Lock()
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        reader_errors: list[OSError] = []

        def drain(stream, chunks: list[bytes]) -> None:
            nonlocal captured, truncated
            try:
                while True:
                    chunk = stream.read(8192)
                    if not chunk:
                        return
                    with lock:
                        remaining = max(0, limit - captured)
                        kept = chunk[:remaining]
                        if kept:
                            chunks.append(kept)
                            captured += len(kept)
                        if len(kept) < len(chunk):
                            truncated = True
            except OSError as exc:
                reader_errors.append(exc)

        started = time.monotonic()
        process = subprocess.Popen(
            [executable, *arguments],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            env=env,
            close_fds=True,
        )
        if process.stdout is None or process.stderr is None:
            process.kill()
            raise RuntimeError("Subprocess output pipes could not be created")

        readers = [
            threading.Thread(
                target=drain, args=(process.stdout, stdout_chunks), daemon=True
            ),
            threading.Thread(
                target=drain, args=(process.stderr, stderr_chunks), daemon=True
            ),
        ]
        for reader in readers:
            reader.start()
        timed_out = False
        try:
            return_code = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            return_code = process.wait()
        for reader in readers:
            reader.join(timeout=1)

        encoding = locale.getpreferredencoding(False)
        stdout = b"".join(stdout_chunks).decode(encoding, errors="replace")
        stderr = b"".join(stderr_chunks).decode(encoding, errors="replace")
        duration = round(time.monotonic() - started, 3)
        data = {
            "exit_code": return_code,
            "stdout": stdout,
            "stderr": stderr,
            "duration_seconds": duration,
            "output_truncated": truncated,
        }
        if reader_errors:
            return ToolResult(False, data=data, error="Failed to capture command output")
        if timed_out:
            return ToolResult(False, data=data, error="Command timed out")
        return ToolResult(
            return_code == 0,
            data=data,
            error=None if return_code == 0 else f"Command exited with {return_code}",
        )

    # Computer
    def computer_status(self) -> ToolResult:
        return ToolResult(True, {"online": True, "platform": platform.platform(),
                                 "boot_time": psutil.boot_time()})

    def system_info(self) -> ToolResult:
        return ToolResult(True, {
            "system": platform.system(), "release": platform.release(),
            "version": platform.version(), "machine": platform.machine(),
            "processor": platform.processor(),
        })

    def disk_usage(self, path: str) -> ToolResult:
        validated = self.security.validate_existing_path(path)
        usage = shutil.disk_usage(validated)
        return ToolResult(True, {"total": usage.total, "used": usage.used,
                                 "free": usage.free, "path": str(validated)})

    def memory_usage(self) -> ToolResult:
        memory = psutil.virtual_memory()
        return ToolResult(True, {"total": memory.total, "available": memory.available,
                                 "used": memory.used, "percent": memory.percent})

    def process_list(self) -> ToolResult:
        return self.list_processes()

    # Files
    def list_files(self, path: str, recursive: bool = False) -> ToolResult:
        root = self.security.validate_existing_path(path)
        if not root.is_dir():
            raise ValueError("Path is not a directory")
        entries = []
        for item, is_dir, size in self._walk_entries(root, recursive):
            entries.append({"name": item.name, "path": str(item),
                            "is_dir": is_dir, "size": size})
            if len(entries) >= 10_000:
                break
        return ToolResult(True, {"path": str(root), "entries": entries})

    def _walk_entries(
        self, root: Path, recursive: bool
    ) -> Iterator[tuple[Path, bool, int]]:
        pending = [root]
        while pending:
            directory = pending.pop()
            for item in directory.iterdir():
                info = item.lstat()
                reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                if stat.S_ISLNK(info.st_mode) or (
                    getattr(info, "st_file_attributes", 0) & reparse_flag
                ):
                    continue
                is_dir = stat.S_ISDIR(info.st_mode)
                yield item, is_dir, info.st_size
                if recursive and is_dir:
                    pending.append(item)

    def read_file(self, path: str) -> ToolResult:
        file = self.security.validate_existing_path(path)
        if not file.is_file():
            raise ValueError("Path is not a file")
        descriptor, file = self.security.open_validated(file, os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as source:
            size = os.fstat(source.fileno()).st_size
            self.security.validate_file_size(size)
            content = source.read(self.security.max_file_size_bytes + 1)
        self.security.validate_file_size(len(content))
        return ToolResult(True, {
            "path": str(file),
            "content": content.decode("utf-8", errors="replace"),
        })

    def write_file(self, path: str, content: str, overwrite: bool = False) -> ToolResult:
        file = self.security.validate_path(path, write=True)
        content_bytes = content.encode("utf-8")
        if len(content_bytes) > self.settings.max_file_size_bytes:
            raise SecurityError("Content exceeds the maximum allowed size")
        try:
            original = file.stat()
        except FileNotFoundError:
            original = None
        if original is not None and not overwrite:
            raise ValueError("File exists; set overwrite=true")
        original_digest = None
        if original is not None:
            try:
                descriptor, _ = self.security.open_validated(file, os.O_RDONLY)
            except FileNotFoundError as exc:
                raise SecurityError("Destination changed before confirmation") from exc
            with os.fdopen(descriptor, "rb") as source:
                original = os.fstat(source.fileno())
                original_digest = hashlib.file_digest(source, "sha256").digest()
        operation = "Overwrite file" if original is not None else "Create file"
        self._require_confirmation(
            f"{operation}: {file}\nWorking directory: {Path.cwd()}"
        )
        if self.security.validate_path(path, write=True) != file:
            raise SecurityError("Destination changed after confirmation")
        self.security.ensure_parent_directories(file)
        if self.security.validate_path(path, write=True) != file:
            raise SecurityError("Destination changed after confirmation")
        if original is None:
            try:
                descriptor, _ = self.security.open_validated(
                    file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, write=True
                )
            except FileExistsError as exc:
                raise SecurityError("Destination changed after confirmation") from exc
            with io.TextIOWrapper(
                os.fdopen(descriptor, "wb"), encoding="utf-8"
            ) as destination:
                destination.write(content)
                destination.flush()
                written_size = os.fstat(destination.fileno()).st_size
        else:
            try:
                descriptor, _ = self.security.open_validated(
                    file, os.O_RDWR, write=True
                )
            except FileNotFoundError as exc:
                raise SecurityError("Destination changed after confirmation") from exc
            with os.fdopen(descriptor, "r+b") as destination:
                current_digest = hashlib.file_digest(destination, "sha256").digest()
                try:
                    current_path = file.stat()
                except FileNotFoundError as exc:
                    raise SecurityError("Destination changed after confirmation") from exc
                current_handle = os.fstat(destination.fileno())
                fields = ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns")
                if (
                    any(getattr(current_path, field) != getattr(original, field)
                        or getattr(current_handle, field) != getattr(original, field)
                        for field in fields)
                    or current_path.st_ctime_ns != original.st_ctime_ns
                    or current_digest != original_digest
                ):
                    raise SecurityError("Destination changed after confirmation")
                destination.seek(0)
                destination.truncate()
                with io.TextIOWrapper(destination, encoding="utf-8") as text:
                    text.write(content)
                    text.flush()
                    written_size = os.fstat(text.fileno()).st_size
        return ToolResult(True, {"path": str(file), "bytes": written_size})

    def create_directory(self, path: str) -> ToolResult:
        directory = self.security.validate_path(path, write=True)
        self._require_confirmation(
            f"Create directory: {directory}\nWorking directory: {Path.cwd()}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        return ToolResult(True, {"path": str(directory)})

    def search_files(self, path: str, pattern: str) -> ToolResult:
        root = self.security.validate_existing_path(path)
        if not root.is_dir():
            raise ValueError("Path is not a directory")
        matches = []
        for item, _is_dir, _size in self._walk_entries(root, True):
            if item.match(pattern):
                matches.append(str(item))
                if len(matches) >= 10_000:
                    break
        return ToolResult(True, {"matches": matches})

    def search_in_files(self, path: str, query: str, glob: str = "*") -> ToolResult:
        root = self.security.validate_existing_path(path)
        if not root.is_dir():
            raise ValueError("Path is not a directory")
        matches = []
        for file, is_dir, size in self._walk_entries(root, True):
            if is_dir:
                continue
            if not file.match(glob) or size > self.settings.max_file_size_bytes:
                continue
            try:
                descriptor, file = self.security.open_validated(file, os.O_RDONLY)
            except (FileNotFoundError, SecurityError):
                continue
            with os.fdopen(descriptor, "rb") as source:
                size = os.fstat(source.fileno()).st_size
                if size > self.settings.max_file_size_bytes:
                    continue
                content = source.read(self.settings.max_file_size_bytes + 1)
            if len(content) > self.settings.max_file_size_bytes:
                continue
            text = io.TextIOWrapper(io.BytesIO(content), errors="replace").read()
            for number, line in enumerate(text.splitlines(), 1):
                if query.lower() in line.lower():
                    matches.append({
                        "path": str(file), "line": number, "text": line[:500]
                    })
                    if len(matches) >= 10_000:
                        return ToolResult(True, {"matches": matches})
        return ToolResult(True, {"matches": matches})

    def get_file_info(self, path: str) -> ToolResult:
        file = self.security.validate_existing_path(path)
        stat = file.stat()
        return ToolResult(True, {"path": str(file), "size": stat.st_size,
                                 "is_file": file.is_file(), "is_dir": file.is_dir(),
                                 "modified": stat.st_mtime})

    def copy_file(self, source: str, destination: str) -> ToolResult:
        src = self.security.validate_existing_path(source)
        dst = self.security.validate_path(destination, write=True)
        if not src.is_file():
            raise ValueError("Source is not a file")
        self.security.validate_file_size(src.stat().st_size)
        operation = "Overwrite destination" if dst.exists() else "Copy file"
        self._require_confirmation(
            f"{operation}: {src}\nDestination: {dst}\n"
            f"Working directory: {Path.cwd()}"
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return ToolResult(True, {"source": str(src), "destination": str(dst)})

    def move_file(self, source: str, destination: str) -> ToolResult:
        src = self.security.validate_existing_path(source)
        dst = self.security.validate_path(destination, write=True)
        if not src.is_file():
            raise ValueError("Source is not a file")
        operation = "Overwrite destination" if dst.exists() else "Move file"
        self._require_confirmation(
            f"{operation}: {src}\nDestination: {dst}\n"
            f"Working directory: {Path.cwd()}"
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return ToolResult(True, {"source": str(src), "destination": str(dst)})

    # Terminal
    def run_powershell(self, command: str, cwd: str | None = None) -> ToolResult:
        if not self.ARBITRARY_EXECUTION_ENABLED:
            return self._execution_disabled()
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command must be non-empty")
        self._require_confirmation(
            f"Execute PowerShell command:\n{command}\n"
            f"Working directory: {cwd or Path.cwd()}"
        )
        return self._run("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", command], cwd=cwd)

    def run_cmd(self, command: str, cwd: str | None = None) -> ToolResult:
        if not self.ARBITRARY_EXECUTION_ENABLED:
            return self._execution_disabled()
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command must be non-empty")
        self._require_confirmation(
            f"Execute CMD command:\n{command}\n"
            f"Working directory: {cwd or Path.cwd()}"
        )
        return self._run("cmd.exe", ["/d", "/s", "/c", command], cwd=cwd)

    def run_python(self, code: str, cwd: str | None = None) -> ToolResult:
        if not self.ARBITRARY_EXECUTION_ENABLED:
            return self._execution_disabled()
        if not isinstance(code, str) or not code.strip():
            raise ValueError("code must be non-empty")
        self._require_confirmation(
            f"Execute Python code:\n{code}\n"
            f"Working directory: {cwd or Path.cwd()}"
        )
        return self._run("python", ["-c", code], cwd=cwd)

    def run_command(self, executable: str, arguments: list[str] | None = None,
                    cwd: str | None = None) -> ToolResult:
        if not self.ARBITRARY_EXECUTION_ENABLED:
            return self._execution_disabled()
        if not isinstance(executable, str) or not executable.strip():
            raise ValueError("executable must be non-empty")
        self._require_confirmation(
            f"Execute external command:\n{executable} {arguments or []}\n"
            f"Working directory: {cwd or Path.cwd()}"
        )
        return self._run(executable, arguments or [], cwd=cwd)

    # Git
    def _git(self, cwd: str, arguments: list[str]) -> ToolResult:
        git_environment = os.environ.copy()
        for key in list(git_environment):
            if key.upper().startswith("GIT_"):
                git_environment.pop(key)
        git_environment.update({
            "GIT_CONFIG_COUNT": "0",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_PAGER": "cat",
            "PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
        })
        return self._run(
            "git",
            ["-c", "core.fsmonitor=false", "-c", "core.pager=cat", *arguments],
            cwd=cwd,
            env=git_environment,
        )

    def git_status(self, cwd: str) -> ToolResult:
        return self._git(cwd, ["status", "--short", "--branch"])

    def git_diff(self, cwd: str, staged: bool = False) -> ToolResult:
        args = ["diff", "--stat"] if not staged else ["diff", "--cached", "--stat"]
        return self._git(cwd, args)

    def git_log(self, cwd: str, limit: int = 20) -> ToolResult:
        limit = max(1, min(int(limit), 100))
        return self._git(cwd, ["log", f"-n{limit}", "--oneline"])

    def git_branch_list(self, cwd: str) -> ToolResult:
        return self._git(cwd, ["branch", "--list"])

    def git_show(self, cwd: str, revision: str = "HEAD") -> ToolResult:
        if revision.strip().startswith("-"):
            raise ValueError("Invalid revision")
        return self._git(cwd, ["show", "--stat", "--oneline", revision])

    # Python
    def python_version(self) -> ToolResult:
        started = time.monotonic()
        output = f"Python {platform.python_version()}\n"
        limit = max(0, self.settings.max_output_chars)
        return ToolResult(True, {
            "exit_code": 0,
            "stdout": output[:limit],
            "stderr": "",
            "duration_seconds": round(time.monotonic() - started, 3),
            "output_truncated": len(output) > limit,
        })

    def pip_list(self) -> ToolResult:
        started = time.monotonic()
        packages = sorted(
            (
                {
                    "name": distribution.metadata.get("Name", "unknown"),
                    "version": distribution.version,
                }
                for distribution in importlib.metadata.distributions()
            ),
            key=lambda package: str(package["name"]).casefold(),
        )
        output = json.dumps(packages, ensure_ascii=False)
        limit = max(0, self.settings.max_output_chars)
        return ToolResult(True, {
            "exit_code": 0,
            "stdout": output[:limit],
            "stderr": "",
            "duration_seconds": round(time.monotonic() - started, 3),
            "output_truncated": len(output) > limit,
        })

    def run_pytest(self, cwd: str, args: list[str] | None = None) -> ToolResult:
        if not self.ARBITRARY_EXECUTION_ENABLED:
            return self._execution_disabled()
        self._require_confirmation(
            f"Run project tests in {cwd} with arguments {args or []}\n"
            f"Working directory: {cwd}"
        )
        return self._run("python", ["-m", "pytest", *(args or [])], cwd=cwd)

    def run_python_tests(self, cwd: str) -> ToolResult:
        return self.run_pytest(cwd)

    def inspect_python_project(self, cwd: str) -> ToolResult:
        root = self.security.validate_existing_path(cwd)
        if not root.is_dir():
            raise ValueError("cwd is not a directory")
        markers = [name for name in ("pyproject.toml", "setup.cfg", "requirements.txt",
                                     "pytest.ini", "tox.ini") if (root / name).exists()]
        return ToolResult(True, {"path": str(root), "markers": markers})

    # Processes
    def list_processes(self) -> ToolResult:
        processes = []
        for process in psutil.process_iter(["pid", "name", "username", "status"]):
            try:
                processes.append(process.info)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return ToolResult(True, {"processes": processes[:5000]})

    def process_info(self, pid: int) -> ToolResult:
        pid = int(pid)
        process = psutil.Process(pid)
        with process.oneshot():
            data = {"pid": pid, "name": process.name(), "status": process.status(),
                    "cpu_percent": process.cpu_percent(), "memory_rss": process.memory_info().rss,
                    "create_time": process.create_time()}
        return ToolResult(True, data)

    def terminate_process(self, pid: int) -> ToolResult:
        pid = int(pid)
        if not self.settings.allow_process_terminate:
            raise SecurityError("Process termination is disabled")
        self._require_confirmation(
            f"Terminate process PID {pid}\nWorking directory: {Path.cwd()}"
        )
        process = psutil.Process(pid)
        process.terminate()
        return ToolResult(True, {"pid": pid, "action": "terminate"})

    # Projects
    def create_project(self, path: str, name: str = "project") -> ToolResult:
        if not name or Path(name).name != name:
            raise ValueError("Invalid project name")
        root = self.security.validate_path(Path(path) / name, write=True)
        self._require_confirmation(
            f"Create project: {root}\nWorking directory: {Path.cwd()}"
        )
        root.mkdir(parents=True, exist_ok=False)
        (root / "README.md").write_text(f"# {name}\n", encoding="utf-8")
        (root / ".gitignore").write_text("__pycache__/\n*.pyc\n.venv/\n", encoding="utf-8")
        return ToolResult(True, {"path": str(root)})

    def inspect_project(self, path: str) -> ToolResult:
        root = self.security.validate_existing_path(path)
        if not root.is_dir():
            raise ValueError("Path is not a directory")
        return ToolResult(True, {"path": str(root), "python_project":
                                 any((root / marker).exists() for marker in
                                     ("pyproject.toml", "setup.py", "requirements.txt")),
                                 "git_project": (root / ".git").exists()})

    def read_project_structure(self, path: str, max_depth: int = 3) -> ToolResult:
        root = self.security.validate_existing_path(path)
        max_depth = max(1, min(int(max_depth), 10))
        node_limit = 10_000
        node_count = 1

        def build(directory: Path, depth: int) -> dict:
            nonlocal node_count
            result = {"name": directory.name, "type": "directory", "children": []}
            if depth >= max_depth:
                return result
            candidates = heapq.nsmallest(
                1001, directory.iterdir(), key=lambda item: item.name.lower()
            )
            children = candidates[:1000]
            for child in children:
                if node_count >= node_limit:
                    result["truncated"] = True
                    break
                info = child.lstat()
                reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                if stat.S_ISLNK(info.st_mode) or (
                    getattr(info, "st_file_attributes", 0) & reparse_flag
                ):
                    continue
                node_count += 1
                if stat.S_ISDIR(info.st_mode):
                    result["children"].append(build(child, depth + 1))
                else:
                    result["children"].append({"name": child.name, "type": "file"})
            if len(candidates) > 1000:
                result["truncated"] = True
            return result

        return ToolResult(True, build(root, 0))

    def run_project_tests(self, path: str) -> ToolResult:
        return self.run_pytest(path)
