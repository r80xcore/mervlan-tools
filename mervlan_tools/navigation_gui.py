"""Group page shortcuts without coupling the page IDs to visual order."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QScrollArea,QWidget,QVBoxLayout,QPushButton,QButtonGroup,QLabel


class Navigation(QScrollArea):
    currentRowChanged = Signal(int)
    sections = (('WORKSPACE',(0,3,8,4)), ('INSPECT',(1,9)), ('MAINTENANCE',(5,2,6)), ('SYSTEM',(7,)))

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        body=QWidget()
        self.setWidget(body)
        self.layout_box=QVBoxLayout(body)
        self.layout_box.setContentsMargins(0,0,3,0)
        self.layout_box.setSpacing(2)
        self.group=QButtonGroup(self)
        self.group.idClicked.connect(self.setCurrentRow)
        self.index=-1
        self.setStyleSheet("""
            QWidget {background:#111820;}
            QLabel {color:#81a2b9; font-size:11px; font-weight:600; padding:8px 8px 3px;}
            QPushButton {border:none; text-align:left; font-weight:500; color:#c8d7e3; padding:7px;}
            QPushButton:hover, QPushButton:focus {background:#202a35;}
            QPushButton:checked {background:#223b4b; color:#a3e6f8; border-left:3px solid #4bb7d8;}
        """)

    def add(self,name):
        item=QPushButton(name.replace('&','&&'))
        item.setCheckable(True)
        self.group.addButton(item,self.count())
        if self.count()==sum(len(ids) for _,ids in self.sections):
            for heading,ids in self.sections:
                self.layout_box.addWidget(QLabel(heading))
                for i in ids:
                    self.layout_box.addWidget(self.item(i))
            self.layout_box.addStretch()

    def item(self,index):
        return self.group.button(index)

    def count(self):
        return len(self.group.buttons())

    def currentRow(self):
        return self.index

    def setCurrentRow(self,index):
        if self.index!=index:
            self.index=index
            self.item(index).setChecked(True)
            self.ensureWidgetVisible(self.item(index))
            self.currentRowChanged.emit(index)
