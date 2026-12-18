from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
import zipfile

import pytest

from matin_commander.core.engine import CoreEngine


ROOT = Path(__file__).resolve().parents[2]
PORTABLE = ROOT / "dist" / "MATIN-Desktop-Commander-Portable"
PORTABLE_ZIP = ROOT / "dist" / "MATIN-Desktop-Commander-Portable.zip"
VERSIONED_PORTABLE_ZIP = ROOT / "dist" / "MATIN-Desktop-Commander-0.1.0-Windows-x64-Portable.zip"
REQUIRED_FILES = {
    "MATIN Desktop Commander.exe",
    "MATIN-LAUNCHER.bat",
    "MATIN-START.bat",
    "MATIN-POWERSHELL.txt",
    "MATIN-START-HERE-RU-EN.txt",
    "INSTALL_AND_START.ps1",
    "INSTALL_AND_START_POWERSHELL.txt",
    "README.txt",
    "UNINSTALL.ps1",
    "VERSION.txt",
}


def _read(name: str) -> str:
    return (PORTABLE / name).read_text(encoding="utf-8")


def test_portable_package_has_expected_files_and_no_user_data() -> None:
    package_files = [path for path in PORTABLE.rglob("*") if path.is_file()]
    actual_files = {path.name for path in package_files}

    assert REQUIRED_FILES <= actual_files
    assert not any(path.suffix.lower() in {".db", ".sqlite", ".sqlite3"} for path in package_files)
    assert not any(path.name.lower() in {"settings.json", "remote.json"} for path in package_files)


def test_universal_launch_assets_match_workspace_files() -> None:
    for name in ("MATIN-LAUNCHER.bat", "MATIN-POWERSHELL.txt", "MATIN-START-HERE-RU-EN.txt"):
        assert (PORTABLE / name).read_bytes() == (ROOT / name).read_bytes()


def test_version_manifest_matches_packaged_executable() -> None:
    manifest = _read("VERSION.txt")
    digest = hashlib.sha256((PORTABLE / "MATIN Desktop Commander.exe").read_bytes()).hexdigest().upper()

    assert "Version: 0.1.0" in manifest
    assert f"SHA-256: {digest}" in manifest


def test_portable_zip_contains_the_complete_clean_package() -> None:
    with zipfile.ZipFile(PORTABLE_ZIP) as archive:
        files = [name for name in archive.namelist() if not name.endswith("/")]

    filenames = {name.replace("\\", "/").rsplit("/", 1)[-1] for name in files}
    assert REQUIRED_FILES <= filenames
    assert len(files) == len(REQUIRED_FILES)
    assert not any(name.lower().endswith((".db", ".sqlite", ".sqlite3", ".json")) for name in files)


def test_versioned_release_zip_matches_the_portable_package() -> None:
    assert VERSIONED_PORTABLE_ZIP.is_file()
    with zipfile.ZipFile(VERSIONED_PORTABLE_ZIP) as archive:
        entries = {
            Path(name).name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in archive.namelist()
            if not name.endswith("/")
        }

    package_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in PORTABLE.iterdir()
        if path.is_file()
    }
    assert entries == package_hashes


def test_public_mcp_catalog_matches_the_core_tool_registry(
    engine: CoreEngine,
) -> None:
    catalog = (ROOT / "MCP_TOOLS.md").read_text(encoding="utf-8")
    documented_names = set(
        re.findall(r"^\|\s*`([^`]+)`\s*\|", catalog, flags=re.MULTILINE)
    )

    assert len(documented_names) == 35
    assert documented_names == set(engine.tools)


def test_public_docs_avoid_workspace_paths_and_ignore_local_artifacts() -> None:
    public_docs = (
        "README.md",
        "README_RU.md",
        "INSTALLATION.md",
        "SECURITY.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "ARCHITECTURE.md",
        "MCP_TOOLS.md",
        "AI_INTEGRATION.md",
        "RELEASE_NOTES.md",
        "MATIN_LINK_V1_REQUIREMENTS.md",
    )
    for name in public_docs:
        text = (ROOT / name).read_text(encoding="utf-8")
        assert re.search(r"\b[A-Z]:[\\/]", text, flags=re.IGNORECASE) is None

    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "/build/" in ignore
    assert "/dist/" in ignore
    assert "/.vscode/mcp.json" in ignore
    assert "settings.json" in ignore
    assert "*.db" in ignore


def test_vscode_token_launcher_uses_relocatable_paths() -> None:
    launcher = (ROOT / "Start-VSCodeWithMatinToken.ps1").read_text(
        encoding="utf-8"
    )

    assert "$workspace = $PSScriptRoot" in launcher
    assert "Get-Command 'Code.exe'" in launcher
    assert re.search(r"\b[A-Z]:\\Users\\", launcher, flags=re.IGNORECASE) is None
    assert re.search(r"\b[A-Z]:\\MATIN_[A-Z0-9_-]+", launcher, flags=re.IGNORECASE) is None


def test_legacy_bat_delegates_to_universal_launcher() -> None:
    launcher = _read("MATIN-START.bat")

    assert 'set "MATIN_LAUNCHER=%~dp0MATIN-LAUNCHER.bat"' in launcher
    assert 'call "%MATIN_LAUNCHER%"' in launcher


def test_powershell_installer_is_per_user_and_creates_shortcuts() -> None:
    installer = _read("INSTALL_AND_START.ps1")

    assert "Join-Path $env:LOCALAPPDATA 'Programs\\MATIN Desktop Commander'" in installer
    assert "Copy-Item -LiteralPath $sourceExe" in installer
    assert "GetFolderPath('Programs')" in installer
    assert "GetFolderPath('Desktop')" in installer
    assert "CreateShortcut" in installer
    assert "Start-Process -FilePath $targetExe" in installer
    assert "Set-ExecutionPolicy" not in installer


def test_uninstaller_removes_only_app_files_and_preserves_user_data() -> None:
    uninstaller = _read("UNINSTALL.ps1")

    assert "$targetExe = Join-Path $installDir 'MATIN Desktop Commander.exe'" in uninstaller
    assert "Remove-Item -LiteralPath $targetExe -Force" in uninstaller
    assert "Remove-Item -LiteralPath $shortcutPath -Force" in uninstaller
    assert "MATIN DESKTOP COMMANDER" in uninstaller
    assert "-Recurse" not in uninstaller
    assert "Remove-Item" not in uninstaller.split("MATIN DESKTOP COMMANDER", 1)[-1]


def test_powershell_instructions_cover_required_operations() -> None:
    instructions = _read("INSTALL_AND_START_POWERSHELL.txt")

    for required in (
        "Test-Path",
        "New-Item -ItemType Directory",
        "Copy-Item",
        "CreateShortcut",
        "Start-Process",
        "http://127.0.0.1:8765/health",
        "Get-Process -Name 'MATIN Desktop Commander'",
        "UNINSTALL.ps1",
    ):
        assert required in instructions
    assert "do not change the machine-wide Execution Policy" in instructions


def test_inno_setup_script_is_per_user_and_preserves_application_data() -> None:
    script = (ROOT / "installer" / "matin.iss").read_text(encoding="utf-8")

    assert "[Setup]" in script
    assert 'AppName "MATIN DESKTOP"' in script
    assert '#define AppVersion "0.1.0"' in script
    assert "DefaultDirName={localappdata}\\Programs\\{#InstallFolder}" in script
    assert "PrivilegesRequired=lowest" in script
    assert 'Source: "..\\dist\\release-build\\MATIN Desktop Commander.exe"' in script
    assert '{autoprograms}\\{#AppName}' in script
    assert '{autodesktop}\\{#AppName}' in script
    assert "postinstall" in script
    assert "[UninstallDelete]" not in script
    assert "{localappdata}\\MATIN DESKTOP COMMANDER" in script


def test_powershell_scripts_parse_without_execution() -> None:
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell is None:
        pytest.skip("PowerShell is unavailable for parser validation")

    parser = (
        "$tokens=$null; $errors=$null; "
        "[System.Management.Automation.Language.Parser]::ParseFile("
        "'{path}', [ref]$tokens, [ref]$errors) | Out-Null; "
        "if ($errors.Count -gt 0) {{ "
        "$errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}"
    )
    scripts = (
        PORTABLE / "INSTALL_AND_START.ps1",
        PORTABLE / "UNINSTALL.ps1",
        ROOT / "Start-VSCodeWithMatinToken.ps1",
    )
    for script_path in scripts:
        path = str(script_path).replace("'", "''")
        result = subprocess.run(
            [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", parser.format(path=path)],
            capture_output=True,
            check=False,
            text=True,
            timeout=20,
        )
        assert result.returncode == 0, result.stderr
