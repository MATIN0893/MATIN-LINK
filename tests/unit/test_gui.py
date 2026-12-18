from types import SimpleNamespace
import threading

from PySide6.QtWidgets import QApplication

from matin_commander.gui.main_window import MainWindow


def test_confirmation_dialog_displays_operation_as_plain_text(
    monkeypatch,
) -> None:
    import matin_commander.app as app_module
    dialogs = []

    class FakeMessageBox:
        class Icon:
            Question = object()

        class StandardButton:
            Yes = 1
            No = 2

        def __init__(self, icon, title: str, text: str, buttons: int) -> None:
            self.arguments = (icon, title, text, buttons)
            self.text_format = None
            self.informative_text = None
            self.default_button = None
            dialogs.append(self)

        def setTextFormat(self, text_format) -> None:
            self.text_format = text_format

        def setInformativeText(self, text: str) -> None:
            self.informative_text = text

        def setDefaultButton(self, button) -> None:
            self.default_button = button

        def exec(self) -> int:
            return self.StandardButton.No

    monkeypatch.setattr(app_module, "QMessageBox", FakeMessageBox)
    bridge = app_module.ConfirmationBridge()
    operation = "<img src=x onerror=approve()>"
    response = {"event": threading.Event(), "approved": True}

    bridge.show(operation, response)

    assert response["approved"] is False
    assert response["event"].is_set()
    assert dialogs[0].text_format == app_module.Qt.TextFormat.PlainText
    assert dialogs[0].informative_text == operation


def test_confirmation_fails_closed_when_qapplication_is_unavailable(
    monkeypatch,
) -> None:
    import matin_commander.app as app_module

    controller = app_module.ServerController.__new__(
        app_module.ServerController
    )
    monkeypatch.setattr(app_module.QApplication, "instance", lambda: None)

    assert controller.confirm("Write file: private.txt") is False


def test_main_window_initializes_dashboard_and_log_widgets_before_refresh(
    monkeypatch,
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    controller = SimpleNamespace(
        running=True,
        settings=SimpleNamespace(
            server_host="127.0.0.1",
            server_port=8765,
            allowed_roots=[],
            start_with_windows=False,
        ),
        audit=SimpleNamespace(recent=lambda _limit: []),
        remote_snapshot=lambda: {
            "connected": False, "device_id": "", "enabled": False,
            "connected_ai_clients": 0, "active_sessions": 0,
            "allow_terminal": False, "allow_writes": False,
        },
        reconnect_remote=lambda: None,
        pair_remote=lambda _url, _code: "device-id",
        disconnect_remote=lambda: None,
        set_remote_terminal=lambda _enabled: None,
        set_remote_writes=lambda _enabled: None,
    )

    window = MainWindow(controller)

    assert window.status_label.text().startswith("Server: Running")
    assert window.log_view.toPlainText() == ""
    assert window.toggle_button.text() == "Stop Server"
    assert not window.remote_terminal_checkbox.isChecked()
    assert not window.remote_writes_checkbox.isChecked()
    assert window.remote_device_label.text() == "Device ID: Not paired"
    window.tray.hide()
    window.deleteLater()
    app.processEvents()
