from __future__ import annotations

from pathlib import Path
import re
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QListWidget, QPlainTextEdit, QPushButton, QLineEdit
from hallflame.agent.workflows import Store

class MemoryDialog(QDialog):
    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store=store
        self.setWindowTitle("Hallflame · Память")
        self.resize(620,520)
        self.setStyleSheet("""QDialog {background:#FFFFFF;color:#29231F;font:13px 'Segoe UI';}
QLabel{color:#29231F;} QLineEdit,QPlainTextEdit,QListWidget{background:#FFFFFF;color:#29231F;border:1px solid #D9CFC8;border-radius:5px;padding:8px;selection-background-color:#F7D8C1;selection-color:#3A2416;}
QLineEdit:focus,QListWidget:focus,QPlainTextEdit:focus{border-color:#B94316;}
QPushButton{background:#FFFFFF;color:#A83D16;padding:8px 14px;border:1px solid #D9CFC8;border-radius:5px;font-weight:600;}
QPushButton:hover{background:#FCF0E7;} QPushButton:focus{border:2px solid #B94316;} QPushButton:disabled{background:#F3F0ED;color:#938984;border-color:#E5DED8;}""")
        box=QVBoxLayout(self)
        heading=QLabel("Память Hallflame")
        heading.setStyleSheet("font-size:20px;font-weight:600;")
        box.addWidget(heading)
        box.addWidget(QLabel("«Запомни название: инструкция» · «Запомни экран» · «Выполни название»"))
        self.search=QLineEdit(placeholderText="Найти запись")
        self.search.textChanged.connect(self.refresh);box.addWidget(self.search)
        self.list=QListWidget();self.list.currentRowChanged.connect(self.select);box.addWidget(self.list,1)
        self.detail=QPlainTextEdit();self.detail.setReadOnly(True);box.addWidget(self.detail,2)
        row=QHBoxLayout();self.screen=QPushButton("Посмотреть снимок");self.screen.clicked.connect(self.open_screen);row.addWidget(self.screen)
        refresh=QPushButton("Обновить");refresh.clicked.connect(self.refresh);row.addWidget(refresh);close=QPushButton("Закрыть");close.clicked.connect(self.close);row.addWidget(close);box.addLayout(row)
        self.rows=[]
        self.refresh()
    def refresh(self,*_):
        q=self.search.text().casefold()
        self.rows=[wf for wf in self.store.entries() if q in (wf.name+" "+wf.task).casefold()]
        self.list.clear()
        for wf in self.rows:self.list.addItem(wf.name)
        if self.rows:self.list.setCurrentRow(0)
        else:self.detail.setPlainText("Память пока пуста. Скажи «запомни», когда действие будет завершено.");self.screen.setEnabled(False)
    def select(self,i):
        if not 0<=i<len(self.rows):return
        wf=self.rows[i]
        steps="\n".join(f"{n}. {s.tool} "+(s.element or {}).get("name","") for n,s in enumerate(wf.steps,1))
        self.detail.setPlainText(wf.task+("\n\nЗаписано действий:\n"+steps if steps else "\n\nИнструкция для повторного выполнения."))
        self.screen.setEnabled(bool(re.fullmatch(r"[a-f0-9]{32}\.jpg",wf.screen or "")))
    def open_screen(self):
        i=self.list.currentRow()
        if not 0<=i<len(self.rows):return
        name=self.rows[i].screen
        if not re.fullmatch(r"[a-f0-9]{32}\.jpg",name or ""):return
        path=self.store.folder/"screens"/name
        try:
            if path.stat().st_size>10_000_000:return
            pix=QPixmap();pix.loadFromData(path.read_bytes())
            if pix.isNull():return
            dialog=QDialog(self);dialog.setWindowTitle("Локальный снимок");lay=QVBoxLayout(dialog);label=QLabel();label.setPixmap(pix.scaled(900,600,Qt.KeepAspectRatio,Qt.SmoothTransformation));lay.addWidget(label);dialog.exec()
        except OSError:return

def show_memory(store: Store, parent=None):
    dialog=MemoryDialog(store,parent)
    dialog.exec()
