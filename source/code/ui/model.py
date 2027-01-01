"""The rows of a folder or of the temporary files: reading, sorting, filtering, showing."""
import math
import os
import re
import stat
from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QDateTime, QLocale, QMimeData, QModelIndex, Qt, QUrl, Signal

from core import DAY
from . import shell

HIDDEN_OR_SYSTEM, NOT_ON_DISK = 0x2 | 0x4, 0x1000 | 0x400000
PATH, LEFT, CUT = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1, Qt.ItemDataRole.UserRole + 2


@dataclass(slots=True)
class Entry:
    path: str
    name: str
    is_dir: bool
    size: int
    modified: float
    online: bool = False


def list_folder(folder, hidden=False):
    """Everything directly in the folder. Raises OSError if it cannot be read."""
    found = []
    with os.scandir(folder) as items:
        for item in items:
            try:
                st = item.stat(follow_symlinks=False)
                is_dir = item.is_dir()
            except OSError:
                continue
            if hidden or not st.st_file_attributes & HIDDEN_OR_SYSTEM:
                found.append(Entry(item.path, item.name, is_dir, st.st_size, st.st_mtime,
                                   bool(st.st_file_attributes & NOT_ON_DISK)))
    return found


def list_files(paths):
    """The same rows for files from anywhere, for the temporary files view."""
    found = []
    for path in paths:
        try:
            st = os.stat(path)
        except OSError:
            continue
        found.append(Entry(path, os.path.basename(path), stat.S_ISDIR(st.st_mode), st.st_size, st.st_mtime,
                           bool(st.st_file_attributes & NOT_ON_DISK)))
    return found


def natural(text):
    """"file 2" before "file 10"."""
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part)
            for part in re.split(r"(\d+)", text.casefold()) if part]


def file_size(size):
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} GB" if unit == "GB" else f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def time_left(seconds):
    if seconds <= 0:
        return "now"
    hours = math.ceil(seconds / 3600)
    count, unit = (hours, "hour") if hours < 24 else (math.ceil(seconds / DAY), "day")
    return f"{count} {unit}" + ("s" if count > 1 else "")


def short_folder(folder):
    """A folder's path, without the part that leads to the user's own folder."""
    home = os.path.expanduser("~")
    if os.path.normcase(folder) == os.path.normcase(home):
        return "Home"
    if os.path.normcase(folder).startswith(os.path.normcase(home) + os.sep):
        return folder[len(home) + 1:]
    return folder


def count(number, noun="item"):
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


FOLDER_COLUMNS = ("Name", "Date modified", "Type", "Size")
TEMPORARY_COLUMNS = ("Name", "Time left", "Size", "Folder")


class FileModel(QAbstractTableModel):
    rename = Signal(str, str)      # path, new name
    wants_icon = Signal(str)       # a path whose own icon should be read in the background

    def __init__(self, parent=None):
        super().__init__(parent)
        self.columns = FOLDER_COLUMNS
        self.entries, self.rows, self.left = [], [], {}
        self.filter, self.sorted_by, self.order = "", 0, Qt.SortOrder.AscendingOrder
        self.own_icons, self.cut = {}, set()
        self.folder = None  # the folder being shown, where renaming is possible

    # content

    def show(self, columns, entries, left, folder):
        """left: {path in lower case: seconds} of temporary files. Returns whether the rows changed."""
        same = (columns, entries, folder) == (self.columns, self.entries, self.folder)
        texts = {p: time_left(s) for p, s in left.items()}
        if same and texts == {p: time_left(s) for p, s in self.left.items()}:
            return False
        self.beginResetModel()
        if columns != self.columns:
            self.sorted_by = 1 if columns is TEMPORARY_COLUMNS else 0
            self.order = Qt.SortOrder.AscendingOrder
        self.columns, self.entries, self.left, self.folder = columns, entries, left, folder
        self._arrange()
        self.endResetModel()
        return True

    def seconds(self, item):
        return self.left.get(os.path.normcase(item.path))

    def _arrange(self):
        words = self.filter.casefold().split()
        rows = [e for e in self.entries if all(w in e.name.casefold() for w in words)]
        column = self.columns[self.sorted_by]
        rows.sort(key=lambda e: natural(e.name))
        keys = {"Date modified": lambda e: e.modified, "Size": lambda e: e.size,
                "Type": lambda e: shell.type_name(e.name, e.is_dir).casefold(),
                "Time left": lambda e: self.seconds(e) or 0,
                "Folder": lambda e: os.path.dirname(e.path).casefold()}
        down = self.order == Qt.SortOrder.DescendingOrder
        if column in keys:
            rows.sort(key=keys[column], reverse=down)
        elif down:
            rows.reverse()
        rows.sort(key=lambda e: not e.is_dir)  # folders stay on top
        self.rows = rows

    def rearrange(self):
        self.beginResetModel()
        self._arrange()
        self.endResetModel()

    def set_filter(self, text):
        if text != self.filter:
            self.filter = text
            self.rearrange()

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        if 0 <= column < len(self.columns) and (column, order) != (self.sorted_by, self.order):
            self.sorted_by, self.order = column, order
            self.rearrange()

    def set_own_icon(self, path, index):
        self.own_icons[path] = index
        for row, e in enumerate(self.rows):
            if e.path == path:
                self.dataChanged.emit(self.index(row, 0), self.index(row, 0), [Qt.ItemDataRole.DecorationRole])

    def set_cut(self, paths):
        self.cut = set(paths)
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0))

    def row_of(self, path):
        key = os.path.normcase(path)
        return next((i for i, e in enumerate(self.rows) if os.path.normcase(e.path) == key), -1)

    # what Qt asks for

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and section < len(self.columns):
            if role == Qt.ItemDataRole.DisplayRole:
                return self.columns[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft

    def icon(self, e):
        own = e.is_dir or os.path.splitext(e.name)[1].lower() in shell.OWN_ICON
        if own and not e.online:
            if e.path not in self.own_icons:
                self.own_icons[e.path] = None
                self.wants_icon.emit(e.path)
            if self.own_icons[e.path]:
                return shell.icon_at(self.own_icons[e.path])
        return shell.generic_icon(e.name, e.is_dir)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        e, column = self.rows[index.row()], self.columns[index.column()]
        if role == PATH:
            return e.path
        if role == LEFT:
            return self.seconds(e)
        if role == CUT:
            return e.path in self.cut
        if role == Qt.ItemDataRole.DecorationRole and index.column() == 0:
            return self.icon(e)
        if role == Qt.ItemDataRole.TextAlignmentRole and column == "Size":
            return Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        if role == Qt.ItemDataRole.ToolTipRole:
            return e.path if column in ("Name", "Folder") else None
        if role == Qt.ItemDataRole.EditRole:
            return e.name
        if role == Qt.ItemDataRole.DisplayRole:
            if column == "Name":
                return e.name
            if column == "Date modified":
                return QLocale.system().toString(QDateTime.fromSecsSinceEpoch(int(e.modified)),
                                                 QLocale.FormatType.ShortFormat)
            if column == "Type":
                return shell.type_name(e.name, e.is_dir)
            if column == "Size":
                return "" if e.is_dir else file_size(e.size)
            if column == "Time left":
                return time_left(self.seconds(e) or 0)
            return short_folder(os.path.dirname(e.path))

    def flags(self, index):
        flags = super().flags(index) | Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled
        return flags | Qt.ItemFlag.ItemIsEditable if index.column() == 0 else flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        e = self.rows[index.row()] if index.isValid() and index.row() < len(self.rows) else None
        if e and role == Qt.ItemDataRole.EditRole and value.strip() and value.strip() != e.name:
            self.rename.emit(e.path, value.strip())
        return False  # the row changes when the file has really been renamed

    def mimeData(self, indexes):
        mime = QMimeData()
        paths = dict.fromkeys(i.data(PATH) for i in indexes)
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        return mime
