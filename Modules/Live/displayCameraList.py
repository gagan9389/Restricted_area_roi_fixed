from PyQt5.QtCore import QObject, QSize, Qt
from PyQt5.QtGui import QStandardItem, QStandardItemModel
from PyQt5.QtWidgets import QAbstractItemView, QStyledItemDelegate, QWidget, QCheckBox, QPushButton, QHBoxLayout
import ast

class CustomItemDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(50, 25)  # Adjust width and height as needed


class CustomWidget(QWidget):
    def __init__(self, checkBoxTrueOrFalse, parent=None):
        super(CustomWidget, self).__init__(parent)
        self.checkBoxTrueOrFalse = checkBoxTrueOrFalse
        self.cbutton = QCheckBox("Activate")

        if self.checkBoxTrueOrFalse:
            self.cbutton.setChecked(True)
        # self.cbutton.setChecked(False)

        self.button = QPushButton("Edit")
        self.button.setEnabled(True)

        self.cbutton.setFixedSize(80, 20)
        self.button.setFixedSize(80, 20)

        lay = QHBoxLayout(self)
        lay.setSpacing(0)
        lay.addWidget(self.cbutton, 30, Qt.AlignCenter)
        # lay.addWidget(self.button, 40)
        lay.setContentsMargins(0, 0, 0, 0)
class DisplayCameraList(QObject):
    def __init__(self, cameraList, selected_camera, parent=None, on_selection_changed=None):
        super(DisplayCameraList, self).__init__(parent)
        self.list = parent
        self.cameraList = cameraList
        self.selected_camera = selected_camera
        self.on_selection_changed = on_selection_changed
        self.display_cam_list()

    def display_cam_list(self):
        model = QStandardItemModel()
        self.list.setModel(model)
        delegate = CustomItemDelegate()
        self.list.setItemDelegate(delegate)
        for camdata in self.cameraList:
            item = QStandardItem(camdata[1])
            if self.selected_camera is not None and len(self.selected_camera) > 0:
                is_active = (camdata[1] in self.selected_camera)
            else:
                is_active = (len(camdata) > 4 and camdata[4] == 1)

            if is_active and camdata[1] not in self.selected_camera:
                self.selected_camera.append(camdata[1])

            widget = CustomWidget(is_active)
            if self.on_selection_changed:
                widget.cbutton.stateChanged.connect(self.on_selection_changed)

            model.appendRow(item)
            self.list.setIndexWidget(item.index(), widget)

        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setSelectionBehavior(QAbstractItemView.SelectRows)