"""Sort preview, duplicates and settings."""
import os

from PySide6.QtCore import QDateTime, QLocale, QSize, Qt, Signal
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
                               QStackedWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import engine
from . import shell, theme
from .lists import FILE, TickList
from .model import count, file_size, short_folder
from .questions import Tick, button, label


def folder_of(path):
    return os.path.normcase(os.path.dirname(path))


class Confirm(QDialog):
    """A yes or no question. Enter and Escape both mean no. With places, each file's folder is shown too."""

    def __init__(self, heading, detail, yes, parent=None, files=(), places=False):
        super().__init__(parent)
        self.setWindowTitle("Organize")
        self.setFixedWidth(460)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        top = QVBoxLayout()
        top.setContentsMargins(24, 20, 24, 16)
        top.setSpacing(8)
        top.addWidget(label(heading, "title", wrap=True))
        for path in files[:5]:
            row = QHBoxLayout()
            picture = QLabel()
            picture.setPixmap(shell.generic_icon(path, os.path.isdir(path)).pixmap(QSize(16, 16), self.devicePixelRatioF()))
            picture.setFixedWidth(20)
            name = label("")
            # The mark keeps an Arabic name at the left, beside its icon, with its ending last.
            name.setText("\u200e" + name.fontMetrics().elidedText(os.path.basename(path), Qt.TextElideMode.ElideMiddle, 370))
            row.addWidget(picture)
            row.addWidget(name, 1)
            top.addLayout(row)
            if places:
                place = label("", "muted")
                place.setText("\u200e" + place.fontMetrics().elidedText(short_folder(os.path.dirname(path)),
                                                                       Qt.TextElideMode.ElideMiddle, 370))
                place.setToolTip(os.path.dirname(path))
                place.setContentsMargins(26, 0, 0, 4)
                top.addWidget(place)
        if len(files) > 5:
            top.addWidget(label(f"and {count(len(files) - 5, 'more item')}", "muted"))
        top.addWidget(label(detail, "muted", wrap=True))
        outer.addLayout(top)
        footer = QFrame()
        footer.setObjectName("footer")
        row = QHBoxLayout(footer)
        row.setContentsMargins(24, 14, 24, 14)
        row.addStretch()
        self.no = button("Cancel", None, self.reject)
        self.yes = button(yes, "danger", self.accept)
        row.addWidget(self.no)
        row.addWidget(self.yes)
        outer.addWidget(footer)
        self.no.setDefault(True)
        self.no.setFocus()


class SortDialog(QDialog):
    """Shows where each file would go. Nothing moves until "Move" is pressed."""
    approved = Signal(list)  # [Move]

    def __init__(self, folder, jobs, parent=None):
        super().__init__(parent)
        self.folder, self.jobs, self.by, self.moves = folder, jobs, None, {}
        name = os.path.basename(folder) or folder
        self.setWindowTitle(f"Organize: sort {name}")
        self.resize(720, 600)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        top = QVBoxLayout()
        top.setContentsMargins(24, 20, 24, 12)
        top.setSpacing(4)
        top.addWidget(label(f"Sort {name}", "title"))
        self.detail = label("", "muted", wrap=True)
        top.addWidget(self.detail)
        row = QHBoxLayout()
        row.setContentsMargins(0, 10, 0, 0)
        self.ways = {}
        for text, by in (("By type", "type"), ("By month", "month")):
            self.ways[by] = button(text, "chip", lambda b=by: self.plan(b))
            self.ways[by].setCheckable(True)
            row.addWidget(self.ways[by])
        row.addStretch()
        top.addLayout(row)
        outer.addLayout(top)

        self.list = TickList()
        self.list.setColumnWidth(1, 150)
        self.list.itemChanged.connect(self._count)
        self.empty = label("", "muted", wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.list)
        self.stack.addWidget(self.empty)
        row = QHBoxLayout()
        row.setContentsMargins(16, 0, 12, 8)
        row.addWidget(self.stack)
        outer.addLayout(row, 1)

        footer = QFrame()
        footer.setObjectName("footer")
        row = QHBoxLayout(footer)
        row.setContentsMargins(24, 14, 24, 14)
        row.setSpacing(8)
        row.addWidget(label("You can undo this afterwards.", "muted"), 1)
        self.go = button("Move files", "primary", self._approve)
        self.go.setMinimumWidth(120)
        row.addWidget(self.go)
        row.addWidget(button("Cancel", None, self.reject))
        outer.addWidget(footer)
        self.plan("type")

    def plan(self, by):
        self.by = by
        for way, chip in self.ways.items():
            chip.setChecked(way == by)
        self.go.setEnabled(False)
        self.detail.setText("Looking at the files…")

        def ready(answer):
            if by == self.by:
                self.show_plan(*answer)

        def broke(error):
            self.show_plan([], {}, False)
            self.empty.setText("This folder could not be read.")

        def work():
            moves = engine.plan_sort(self.folder, by)
            sizes = {}
            for m in moves:
                try:
                    sizes[m.src] = os.path.getsize(m.src)
                except OSError:
                    sizes[m.src] = 0
            return moves, sizes, engine.is_protected(self.folder)

        self.jobs.run("plan", work, ready, broke)

    def show_plan(self, moves, sizes, protected):
        self.list.blockSignals(True)
        self.list.clear()
        self.moves, groups = {}, {}
        for move in moves:
            groups.setdefault(os.path.dirname(move.dst), []).append(move)
        for target, members in sorted(groups.items()):
            new = "" if os.path.isdir(target) else "new folder, "
            group = QTreeWidgetItem(self.list, [os.path.basename(target), new + count(len(members), "file")])
            group.setIcon(0, shell.generic_icon("", True))
            group.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
                           | Qt.ItemFlag.ItemIsAutoTristate)
            for move in members:
                item = self.list.add_file(move.src, file_size(sizes.get(move.src, 0)), parent=group)
                self.moves[move.src] = (move, item)
            group.setCheckState(0, Qt.CheckState.Checked)
            group.setExpanded(True)
        self.list.setIndentation(22)
        self.list.blockSignals(False)
        self.stack.setCurrentIndex(0 if moves else 1)
        if protected:
            self.empty.setText("This folder belongs to a program, a game or Windows.\n"
                               "Moving its files could break something, so Organize leaves it alone.")
        elif not moves:
            self.empty.setText("There are no loose files here to sort.\nFolders and their contents stay as they are.")
        self.detail.setText("Each file goes into the folder shown above it. Untick anything that should stay. "
                            "Folders that are already here are not touched." if moves else "")
        self._count()

    def ticked(self):
        return [move for move, item in self.moves.values() if item.checkState(0) == Qt.CheckState.Checked]

    def _count(self, *_):
        number = len(self.ticked())
        self.go.setText(f"Move {count(number, 'file')}")
        self.go.setEnabled(number > 0)

    def _approve(self):
        moves = self.ticked()
        self.accept()
        self.approved.emit(moves)


class DuplicatesPage(QWidget):
    """Finds identical files in the background. One copy in each group always stays."""
    delete = Signal(list, list)  # groups, paths to recycle
    show_file = Signal(str)

    def __init__(self, jobs, folders, parent=None):
        super().__init__(parent)
        self.jobs, self.folders, self.groups, self.cancel, self.scanning = jobs, list(folders), [], None, False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 12, 0)
        outer.setSpacing(4)
        outer.addWidget(label("Duplicates", "title"))
        outer.addWidget(label("Finds files with exactly the same content, whatever they are called. "
                              "You choose what goes to the Recycle Bin.", "muted", wrap=True))
        row = QHBoxLayout()
        row.setContentsMargins(0, 10, 12, 8)
        row.setSpacing(6)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        row.addLayout(self.chips)
        row.addWidget(button("Add folder…", "link", self.add_folder))
        row.addStretch()
        self.start = button("Find duplicates", "primary", self.toggle)
        row.addWidget(self.start)
        outer.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.hide()
        outer.addWidget(self.bar)
        self.progress = label("", "muted")
        outer.addWidget(self.progress)

        self.list = TickList(3)
        self.list.setIndentation(22)
        self.list.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.list.setColumnWidth(2, 140)
        self.list.itemChanged.connect(self._changed)
        self.list.itemDoubleClicked.connect(lambda item: item.data(0, FILE) and self.show_file.emit(item.data(0, FILE)))
        self.empty = label("", "muted", wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.list)
        outer.addWidget(self.stack, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 8, 12, 10)
        self.pick = button("Tick all but the oldest copy", None, self.tick_newer)
        self.none = button("Clear ticks", None, lambda: self._tick(set()))
        self.recycle = button("", "danger", lambda: self.delete.emit(self.groups, self.ticked()))
        footer.addWidget(self.pick)
        footer.addWidget(self.none)
        self.note = label("", "muted")
        footer.addWidget(self.note, 1)
        footer.addWidget(self.recycle)
        self.footer = QWidget()
        self.footer.setLayout(footer)
        outer.addWidget(self.footer)
        self._chips()
        self.show_groups([], {})
        self.empty.setText("Choose the folders to look in, then press Find duplicates.")

    def _chips(self):
        while self.chips.count():
            self.chips.takeAt(0).widget().deleteLater()
        for folder in self.folders:
            chip = button(f"{os.path.basename(folder) or folder}  ", "chip", lambda f=folder: self.remove_folder(f))
            chip.setIcon(theme.glyph("close", theme.MUTED))
            chip.setIconSize(QSize(10, 10))
            chip.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            chip.setToolTip(f"{folder}\nClick to leave it out")
            self.chips.addWidget(chip)
        self.start.setEnabled(bool(self.folders) or self.scanning)

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder to look in")
        if folder and os.path.normpath(folder) not in self.folders:
            self.folders.append(os.path.normpath(folder))
            self._chips()

    def remove_folder(self, folder):
        self.folders = [f for f in self.folders if f != folder]
        self._chips()

    def toggle(self):
        if self.scanning:
            self.stop()
            return
        self.scanning, state = True, {"stop": False, "text": ""}
        self.cancel = state
        self.start.setText("Stop")
        self.bar.show()
        self.show_groups([], {})
        self.empty.setText("Looking for files with the same content…")
        folders = list(self.folders)

        def work():
            groups = engine.find_duplicates(folders, lambda text: state.update(text=text), lambda: state["stop"])
            details = {}
            for path in (p for g in groups for p in g):
                try:
                    st = os.stat(path)
                    details[path] = (st.st_size, min(st.st_mtime, st.st_birthtime))
                except OSError:
                    details[path] = (0, 0)
            return groups, details

        def done(answer):
            self._stopped()
            self.show_groups(*answer)
            if state["stop"]:
                self.empty.setText("Stopped.")
            elif not self.groups:
                self.empty.setText("No duplicates here. Every file is different.")

        def broke(error):
            self._stopped()
            self.empty.setText("Something went wrong while reading the files. Please try again.")

        self.timer = self.startTimer(200)
        self.jobs.run("duplicates", work, done, broke)

    def timerEvent(self, event):
        if self.cancel:
            text = self.cancel["text"]
            self.progress.setText(self.progress.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideMiddle, max(self.width() - 60, 100)))

    def stop(self):
        if self.cancel:
            self.cancel["stop"] = True

    def _stopped(self):
        self.scanning = False
        self.killTimer(self.timer)
        self.start.setText("Find duplicates")
        self.start.setEnabled(bool(self.folders))
        self.bar.hide()
        self.progress.setText("")

    def show_groups(self, groups, details):
        size = lambda group: details.get(group[0], (0, 0))[0]
        self.groups = sorted((g for g in groups if len(g) > 1), key=lambda g: -size(g) * (len(g) - 1))
        self.details, self.items = details, {}
        self.list.blockSignals(True)
        self.list.clear()
        picture = theme.glyph("folder", theme.MUTED)
        for group in self.groups:
            places = len({folder_of(p) for p in group})
            where = "in the same folder" if places == 1 else f"in {places} different folders"
            head = QTreeWidgetItem(self.list, [f"{len(group)} identical files, {file_size(size(group))} each, {where}"])
            head.setFlags(Qt.ItemFlag.ItemIsEnabled)
            head.setFirstColumnSpanned(True)
            for path in sorted(group, key=lambda p: details.get(p, (0, 0))[1]):
                date = QLocale.system().toString(QDateTime.fromSecsSinceEpoch(int(details.get(path, (0, 0))[1])),
                                                 QLocale.FormatType.ShortFormat)
                self.items[path] = self.list.add_file(path, short_folder(os.path.dirname(path)), date, parent=head,
                                                      ticked=False)
                self.items[path].setIcon(1, picture)
                self.items[path].setToolTip(1, os.path.dirname(path))
            head.setExpanded(True)
        self.list.blockSignals(False)
        self.stack.setCurrentIndex(1 if self.groups else 0)
        self.footer.setVisible(bool(self.groups))
        wasted = sum(size(g) * (len(g) - 1) for g in self.groups)
        if self.groups:
            self.progress.setText(f"{count(len(self.groups), 'group')}. Extra copies take {file_size(wasted)}.")
        self._count()

    def remove(self, paths):
        """Takes recycled files out of the list."""
        gone = set(paths)
        groups = [[p for p in g if p not in gone] for g in self.groups]
        self.show_groups(groups, self.details)
        if not self.groups:
            self.progress.setText("")
            self.empty.setText("All done. No duplicates are left here.")

    def last_in_folder(self, paths):
        """Those of these files whose folder keeps no copy once they are gone."""
        gone, last = set(paths), []
        for group in self.groups:
            kept = {folder_of(p) for p in group if p not in gone}
            last += [p for p in group if p in gone and folder_of(p) not in kept]
        return last

    def ticked(self):
        return [p for p, item in self.items.items() if item.checkState(0) == Qt.CheckState.Checked]

    def _tick(self, paths):
        self.list.blockSignals(True)
        for path, item in self.items.items():
            item.setCheckState(0, Qt.CheckState.Checked if path in paths else Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self.list.viewport().update()
        self._count()

    def tick_newer(self):
        age = lambda p: self.details.get(p, (0, 0))[1]
        self._tick({p for g in self.groups for p in sorted(g, key=age)[1:]})

    def _changed(self, item):
        group = item.parent()
        note = ""
        if group and all(group.child(i).checkState(0) == Qt.CheckState.Checked for i in range(group.childCount())):
            self.list.blockSignals(True)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            self.list.blockSignals(False)
            note = "One copy always stays."
        self._count(note)

    def _count(self, note=""):
        ticked = self.ticked()
        self.recycle.setText(f"Delete {count(len(ticked), 'file')}")
        self.recycle.setEnabled(bool(ticked))
        size = sum(self.details.get(p, (0, 0))[0] for p in ticked)
        self.note.setText("  " + (note or (f"Frees {file_size(size)}" if ticked else "")))


class Setting(QFrame):
    def __init__(self, heading, detail, on, change):
        super().__init__()
        self.setObjectName("row")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 12, 16, 12)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(label(heading))
        text.addWidget(label(detail, "muted", wrap=True))
        row.addLayout(text, 1)
        self.tick = Tick("On" if on else "Off")
        self.tick.setAccessibleName(heading)
        self.tick.setFixedWidth(76)
        self.tick.set_state(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.change = change
        self.tick.clicked.connect(self._clicked)
        row.addWidget(self.tick)

    def _clicked(self):
        on = self.tick.state != Qt.CheckState.Checked
        try:
            self.change(on)
        except OSError:
            on = not on
        self.tick.set_state(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.tick.setText("On" if on else "Off")


class SettingsPage(QWidget):
    def __init__(self, settings, startup, folders, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 18)
        outer.setSpacing(6)
        outer.addWidget(label("Settings", "title"))
        outer.addSpacing(8)
        self.startup = Setting("Start with Windows", "Opens quietly in the notification area when you sign in, "
                               "so new downloads are noticed.", startup.enabled(), startup.set)
        self.keep = Setting("Keep watching when the window is closed", "Organize stays in the notification area. "
                            "If this is off, closing the window quits the program.",
                            settings["keep_watching"], lambda on: settings.set("keep_watching", on))
        self.hidden = Setting("Show hidden files", "Files and folders that Windows normally hides.",
                              settings["show_hidden"], lambda on: settings.set("show_hidden", on))
        for row in (self.startup, self.keep, self.hidden):
            row.setMaximumWidth(720)
            outer.addWidget(row)
        outer.addSpacing(14)
        outer.addWidget(label("What Organize watches", "heading"))
        outer.addWidget(label("\n".join(folders), "muted", wrap=True))
        outer.addWidget(label("It asks only about new files that came from the internet. Program, game and hidden "
                              "folders are skipped. Nothing is ever deleted without your approval, and deleted files "
                              "go to the Recycle Bin.", "muted", wrap=True))
        outer.addStretch()
