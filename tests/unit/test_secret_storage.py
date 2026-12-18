from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

from matin_commander.config import Settings
from matin_commander.security.secret_storage import protect_secret, unprotect_secret


@pytest.mark.skipif(os.name != "nt", reason="DPAPI is available only on Windows")
def test_dpapi_secret_round_trip_and_powershell_compatibility() -> None:
    secret = "matin-test-token-not-a-real-credential"
    protected = protect_secret(secret)

    assert protected != secret
    assert unprotect_secret(protected) == secret

    script = (
        "Add-Type -AssemblyName System.Security; "
        f"$cipher = [Convert]::FromBase64String('{protected}'); "
        "$plain = [System.Security.Cryptography.ProtectedData]::Unprotect("
        "$cipher, $null, "
        "[System.Security.Cryptography.DataProtectionScope]::CurrentUser); "
        "$value = [System.Text.Encoding]::UTF8.GetString($plain); "
        f"if ($value -cne '{secret}') {{ exit 1 }}; "
        "[Array]::Clear($plain, 0, $plain.Length); 'DPAPI_OK'"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )

    assert result.returncode == 0, result.stderr
    assert "DPAPI_OK" in result.stdout


def test_legacy_settings_are_migrated_without_persisting_plaintext(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import matin_commander.app as app_module

    settings = Settings(data_dir=tmp_path)
    controller = app_module.ServerController.__new__(app_module.ServerController)
    controller.settings = settings
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({
        "api_token": "legacy-local-token",
        "allowed_roots": [str(tmp_path)],
    }), encoding="utf-8")
    monkeypatch.setattr(
        app_module, "protect_secret", lambda value: f"protected:{value}"
    )

    controller._load()
    controller.save()
    saved = json.loads(settings_path.read_text(encoding="utf-8"))

    assert settings.api_token == "legacy-local-token"
    assert "api_token" not in saved
    assert saved["api_token_protected"] == "protected:legacy-local-token"


def test_unreadable_protected_settings_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import matin_commander.app as app_module

    settings = Settings(data_dir=tmp_path, api_token="generated-token")
    controller = app_module.ServerController.__new__(app_module.ServerController)
    controller.settings = settings
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({
        "api_token_protected": "invalid-protected-data",
    }), encoding="utf-8")

    def fail_decryption(_value: str) -> str:
        raise ValueError("decryption failure")

    monkeypatch.setattr(app_module, "unprotect_secret", fail_decryption)

    with pytest.raises(RuntimeError, match="Could not decrypt"):
        controller._load()

    assert settings.api_token == "generated-token"


def test_invalid_settings_are_not_silently_overwritten(tmp_path: Path) -> None:
    import matin_commander.app as app_module

    settings = Settings(data_dir=tmp_path)
    controller = app_module.ServerController.__new__(app_module.ServerController)
    controller.settings = settings
    settings_path = tmp_path / "settings.json"
    original = "{invalid json"
    settings_path.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="refusing to replace"):
        controller._load()

    assert settings_path.read_text(encoding="utf-8") == original


def test_launcher_reads_protected_token_without_echoing_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import matin_commander.launcher as launcher

    settings_dir = tmp_path / launcher.CONFIG_DIR_NAME
    settings_dir.mkdir()
    (settings_dir / "settings.json").write_text(
        json.dumps({"api_token_protected": "test-ciphertext"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(launcher, "unprotect_secret", lambda _value: "test-token")

    token, detail = launcher._read_api_token(launcher.settings_file(tmp_path))

    assert token == "test-token"
    assert "test-token" not in detail
