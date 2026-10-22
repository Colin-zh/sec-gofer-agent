"""胶囊样式开关：单个 QCheckBox，样式由页面 QSS 提供。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QWidget


class Switch(QCheckBox):
    """objectName("switch") 的开关；页面 QSS 定义 QCheckBox#switch::indicator。"""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("switch")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
