from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
import winreg

import uvicorn
from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from matin_commander.config import Settings
from matin_commander.core.engine import CoreEngine
from matin_commander.security.manager import SecurityManager
from matin_commander.storage.audit import AuditStore
from matin_commander.api.app import create_app
from matin_commander.gui.main_window import MainWindow
from matin_commander.remote.agent import RemoteAgent, pair_with_relay
from matin_commander.remote.credentials import RelayCredentialStore
from matin_commander.security.secret_storage import protect_secret, unprotect_secret


class ConfirmationBridge(QObject):
    requested = Signal(str, object)

    @Slot(str, object)
    def show(self, operation: str, response: dict) -> None:
        dialog = QMessageBox(
            QMessageBox.Icon.Question,
            "Confirm Operation",
            "Do you explicitly approve this operation?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setInformativeText(operation)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        response["approved"] = (
            dialog.exec() == QMessageBox.StandardButton.Yes
        )
        response["event"].set()


class ServerController:
    def __init__(self) -> None:
        self.settings = Settings()
        self.settings.allowed_roots = [
            self.settings.data_dir,
            Path.cwd(),
        ]
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self._load()
        self.settings.allowed_roots = [root.resolve(strict=False) for root in self.settings.allowed_roots]
        self.security = SecurityManager(
            self.settings.allowed_roots,
            confirmation=self.confirm,
            allow_delete=self.settings.allow_delete,
            allow_process_terminate=self.settings.allow_process_terminate,
            max_file_size_bytes=self.settings.max_file_size_bytes,
        )
        self.audit = AuditStore(self.settings.database_path)
        self.engine = CoreEngine(self.settings, self.security, self.audit)
        self.app = create_app(self.engine, self.settings)
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._credential_store = RelayCredentialStore()
        self._remote_config: dict = {}
        self._remote_agent: RemoteAgent | None = None
        self._remote_lock = threading.RLock()
        self._remote_status = {
            "connected": False, "device_id": "",
            "connected_ai_clients": 0, "active_sessions": 0,
            "last_error": None,
        }
        self._confirmation_bridge = ConfirmationBridge()
        self._confirmation_bridge.requested.connect(self._confirmation_bridge.show)
        self._load_remote()

    def _load(self) -> None:
        path = self.settings.data_dir / "settings.json"
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("MATIN settings must be a JSON object")
            if isinstance(data.get("allowed_roots"), list):
                self.settings.allowed_roots = [Path(item) for item in data["allowed_roots"]]
            for name in ("server_port", "command_timeout_seconds", "max_output_chars",
                         "max_file_size_bytes", "allow_delete",
                         "allow_process_terminate", "start_with_windows"):
                if name in data:
                    setattr(self.settings, name, data[name])
        except (json.JSONDecodeError, OSError) as exc:
            raise RuntimeError(
                "Could not read MATIN settings; refusing to replace them"
            ) from exc
        else:
            if "api_token_protected" in data:
                try:
                    self.settings.api_token = unprotect_secret(
                        data["api_token_protected"]
                    )
                except (OSError, TypeError, ValueError) as exc:
                    raise RuntimeError(
                        "Could not decrypt the saved API token for this Windows user"
                    ) from exc
            elif isinstance(data.get("api_token"), str) and data["api_token"]:
                self.settings.api_token = data["api_token"]

    def save(self) -> None:
        path = self.settings.data_dir / "settings.json"
        data = {
            "allowed_roots": [str(root) for root in self.settings.allowed_roots],
            "server_port": self.settings.server_port,
            "command_timeout_seconds": self.settings.command_timeout_seconds,
            "max_output_chars": self.settings.max_output_chars,
            "max_file_size_bytes": self.settings.max_file_size_bytes,
            "allow_delete": self.settings.allow_delete,
            "allow_process_terminate": self.settings.allow_process_terminate,
            "start_with_windows": self.settings.start_with_windows,
            "api_token_protected": protect_secret(self.settings.api_token),
        }
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _remote_config_path(self) -> Path:
        return self.settings.data_dir / "remote.json"

    def _save_remote_config(self) -> None:
        path = self._remote_config_path()
        path.write_text(json.dumps(self._remote_config, indent=2), encoding="utf-8")

    def _load_remote(self) -> None:
        path = self._remote_config_path()
        if not path.exists():
            return
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                raise ValueError("Remote configuration must be an object")
            self._remote_config = config
            device_id = config.get("device_id", "")
            self._remote_status["device_id"] = device_id
            if config.get("enabled"):
                credential = self._credential_store.load(device_id)
                if not credential:
                    self._remote_status["last_error"] = "Device credential is unavailable"
                else:
                    self._start_remote_agent(credential)
        except (OSError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
            self._remote_status["last_error"] = f"Remote configuration: {type(exc).__name__}"

    def _remote_state_changed(self, status: dict) -> None:
        with self._remote_lock:
            self._remote_status.update(status)

    def _start_remote_agent(self, credential: str) -> None:
        if self._remote_agent:
            self._remote_agent.stop()
        agent = RemoteAgent(
            self.engine,
            self._remote_config["relay_url"],
            self._remote_config["device_id"],
            credential,
            allow_terminal=bool(self._remote_config.get("allow_terminal", False)),
            allow_writes=bool(self._remote_config.get("allow_writes", False)),
            on_state=self._remote_state_changed,
        )
        self._remote_agent = agent
        self._remote_status["device_id"] = agent.device_id
        agent.start()

    def pair_remote(self, relay_url: str, pairing_code: str) -> str:
        device_id, credential = pair_with_relay(
            relay_url, pairing_code, "MATIN Desktop Commander",
        )
        self._credential_store.save(device_id, credential)
        self._remote_config = {
            "relay_url": relay_url.strip().rstrip("/"),
            "device_id": device_id,
            "enabled": True,
            "allow_terminal": False,
            "allow_writes": False,
        }
        self._save_remote_config()
        self._start_remote_agent(credential)
        return device_id

    def reconnect_remote(self) -> None:
        device_id = self._remote_config.get("device_id")
        credential = self._credential_store.load(device_id) if device_id else None
        if not credential:
            raise RuntimeError("No paired MATIN Relay device is saved")
        self._remote_config["enabled"] = True
        self._save_remote_config()
        self._start_remote_agent(credential)

    def disconnect_remote(self) -> None:
        if self._remote_agent:
            self._remote_agent.stop()
            self._remote_agent = None
        self._remote_config["enabled"] = False
        if self._remote_config:
            self._save_remote_config()
        self._remote_state_changed(connected=False, active_sessions=0)

    def set_remote_terminal(self, enabled: bool) -> None:
        self._remote_config["allow_terminal"] = bool(enabled)
        self._save_remote_config()
        if self._remote_agent:
            credential = self._credential_store.load(self._remote_config["device_id"])
            if not credential:
                raise RuntimeError("Device credential is unavailable")
            self._start_remote_agent(credential)

    def set_remote_writes(self, enabled: bool) -> None:
        self._remote_config["allow_writes"] = bool(enabled)
        self._save_remote_config()
        if self._remote_agent:
            credential = self._credential_store.load(self._remote_config["device_id"])
            if not credential:
                raise RuntimeError("Device credential is unavailable")
            self._start_remote_agent(credential)

    def remote_snapshot(self) -> dict:
        with self._remote_lock:
            snapshot = dict(self._remote_status)
        snapshot["relay_url"] = self._remote_config.get("relay_url", "")
        snapshot["enabled"] = bool(self._remote_config.get("enabled", False))
        snapshot["allow_terminal"] = bool(self._remote_config.get("allow_terminal", False))
        snapshot["allow_writes"] = bool(self._remote_config.get("allow_writes", False))
        return snapshot

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def confirm(self, operation: str) -> bool:
        application = QApplication.instance()
        if application is None:
            return False
        if QThread.currentThread() == application.thread():
            response = {"event": threading.Event(), "approved": False}
            self._confirmation_bridge.show(operation, response)
            return bool(response["approved"])
        response = {"event": threading.Event(), "approved": False}
        self._confirmation_bridge.requested.emit(operation, response)
        if not response["event"].wait(timeout=120):
            return False
        return bool(response["approved"])

    def start(self) -> None:
        if self.running:
            return
        config = uvicorn.Config(
            self.app, host="127.0.0.1", port=self.settings.server_port,
            log_level="warning", access_log=False, log_config=None,
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
            if self._thread:
                self._thread.join(timeout=5)

    def set_start_with_windows(self, enabled: bool) -> bool:
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            )
            if enabled:
                executable = sys.executable
                if getattr(sys, "frozen", False):
                    command = f'"{sys.executable}"'
                else:
                    command = f'"{sys.executable}" -m matin_commander'
                winreg.SetValueEx(key, "MATINDesktopCommander",
                                  0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, "MATINDesktopCommander")
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
            self.settings.start_with_windows = enabled
            self.save()
            return True
        except OSError:
            return False


def main() -> int:
    app = QApplication(sys.argv)
    controller = ServerController()
    controller.save()
    controller.start()
    window = MainWindow(controller)
    window.show()
    return app.exec()
