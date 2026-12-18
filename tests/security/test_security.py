import os
from pathlib import Path
import pytest

from matin_commander.core.engine import CoreEngine
from matin_commander.security.manager import SecurityError, SecurityManager


def test_path_traversal_is_blocked(engine: CoreEngine) -> None:
    result = engine.invoke("read_file", {"path": r"C:\Windows\win.ini"})
    assert result["ok"] is False
    assert "outside allowed roots" in result["error"]


def test_relative_paths_are_blocked(engine: CoreEngine) -> None:
    result = engine.invoke("read_file", {"path": "relative.txt"})
    assert result["ok"] is False
    assert "Relative paths" in result["error"]


def test_confirmation_required_for_destructive_action(tmp_path: Path) -> None:
    security = SecurityManager([tmp_path], confirmation=lambda _operation: False)
    with pytest.raises(SecurityError):
        security.require_confirmation("terminate process")


def test_secret_file_is_blocked(tmp_path: Path) -> None:
    security = SecurityManager([tmp_path])
    with pytest.raises(SecurityError):
        security.validate_path(tmp_path / ".env")


def test_write_outside_allowed_root_is_blocked(
    engine: CoreEngine, tmp_path: Path
) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"

    result = engine.invoke("write_file", {
        "path": str(outside), "content": "must not be written",
    })

    assert result["ok"] is False
    assert "outside allowed roots" in result["error"]
    assert not outside.exists()


def test_mutations_fail_closed_without_gui_confirmation(
    engine: CoreEngine, tmp_path: Path
) -> None:
    engine.security.confirmation = None
    source = tmp_path / "source.txt"
    source.write_text("source", encoding="utf-8")
    new_file = tmp_path / "new.txt"
    new_directory = tmp_path / "new-directory"
    copied = tmp_path / "copied.txt"
    moved = tmp_path / "moved.txt"

    results = [
        engine.invoke("write_file", {"path": str(new_file), "content": "new"}),
        engine.invoke("create_directory", {"path": str(new_directory)}),
        engine.invoke("copy_file", {
            "source": str(source), "destination": str(copied),
        }),
        engine.invoke("move_file", {
            "source": str(source), "destination": str(moved),
        }),
        engine.invoke("create_project", {
            "path": str(tmp_path), "name": "new-project",
        }),
    ]

    assert all(result["ok"] is False for result in results)
    assert not new_file.exists()
    assert not new_directory.exists()
    assert not copied.exists()
    assert source.exists()
    assert not moved.exists()
    assert not (tmp_path / "new-project").exists()
    assert all(item["confirmation"] == "denied" for item in engine.audit.recent(5))


def test_symlink_components_are_rejected(tmp_path: Path) -> None:
    security = SecurityManager([tmp_path])
    target = tmp_path / "target.txt"
    target.write_text("target", encoding="utf-8")
    link = tmp_path / "link.txt"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlink creation is unavailable: {exc}")

    with pytest.raises(SecurityError, match="Symbolic links and junctions"):
        security.validate_existing_path(link)


def test_hard_linked_file_is_rejected_at_allowed_root_boundary(
    tmp_path: Path,
) -> None:
    security = SecurityManager([tmp_path])
    source = tmp_path / "source.txt"
    source.write_text("outside-linked data", encoding="utf-8")
    external_link = tmp_path.parent / f"{tmp_path.name}-linked.txt"
    try:
        os.link(source, external_link)
    except OSError as exc:
        pytest.skip(f"Hard-link creation is unavailable: {exc}")

    try:
        with pytest.raises(SecurityError, match="Hard-linked files"):
            security.validate_existing_path(source)
    finally:
        external_link.unlink(missing_ok=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows path forms only")
def test_unc_and_alternate_data_stream_paths_are_rejected(
    tmp_path: Path,
) -> None:
    security = SecurityManager([tmp_path])

    with pytest.raises(SecurityError, match="Network paths"):
        security.validate_path(r"\\server\share\file.txt")
    with pytest.raises(SecurityError, match="Alternate data streams"):
        security.validate_path(str(tmp_path / "file.txt") + ":stream")
