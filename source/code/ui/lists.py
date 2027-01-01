"""A list of files with ticks, used by the questions, the sort preview and duplicates."""
import os

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTreeWidget,
                               QTreeWidgetItem)

from . import shell, theme

CHECK, FILE = Qt.ItemDataRole.CheckStateRole, Qt.ItemDataRole.UserRole


class TickDelegate(QStyledItemDelegate):
    """The whole row is the target: a click anywhere on it changes the tick."""

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), 34 if index.siblingAtColumn(0).data(FILE) else 38)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect, font = option.rect.adjusted(8, 0, -8, 0), QFont(option.font)
        # A column with an icon, such as the folder of a duplicate, is as easy to see as the name.
        place = index.data(Qt.ItemDataRole.DecorationRole) if index.column() else None
        main = index.column() == 0 or bool(place)
        if index.column() == 0:
            state = index.data(CHECK)
            if state is not None:
                theme.draw_check(painter, QRect(rect.left(), rect.center().y() - 8, 18, 18), Qt.CheckState(state))
                rect.setLeft(rect.left() + 28)
            icon = index.data(Qt.ItemDataRole.DecorationRole)
            if icon:
                icon.paint(painter, QRect(rect.left(), rect.center().y() - 7, 16, 16))
                rect.setLeft(rect.left() + 24)
            if not index.data(FILE):
                font.setWeight(QFont.Weight.DemiBold)
        elif place:
            place.paint(painter, QRect(rect.left(), rect.center().y() - 7, 16, 16))
            rect.setLeft(rect.left() + 24)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT if main else theme.MUTED))
        where = Qt.TextElideMode.ElideMiddle
        text = painter.fontMetrics().elidedText(index.data() or "", where, rect.width())
        side = Qt.AlignmentFlag.AlignLeft if main else Qt.AlignmentFlag.AlignRight
        painter.drawText(rect, side | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute
                         | Qt.TextFlag.TextSingleLine, text)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        first = index.siblingAtColumn(0)
        pressed = event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Select)
        clicked = (event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton)
        if (pressed or clicked) and first.data(CHECK) is not None:
            on = Qt.CheckState(first.data(CHECK)) == Qt.CheckState.Checked
            return model.setData(first, Qt.CheckState.Unchecked if on else Qt.CheckState.Checked, CHECK)
        return False


class TickList(QTreeWidget):
    def __init__(self, columns=2, parent=None):
        super().__init__(parent)
        self.setColumnCount(columns)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setItemDelegate(TickDelegate(self))
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().setSingleStep(34)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

    def add_file(self, path, *texts, parent=None, ticked=True):
        item = QTreeWidgetItem(parent or self, [os.path.basename(path), *texts])
        item.setData(0, FILE, path)
        item.setIcon(0, shell.generic_icon(path))
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
        item.setToolTip(0, path)
        return item

    def drawRow(self, painter, option, index):
        if self.currentIndex().siblingAtColumn(0) == index.siblingAtColumn(0) and self.hasFocus():
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.HOVER))
            painter.drawRoundedRect(option.rect.adjusted(2, 1, -2, -1), 4, 4)
            painter.restore()
        option.state &= ~QStyle.StateFlag.State_Selected
        super().drawRow(painter, option, index)
