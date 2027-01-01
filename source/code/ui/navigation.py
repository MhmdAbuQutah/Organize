"""The sidebar and the path bar."""
import os

from PySide6.QtCore import QRect, QSize, QStandardPaths, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QStyle, QStyledItemDelegate, QToolButton)

from . import shell, theme
from .views import can_drop, drop_action, paths_in

TEMPORARY, DUPLICATES, SETTINGS, ORGANIZE = "view:temporary", "view:duplicates", "view:settings", "view:organize"
TARGET, BADGE, GLYPH = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1, Qt.ItemDataRole.UserRole + 2


def known_folders():
    """[(name, symbol, path)], wherever Windows keeps them."""
    place = QStandardPaths.StandardLocation
    found = [("Home", "home", os.path.expanduser("~"))]
    for name, symbol, location in (("Desktop", "desktop", place.DesktopLocation),
                                   ("Downloads", "downloads", place.DownloadLocation),
                                   ("Documents", "documents", place.DocumentsLocation),
                                   ("Pictures", "pictures", place.PicturesLocation),
                                   ("Videos", "videos", place.MoviesLocation),
                                   ("Music", "music", place.MusicLocation)):
        path = os.path.normpath(QStandardPaths.writableLocation(location))
        if os.path.isdir(path):
            found.append((name, symbol, path))
    return found


class SidebarDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(0, 34 if index.data(TARGET) else 36)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect, font = option.rect.adjusted(6, 1, -6, -1), QFont(option.font)
        if not index.data(TARGET):  # a section title
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(rect.adjusted(10, 8, 0, 0), Qt.AlignmentFlag.AlignVCenter, index.data())
            painter.restore()
            return
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        target = option.widget.target == index.row()
        if selected or target or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.SELECTED if target else "#e4e4e4" if selected else "#eaeaea"))
            painter.drawRoundedRect(rect, 5, 5)
        if selected:
            painter.setBrush(QColor(theme.ACCENT))
            painter.drawRoundedRect(QRect(rect.left(), rect.center().y() - 7, 3, 16), 1.5, 1.5)
        theme.glyph(index.data(GLYPH), theme.ACCENT).paint(
            painter, QRect(rect.left() + 12, rect.center().y() - 7, 16, 16))
        right = rect.right() - 8
        badge = index.data(BADGE)
        if badge:
            number, soon = badge
            font.setPixelSize(12)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            width = max(22, painter.fontMetrics().horizontalAdvance(str(number)) + 14)
            pill = QRect(right - width + 1, rect.center().y() - 9, width, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.SOON_BACK if soon else "#dcdcdc"))
            painter.drawRoundedRect(pill, 10, 10)
            painter.setPen(QColor(theme.SOON_TEXT if soon else theme.MUTED))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, str(number))
            right = pill.left() - 6
        font = QFont(option.font)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        area = QRect(rect.left() + 40, rect.top(), right - rect.left() - 40, rect.height())
        text = painter.fontMetrics().elidedText(index.data(), Qt.TextElideMode.ElideRight, area.width())
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()


class Sidebar(QListWidget):
    chosen = Signal(str)
    dropped = Signal(list, str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.target = -1
        self.setItemDelegate(SidebarDelegate(self))
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.badge, self.content = None, None
        self.itemClicked.connect(self._choose)
        self.itemActivated.connect(self._choose)
        self.reload()

    def _choose(self, item):
        if item.data(TARGET):
            self.chosen.emit(item.data(TARGET))

    def reload(self):
        """Lists the places again if a drive or folder came or went."""
        content = [("Organize", None, None), ("Organize a folder", "stacks", ORGANIZE), ("Temporary files", "clock", TEMPORARY),
                   ("Duplicates", "duplicates", DUPLICATES), ("Folders", None, None), *known_folders(),
                   ("Drives", None, None)]
        content += [(label, "drive", path) for path, label in shell.drives()]
        content += [("", None, None), ("Settings", "settings", SETTINGS)]
        if content == self.content:
            return
        current = self.currentItem().data(TARGET) if self.currentItem() else None
        self.content = content
        self.clear()
        for name, symbol, target in content:
            item = QListWidgetItem(name)
            item.setData(TARGET, target)
            item.setData(GLYPH, symbol)
            if not target:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            elif not target.startswith("view:"):
                item.setToolTip(target)
            self.addItem(item)
        self.set_badge(self.badge)
        self.mark(current)

    def set_badge(self, badge):
        self.badge = badge
        next(self.item(row) for row in range(self.count()) if self.item(row).data(TARGET) == TEMPORARY).setData(BADGE, badge)

    def mark(self, place):
        """Shows which entry the open folder belongs to."""
        for row in range(self.count()):
            target = self.item(row).data(TARGET)
            if target and place and os.path.normcase(target) == os.path.normcase(place):
                self.setCurrentRow(row)
                return
        self.setCurrentItem(None)
        self.clearSelection()

    def folder_at(self, position):
        item = self.itemAt(position)
        target = item.data(TARGET) if item else None
        return target if target and not target.startswith("view:") else None

    def dragEnterEvent(self, event):
        event.acceptProposedAction() if event.mimeData().hasUrls() else event.ignore()

    def dragMoveEvent(self, event):
        position = event.position().toPoint()
        folder = self.folder_at(position)
        ok = can_drop(event.mimeData(), folder)
        self.target = self.row(self.itemAt(position)) if ok else -1
        if ok:
            event.setDropAction(drop_action(event, folder))
            event.accept()
        else:
            event.ignore()
        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.target = -1
        self.viewport().update()

    def dropEvent(self, event):
        folder = self.folder_at(event.position().toPoint())
        self.target = -1
        self.viewport().update()
        if can_drop(event.mimeData(), folder):
            move = drop_action(event, folder) == Qt.DropAction.MoveAction
            self.dropped.emit(paths_in(event.mimeData()), folder, move)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()


class PathBar(QFrame):
    """Shows the folders on the way here as buttons. A click beside them allows typing."""
    chosen = Signal(str)
    dropped = Signal(list, str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pathbar")
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(6, 1, 6, 1)
        self.row.setSpacing(0)
        self.edit = QLineEdit(self)
        self.edit.setAccessibleName("Path")
        self.edit.hide()
        self.edit.returnPressed.connect(self._typed)
        self.edit.installEventFilter(self)
        self.path, self.crumbs, self.title = "", [], None

    def parts(self):
        """[(text, folder)]"""
        home, found, path = os.path.expanduser("~"), [], self.path
        while True:
            if os.path.normcase(path) == os.path.normcase(home):
                return [("Home", path)] + found
            parent = os.path.dirname(path)
            if parent == path:
                return [(path.rstrip("\\") or path, path)] + found
            found.insert(0, (os.path.basename(path), path))
            path = parent

    def show_path(self, path, title=None):
        """title: shown instead of the path, for views that are not a folder."""
        self.path, self.title = path, title
        self.stop_typing()
        self._build()

    def _button(self, text="", icon=None):
        button = QToolButton(self)
        button.setObjectName("crumb")
        button.setCursor(Qt.CursorShape.ArrowCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setText(text.replace("&", "&&"))
        if icon:
            button.setIcon(theme.glyph(icon, theme.MUTED))
            button.setIconSize(QSize(14, 14))
        button.ensurePolished()
        return button

    def _build(self):
        while self.row.count():
            widget = self.row.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        self.crumbs = []
        if self.title:
            self.row.addWidget(self._button(self.title))
            self.row.addStretch()
            return
        parts = self.parts()
        buttons = []
        for text, folder in parts:
            shown = text if len(text) <= 30 else text[:28] + "…"
            button = self._button(shown)
            button.setToolTip(folder)
            button.clicked.connect(lambda _=False, f=folder: self.chosen.emit(f))
            buttons.append(button)
        room, first = self.width() - 60, len(parts) - 1
        used = buttons[-1].sizeHint().width()
        while first > 0 and used + buttons[first - 1].sizeHint().width() + 16 < room:
            first -= 1
            used += buttons[first].sizeHint().width() + 16
        if first:
            more = self._button(icon="more")
            more.setToolTip("Folders above")
            menu = QMenu(more)
            for text, folder in parts[:first]:
                menu.addAction(text.replace("&", "&&"), lambda f=folder: self.chosen.emit(f))
            more.setMenu(menu)
            more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            self.row.addWidget(more)
        for i, button in enumerate(buttons):
            if i < first:
                button.deleteLater()
                continue
            if self.row.count():
                arrow = self._button(icon="chevron")
                arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                arrow.setIconSize(QSize(9, 9))
                arrow.setFixedWidth(18)
                self.row.addWidget(arrow)
            self.row.addWidget(button)
            self.crumbs.append(button)
        self.row.addStretch()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.edit.setGeometry(self.rect().adjusted(1, 1, -1, -1))
        if self.path and not self.edit.isVisible():
            self._build()

    def mousePressEvent(self, event):
        self.start_typing()

    def start_typing(self):
        self.edit.setText(self.path)
        self.edit.setGeometry(self.rect().adjusted(1, 1, -1, -1))
        for i in range(self.row.count()):
            if self.row.itemAt(i).widget():
                self.row.itemAt(i).widget().hide()
        self.edit.show()
        self.edit.raise_()
        self.edit.setFocus()
        self.edit.selectAll()

    def stop_typing(self):
        if self.edit.isVisibleTo(self):
            self.edit.hide()
            self._build()

    def _typed(self):
        text = os.path.expandvars(self.edit.text().strip().strip('"'))
        self.stop_typing()
        if text:
            self.chosen.emit(text)

    def eventFilter(self, watched, event):
        if event.type() == event.Type.FocusOut:
            self.stop_typing()
        elif event.type() == event.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.stop_typing()
            return True
        return False
