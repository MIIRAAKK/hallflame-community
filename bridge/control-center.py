"""Hallflame control center. Existing signed-in ChatGPT bridge + voice Beta, no visible console."""
from __future__ import annotations
import ctypes
import json
import os
import subprocess
import shutil
import sys
import threading
from pathlib import Path
from PySide6.QtCore import QObject, Signal, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget)

ROOT = Path(__file__).resolve().parents[1]
NODE = (ROOT / 'node-v24.24.0-win-x64' / 'node.exe') if (ROOT / 'node-v24.24.0-win-x64' / 'node.exe').is_file() else shutil.which('node.exe')
STYLE = '''
QWidget { color: #29231F; font: 13px "Segoe UI"; }
QMainWindow, QWidget#surface, QMessageBox { background: #FFFFFF; }
QLabel { background: transparent; }
QLabel#title { font-size: 30px; font-weight: 650; color: #29231F; }
QLabel#heading { font-size: 15px; font-weight: 650; }
QLabel#muted { color: #6A605A; font-size: 12px; }
QLabel#status { background: #F7F2EE; border: 1px solid #E7DBD3; border-radius: 5px;
                padding: 8px 12px; color: #54443B; font-weight: 600; }
QFrame#session { background: #FFF7F1; border: 1px solid #F0DDCE; border-radius: 8px; }
QFrame#section { background: transparent; border: none; }
QFrame#rule { background: #E8DED7; border: none; }
QPushButton { background: #FFFFFF; color: #382D27; border: 1px solid #D9CFC8;
              border-radius: 5px; padding: 8px 12px; font-weight: 600; min-height: 19px; }
QPushButton:hover { background: #FCF0E7; border-color: #CA805C; }
QPushButton:pressed { background: #F2DFD1; }
QPushButton:focus { border: 2px solid #B94316; padding: 7px 11px; }
QPushButton#primary { background: #B94316; color: #FFFFFF; border: 1px solid #B94316; }
QPushButton#primary:hover { background: #A43611; border-color: #A43611; }
QPushButton#primary:pressed { background: #892C0D; border-color: #892C0D; }
QPushButton#primary:focus { border: 2px solid #73310D; }
QPushButton#send { color: #A83D16; border-color: #C77752; }
QPushButton#danger { color: #A52D23; border-color: #D7B3AB; }
QPushButton#danger:hover { background: #FFF0EE; }
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#danger:disabled,
QPushButton#send:disabled { background: #F3F0ED; color: #938984; border: 1px solid #E5DED8; }
QComboBox, QLineEdit { background: #FFFFFF; color: #29231F; border: 1px solid #D9CFC8;
                       border-radius: 5px; padding: 8px 10px; min-height: 19px;
                       selection-background-color: #F7D8C1; selection-color: #3A2416; }
QComboBox:focus, QLineEdit:focus { border: 2px solid #B94316; padding: 7px 9px; }
QComboBox:disabled, QLineEdit:disabled { background: #F3F0ED; color: #938984; border-color: #E5DED8; }
QComboBox::drop-down { border: 0; width: 25px; }
QComboBox QAbstractItemView { background: #FFFFFF; color: #29231F; border: 1px solid #D9CFC8;
                              selection-background-color: #F7D8C1; selection-color: #3A2416; padding: 3px; }
QTabWidget, QTabBar { background: #FFFFFF; }
QTabWidget::pane { border: none; background: #FFFFFF; }
QTabBar::tab { background: #FFFFFF; color: #6A605A; padding: 10px 19px; border-bottom: 2px solid #E8DED7; font-weight: 600; }
QTabBar::tab:selected { color: #A83D16; border-bottom: 2px solid #B94316; }
QTabBar::tab:hover { color: #B94316; background: #FFF7F1; }
QTabBar::tab:focus { border: 2px solid #B94316; padding: 8px 17px; }
QToolTip { color: #29231F; background: #FFFFFF; border: 1px solid #D9CFC8; padding: 5px; }
'''

ERRORS = {
 'already_running': 'Другой экземпляр Beta уже запущен. Закрой его через меню Hallflame и повтори.',
 'original_running': 'Сначала закрой оригинальный Hallflame.', 'sign_in_required': 'Войди через ChatGPT.',
 'sharing_not_enabled': 'Разреши использование плана ChatGPT в официальном окне входа.',
 'invalid_model':'Выбери доступную модель.', 'busy':'Дождись завершения текущего действия.',
 'beta_stopped':'Beta остановилась. Проверь соединение и попробуй снова.',
 'model_list_temporarily_unavailable':'Список моделей временно недоступен. Оставлена GPT-6.3 Astra.',
 'usage_limit':'Достигнут лимит ChatGPT. Проверь использование.', 'beta_not_running':'Сначала запусти Hallflame.',
 'invalid_text':'Введите команду до 2000 символов.', 'cancelled':'Действие отменено.',
 'network_error':'Ошибка соединения. Повтори попытку.', 'controller_stopped':'Центр управления отключился. Открой его заново.',
}


def external_beta_active():
    if os.name != 'nt':
        return False
    try:
        k=ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenMutexW.argtypes=(ctypes.c_uint32,ctypes.c_int,ctypes.c_wchar_p)
        k.OpenMutexW.restype=ctypes.c_void_p
        k.CloseHandle.argtypes=(ctypes.c_void_p,)
        h=k.OpenMutexW(0x00100000,False,r'Local\HallflameChatGPT.Beta')
        if h:
            k.CloseHandle(h)
            return True
    except OSError:
        pass
    return False

class Transport(QObject):
    event=Signal(object)
    def __init__(self):
        super().__init__();self.closed=False
        self.proc=subprocess.Popen([str(NODE),'--use-system-ca',str(ROOT/'bridge'/'gui-controller.mjs')],
            cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        threading.Thread(target=self.read,daemon=True,name='hallflame-gui-events').start()
    def read(self):
        try:
            for raw in self.proc.stdout:
                if raw.startswith(b'HF_GUI:') and len(raw)<200000:
                    try:self.event.emit(json.loads(raw[7:].decode('utf-8')))
                    except (ValueError,UnicodeError,RuntimeError):pass
        finally:
            if not self.closed:self.event.emit({'event':'error','code':'controller_stopped'})
    def send(self,cmd,**data):
        if self.closed or self.proc.poll() is not None:return
        try:self.proc.stdin.write((json.dumps({'command':cmd,**data},ensure_ascii=False)+'\n').encode('utf-8'));self.proc.stdin.flush()
        except (BrokenPipeError,OSError):self.event.emit({'event':'error','code':'controller_stopped'})
    def close(self):
        if self.closed:return
        self.send('quit');self.closed=True
        try:self.proc.stdin.close()
        except OSError:pass

class ControlCenter(QMainWindow):
    def __init__(self,transport=None,external_check=external_beta_active):
        super().__init__();self.setWindowTitle('Hallflame — Центр управления');self.setMinimumSize(680,565);self.resize(720,600)
        icon=ROOT/'hallflame-src'/'assets'/'hallflame.ico'
        if icon.is_file():self.setWindowIcon(QIcon(str(icon)))
        self.transport=transport or Transport(); self.external_check=external_check
        self.connected=False;self.busy=False;self.running=False;self.external=False;self.phase='stopped'
        self.transport.event.connect(self.on_event)
        base=QWidget();base.setObjectName('surface');self.setCentralWidget(base)
        layout=QVBoxLayout(base);layout.setContentsMargins(26,22,26,22);layout.setSpacing(14)
        header=QHBoxLayout()
        if icon.is_file():
            logo=QLabel();logo.setPixmap(QIcon(str(icon)).pixmap(39,39));logo.setAccessibleName('Hallflame');header.addWidget(logo)
        wordmark=QVBoxLayout();wordmark.setSpacing(0)
        title=QLabel('Hallflame');title.setObjectName('title');wordmark.addWidget(title)
        sub=QLabel('Голосовой помощник');sub.setObjectName('muted');wordmark.addWidget(sub)
        header.addLayout(wordmark);header.addStretch()
        self.status=QLabel('Проверка…');self.status.setObjectName('status');header.addWidget(self.status,0,Qt.AlignVCenter)
        layout.addLayout(header)

        tabs=QTabWidget();tabs.setObjectName('navigation');tabs.setDocumentMode(False);tabs.tabBar().setDrawBase(False)
        tabs.setAccessibleName('Разделы Hallflame');layout.addWidget(tabs,1)
        home=QWidget();main=QVBoxLayout(home);main.setContentsMargins(0,16,0,0);main.setSpacing(14)
        tabs.addTab(home,'Управление')
        session,ctl=self.section('Голосовой помощник',kind='session');session.setMinimumHeight(216);main.addWidget(session)
        help_voice=QLabel('После запуска просто говори. Нажимать кнопки не нужно.');help_voice.setObjectName('muted');help_voice.setWordWrap(True);ctl.addWidget(help_voice)
        self.start=self.button('Запустить',self.start_beta,'primary')
        self.stop=self.button('Остановить',lambda:self.command('stop'),'danger')
        row=QHBoxLayout();row.setSpacing(8);row.addWidget(self.start,2);row.addWidget(self.stop,1);ctl.addLayout(row)
        input_controls=QHBoxLayout();input_controls.setSpacing(8)
        mic_label=QLabel('Микрофон');input_controls.addWidget(mic_label);input_controls.addStretch()
        self.mic_on=self.button('Вкл.',lambda:self.command('mute',muted=False));self.mic_on.setAccessibleName('Включить микрофон')
        self.mic_off=self.button('Выкл.',lambda:self.command('mute',muted=True));self.mic_off.setAccessibleName('Выключить микрофон')
        input_controls.addWidget(self.mic_on);input_controls.addWidget(self.mic_off);ctl.addLayout(input_controls)
        self.stop_task=self.button('Отменить действие',lambda:self.command('stop_task'))
        ctl.addWidget(self.stop_task)

        chat,ch=self.section('Текстовая команда');main.addWidget(chat)
        self.text=QLineEdit(placeholderText='Например, открой Blender')
        self.text.setAccessibleName('Команда или вопрос');self.text.setMaxLength(2000);self.text.returnPressed.connect(self.send_text)
        self.send=self.button('Отправить',self.send_text,'send')
        row=QHBoxLayout();row.setSpacing(8);row.addWidget(self.text,1);row.addWidget(self.send);ch.addLayout(row)
        memory_line=QHBoxLayout();memory_line.setSpacing(8)
        memory_hint=QLabel('Запомненные действия и инструкции');memory_hint.setObjectName('muted');memory_hint.setWordWrap(True);memory_line.addWidget(memory_hint,1)
        self.memory=self.button('Память Hallflame',self.show_memory);memory_line.addWidget(self.memory)
        main.addLayout(memory_line);main.addStretch(1)

        settings=QWidget();config_layout=QVBoxLayout(settings);config_layout.setContentsMargins(0,16,0,0);config_layout.setSpacing(16)
        tabs.addTab(settings,'Настройки')
        config,conf=self.section('Модель и голос');config_layout.addWidget(config)
        label=QLabel('Модель для сложных действий');label.setObjectName('muted')
        self.model=QComboBox();self.model.setAccessibleName('Модель ChatGPT');self.model.setMinimumWidth(220);self.model.currentIndexChanged.connect(self.controls)
        row=QHBoxLayout();row.addWidget(label,1);row.addWidget(self.model,1);conf.addLayout(row)
        voice=QLabel('Gemini Live 1 / Puck')
        self.key=self.button('Ключ Gemini',self.voice_settings)
        row=QHBoxLayout();row.addWidget(voice,1);row.addWidget(self.key);conf.addLayout(row)
        divider=QFrame();divider.setObjectName('rule');divider.setFixedHeight(1);config_layout.addWidget(divider)
        account,acc=self.section('Аккаунт ChatGPT');config_layout.addWidget(account)
        self.account=QLabel('Проверка подключения:');self.account.setWordWrap(True);acc.addWidget(self.account)
        self.login=self.button('Войти через ChatGPT',lambda:self.command('signin'))
        self.logout=self.button('Выйти из аккаунта',self.signout)
        self.usage=self.button('Лимиты ChatGPT',lambda:QDesktopServices.openUrl(QUrl('https://chatgpt.com/settings/usage')))
        self.refresh=self.button('Обновить',lambda:self.command('refresh'))
        row=QHBoxLayout();row.setSpacing(8);row.addWidget(self.login);row.addWidget(self.logout);acc.addLayout(row)
        row=QHBoxLayout();row.setSpacing(8);row.addWidget(self.usage);row.addWidget(self.refresh);acc.addLayout(row)
        config_layout.addStretch(1)
        rule=QFrame();rule.setObjectName('rule');rule.setFixedHeight(1);layout.addWidget(rule)
        self.notice=QLabel('');self.notice.setWordWrap(True);self.notice.setObjectName('muted');layout.addWidget(self.notice)
        footer=QLabel('Микрофон и экран передаются только выбранным сервисам. Ключи и пароли не отображаются.')
        footer.setObjectName('muted');footer.setWordWrap(True);layout.addWidget(footer)
        self.timer=QTimer(self);self.timer.timeout.connect(self.check_external);self.timer.start(1500)
        self.setStyleSheet(STYLE);self.check_external();self.command('refresh')
    def section(self,title,kind='section'):
        frame=QFrame();frame.setObjectName(kind);v=QVBoxLayout(frame)
        v.setContentsMargins(*( (16,14,16,14) if kind=='session' else (0,0,0,0) ))
        v.setSpacing(8)
        t=QLabel(title);t.setObjectName('heading');v.addWidget(t)
        return frame,v
    def button(self,text,fn,kind=''):
        b=QPushButton(text);b.setObjectName(kind);b.clicked.connect(fn);return b
    def command(self,name,**data):
        self.transport.send(name,**data)
    def check_external(self):
        self.external=not self.running and self.external_check();self.controls()
    def controls(self,*_):
        locked=self.busy or self.running or self.external
        for w in (self.login,self.logout,self.key,self.model,self.refresh):w.setEnabled(not locked)
        self.login.setEnabled(not locked and not self.connected);self.logout.setEnabled(not locked and self.connected)
        self.start.setEnabled(not locked and self.connected and self.model.currentIndex()>=0);self.stop.setEnabled(self.running)
        for w in (self.stop_task,self.mic_on,self.mic_off,self.text,self.send):w.setEnabled(self.running and self.phase=='running')
        if self.running: status={'starting':'Запуск…','running':'●  Помощник запущен','stopping':'Остановка…'}.get(self.phase,'Запуск…')
        elif self.external:status='Другой экземпляр запущен';self.notice.setText('Закрой предыдущую Beta из меню Quit hallflame. Затем запусти её из этого окна.')
        elif self.busy:status='Подключение…'
        else:status='●  Готов к запуску' if self.connected else 'Не подключён'
        self.status.setText(status)
    def on_event(self,e):
        kind=e.get('event')
        if kind=='session':
            self.connected=bool(e.get('sharing'));self.account.setText('Подключён. Используется план ChatGPT.' if self.connected else 'Не подключён. Войти в свой аккаунт.');
        elif kind=='models':
            prev=self.model.currentData() or 'gpt-6.3-astra';self.model.blockSignals(True);self.model.clear()
            for m in e.get('models',[]):self.model.addItem(m['label'],m['slug'])
            self.model.setCurrentIndex(max(0,self.model.findData(prev)) if self.model.count() else -1);self.model.blockSignals(False)
        elif kind=='busy':self.busy=bool(e.get('busy'))
        elif kind=='running':self.running=bool(e.get('running'));self.phase=e.get('phase','stopped');self.external=False
        elif kind in ('error','notice'):
            code=e.get('code');self.notice.setText(ERRORS.get(code,'Не удалось завершить действие. Попробуй снова.'))
            if code=='controller_stopped':self.connected=False;self.running=False;self.busy=False;self.phase='stopped'
        self.controls()
    def start_beta(self):
        m=self.model.currentData()
        if self.start.isEnabled() and m:self.notice.clear();self.command('start',model=m)
    def signout(self):
        if QMessageBox.question(self,'Hallflame','Выйти из аккаунта ChatGPT в Hallflame?')==QMessageBox.Yes:self.command('signout')
    def show_memory(self):
        source=ROOT/'hallflame-src'/'src'
        if str(source) not in sys.path:sys.path.insert(0,str(source))
        from hallflame.agent.workflows import Store
        from hallflame.overlay.memory import show_memory
        folder=Path(os.environ.get("APPDATA",str(Path.home())))/"Hallflame-ChatGPT"/"beta"/"workflows"
        show_memory(Store(folder),self)

    def voice_settings(self):
        if self.running or self.external_check():self.notice.setText('Сначала останови помощника.');return
        subprocess.Popen([str(ROOT/'.beta'/'venv'/'Scripts'/'pythonw.exe'),'-I','-B',str(ROOT/'bridge'/'voice-settings.py')],cwd=ROOT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    def send_text(self):
        value=self.text.text().strip()
        if self.send.isEnabled() and value:self.command('text',text=value);self.text.clear()
    def closeEvent(self,event):
        if self.running and QMessageBox.question(self,'Hallflame','Остановить помощника и закрыть центр управления?')!=QMessageBox.Yes:event.ignore();return
        self.transport.close();event.accept()

if __name__=='__main__':
    app=QApplication(sys.argv);app.setApplicationName('Hallflame Control Center');w=ControlCenter();w.show();sys.exit(app.exec())
