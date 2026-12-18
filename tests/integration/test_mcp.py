import json
import io
import os
from pathlib import Path
import subprocess
import sys

from matin_commander.core.engine import CoreEngine
from matin_commander.mcp_server import handle_message
import matin_commander.mcp_server as mcp_server


def test_mcp_initialize_list_and_call(
    engine: CoreEngine, tmp_path: Path
) -> None:
    initialized = handle_message(engine, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}
    })
    assert initialized is not None
    assert initialized["result"]["serverInfo"]["name"] == "matin-desktop-commander"

    listed = handle_message(engine, {
        "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}
    })
    assert listed is not None
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert "computer_status" in names
    assert len(names) == 35

    called = handle_message(engine, {
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "computer_status", "arguments": {}},
    })
    assert called is not None
    assert called["result"]["isError"] is False

    fixture = tmp_path / "mcp-readable.txt"
    fixture.write_text("MCP read regression", encoding="utf-8")
    files = handle_message(engine, {
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {
            "name": "list_files",
            "arguments": {"path": str(tmp_path)},
        },
    })
    assert files is not None
    assert files["result"]["isError"] is False
    assert "mcp-readable.txt" in files["result"]["content"][0]["text"]

    read = handle_message(engine, {
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {
            "name": "read_file",
            "arguments": {"path": str(fixture)},
        },
    })
    assert read is not None
    assert read["result"]["isError"] is False
    assert "MCP read regression" in read["result"]["content"][0]["text"]


def test_mcp_initialized_notification_has_no_response(engine: CoreEngine) -> None:
    response = handle_message(engine, {
        "jsonrpc": "2.0", "method": "notifications/initialized"
    })
    assert response is None


def test_stdio_mcp_rejects_oversized_input_line(monkeypatch) -> None:
    input_stream = io.BytesIO(b"x" * 9)
    output_stream = io.BytesIO()
    monkeypatch.setattr(mcp_server, "MAX_MCP_MESSAGE_BYTES", 8)
    monkeypatch.setattr(mcp_server.sys, "stdin", type(
        "Input", (), {"buffer": input_stream},
    )())
    monkeypatch.setattr(mcp_server.sys, "stdout", type(
        "Output", (), {"buffer": output_stream},
    )())
    monkeypatch.setattr(mcp_server, "build_engine", lambda: object())

    mcp_server.main()

    response = json.loads(output_stream.getvalue().decode("utf-8"))
    assert response["error"]["code"] == -32700
    assert response["error"]["message"] == "Request line exceeds size limit"


def test_mcp_file_changes_fail_closed_without_gui_confirmation(
    engine: CoreEngine,
    tmp_path: Path,
) -> None:
    engine.security.confirmation = None
    destination = tmp_path / "mcp-created.txt"

    response = handle_message(engine, {
        "jsonrpc": "2.0", "id": 8, "method": "tools/call",
        "params": {
            "name": "create_directory",
            "arguments": {"path": str(destination)},
        },
    })

    assert response is not None
    assert response["result"]["isError"] is True
    assert not destination.exists()
    audit = engine.audit.recent(1)[0]
    assert audit["confirmation"] == "denied"
    assert audit["action"] == "write"


def test_mcp_module_cli_serves_stdio_requests(tmp_path: Path) -> None:
    (tmp_path / "MATIN DESKTOP COMMANDER").mkdir()
    environment = os.environ.copy()
    environment["LOCALAPPDATA"] = str(tmp_path)
    requests = "\n".join((
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
        "",
    ))
    result = subprocess.run(
        [sys.executable, "-m", "matin_commander.mcp_server"],
        input=requests,
        capture_output=True,
        check=False,
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        text=True,
        timeout=20,
    )

    assert result.returncode == 0, result.stderr
    responses = [json.loads(line) for line in result.stdout.splitlines()]
    assert responses[0]["result"]["serverInfo"]["name"] == "matin-desktop-commander"
    assert len(responses[1]["result"]["tools"]) == 35


def test_mcp_stdio_handles_unicode_and_sequential_tool_calls(tmp_path: Path) -> None:
    project = tmp_path / "MATIN DESKTOP COMMANDER" / "Проект"
    project.mkdir(parents=True)
    (project / "отчёт.txt").write_text("готово", encoding="utf-8")

    environment = os.environ.copy()
    environment["LOCALAPPDATA"] = str(tmp_path)
    environment["PYTHONIOENCODING"] = "cp1251"
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "list_files", "arguments": {"path": str(project)}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "read_project_structure", "arguments": {"path": str(project)}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
         "params": {"name": "computer_status", "arguments": {}}},
    ]
    payload = b"\n".join(
        json.dumps(request, ensure_ascii=False).encode("utf-8")
        for request in requests
    ) + b"\n"
    result = subprocess.run(
        [sys.executable, "-m", "matin_commander.mcp_server"],
        input=payload,
        capture_output=True,
        check=False,
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        timeout=20,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    responses = [
        json.loads(line)
        for line in result.stdout.decode("utf-8").splitlines()
    ]
    assert [response["id"] for response in responses] == [1, 2, 3, 4, 5]
    assert len(responses[1]["result"]["tools"]) == 35
    files = json.loads(responses[2]["result"]["content"][0]["text"])
    assert files["data"]["entries"][0]["name"] == "отчёт.txt"
    structure = json.loads(responses[3]["result"]["content"][0]["text"])
    assert structure["data"]["children"][0]["name"] == "отчёт.txt"
    assert responses[4]["result"]["isError"] is False
