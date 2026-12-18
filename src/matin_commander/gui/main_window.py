from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QApplication, QLabel, QMainWindow, QMessageBox, QPushButton,
    QSystemTrayIcon, QTabWidget, QTextEdit, QVBoxLayout, QWidget, QCheckBox,
    QLineEdit,
)

from matin_commander import __version__


class RemoteUiSignals(QObject):
    pairing_finished = Signal(bool, str)


class MainWindow(QMainWindow):
    def __init__(self, server_controller) -> None:
        super().__init__()
        self.server_controller = server_controller
        self._quitting = False
        self.setWindowTitle("MATIN DESKTOP COMMANDER")
        self.resize(1100, 700)
        tabs = QTabWidget()
        tabs.addTab(self._dashboard(), "Dashboard")
        tabs.addTab(self._section("Computer Status"), "Computer Status")
        tabs.addTab(self._section("File Access"), "File Access")
        tabs.addTab(self._section("Terminal"), "Terminal")
        tabs.addTab(self._section("Git"), "Git")
        tabs.addTab(self._section("Python & Tests"), "Python & Tests")
        tabs.addTab(self._section("AI Connections"), "AI Connections")
        tabs.addTab(self._remote_connection(), "Remote Connection")
        tabs.addTab(self._section("Security"), "Security")
        tabs.addTab(self._logs(), "Activity Logs")
        tabs.addTab(self._settings(), "Settings")
        self.setCentralWidget(tabs)
        self._create_tray()
        self.refresh_status()
        self._remote_signals = RemoteUiSignals(self)
        self._remote_signals.pairing_finished.connect(self._pairing_finished)
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self.refresh_status)
        self._status_timer.start(2000)

    def _dashboard(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.status_label = QLabel()
        self.logs_label = QLabel()
        refresh = QPushButton("Refresh Status")
        toggle = QPushButton("Stop Server" if self.server_controller.running else "Start Server")
        refresh.clicked.connect(self.refresh_status)
        toggle.clicked.connect(self.toggle_server)
        layout.addWidget(QLabel(f"<b>MATIN DESKTOP COMMANDER</b> - Version {__version__}"))
        layout.addWidget(self.status_label)
        layout.addWidget(self.logs_label)
        layout.addWidget(refresh)
        layout.addWidget(toggle)
        self.toggle_button = toggle
        return page

    def _section(self, title: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(title))
        layout.addWidget(QTextEdit(f"{title} is available through the local REST API and MCP tools."))
        return page

    def _logs(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        refresh = QPushButton("Refresh Logs")
        refresh.clicked.connect(self.refresh_status)
        layout.addWidget(self.log_view)
        layout.addWidget(refresh)
        return page

    def _settings(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        settings = self.server_controller.settings
        layout.addWidget(QLabel("Loopback host: " + settings.server_host))
        layout.addWidget(QLabel(f"Port: {settings.server_port}"))
        layout.addWidget(QLabel("Allowed roots:"))
        for root in settings.allowed_roots:
            layout.addWidget(QLabel(str(root)))
        layout.addWidget(QLabel("API token: stored locally; not displayed"))
        startup = QCheckBox("Start with Windows")
        startup.setChecked(settings.start_with_windows)
        startup.toggled.connect(self._set_startup)
        layout.addWidget(startup)
        return page

    def _remote_connection(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        status = self.server_controller.remote_snapshot()
        layout.addWidget(QLabel("Relay URL (HTTPS required except loopback development):"))
        self.relay_url_input = QLineEdit(status.get("relay_url", ""))
        self.relay_url_input.setPlaceholderText("https://relay.example.com")
        layout.addWidget(self.relay_url_input)
        layout.addWidget(QLabel("One-time pairing code from your Relay account:"))
        self.pairing_code_input = QLineEdit()
        self.pairing_code_input.setEchoMode(QLineEdit.Password)
        self.pairing_code_input.setPlaceholderText("Pairing code")
        layout.addWidget(self.pairing_code_input)
        self.remote_device_label = QLabel(f"Device ID: {status.get('device_id') or 'Not paired'}")
        self.remote_status_label = QLabel()
        self.remote_clients_label = QLabel()
        self.remote_sessions_label = QLabel()
        layout.addWidget(self.remote_device_label)
        layout.addWidget(self.remote_status_label)
        layout.addWidget(self.remote_clients_label)
        layout.addWidget(self.remote_sessions_label)
        self.remote_connect_button = QPushButton("Pair / Connect")
        self.remote_connect_button.clicked.connect(self._connect_remote)
        self.remote_disconnect_button = QPushButton("Disconnect Device")
        self.remote_disconnect_button.clicked.connect(self._disconnect_remote)
        layout.addWidget(self.remote_connect_button)
        layout.addWidget(self.remote_disconnect_button)
        self.remote_terminal_checkbox = QCheckBox(
            "Allow remote terminal, Python execution, and test-runner tools"
        )
        self.remote_terminal_checkbox.setChecked(status.get("allow_terminal", False))
        self.remote_terminal_checkbox.toggled.connect(self._set_remote_terminal)
        layout.addWidget(self.remote_terminal_checkbox)
        self.remote_writes_checkbox = QCheckBox("Allow remote file changes")
        self.remote_writes_checkbox.setChecked(status.get("allow_writes", False))
        self.remote_writes_checkbox.toggled.connect(self._set_remote_writes)
        layout.addWidget(self.remote_writes_checkbox)
        layout.addWidget(QLabel(
            "Remote execution is disabled by default. Enabling it exposes command "
            "execution to authorized MCP clients. File changes are separately "
            "disabled by default; existing files cannot be overwritten remotely."
        ))
        self._update_remote_status(status)
        return page

    def _connect_remote(self) -> None:
        relay_url = self.relay_url_input.text().strip()
        pairing_code = self.pairing_code_input.text().strip()
        self.remote_connect_button.setEnabled(False)
        if not pairing_code:
            try:
                self.server_controller.reconnect_remote()
                self._pairing_finished(True, self.server_controller.remote_snapshot().get("device_id", ""))
            except Exception as exc:
                self._pairing_finished(False, type(exc).__name__)
            return

        def pair() -> None:
            try:
                device_id = self.server_controller.pair_remote(relay_url, pairing_code)
                self._remote_signals.pairing_finished.emit(True, device_id)
            except Exception as exc:
                self._remote_signals.pairing_finished.emit(False, type(exc).__name__)

        threading.Thread(target=pair, name="MATIN Relay Pairing", daemon=True).start()

    def _pairing_finished(self, succeeded: bool, result: str) -> None:
        self.remote_connect_button.setEnabled(True)
        if succeeded:
            self.pairing_code_input.clear()
            self.remote_device_label.setText(f"Device ID: {result}")
            self.remote_status_label.setText("Connection: Connecting")
        else:
            self.remote_status_label.setText(f"Connection failed: {result}")
        self._update_remote_status(self.server_controller.remote_snapshot())

    def _disconnect_remote(self) -> None:
        self.server_controller.disconnect_remote()
        self._update_remote_status(self.server_controller.remote_snapshot())

    def _set_remote_terminal(self, enabled: bool) -> None:
        if enabled:
            approved = QMessageBox.warning(
                self, "Enable Remote Command Execution",
                "Authorized remote MCP clients will be able to run terminal, Python, "
                "and test commands on this computer. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) == QMessageBox.Yes
            if not approved:
                self.remote_terminal_checkbox.blockSignals(True)
                self.remote_terminal_checkbox.setChecked(False)
                self.remote_terminal_checkbox.blockSignals(False)
                return
        try:
            self.server_controller.set_remote_terminal(enabled)
        except Exception as exc:
            QMessageBox.warning(self, "Remote Security Setting", type(exc).__name__)
            self.remote_terminal_checkbox.blockSignals(True)
            self.remote_terminal_checkbox.setChecked(not enabled)
            self.remote_terminal_checkbox.blockSignals(False)

    def _set_remote_writes(self, enabled: bool) -> None:
        if enabled:
            approved = QMessageBox.warning(
                self, "Enable Remote File Changes",
                "Authorized remote MCP clients will be able to create and modify "
                "files inside allowed roots. Existing files cannot be overwritten. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) == QMessageBox.Yes
            if not approved:
                self.remote_writes_checkbox.blockSignals(True)
                self.remote_writes_checkbox.setChecked(False)
                self.remote_writes_checkbox.blockSignals(False)
                return
        try:
            self.server_controller.set_remote_writes(enabled)
        except Exception as exc:
            QMessageBox.warning(self, "Remote Security Setting", type(exc).__name__)
            self.remote_writes_checkbox.blockSignals(True)
            self.remote_writes_checkbox.setChecked(not enabled)
            self.remote_writes_checkbox.blockSignals(False)

    def _update_remote_status(self, status: dict) -> None:
        self.remote_device_label.setText(
            f"Device ID: {status.get('device_id') or 'Not paired'}"
        )
        if status.get("connected"):
            state = "Connected"
        elif status.get("enabled"):
            state = "Reconnecting" if not status.get("last_error") else "Offline"
        elif status.get("device_id"):
            state = "Disconnected"
        else:
            state = "Not paired"
        self.remote_status_label.setText(
            f"Connection: {state}"
            + (f" ({status['last_error']})" if status.get("last_error") else "")
        )
        self.remote_clients_label.setText(
            f"Connected AI clients: {status.get('connected_ai_clients', 0)}"
        )
        self.remote_sessions_label.setText(
            f"Active sessions: {status.get('active_sessions', 0)}"
        )

    def _set_startup(self, enabled: bool) -> None:
        if not self.server_controller.set_start_with_windows(enabled):
            QMessageBox.warning(self, "Startup Setting",
                                "Windows startup registration could not be updated.")

    def refresh_status(self) -> None:
        running = self.server_controller.running
        settings = self.server_controller.settings
        self.status_label.setText(
            f"Server: {'Running' if running else 'Stopped'} | "
            f"{settings.server_host}:{settings.server_port} | "
            f"Allowed roots: {len(settings.allowed_roots)}"
        )
        operations = self.server_controller.audit.recent(20)
        self.log_view.setPlainText(
            "\n".join(json.dumps(operation, ensure_ascii=False) for operation in operations)
        )
        self.toggle_button.setText("Stop Server" if running else "Start Server")
        self._update_remote_status(self.server_controller.remote_snapshot())

    def toggle_server(self) -> None:
        if self.server_controller.running:
            self.server_controller.stop()
        else:
            self.server_controller.start()
        QTimer.singleShot(100, self.refresh_status)

    def _create_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self.tray.setToolTip("MATIN DESKTOP COMMANDER")
        show_action = QAction("Show", self)
        quit_action = QAction("Quit", self)
        show_action.triggered.connect(self.showNormal)
        quit_action.triggered.connect(self.quit_application)
        from PySide6.QtWidgets import QMenu
        menu = QMenu()
        menu.addAction(show_action)
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.show()

    def quit_application(self) -> None:
        self._quitting = True
        self.server_controller.stop()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        if self._quitting:
            event.accept()
        else:
            event.ignore()
            self.hide()
            self.tray.showMessage("MATIN Desktop Commander",
                                  "Application minimized to the system tray.",
                                  QSystemTrayIcon.Information, 3000)
