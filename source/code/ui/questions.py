"""The questions about files, with the same answer rules as before:
unticked files are asked about next; closing or silence is "not answered"; closing the program
records nothing; nothing is deleted without a press of Delete."""
import os
import time

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QVBoxLayout)

from . import theme
from .lists import TickList
from .model import count, short_folder

ANSWER_TIMEOUT_MS = 5 * 60 * 1000
POLL_MS = 3000
PRESETS = (("1 day", "1"), ("2 days", "2"), ("1 week", "7"), ("30 days", "30"))


def label(text, role=None, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


def button(text, kind=None, command=None):
    widget = QPushButton(text)
    widget.setProperty("kind", kind)
    widget.setAutoDefault(False)
    if command:
        widget.clicked.connect(lambda _=False: command())
    return widget


class Tick(QAbstractButton):
    """A check box drawn like the ticks in the list."""

    def __init__(self, text):
        super().__init__()
        self.setText(text)
        self.setCheckable(True)
        self.state = Qt.CheckState.Checked
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(32)

    def set_state(self, state):
        self.state = state
        self.setChecked(state == Qt.CheckState.Checked)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        theme.draw_check(painter, QRect(8, self.height() // 2 - 9, 18, 18), self.state, self.isEnabled())
        painter.setPen(QColor(theme.TEXT if self.isEnabled() else theme.FAINT))
        painter.drawText(self.rect().adjusted(36, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(theme.TEXT), 1.5))
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -3, -3), 4, 4)
        painter.end()


class Question(QDialog):
    """answered: (value, files, days), or None for closed or silence."""
    answered = Signal(object)

    def __init__(self, title, heading, detail, paths, buttons, ask_days=False, hint="", rest="", parent=None,
                 timeout=True):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.abandoned, self.result_value, self.rest = False, None, rest
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QVBoxLayout()
        top.setContentsMargins(24, 20, 24, 12)
        top.setSpacing(4)
        top.addWidget(label(heading, "title", wrap=True))
        top.addWidget(label(detail, "muted", wrap=True))
        outer.addLayout(top)

        self.all = Tick("")
        self.all.clicked.connect(self._toggle_all)
        row = QHBoxLayout()
        row.setContentsMargins(16, 0, 16, 0)
        row.addWidget(self.all)
        self.all.setVisible(len(paths) > 1)
        outer.addLayout(row)

        self.list = TickList()
        self.list.setColumnWidth(1, 170)
        self.items = {p: self.list.add_file(p, short_folder(os.path.dirname(p))) for p in paths}
        self.list.itemChanged.connect(self._count)
        if len(paths) <= 8:
            self.list.setFixedHeight(len(paths) * 34 + 2)
        else:
            self.list.setMinimumHeight(8 * 34)
        row = QHBoxLayout()
        row.setContentsMargins(16, 0, 12, 12)
        row.addWidget(self.list)
        outer.addLayout(row, 1)

        self.days, self.presets = QLineEdit("2"), {}
        self.error = label("", "error")
        if ask_days:
            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet(f"background: {theme.LINE}")
            outer.addWidget(line)
            row = QHBoxLayout()
            row.setContentsMargins(24, 12, 24, 4)
            row.setSpacing(6)
            row.addWidget(label("Ask me again in" if len(buttons) == 1 else "If temporary, ask again in"))
            row.addSpacing(4)
            for text, days in PRESETS:
                chip = button(text, "chip", lambda d=days: self.days.setText(d))
                chip.setCheckable(True)
                self.presets[days] = chip
                row.addWidget(chip)
            row.addSpacing(6)
            self.days.setFixedWidth(52)
            self.days.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.days.setAccessibleName("Days")
            row.addWidget(self.days)
            row.addWidget(label("days"))
            row.addStretch()
            outer.addLayout(row)
            self.days.textChanged.connect(self._days_changed)
            self._days_changed("2")
        row = QHBoxLayout()
        row.setContentsMargins(24, 0, 24, 8)
        row.addWidget(self.error)
        outer.addLayout(row)

        footer = QFrame()
        footer.setObjectName("footer")
        row = QHBoxLayout(footer)
        row.setContentsMargins(24, 14, 24, 14)
        row.setSpacing(8)
        row.addWidget(label(hint, "muted", wrap=True), 1)
        self.buttons, self.primary = {}, None
        for text, value, kind in buttons:
            press = button(text, kind, lambda v=value: self.answer(v))
            press.setMinimumWidth(104)
            self.buttons[value] = press
            row.addWidget(press)
            if kind == "primary":
                self.primary = press
        outer.addWidget(footer)

        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.reject)
        if timeout:
            self.timer.start(ANSWER_TIMEOUT_MS)
        self.finished.connect(self._finished)
        self._count()
        self.setFixedWidth(600)
        if len(paths) > 8:
            self.resize(600, min(640, self.screen().availableGeometry().height() - 60))
        self.list.setFocus()

    # answering

    def ticked(self):
        return [p for p, item in self.items.items() if item.checkState(0) == Qt.CheckState.Checked]

    def answer(self, value):
        files, days = self.ticked(), self.days.text().strip()
        if not files:
            self.error.setText("Tick at least one file.")
        elif value == "temp" and not (days.isascii() and days.isdigit() and 1 <= int(days) <= 3650):
            self.error.setText("Days must be a number from 1 to 3650.")
            self.days.setFocus()
            self.days.selectAll()
        else:
            self.result_value = (value, files, int(days) if value == "temp" else None)
            self.accept()

    def _finished(self, _):
        self.timer.stop()
        if not self.abandoned:
            self.answered.emit(self.result_value)
        self.deleteLater()

    def abandon(self):
        """The program is closing: there is no answer to record."""
        self.abandoned = True
        self.reject()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Enter presses the button reached with Tab, otherwise the blue one. Never Delete.
            focused = self.focusWidget()
            press = focused if focused in self.buttons.values() else self.primary
            if press and press is not self.buttons.get("delete"):
                press.click()
            return
        super().keyPressEvent(event)

    # keeping the window up to date

    def _days_changed(self, text):
        self.error.setText("")
        for days, chip in self.presets.items():
            chip.setChecked(days == text.strip())

    def _toggle_all(self):
        on = len(self.ticked()) < len(self.items)
        self.list.blockSignals(True)
        for item in self.items.values():
            item.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.list.blockSignals(False)
        self.list.viewport().update()
        self._count()

    def _count(self, *_):
        ticked, total = len(self.ticked()), len(self.items)
        self.error.setText("")
        self.all.set_state(Qt.CheckState.Checked if ticked == total else
                           Qt.CheckState.PartiallyChecked if ticked else Qt.CheckState.Unchecked)
        text = f"All {total} files" if ticked == total else f"{ticked} of {total} files"
        self.all.setText(text + (f". {self.rest}" if 0 < ticked < total and self.rest else ""))
        if "delete" in self.buttons:
            self.buttons["delete"].setText(f"Delete {count(ticked, 'file')}")


class Watcher(QObject):
    """Looks for new downloads every few seconds and asks one question at a time."""
    changed = Signal()          # answers or files changed
    problem = Signal(str, list)  # title, [(path, reason)]

    def __init__(self, store, folders, operations, jobs, parent=None):
        super().__init__(parent)
        self.store, self.folders, self.operations, self.jobs = store, folders, operations, jobs
        self.question, self.deleting, self.closing = None, False, False
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.tick)

    def tick(self):
        start = time.monotonic()

        def finish(_=None):
            # A large home folder takes longer to look through, so it is done less often.
            self.timer.start(max(POLL_MS, int((time.monotonic() - start) * 10000)))

        def done(_):
            finish()
            self.changed.emit()
            self.ask()

        if not self.closing:
            self.jobs.run("watch", lambda: self.store.update(self.folders), done, finish)

    def _open(self, question, done):
        question.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)  # do not catch typing elsewhere
        question.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.question = question

        def answered(result):
            self.question = None
            done(result)
            self.changed.emit()
            QTimer.singleShot(0, self, self.ask)

        question.answered.connect(answered)
        question.show()

    def ask(self):
        if self.question or self.deleting or self.closing:
            return
        batch = self.store.due_batch()
        if batch:
            self.ask_new(batch)
            return
        due = self.store.due_expired()
        if due:
            self.ask_expired(due)

    def ask_new(self, paths):
        one = len(paths) == 1
        question = Question(
            "Organize: new downloads", f"{count(len(paths), 'new file')} from the internet",
            ("Is it temporary, or do you want to keep it?" if one else
             "Are they temporary, or do you want to keep them?") + " Nothing is moved or deleted now.",
            paths, [("Temporary", "temp", "primary"), ("Keep", "keep", None)], ask_days=True,
            hint="Close this window to decide later.", rest="You are asked about the others next.")

        def done(result):
            if result is None:
                self.store.unanswered(paths)
                return
            value, files, days = result
            self.store.mark_temp(files, days) if value == "temp" else self.store.mark_keep(files)
            rest = [p for p in paths if p not in files]
            if rest:
                self.ask_new(rest)

        self._open(question, done)

    def ask_expired(self, paths):
        question = Question(
            "Organize: time is up", f"Time is up for {count(len(paths), 'temporary file')}",
            "Delete or keep? Deleted files go to the Recycle Bin, so you can still get them back.",
            paths, [("Keep", "keep", None), ("Delete", "delete", "danger")],
            hint="Close this window to be asked again tomorrow.", rest="The others stay until tomorrow.")

        def done(result):
            if result is None:
                self.store.snooze(paths)
                return
            value, files, _ = result
            self.store.snooze([p for p in paths if p not in files])
            if value == "keep":
                self.store.mark_keep(files)
                return
            self.deleting, reasons = True, {}

            def recycle(path):
                result = self.operations.recycle([path])
                reasons.update(result.failed)
                return not result.failed

            def deleted(failed):
                self.deleting = False
                if failed:
                    self.store.snooze(failed)
                    self.problem.emit("Not deleted", [(p, reasons.get(p, "The file has changed.")) for p in failed])
                self.changed.emit()
                self.ask()

            def broke(error):
                deleted(files)

            self.jobs.run("files", lambda: self.store.delete_approved(files, recycle), deleted, broke)

        self._open(question, done)

    def close(self):
        self.closing = True
        self.timer.stop()
        if self.question:
            self.question.abandon()
