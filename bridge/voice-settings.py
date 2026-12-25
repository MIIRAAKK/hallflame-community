"""Local-only voice settings for the existing Beta. No network, mic or screenshots."""
import os
import sys
import re
from pathlib import Path

os.environ['HALLFLAME_CHATGPT_BETA'] = '1'
os.environ.pop('GEMINI_API_KEY', None)
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'hallflame-src' / 'src'))
from PySide6.QtWidgets import QApplication, QMessageBox
from hallflame.config import save_user_setting, setting_file, user_env_file
from hallflame.overlay.setup import ask_for_keys, app_icon

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
app.setApplicationName('Hallflame Beta - Voice settings')
app.setWindowIcon(app_icon())
try:
    values = ask_for_keys()
    if values and values.get('GEMINI_API_KEY'):
        value = values['GEMINI_API_KEY']
        if not re.fullmatch(r'[A-Za-z0-9._~+/-]{21,512}={0,2}', value):
            QMessageBox.warning(None, 'Hallflame Beta', 'Check the format of your Gemini key. Nothing was saved.')
        else:
            assert setting_file('GEMINI_API_KEY') == user_env_file()
            save_user_setting('GEMINI_API_KEY', value)
            QMessageBox.information(None, 'Hallflame Beta', 'Voice key saved for Beta. Start Hallflame ChatGPT (Beta) again.')
except Exception:
    QMessageBox.critical(None, 'Hallflame Beta', 'Could not save voice settings. Your key has not been printed.')