from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget, QDialog
from hallflame.overlay.setup import KeyDialog, ask_for_keys


def test_key_dialog_attaches_to_overlay_and_stays_above(monkeypatch):
    monkeypatch.setenv('HALLFLAME_CHATGPT_BETA','1')
    app = QApplication.instance() or QApplication([])
    owner = QWidget(None, Qt.WindowStaysOnTopHint | Qt.Tool)
    dlg = KeyDialog(parent=owner)
    assert dlg.parentWidget() is owner
    assert dlg.windowFlags() & Qt.WindowStaysOnTopHint
    assert dlg.key.echoMode() == dlg.key.EchoMode.Password
    dlg.reject()
    owner.close()


def test_key_dialog_cancel_unblocks_overlay(monkeypatch):
    monkeypatch.setenv('HALLFLAME_CHATGPT_BETA','1')
    app = QApplication.instance() or QApplication([])
    owner=QWidget(None, Qt.WindowStaysOnTopHint | Qt.Tool)
    def cancel():
        dialog=app.activeModalWidget()
        if dialog:
            dialog.reject()
    QTimer.singleShot(20,cancel)
    assert ask_for_keys(parent=owner) is None
    assert app.activeModalWidget() is None
    owner.close()