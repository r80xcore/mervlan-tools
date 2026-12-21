"""Client-side browsing of the active bounded router log tail."""
from . import app_log
import re
from time import strftime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QSyntaxHighlighter, QTextCursor
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QTabBar

from .gui import button, label

ERROR = re.compile(r'\b(?:err(?:or)?s?|fail(?:ed|ures?)?|fatal|panic|critical)\b',re.I)
WARNING = re.compile(r'\b(?:warn(?:ing)?s?|timeout|timed out|denied)\b',re.I)


class Severity(QSyntaxHighlighter):
    def highlightBlock(self,text):
        if ERROR.search(text):
            self.setFormat(0,self.currentBlock().length()-1,QColor('#ff9999'))
        elif WARNING.search(text):
            self.setFormat(0,self.currentBlock().length()-1,QColor('#ffcb74'))


class LogView:
    def __init__(self, owner, layout):
        self.owner = owner
        self.body = owner.log_text
        self.body.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.highlighter = Severity(self.body.document())
        self.snapshots = {}
        self.tabs = QTabBar()
        self.tabs.setStyleSheet(
            'QTabBar::tab { background:#253645; color:#d5e5ee; padding:6px; margin-right:3px; }'
            'QTabBar::tab:selected { background:#17627d; color:white; }')
        self.tabs.setTabsClosable(True)
        self.tabs.setExpanding(False)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.setDocumentMode(True)
        self.tabs.currentChanged.connect(self.activate)
        self.tabs.tabCloseRequested.connect(self.close)
        layout.addWidget(self.tabs)
        self.query = QLineEdit()
        self.query.setPlaceholderText('Filter lines…')
        self.query.setClearButtonEnabled(True)
        self.level = QComboBox()
        self.level.addItems(['All lines','Warnings + errors','Errors'])
        self.level.setToolTip('Keyword matches only. Inspect the surrounding lines to confirm a problem.')
        self.pause = QCheckBox('Pause')
        self.pause.setToolTip('Freeze this log while router action status continues to update.')
        self.pause.toggled.connect(self.resume)
        self.query.textChanged.connect(self.render)
        self.level.currentIndexChanged.connect(self.render)
        row = QHBoxLayout()
        for widget in (self.query,self.level,self.pause,button('Next issue',self.next_issue)):
            row.addWidget(widget)
        layout.addLayout(row)
        layout.addWidget(self.body,1)
        bottom = QHBoxLayout()
        self.count = label('','sub')
        bottom.addWidget(self.count,1)
        bottom.addWidget(button('Bottom',self.bottom))
        self.copy = button('Copy',self.copy_text)
        self.copy.setToolTip('Copy selected text or all visible lines to the clipboard.')
        bottom.addWidget(self.copy)
        self.save = button('Save visible…',self.save_text)
        bottom.addWidget(self.save)
        layout.addLayout(bottom)
        self.reset()

    def reset(self):
        self.snapshots.clear()
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        self.tabs.blockSignals(False)
        self.tabs.hide()
        self.query.clear()
        self.level.setCurrentIndex(0)
        self.select()

    def key(self):
        return self.owner.device.currentData(),self.owner.log.currentData()

    def select(self):
        self.pause.blockSignals(True)
        self.pause.setChecked(False)
        self.pause.blockSignals(False)
        self.tabs.blockSignals(True)
        for i in range(self.tabs.count()):
            if self.tabs.tabData(i)==self.key():
                self.tabs.setCurrentIndex(i)
                break
        self.tabs.setVisible(self.key() in self.snapshots)
        self.tabs.blockSignals(False)
        text,stamp = self.snapshots.get(self.key(),(None,'Refresh to read the latest 64 KiB.'))
        self.owner.current_log = text
        self.owner.log_status.setText(stamp)
        self.render()
        self.bottom()

    def activate(self,index):
        if index < 0:
            return
        role,source = self.tabs.tabData(index)
        device,log = self.owner.device,self.owner.log
        device.setCurrentIndex(device.findData(role))
        log.setCurrentIndex(log.findData(source))
        self.select()

    def close(self,index):
        key = self.tabs.tabData(index)
        self.snapshots.pop(key,None)
        self.tabs.removeTab(index)
        if key==self.key():
            self.select()

    def receive(self,text,state):
        if self.pause.isChecked():
            return
        key = self.key()
        stamp = state + strftime(' · %H:%M:%S')
        if key not in self.snapshots:
            self.tabs.blockSignals(True)
            index = self.tabs.addTab(key[0]+' · '+self.owner.log.currentText())
            self.tabs.setTabData(index,key)
            self.tabs.setCurrentIndex(index)
            self.tabs.blockSignals(False)
            self.tabs.show()
        self.snapshots[key] = text,stamp
        self.owner.log_status.setText(stamp)
        if text != self.owner.current_log:
            self.owner.current_log = text
            self.render()

    def resume(self,paused):
        if not paused:
            self.owner.tick()

    def render(self,*_):
        lines = (self.owner.current_log or '').splitlines()
        query = self.query.text().casefold()
        level = self.level.currentIndex()
        shown = [line for line in lines if (not query or query in line.casefold())
                 and (not level or ERROR.search(line) or (level==1 and WARNING.search(line)))]
        bar = self.body.verticalScrollBar()
        position = bar.value()
        tail = position==bar.maximum()
        text = '\n'.join(shown)
        changed=text != self.body.toPlainText()
        app_log.emit(3,'ui.log_render',count=len(shown),size=len(text),changed=changed)
        if changed:
            self.body.setPlainText(text)
            bar.setValue(bar.maximum() if tail else position)
        self.count.setText(f'{len(shown)} / {len(lines)} lines')
        self.copy.setEnabled(bool(text))
        self.save.setEnabled(bool(text))

    def next_issue(self):
        cursor = self.body.textCursor()
        start = cursor.blockNumber()
        doc = self.body.document()
        for offset in range(1,doc.blockCount()+1):
            block = doc.findBlockByNumber((start+offset)%doc.blockCount())
            if ERROR.search(block.text()) or WARNING.search(block.text()):
                cursor = QTextCursor(block)
                cursor.select(QTextCursor.BlockUnderCursor)
                self.body.setTextCursor(cursor)
                self.body.centerCursor()
                return
        self.owner.window.footer.setText('No visible warning or error keywords.')

    def bottom(self):
        bar = self.body.verticalScrollBar()
        bar.setValue(bar.maximum())

    def copy_text(self):
        if self.body.textCursor().hasSelection():
            self.body.copy()
        else:
            QApplication.clipboard().setText(self.body.toPlainText())

    def save_text(self):
        w = self.owner.window
        w.desktop.save_log(w,'-'.join(self.key())+'.log',self.body.toPlainText())
