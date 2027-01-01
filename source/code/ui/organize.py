"""Organizing one of the main folders: its stacks, one button to move them, one to put everything back."""
import os

from PySide6.QtCore import QDateTime, QLocale, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

import organizing
from . import shell
from .model import count, file_size, short_folder
from .questions import button, label

FOLDERS = ("Downloads", "Desktop", "Documents")
LOOK_AGAIN_MS = 15000  # while something is still downloading
CARD_WIDTH, SHOWN = 260, 3
WHY = {"together": "Downloaded at about the same time", "similar": "Similar names", "type": "Same type"}


def left_to_right(name):
    """The mark keeps an Arabic name at the left, with its ending last."""
    return "\u200e" + name


class Pile(QWidget):
    """Sheets on top of each other, with the icon of the first files."""

    def __init__(self, paths):
        super().__init__()
        kinds = {os.path.splitext(p)[1].lower(): p for p in reversed(paths)}
        self.icons = [shell.generic_icon(p) for p in list(kinds.values())[::-1][:3]]
        self.sheets = min(len(paths), 3)
        self.setFixedSize(96, 84)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        for i in reversed(range(self.sheets)):
            painter.save()
            painter.translate(QPointF(40, 46))
            painter.rotate((0, 7, -6)[i])
            painter.setPen(QPen(QColor("#c9d3dc"), 1))
            painter.setBrush(QColor(("#ffffff", "#f4f8fb", "#e6eef5")[i]))
            painter.drawRoundedRect(QRectF(-27, -33, 54, 66), 5, 5)
            painter.restore()
        if len(self.icons) == 1:
            self.icons[0].paint(painter, QRect(24, 30, 32, 32))
        else:
            for icon, x, y in zip(self.icons, (18, 38, 28), (22, 32, 50)):
                icon.paint(painter, QRect(x, y, 24, 24))
        painter.end()


class Card(QFrame):
    """One stack: what is in it and where it goes."""
    taken_apart = Signal(list)  # paths

    def __init__(self, stack):
        super().__init__()
        self.stack, self.all = stack, False
        self.setObjectName("row")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(Pile([m.src for m in stack.moves]))
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addStretch()
        text.addWidget(label(left_to_right(stack.title), "heading", wrap=True))
        text.addWidget(label(f"{count(len(stack.moves), 'file')}, {file_size(stack.size)}"))
        text.addWidget(label(WHY[stack.why], "muted", wrap=True))
        text.addStretch()
        top.addLayout(text, 1)
        outer.addLayout(top)
        self.target = label("Goes to " + left_to_right(short_folder(stack.target)), "muted", wrap=True)
        self.target.setToolTip(stack.target)
        outer.addWidget(self.target)
        self.names = label("", wrap=True)
        outer.addWidget(self.names)
        self.more = button("", "link", self.toggle)
        self.more.setVisible(len(stack.moves) > SHOWN)
        row = QHBoxLayout()
        row.addWidget(self.more)
        row.addStretch()
        self.separate = None
        if stack.why == "together":
            self.separate = button("Separate", None, lambda: self.taken_apart.emit([m.src for m in stack.moves]))
            self.separate.setToolTip("These files have nothing to do with each other.\n"
                                     "Sort them by name and type like all others.")
            row.addWidget(self.separate)
        outer.addLayout(row)
        outer.addStretch()
        self.show_names()

    def toggle(self):
        self.all = not self.all
        self.show_names()

    def show_names(self):
        moves = self.stack.moves if self.all else self.stack.moves[:SHOWN]
        lines = []
        for move in moves:
            old, new = os.path.basename(move.src), os.path.basename(move.dst)
            lines.append(left_to_right(old) + (f"  (as {new})" if new != old else ""))
        # Long names without spaces may break anywhere.
        self.names.setText("\n".join(line.replace("_", "_\u200b").replace("-", "-\u200b") for line in lines))
        self.more.setText("Show fewer" if self.all else f"Show all {len(self.stack.moves)}")


class OrganizePage(QWidget):
    organize = Signal(str, list)  # folder, [Move]
    put_back = Signal(str)
    open_folder = Signal(str)
    chosen = Signal()

    def __init__(self, jobs, operations, places, parent=None):
        super().__init__(parent)
        self.jobs, self.operations, self.places = jobs, operations, places
        self.name = next((name for name in FOLDERS if name in places), None)
        self.plan, self.step, self.token = None, None, 0
        self.cards, self.columns, self.working = [], 0, False
        self.apart = set()  # files the user does not want kept together, until the program is closed
        self.again = QTimer(self, singleShot=True)
        self.again.timeout.connect(lambda: self.isVisible() and self.look())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        top = QVBoxLayout()
        top.setContentsMargins(24, 18, 24, 10)
        top.setSpacing(4)
        top.addWidget(label("Organize a folder", "title"))
        top.addWidget(label("Pictures, videos, PDFs, Word, Excel and PowerPoint files and archives are put in order. "
                            "Folders and everything else stay where they are.", "muted", wrap=True))
        row = QHBoxLayout()
        row.setContentsMargins(0, 10, 0, 0)
        row.setSpacing(6)
        self.chips = {}
        for name in FOLDERS:
            if name in places:
                self.chips[name] = button(name, "chip", lambda n=name: self.choose(n))
                self.chips[name].setCheckable(True)
                row.addWidget(self.chips[name])
        row.addStretch()
        top.addLayout(row)
        outer.addLayout(top)

        content = QWidget()
        self.content = QVBoxLayout(content)
        self.content.setContentsMargins(24, 4, 24, 16)
        self.content.setSpacing(12)
        self.last = QFrame()
        self.last.setObjectName("notice")
        self.last_rows = QVBoxLayout(self.last)
        self.last_rows.setContentsMargins(16, 12, 12, 12)
        self.last_rows.setSpacing(2)
        self.content.addWidget(self.last)
        self.empty = label("", "muted", wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setContentsMargins(0, 50, 0, 50)
        self.content.addWidget(self.empty)
        self.rejoin = button("", "link", self.join_again)
        self.content.addWidget(self.rejoin, 0, Qt.AlignmentFlag.AlignLeft)
        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        self.content.addLayout(self.grid)
        self.stays = button("", "link", self.toggle_reasons)
        self.content.addWidget(self.stays, 0, Qt.AlignmentFlag.AlignLeft)
        self.reasons = label("", "muted", wrap=True)
        self.reasons.setContentsMargins(8, 0, 0, 0)
        self.content.addWidget(self.reasons)
        self.content.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setObjectName("stacks")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll, 1)

        self.footer = QFrame()
        self.footer.setObjectName("footer")
        row = QHBoxLayout(self.footer)
        row.setContentsMargins(24, 12, 24, 12)
        text = QVBoxLayout()
        text.addWidget(label("Nothing moves until you press Organize. Afterwards, one button puts everything back.", "muted", wrap=True))
        self.uploads = label("Some of these places are in OneDrive, so those files will also be uploaded there.",
                             wrap=True)
        text.addWidget(self.uploads)
        row.addLayout(text, 1)
        self.go = button("", "primary", self.press)
        self.go.setMinimumWidth(160)
        row.addWidget(self.go)
        outer.addWidget(self.footer)
        self.clear()

    @property
    def folder(self):
        return self.places.get(self.name)

    def choose(self, name):
        """Shows the stacks of this folder at once. Moves nothing."""
        if name != self.name:
            self.name = name
            self.clear()
        self.chosen.emit()
        self.look()

    def clear(self):
        self.plan = self.step = None
        for name, chip in self.chips.items():
            chip.setChecked(name == self.name)
        self.show_plan(None)
        self.show_last(None)
        self.empty.setText("Looking at the files…")
        self.scroll.verticalScrollBar().setValue(0)

    def set_working(self, working):
        """While files are being moved, the stacks are out of date."""
        self.working = working
        self.go.setEnabled(not working)
        for each in (*self.chips.values(), *self.last.findChildren(QWidget)):
            each.setEnabled(not working)

    def take_apart(self, paths):
        self.apart.update(paths)
        self.look()

    def join_again(self):
        self.apart -= {move.src for card in self.cards for move in card.stack.moves}
        self.look()

    def look(self):
        if self.working or not self.folder:
            return
        self.token += 1
        token, name, places, apart = self.token, self.name, dict(self.places), set(self.apart)

        def ready(plan):
            if token != self.token or self.working:
                return
            step = self.operations.organized(places[name])
            self.show_last(step)
            if plan != self.plan:
                self.show_plan(plan)
            if plan.changing:
                self.again.start(LOOK_AGAIN_MS)

        def broke(error):
            if token == self.token:
                self.clear()
                self.empty.setText("This folder cannot be read. It may be gone, or its drive is not connected.")

        self.jobs.run("plan", lambda: organizing.plan(name, places, apart=apart), ready, broke)

    # showing

    def show_plan(self, plan):
        self.plan = plan
        for card in self.cards:
            self.grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards = [Card(stack) for stack in plan.stacks] if plan else []
        for card in self.cards:
            card.taken_apart.connect(self.take_apart)
        self.arrange()
        separated = sum(move.src in self.apart for card in self.cards for move in card.stack.moves)
        self.rejoin.setText(f"Keep {count(separated, 'separated file')} together again")
        self.rejoin.setVisible(bool(separated))
        staying = plan.staying if plan else []
        number = len(staying)
        self.stays.setText(f"{count(number, 'file')} {'stays' if number == 1 else 'stay'} here")
        self.stays.setVisible(bool(number))
        by_reason = {}
        for path, reason in staying:
            by_reason.setdefault(reason, []).append("     " + left_to_right(os.path.basename(path)))
        self.reasons.setText("\n\n".join("\n".join([reason, *names]) for reason, names in by_reason.items()))
        self.reasons.setVisible(bool(number) and not self.reasons.isHidden())
        if plan and plan.protected:
            self.empty.setText("This folder belongs to a program, a game or Windows.\n"
                               "Moving its files could break something, so Organize leaves it alone.")
        else:
            self.empty.setText("Nothing to organize here.\nFolders and their contents stay as they are.")
        self.empty.setVisible(not self.cards)
        total = sum(len(card.stack.moves) for card in self.cards)
        self.go.setText(f"Organize {count(total, 'file')}")
        self.go.setVisible(bool(total))
        self.footer.setVisible(bool(total))
        self.uploads.setVisible(bool(plan and plan.uploads))

    def arrange(self):
        columns = max(1, (self.width() - 48) // (CARD_WIDTH + 12))
        for i, card in enumerate(self.cards):
            self.grid.addWidget(card, i // columns, i % columns)
        for i in range(max(columns, self.columns)):
            self.grid.setColumnStretch(i, int(i < columns))
        self.columns = columns

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if max(1, (self.width() - 48) // (CARD_WIDTH + 12)) != self.columns:
            self.arrange()

    def toggle_reasons(self):
        self.reasons.setVisible(self.reasons.isHidden())

    def show_last(self, step):
        """Where everything went the last time, and the way back."""
        while self.last_rows.count():
            widget = self.last_rows.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        self.step, self.back = step, None
        self.last.setVisible(bool(step))
        if not step:
            return
        moved = list(step.moved.values())
        when = QLocale.system().toString(QDateTime.fromSecsSinceEpoch(int(step.when)), QLocale.FormatType.ShortFormat)
        self.back = button("Put everything back", None, lambda: self.put_back.emit(self.folder))
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(label(f"Organized {count(len(moved), 'file')}", "heading"))
        text.addWidget(label(when, "muted"))
        row.addLayout(text, 1)
        row.addWidget(self.back)
        self.last_rows.addWidget(head)
        folders = {}
        for m in moved:
            folders.setdefault(os.path.dirname(m["dst"]), []).append(m)
        for folder, members in folders.items():
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(label(f"{count(len(members), 'file')} in {left_to_right(short_folder(folder))}", wrap=True), 1)
            row.addWidget(button("Open", "link", lambda f=folder: self.open_folder.emit(f)))
            self.last_rows.addWidget(line)

    def press(self):
        if not self.working and self.plan:
            self.organize.emit(self.folder, [move for stack in self.plan.stacks for move in stack.moves])
