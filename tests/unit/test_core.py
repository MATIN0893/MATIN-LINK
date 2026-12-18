import json
import os
from pathlib import Path
import sys

import pytest

from matin_commander.core.engine import CoreEngine
from matin_commander.security.manager import SecurityError


def test_file_read_write_and_info(engine: CoreEngine, tmp_path: Path) -> None:
    file = tmp_path / "hello.txt"
    written = engine.invoke("write_file", {"path": str(file), "content": "hello"})
    assert written["ok"] is True

    read = engine.invoke("read_file", {"path": str(file)})
    assert read["ok"] is True
    assert read["data"]["content"] == "hello"

    info = engine.invoke("get_file_info", {"path": str(file)})
    assert info["ok"] is True
    assert info["data"]["size"] == 5


def test_write_creates_missing_parent_directories(
    engine: CoreEngine, tmp_path: Path
) -> None:
    file = tmp_path / "nested" / "child" / "hello.txt"

    result = engine.invoke("write_file", {
        "path": str(file), "content": "hello",
    })

    assert result["ok"] is True
    assert file.read_text(encoding="utf-8") == "hello"


def test_read_rejects_opened_file_outside_allowed_root(
    engine: CoreEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("private sentinel", encoding="utf-8")
    outside = tmp_path.parent / f"{tmp_path.name}-outside" / victim.name
    checked_handles = []

    def report_changed_path(_descriptor: int) -> Path:
        checked_handles.append(_descriptor)
        return outside

    monkeypatch.setattr(
        engine.security, "_final_path", report_changed_path, raising=False
    )
    result = engine.invoke("read_file", {"path": str(victim)})

    assert result["ok"] is False
    assert checked_handles
    assert "private sentinel" not in repr(result)


def test_directory_search_and_copy(engine: CoreEngine, tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("needle in text", encoding="utf-8")
    copied = engine.invoke("copy_file", {
        "source": str(source), "destination": str(tmp_path / "copied.txt")
    })
    assert copied["ok"] is True
    assert (tmp_path / "copied.txt").exists()

    search = engine.invoke("search_in_files", {"path": str(tmp_path), "query": "needle"})
    assert search["ok"] is True
    assert search["data"]["matches"]


def test_search_skips_files_denied_by_security(
    engine: CoreEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "visible.txt").write_text("needle visible", encoding="utf-8")
    (tmp_path / ".env").write_text("needle private", encoding="utf-8")
    (tmp_path / "credentials.json").write_text("needle private", encoding="utf-8")
    protected = tmp_path / "protected.txt"
    protected.write_text("needle private", encoding="utf-8")
    validate = engine.security.validate_existing_path

    def validate_path(path, *, write=False):
        if path == protected:
            raise SecurityError("Protected test path")
        return validate(path, write=write)

    monkeypatch.setattr(engine.security, "validate_existing_path", validate_path)
    result = engine.invoke("search_in_files", {"path": str(tmp_path), "query": "needle"})

    assert result["ok"] is True
    assert [Path(match["path"]).name for match in result["data"]["matches"]] == [
        "visible.txt"
    ]


def test_search_rejects_opened_file_outside_allowed_root(
    engine: CoreEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("needle ordinary", encoding="utf-8")
    outside = tmp_path.parent / f"{tmp_path.name}-outside" / victim.name
    checked_handles = []

    def report_changed_path(_descriptor: int) -> Path:
        checked_handles.append(_descriptor)
        return outside

    monkeypatch.setattr(
        engine.security, "_final_path", report_changed_path, raising=False
    )
    result = engine.invoke("search_in_files", {
        "path": str(tmp_path), "query": "needle",
    })

    assert result["ok"] is True
    assert checked_handles
    assert result["data"]["matches"] == []


@pytest.mark.parametrize("overwrite", [False, True])
def test_write_rejects_file_created_during_confirmation(
    engine: CoreEngine, tmp_path: Path, overwrite: bool
) -> None:
    destination = tmp_path / "created-during-confirmation.txt"
    prompts = []

    def confirm(operation: str) -> bool:
        prompts.append(operation)
        destination.write_text("unapproved file", encoding="utf-8")
        return True

    engine.security.confirmation = confirm
    result = engine.invoke("write_file", {
        "path": str(destination), "content": "replacement", "overwrite": overwrite,
    })

    assert result["ok"] is False
    assert destination.read_text(encoding="utf-8") == "unapproved file"
    assert len(prompts) == 1
    record = engine.audit.recent(1)[0]
    assert record["allowed"] == 0
    assert record["success"] == 0
    assert record["confirmation"] == "approved"


def test_write_rejects_changed_parent_before_creating_destination(
    engine: CoreEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = tmp_path / "parent"
    parent.mkdir()
    destination = parent / "new.txt"
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    checked_handles = []
    final_path = engine.security._final_path

    def report_changed_path(_descriptor: int) -> Path:
        checked_handles.append(_descriptor)
        if len(checked_handles) == 1:
            return final_path(_descriptor)
        return outside

    monkeypatch.setattr(engine.security, "_final_path", report_changed_path)
    result = engine.invoke("write_file", {
        "path": str(destination), "content": "approved-root only",
    })

    assert result["ok"] is False
    assert checked_handles
    assert not destination.exists()


def test_write_rejects_untrusted_original_before_confirmation(
    engine: CoreEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "existing.txt"
    destination.write_text("unchanged", encoding="utf-8")
    outside = tmp_path.parent / f"{tmp_path.name}-outside" / destination.name
    checked_handles = []

    def report_changed_path(_descriptor: int) -> Path:
        checked_handles.append(_descriptor)
        return outside

    monkeypatch.setattr(engine.security, "_final_path", report_changed_path)
    result = engine.invoke("write_file", {
        "path": str(destination), "content": "replacement", "overwrite": True,
    })

    assert result["ok"] is False
    assert checked_handles
    assert destination.read_text(encoding="utf-8") == "unchanged"


def test_write_cleans_up_destination_rejected_by_handle_path(
    engine: CoreEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "new.txt"
    outside = tmp_path.parent / f"{tmp_path.name}-outside" / destination.name
    final_path = engine.security._final_path
    checked_handles = 0

    def report_changed_path(descriptor: int) -> Path:
        nonlocal checked_handles
        checked_handles += 1
        if checked_handles >= 3:
            return outside
        return final_path(descriptor)

    monkeypatch.setattr(engine.security, "_final_path", report_changed_path)
    result = engine.invoke("write_file", {
        "path": str(destination), "content": "approved-root only",
    })

    assert result["ok"] is False
    assert checked_handles
    assert not destination.exists()


def test_write_creation_is_exclusive_after_final_path_validation(
    engine: CoreEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "created-before-open.txt"
    validate = engine.security.validate_path
    validations = 0

    def validate_path(path, *, write=False):
        nonlocal validations
        validated = validate(path, write=write)
        validations += 1
        if validations == 3:
            destination.write_text("unapproved file", encoding="utf-8")
        return validated

    monkeypatch.setattr(engine.security, "validate_path", validate_path)
    result = engine.invoke("write_file", {
        "path": str(destination), "content": "replacement",
    })

    assert result["ok"] is False
    assert destination.read_text(encoding="utf-8") == "unapproved file"


def test_write_rejects_existing_file_changed_during_confirmation(
    engine: CoreEngine, tmp_path: Path
) -> None:
    destination = tmp_path / "existing.txt"
    destination.write_text("original", encoding="utf-8")

    def confirm(_operation: str) -> bool:
        destination.write_text("changed during confirmation", encoding="utf-8")
        return True

    engine.security.confirmation = confirm
    result = engine.invoke("write_file", {
        "path": str(destination), "content": "replacement", "overwrite": True,
    })

    assert result["ok"] is False
    assert destination.read_text(encoding="utf-8") == "changed during confirmation"


def test_write_rejects_content_change_with_preserved_mtime(
    engine: CoreEngine, tmp_path: Path
) -> None:
    destination = tmp_path / "existing.txt"
    destination.write_text("original", encoding="utf-8")
    original = destination.stat()

    def confirm(_operation: str) -> bool:
        destination.write_text("modified", encoding="utf-8")
        os.utime(destination, ns=(original.st_atime_ns, original.st_mtime_ns))
        return True

    engine.security.confirmation = confirm
    result = engine.invoke("write_file", {
        "path": str(destination), "content": "replacement", "overwrite": True,
    })

    assert result["ok"] is False
    assert destination.read_text(encoding="utf-8") == "modified"


def test_write_overwrites_unchanged_file_after_confirmation(
    engine: CoreEngine, tmp_path: Path
) -> None:
    destination = tmp_path / "existing.txt"
    destination.write_text("original", encoding="utf-8")

    result = engine.invoke("write_file", {
        "path": str(destination), "content": "replacement", "overwrite": True,
    })

    assert result["ok"] is True
    assert destination.read_text(encoding="utf-8") == "replacement"
    assert engine.audit.recent(1)[0]["confirmation"] == "approved"


def test_copy_overwrite_requires_confirmation(engine: CoreEngine, tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    destination = tmp_path / "destination.txt"
    source.write_text("new content", encoding="utf-8")
    destination.write_text("original content", encoding="utf-8")
    requested: list[str] = []

    def reject(operation: str) -> bool:
        requested.append(operation)
        return False

    engine.security.confirmation = reject
    result = engine.invoke("copy_file", {
        "source": str(source), "destination": str(destination),
    })

    assert result["ok"] is False
    assert destination.read_text(encoding="utf-8") == "original content"
    assert str(destination) in requested[0]
    assert str(destination) not in repr(engine.audit.recent())


def test_write_file_requires_a_fresh_confirmation_each_time(
    engine: CoreEngine, tmp_path: Path
) -> None:
    first = engine.invoke("write_file", {
        "path": str(tmp_path / "first.txt"), "content": "first",
    })
    assert first["ok"] is True
    assert engine.audit.recent(1)[0]["confirmation"] == "approved"

    requested: list[str] = []
    engine.security.confirmation = lambda operation: (
        requested.append(operation) is None and False
    )
    second_path = tmp_path / "second.txt"
    second = engine.invoke("write_file", {
        "path": str(second_path), "content": "second",
    })

    assert second["ok"] is False
    assert not second_path.exists()
    assert len(requested) == 1
    assert str(second_path) in requested[0]
    assert str(tmp_path) in requested[0]
    audit = engine.audit.recent(1)[0]
    assert audit["confirmation"] == "denied"
    assert audit["action"] == "write"
    assert audit["allowed"] == 0
    assert second_path.name not in repr(audit)


def test_computer_and_process_tools(engine: CoreEngine) -> None:
    assert engine.invoke("computer_status")["ok"] is True
    assert engine.invoke("system_info")["ok"] is True
    assert engine.invoke("memory_usage")["ok"] is True
    assert engine.invoke("list_processes")["ok"] is True


def test_arbitrary_execution_tools_are_disabled(engine: CoreEngine, tmp_path: Path) -> None:
    confirmation_requests: list[str] = []

    def request_confirmation(operation: str) -> bool:
        confirmation_requests.append(operation)
        return False

    engine.security.confirmation = request_confirmation
    calls = [
        ("run_powershell", {"command": "Write-Output denied"}),
        ("run_cmd", {"command": "echo denied"}),
        ("run_python", {"code": "print('denied')"}),
        ("run_command", {"executable": sys.executable, "arguments": ["-c", "pass"]}),
        ("run_pytest", {"cwd": str(tmp_path)}),
        ("run_python_tests", {"cwd": str(tmp_path)}),
        ("run_project_tests", {"path": str(tmp_path)}),
    ]

    for name, arguments in calls:
        result = engine.invoke(name, arguments)
        assert result["ok"] is False
        assert "disabled" in result["error"]

    assert confirmation_requests == []
    version = engine.invoke("python_version")
    assert version["ok"] is True
    version_audit = engine.audit.recent(1)[0]
    assert version_audit["exit_code"] == 0
    assert version_audit["duration_seconds"] >= 0
    assert version_audit["working_directory"]
    packages = engine.invoke("pip_list")
    assert packages["ok"] is True
    assert isinstance(json.loads(packages["data"]["stdout"]), list)


def test_subprocess_timeout_kills_process(
    engine: CoreEngine, tmp_path: Path
) -> None:
    result = engine._run(
        sys.executable, ["-c", "import time; time.sleep(5)"],
        cwd=str(tmp_path), timeout=0.1,
    )

    assert result.ok is False
    assert result.error == "Command timed out"
    assert result.data["exit_code"] is not None
    assert result.data["duration_seconds"] < 2


def test_subprocess_output_is_bounded_during_capture(
    engine: CoreEngine, tmp_path: Path
) -> None:
    engine.settings.max_output_chars = 256
    result = engine._run(
        sys.executable,
        ["-c", "import sys; sys.stdout.write('x' * 1000000); sys.stderr.write('y' * 1000000)"],
        cwd=str(tmp_path),
    )

    assert result.ok is True
    assert len(result.data["stdout"]) + len(result.data["stderr"]) <= 256
    assert result.data["output_truncated"] is True


def test_subprocess_output_and_timeout_have_hard_upper_bounds(
    engine: CoreEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import matin_commander.core.engine as engine_module

    captured_timeouts: list[float] = []

    class FakeProcess:
        def __init__(self, *_args, **_kwargs) -> None:
            self.stdout = io.BytesIO(b"x" * 1_100_000)
            self.stderr = io.BytesIO()

        def wait(self, timeout: float) -> int:
            captured_timeouts.append(timeout)
            return 0

        def kill(self) -> None:
            raise AssertionError("The fake process should not be killed")

    monkeypatch.setattr(engine_module.subprocess, "Popen", FakeProcess)
    engine.settings.command_timeout_seconds = 10**9
    engine.settings.max_output_chars = 10**9

    result = engine._run("fake-command", [])

    assert result.ok is True
    assert captured_timeouts[0] <= 300
    assert len(result.data["stdout"]) + len(result.data["stderr"]) <= 1_000_000
    assert result.data["output_truncated"] is True


def test_project_structure_has_a_bounded_width(
    engine: CoreEngine, tmp_path: Path
) -> None:
    for index in range(1001):
        (tmp_path / f"entry-{index:04}.txt").touch()

    result = engine.invoke("read_project_structure", {"path": str(tmp_path)})

    assert result["ok"] is True
    assert len(result["data"]["children"]) == 1000
    assert result["data"]["truncated"] is True
