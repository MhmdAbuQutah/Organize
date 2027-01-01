"""The file list (details) and the icon view: painting, renaming in place, drag and drop."""
import os

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QLineEdit, QListView, QStyle, QStyledItemDelegate,
                               QTreeView)

from core import DAY
from . import theme
from .model import CUT, LEFT, PATH, time_left

ROW, GAP = 32, 8
TILE = QSize(116, 112)


def paths_in(mime):
    return [os.path.normpath(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]


def drop_action(event, folder):
    """As in File Explorer: move on the same drive, copy to another, Ctrl copies, Shift moves."""
    if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
        return Qt.DropAction.CopyAction
    if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
        return Qt.DropAction.MoveAction
    drives = {os.path.splitdrive(p)[0].lower() for p in paths_in(event.mimeData())}
    same = drives == {os.path.splitdrive(folder)[0].lower()}
    return Qt.DropAction.MoveAction if same else Qt.DropAction.CopyAction


def can_drop(mime, folder):
    """Not onto itself, and not where everything already is."""
    paths = paths_in(mime)
    key = os.path.normcase
    return bool(folder and paths) and not any(key(p) == key(folder) for p in paths)


def draw_time(painter, rect, seconds, font, right=True):
    """A small label with a clock. Due within a day: coloured, bold and with "due"."""
    soon = seconds <= DAY
    text = time_left(seconds)
    text = ("due now" if text == "now" else f"due in {text}") if soon else text
    font = QFont(font)
    font.setPixelSize(12)
    font.setWeight(QFont.Weight.DemiBold if soon else QFont.Weight.Normal)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(text) + 30
    pill = QRect(rect.right() - width + 1 if right else rect.left(), rect.center().y() - 9, width, 20)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(theme.SOON_BACK if soon else "#ececec"))
    painter.drawRoundedRect(pill, 10, 10)
    ink = QColor(theme.SOON_TEXT if soon else theme.MUTED)
    painter.setPen(ink)
    painter.drawText(pill.adjusted(23, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
    painter.setFont(theme.glyph_font(12))
    painter.drawText(pill.adjusted(8, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, chr(theme.GLYPHS["clock"]))
    painter.restore()
    return width


class Delegate(QStyledItemDelegate):
    def draw_icon(self, painter, rect, index):
        painter.save()
        if index.data(CUT):
            painter.setOpacity(0.45)
        index.siblingAtColumn(0).data(Qt.ItemDataRole.DecorationRole).paint(painter, rect)
        painter.restore()

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        editor.setObjectName("rename")
        return editor

    def setEditorData(self, editor, index):
        name = index.data(Qt.ItemDataRole.EditRole)
        editor.setText(name)
        stem = name if os.path.isdir(index.data(PATH)) else os.path.splitext(name)[0]
        # Qt selects everything just after this, so the part before the ending is chosen later.
        QTimer.singleShot(0, editor, lambda: editor.setSelection(0, len(stem)))


class RowDelegate(Delegate):
    """One cell of the details view. The row's background is drawn by the view."""

    def paint(self, painter, option, index):
        rect = option.rect.adjusted(GAP, 0, -GAP, 0)
        name = index.column() == 0
        if name:
            self.draw_icon(painter, QRect(rect.left(), rect.center().y() - 7, 16, 16), index)
            rect.setLeft(rect.left() + 26)
        seconds = index.data(LEFT)
        header = index.model().headerData(index.column(), Qt.Orientation.Horizontal)
        if header == "Time left" and seconds is not None:
            draw_time(painter, rect, seconds, option.font, right=False)
            return
        if name and seconds is not None and "Time left" not in index.model().columns:
            rect.setRight(rect.right() - draw_time(painter, rect, seconds, option.font) - 8)
        painter.setFont(option.font)
        painter.setPen(QColor(theme.TEXT if name else theme.MUTED))
        where = Qt.TextElideMode.ElideMiddle if name else Qt.TextElideMode.ElideRight
        text = painter.fontMetrics().elidedText(index.data() or "", where, rect.width())
        side = index.data(Qt.ItemDataRole.TextAlignmentRole)
        # An Arabic name still starts at the left, beside its icon.
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute
        right = side is not None and bool(side & Qt.AlignmentFlag.AlignRight)
        painter.drawText(rect, align | (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft)
                         | Qt.TextFlag.TextSingleLine, text)

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), ROW)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect.adjusted(GAP + 20, 3, -4, -3))


class TileDelegate(Delegate):
    def paint(self, painter, option, index):
        box = option.rect.adjusted(3, 3, -3, -3)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = option.state & QStyle.StateFlag.State_Selected
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.SELECTED if selected else theme.HOVER))
            painter.drawRoundedRect(box, 5, 5)
        painter.restore()
        self.draw_icon(painter, QRect(box.center().x() - 23, box.top() + 8, 48, 48), index)
        if index.data(LEFT) is not None:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            dot = QRectF(box.center().x() + 11, box.top() + 40, 20, 20)
            soon = index.data(LEFT) <= DAY
            painter.setPen(QPen(QColor("white"), 1.5))
            painter.setBrush(QColor(theme.SOON_BACK if soon else "#ececec"))
            painter.drawEllipse(dot)
            painter.setPen(QColor(theme.SOON_TEXT if soon else theme.MUTED))
            painter.setFont(theme.glyph_font(12))
            painter.drawText(dot, Qt.AlignmentFlag.AlignCenter, chr(theme.GLYPHS["clock"]))
            painter.restore()
        painter.setPen(QColor(theme.TEXT))
        painter.setFont(option.font)
        area = QRect(box.left() + 4, box.top() + 62, box.width() - 8, box.height() - 64)
        metrics = painter.fontMetrics()
        lines = self.two_lines(metrics, index.data(), area.width())
        for i, line in enumerate(lines):
            painter.drawText(QRect(area.left(), area.top() + i * metrics.height(), area.width(), metrics.height()),
                             Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextSingleLine, line)

    @staticmethod
    def two_lines(metrics, text, width):
        if metrics.horizontalAdvance(text) <= width:
            return [text]
        end = len(text)
        while metrics.horizontalAdvance(text[:end]) > width:
            end -= 1
        space = max(text.rfind(c, 0, end) for c in " -_")
        end = space + 1 if space > end // 2 else end
        return [text[:end].strip(), metrics.elidedText(text[end:].strip(), Qt.TextElideMode.ElideMiddle, width)]

    def sizeHint(self, option, index):
        return TILE

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect.adjusted(4, 62, -4, -18))


class Files:
    """What both views share. Mixed into a Qt view."""

    def prepare(self, model, selection):
        self.setModel(model)
        if selection:
            self.setSelectionModel(selection)
        self.target = None  # the folder under the mouse during a drag
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(ROW)

    def startDrag(self, actions):
        indexes = [i for i in self.selectedIndexes() if i.column() == 0]
        if not indexes:
            return
        drag = QDrag(self)
        drag.setMimeData(self.model().mimeData(indexes))
        icon = indexes[0].data(Qt.ItemDataRole.DecorationRole)
        drag.setPixmap(self.drag_picture(icon, len(indexes)))
        drag.setHotSpot(QPoint(20, 20))
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, Qt.DropAction.MoveAction)

    def drag_picture(self, icon, number):
        ratio = self.devicePixelRatioF()
        picture = QPixmap(QSize(56, 56) * ratio)
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        icon.paint(painter, QRect(4, 4, 40, 40))
        if number > 1:
            painter.setBrush(QColor(theme.ACCENT))
            painter.setPen(QPen(QColor("white"), 1))
            painter.drawRoundedRect(QRectF(26, 30, 28, 20), 10, 10)
            painter.drawText(QRectF(26, 30, 28, 20), Qt.AlignmentFlag.AlignCenter, str(number))
        painter.end()
        return picture

    def drop_folder(self, position):
        index = self.indexAt(position)
        if index.isValid():
            entry = self.model().rows[index.row()]
            if entry.is_dir:
                return entry.path
        return self.model().folder

    def dragEnterEvent(self, event):
        event.acceptProposedAction() if event.mimeData().hasUrls() else event.ignore()

    def dragMoveEvent(self, event):
        folder = self.drop_folder(event.position().toPoint())
        ok = can_drop(event.mimeData(), folder)
        if ok and folder == self.model().folder and event.source() in (self, self.viewport()):
            ok = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)  # a copy beside the original
        self.target = folder if ok and folder != self.model().folder else None
        if ok:
            event.setDropAction(drop_action(event, folder))
            event.accept()
        else:
            event.ignore()
        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.target = None
        self.viewport().update()

    def dropEvent(self, event):
        folder = self.drop_folder(event.position().toPoint())
        self.target = None
        self.viewport().update()
        if can_drop(event.mimeData(), folder):
            action = drop_action(event, folder)
            self.dropped.emit(paths_in(event.mimeData()), folder, action == Qt.DropAction.MoveAction)
            # organize does the moving itself, so the other program must not remove anything.
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()


class DetailsView(Files, QTreeView):
    dropped = Signal(list, str, bool)  # paths, folder, whether to move

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.prepare(model, None)
        self.setItemDelegate(RowDelegate(self))
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.header().setSortIndicator(model.sorted_by, model.order)  # Qt itself would start with Z to A
        self.setSortingEnabled(True)
        self.hovered = -1
        header = self.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(70)
        header.setHighlightSections(False)
        self.columns = None
        model.modelReset.connect(self.match_columns)
        self.match_columns()

    def match_columns(self):
        model, header = self.model(), self.header()
        if self.columns is not model.columns:
            self.columns = model.columns
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            for i, title in enumerate(model.columns[1:], 1):
                header.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
                header.resizeSection(i, {"Date modified": 150, "Type": 170, "Size": 90, "Time left": 140,
                                         "Folder": 220}[title])
        header.blockSignals(True)
        header.setSortIndicator(model.sorted_by, model.order)
        header.blockSignals(False)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        row = self.indexAt(event.position().toPoint()).row()
        if row != self.hovered:
            self.hovered = row
            self.viewport().update()

    def leaveEvent(self, event):
        self.hovered = -1
        self.viewport().update()
        super().leaveEvent(event)

    def drawRow(self, painter, option, index):
        selected = self.selectionModel().isRowSelected(index.row(), index.parent())
        target = self.target and index.data(PATH) == self.target
        current = self.hasFocus() and index.row() == self.currentIndex().row()
        if selected or target or index.row() == self.hovered or current:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            box = QRectF(option.rect).adjusted(3.5, 1.5, -3.5, -1.5)
            painter.setPen(QPen(QColor("#8fc1ea"), 1) if target or current and not selected else Qt.PenStyle.NoPen)
            hover = index.row() == self.hovered
            painter.setBrush(QColor(theme.SELECTED if selected or target else theme.HOVER) if selected or target or hover
                             else Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box, 4, 4)
            painter.restore()
        option.state &= ~QStyle.StateFlag.State_Selected
        super().drawRow(painter, option, index)


class IconsView(Files, QListView):
    dropped = Signal(list, str, bool)

    def __init__(self, model, selection, parent=None):
        super().__init__(parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.prepare(model, selection)
        self.setItemDelegate(TileDelegate(self))
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setGridSize(TILE)
        self.setSelectionRectVisible(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
