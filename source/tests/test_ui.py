"""The PySide6 windows, used through real key presses and clicks on temporary folders.

Nothing appears on the screen. The clipboard, the Recycle Bin and "Start with Windows" are
stand-ins, so the computer's own are not touched.
"""
import ctypes
import os
import struct
import sys
import tempfile
import time
import unittest
from ctypes import wintypes
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton

import core
import engine
from ui import model, theme, views
from ui.jobs import Jobs
from ui.navigation import DUPLICATES, ORGANIZE, SETTINGS, TEMPORARY
from ui.pages import SortDialog
from ui.settings import Settings
from ui.window import COPY_EFFECT, DROP_EFFECT, MOVE_EFFECT, SHOW_MESSAGE, Window

KEY, CTRL = Qt.Key, Qt.KeyboardModifier.ControlModifier
ALT, SHIFT = Qt.KeyboardModifier.AltModifier, Qt.KeyboardModifier.ShiftModifier
LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
app = QApplication.instance() or QApplication(["test"])
theme.apply(app)


class Clipboard(QObject):
    dataChanged = Signal()

    def __init__(self):
        super().__init__()
        self.mime = QMimeData()

    def mimeData(self):
        return self.mime

    def setMimeData(self, mime):
        self.mime = mime
        self.dataChanged.emit()

    def clear(self):
        self.setMimeData(QMimeData())


class Startup:
    on = False

    def enabled(self):
        return self.on

    def set(self, on):
        self.on = on


def mark_from_internet(path):
    with open(path + ":Zone.Identifier", "w") as f:
        f.write("[ZoneTransfer]\nZoneId=3\n")


def pause(milliseconds):
    """Handles events for a while. QTest.qWait would keep the background threads from running."""
    end = time.monotonic() + milliseconds / 1000
    while True:
        app.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.002)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.dir = os.path.join(self.home, "Stuff")
        self.data = os.path.join(self.home, "data")
        os.mkdir(self.dir)
        self.now, self.recycled, self.errors = time.time(), [], []

        def recycle(path):
            self.recycled.append(os.path.basename(path))
            os.remove(path) if os.path.isfile(path) else os.rmdir(path)
            return True

        for patcher in (mock.patch("core.time.time", lambda: self.now), mock.patch("core.recycle", recycle),
                        mock.patch("core.recycle_problem", lambda path: None),
                        mock.patch.dict(os.environ, {"USERPROFILE": self.home}),
                        # Qt only prints an error inside a slot, so it is collected here.
                        mock.patch("sys.excepthook", lambda kind, error, trace: self.errors.append(error))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))

    def file(self, *parts, content="x"):
        path = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    def open(self, place=None):
        self.store = core.Store(os.path.join(self.data, "state.json"))
        self.store.update([self.dir])
        self.clipboard, self.startup = Clipboard(), Startup()
        self.operations = engine.Operations(os.path.join(self.data, "undo.jsonl"))
        self.window = w = Window([self.dir], self.store, self.operations,
                                 Settings(os.path.join(self.data, "settings.json")), Jobs(), self.startup,
                                 self.clipboard, tray=False)
        self.addCleanup(self.shut)
        w.bring_up()
        w.go(place or self.dir)
        self.settle()
        return w

    def shut(self):
        w, self.window = self.window, None
        if not w:
            return
        self.wait(lambda: all(w.jobs.idle(lane) for lane in w.jobs.lanes))
        w.closing = True
        w.watcher.close()
        w.jobs.stopped = True
        if w.files.directories():
            w.files.removePaths(w.files.directories())
        w.hide()
        w.deleteLater()
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait(self, condition, seconds=5):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, "waited too long")
            pause(5)

    def settle(self):
        """Until nothing is being read or moved and the list is up to date."""
        quiet, end, jobs = 0, time.monotonic() + 8, self.window.jobs
        while quiet < 4:
            self.assertLess(time.monotonic(), end, "never became quiet")
            pause(5)
            quiet = quiet + 1 if all(jobs.idle(lane) for lane in jobs.lanes) else 0

    def names(self):
        return [e.name for e in self.window.model.rows]

    def row(self, name):
        return self.window.model.index(self.names().index(name), 0)

    def pick(self, *names):
        """Clicks the rows, the others with Ctrl."""
        view = self.window.view
        for i, name in enumerate(names):
            index = self.row(name)
            view.scrollTo(index)
            QTest.mouseClick(view.viewport(), LEFT, CTRL if i else NONE, view.visualRect(index).center())
        self.assertEqual(sorted(map(os.path.basename, self.window.selected())), sorted(names))

    def press(self, key, modifiers=NONE, widget=None):
        self.window.activateWindow()  # the off-screen system does not do it after a dialog
        app.processEvents()
        QTest.keyClick(widget or self.window.view, key, modifiers)
        self.settle()

    @staticmethod
    def mime(*paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        return mime

    def drop(self, path, where, modifiers=NONE):
        mime = self.mime(path)
        self.window.view.dropEvent(QDropEvent(
            QPointF(where), Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, mime, LEFT, modifiers))
        self.settle()


class Explorer(Base):
    def test_folders_first_natural_order_and_column_sorting(self):
        self.file("file 10.txt")
        self.file("file 2.txt", content="x" * 5000)
        self.file("تقرير.docx")
        os.mkdir(os.path.join(self.dir, "zebra"))
        w = self.open()
        self.assertEqual(self.names(), ["zebra", "file 2.txt", "file 10.txt", "تقرير.docx"])
        header = w.details.header()
        spot = QPoint(header.sectionViewportPosition(3) + 20, 10)
        QTest.mouseClick(header.viewport(), LEFT, NONE, spot)
        self.assertEqual((self.names()[0], self.names()[-1]), ("zebra", "file 2.txt"))

    def test_open_back_forward_and_up(self):
        self.file("inner", "a.txt")
        w = self.open()
        spot = w.view.visualRect(self.row("inner")).center()
        QTest.mouseClick(w.view.viewport(), LEFT, NONE, spot)
        QTest.mouseDClick(w.view.viewport(), LEFT, NONE, spot)
        self.settle()
        self.assertEqual(self.names(), ["a.txt"])
        self.press(KEY.Key_Left, ALT)
        self.assertEqual(self.names(), ["inner"])
        self.press(KEY.Key_Right, ALT)
        self.assertEqual(self.names(), ["a.txt"])
        self.press(KEY.Key_Up, ALT)
        self.assertEqual([os.path.basename(p) for p in w.selected()], ["inner"], "the folder we came from is selected")
        self.press(KEY.Key_Return)
        self.assertEqual(self.names(), ["a.txt"])
        self.press(KEY.Key_Backspace)
        self.assertEqual(self.names(), ["inner"])

    def test_path_bar_crumbs_and_typing(self):
        self.file("one", "two", "a.txt")
        deep = os.path.join(self.dir, "one", "two")
        w = self.open(deep)
        self.assertEqual([c.text() for c in w.pathbar.crumbs], ["Home", "Stuff", "one", "two"])
        QTest.mouseClick(w.pathbar.crumbs[1], LEFT)
        self.settle()
        self.assertEqual(self.names(), ["one"])
        self.press(KEY.Key_L, CTRL)
        self.assertEqual(w.pathbar.edit.selectedText(), self.dir)
        QTest.keyClicks(w.pathbar.edit, deep)
        self.press(KEY.Key_Return, widget=w.pathbar.edit)
        self.assertEqual(self.names(), ["a.txt"])
        self.press(KEY.Key_L, CTRL)
        QTest.keyClicks(w.pathbar.edit, r"C:\no\such\folder")
        self.press(KEY.Key_Return, widget=w.pathbar.edit)
        self.assertEqual(self.names(), ["a.txt"])
        self.assertIn("There is no folder", w.notice.text.text())

    def test_filter(self):
        for name in ("apple.txt", "banana.txt", "pineapple.txt"):
            self.file(name)
        w = self.open()
        self.press(KEY.Key_F, CTRL)
        QTest.keyClicks(w.filter, "APPLE")
        self.assertEqual(self.names(), ["apple.txt", "pineapple.txt"])
        w.filter.setText("zzz")
        self.assertEqual(w.empty_heading.text(), "Nothing matches")
        self.assertTrue(w.empty.isVisible())
        w.filter.clear()
        self.assertFalse(w.empty.isVisible())

    def test_changes_made_elsewhere_appear_and_keep_the_selection(self):
        self.file("a.txt")
        self.file("b.txt")
        w = self.open()
        self.pick("b.txt")
        self.file("aa.txt")
        self.wait(lambda: "aa.txt" in self.names())
        self.assertEqual([os.path.basename(p) for p in w.selected()], ["b.txt"])

    def test_icon_view_shares_the_selection_and_opens_folders(self):
        self.file("inner", "a.txt")
        self.file("b.txt")
        w = self.open()
        self.pick("b.txt")
        QTest.mouseClick(w.tools["icons_view"], LEFT)
        self.assertIs(w.pages.currentWidget(), w.icons)
        self.assertEqual(len(w.icons.selectedIndexes()), 1)
        self.pick("inner")
        self.press(KEY.Key_Return)
        self.assertEqual(self.names(), ["a.txt"])
        self.assertEqual(Settings(w.settings.path)["view"], "icons")

    def test_hidden_files_and_unreadable_folder(self):
        ctypes.windll.kernel32.SetFileAttributesW(self.file("secret.txt"), 0x2)
        self.file("a.txt")
        w = self.open()
        self.assertEqual(self.names(), ["a.txt"])
        w.settings.set("show_hidden", True)
        self.settle()
        self.assertEqual(self.names(), ["a.txt", "secret.txt"])
        with mock.patch("ui.window.list_folder", side_effect=PermissionError(13, "no")):
            w.refresh()
            self.settle()
        self.assertEqual(w.empty_heading.text(), "This folder cannot be opened")

    def test_removed_folder_goes_up(self):
        path = self.file("inner", "a.txt")
        w = self.open(os.path.dirname(path))
        os.remove(path)
        os.rmdir(os.path.dirname(path))
        self.wait(lambda: w.place == self.dir)

    def test_five_thousand_files_stay_quick(self):
        for i in range(5000):
            open(os.path.join(self.dir, f"file {i}.txt"), "w").close()
        w = self.open()
        self.assertEqual(len(self.names()), 5000)
        for name, work in (("filter", lambda: w.filter.setText("99")), ("unfilter", lambda: w.filter.setText("")),
                           ("sort", lambda: w.model.sort(1)), ("select all", w.select_all),
                           ("icons", lambda: w.set_view("icons")), ("draw", w.grab)):
            start = time.perf_counter()
            work()
            app.processEvents()
            self.assertLess(time.perf_counter() - start, 0.7, name)


class Actions(Base):
    def test_copy_and_paste(self):
        self.file("a.txt", content="hello")
        target = os.path.join(self.dir, "target")
        os.mkdir(target)
        w = self.open()
        self.pick("a.txt")
        self.press(KEY.Key_C, CTRL)
        self.assertEqual(bytes(self.clipboard.mime.data(DROP_EFFECT)), struct.pack("<I", COPY_EFFECT))
        w.go(target)
        self.settle()
        self.press(KEY.Key_V, CTRL)
        self.press(KEY.Key_V, CTRL)
        self.assertEqual(sorted(self.names()), ["a (2).txt", "a.txt"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "a.txt")))

    def test_cut_paste_and_undo_keep_the_temporary_answer(self):
        path = self.file("a.txt")
        self.file("target", "other.txt")
        w = self.open()
        self.store.add([path], 5)
        self.pick("a.txt")
        self.press(KEY.Key_X, CTRL)
        self.assertEqual(bytes(self.clipboard.mime.data(DROP_EFFECT)), struct.pack("<I", MOVE_EFFECT))
        self.assertTrue(self.row("a.txt").data(model.CUT))
        w.go(os.path.join(self.dir, "target"))
        self.settle()
        self.press(KEY.Key_V, CTRL)
        moved = os.path.join(self.dir, "target", "a.txt")
        self.assertEqual([p for p, _ in self.store.temporary()], [moved])
        self.assertEqual(w.selected(), [moved])
        self.assertFalse(self.clipboard.mime.hasUrls(), "a second paste must not try to move again")
        self.press(KEY.Key_Z, CTRL)
        self.assertEqual([p for p, _ in self.store.temporary()], [path])
        self.assertEqual(self.names(), ["other.txt"])

    def test_files_cut_in_file_explorer_are_moved(self):
        outside = os.path.join(self.home, "from explorer.txt")
        open(outside, "w").close()
        self.open()
        mime = self.mime(outside)
        mime.setData(DROP_EFFECT, struct.pack("<I", 2))
        self.clipboard.setMimeData(mime)
        self.press(KEY.Key_V, CTRL)
        self.assertEqual((self.names(), os.path.exists(outside)), (["from explorer.txt"], False))

    def test_rename_with_f2_selects_the_name_without_the_ending(self):
        self.file("old.txt")
        w = self.open()
        self.pick("old.txt")
        self.press(KEY.Key_F2)
        editor = w.view.findChild(QLineEdit, "rename")
        self.assertEqual(editor.selectedText(), "old")
        QTest.keyClicks(editor, "new")
        self.press(KEY.Key_Return, widget=editor)
        self.assertEqual(self.names(), ["new.txt"])
        self.assertEqual([os.path.basename(p) for p in w.selected()], ["new.txt"])

    def test_bad_name_says_why(self):
        path = self.file("old.txt")
        w = self.open()
        w.rename(path, "a?b.txt")
        self.settle()
        self.assertEqual(self.names(), ["old.txt"])
        self.assertIn("cannot contain", w.notice.text.text())

    def test_new_folder_can_be_named_at_once(self):
        w = self.open()
        self.press(KEY.Key_N, CTRL | SHIFT)
        self.wait(lambda: w.view.findChild(QLineEdit, "rename"))
        editor = w.view.findChild(QLineEdit, "rename")
        self.wait(editor.selectedText)
        QTest.keyClicks(editor, "Trips")
        self.press(KEY.Key_Return, widget=editor)
        self.assertEqual(self.names(), ["Trips"])

    def test_delete_asks_and_enter_means_no(self):
        for name in ("a.txt", "b.txt", "c.txt"):
            self.file(name)
        w = self.open()
        self.pick("a.txt", "b.txt")
        self.press(KEY.Key_Delete)
        QTest.keyClick(w.box, KEY.Key_Return)
        self.settle()
        self.assertEqual(len(self.names()), 3)
        self.press(KEY.Key_Delete)
        self.assertFalse(w.box.yes.isDefault() or w.box.yes.autoDefault())
        QTest.mouseClick(w.box.yes, LEFT)
        self.settle()
        self.assertEqual((self.names(), sorted(self.recycled)), (["c.txt"], ["a.txt", "b.txt"]))

    def test_drop_moves_on_the_same_drive_and_ctrl_copies(self):
        a, b = self.file("a.txt"), self.file("b.txt")
        target = os.path.join(self.dir, "target")
        os.mkdir(target)
        w = self.open()
        self.drop(a, w.view.visualRect(self.row("target")).center())
        self.assertEqual((os.listdir(target), os.path.exists(a)), (["a.txt"], False))
        self.drop(b, w.view.visualRect(self.row("target")).center(), CTRL)
        self.assertEqual((sorted(os.listdir(target)), os.path.exists(b)), (["a.txt", "b.txt"], True))
        self.assertFalse(views.can_drop(self.mime(target), target), "a folder into itself")

    def test_right_click_menu(self):
        self.file("a.txt")
        w = self.open()
        self.pick("a.txt")
        menu = w.context_menu(w.view.visualRect(self.row("a.txt")).center())
        shown = [a.text() for a in menu.actions()]
        for text in ("Open", "Cut", "Rename", "Delete", "Mark as temporary…", "Show in File Explorer"):
            self.assertIn(text, shown)
        menu.close()

    def test_protected_folder_is_refused_with_a_reason(self):
        path = self.file("steamapps", "game.dll")
        w = self.open(os.path.dirname(path))
        self.pick("game.dll")
        self.press(KEY.Key_Delete)
        QTest.mouseClick(w.box.yes, LEFT)
        self.settle()
        self.assertTrue(os.path.exists(path))
        self.assertIn("left alone", w.notice.text.text())


class Questions(Base):
    def arrive(self, count=3):
        paths = [self.file(f"download {i}.png") for i in range(count)]
        for path in paths:
            mark_from_internet(path)
        self.store.update([self.dir])
        self.now += core.BATCH_QUIET
        return paths

    def ask(self, later=0):
        self.now += later
        self.store.update([self.dir])
        self.window.watcher.ask()
        return self.window.watcher.question

    def after(self):
        """Lets the next question, if any, appear."""
        self.settle()
        return self.window.watcher.question

    def status(self, path):
        return self.store.files[path]["status"]

    def click(self, question, value):
        QTest.mouseClick(question.buttons[value], LEFT)

    def test_exclude_then_second_question_then_expiry_and_delete(self):
        w = self.open()
        a, b, c = self.arrive()
        q = self.ask()
        self.assertEqual(list(q.items), [a, b, c])
        row = q.list.visualItemRect(q.items[b])
        QTest.mouseClick(q.list.viewport(), LEFT, NONE, QPoint(300, row.center().y()))  # anywhere on the row
        QTest.mouseClick(q.presets["7"], LEFT)
        self.click(q, "temp")
        q = self.after()
        self.assertEqual(list(q.items), [b], "the unticked file gets its own question")
        self.click(q, "keep")
        self.assertIsNone(self.after())
        self.assertEqual([self.status(p) for p in (a, b, c)], ["temp", "keep", "temp"])
        self.assertEqual(w.sidebar.badge, (2, False))

        q = self.ask(later=7 * core.DAY)
        self.assertEqual(list(q.items), [a, c])
        q.list.setCurrentItem(q.items[a])
        QTest.keyClick(q.list, KEY.Key_Space)  # the keyboard changes the tick as well
        self.assertEqual(q.ticked(), [c])
        self.click(q, "delete")
        self.assertIsNone(self.after())
        self.assertEqual(self.recycled, ["download 2.png"])
        self.assertIsNone(self.ask(), "the unticked file waits a day")
        q = self.ask(later=core.DAY)
        self.assertEqual(list(q.items), [a])
        q.close()
        self.after()

    def test_closing_twice_means_want_to_keep(self):
        self.open()
        a, = self.arrive(1)
        QTest.keyClick(self.ask(), KEY.Key_Escape)
        self.assertIsNone(self.after())
        self.assertIsNone(self.ask(later=core.DAY))
        self.ask(later=core.DAY).close()
        self.assertIsNone(self.after())
        self.assertEqual(self.status(a), "want_to_keep")

    def test_silence_is_not_an_answer(self):
        self.open()
        a, = self.arrive(1)
        with mock.patch("ui.questions.ANSWER_TIMEOUT_MS", 50):
            self.ask()
        self.wait(lambda: self.store.files[a]["asked"] == 1)
        self.assertEqual(self.status(a), "new")

    def test_closing_the_program_records_nothing(self):
        w = self.open()
        a, = self.arrive(1)
        self.ask()
        w.quit()
        self.assertEqual(self.store.files[a]["asked"], 0)

    def test_ignored_time_is_up_deletes_nothing_and_returns_tomorrow(self):
        self.open()
        a = self.file("a.txt")
        self.store.add([a], 1)
        self.ask(later=core.DAY).close()
        self.assertIsNone(self.after())
        self.assertTrue(os.path.exists(a))
        self.assertIsNone(self.ask())
        self.ask(later=core.DAY).close()
        self.after()

    def test_enter_never_deletes(self):
        w = self.open()
        a = self.file("a.txt")
        self.store.add([a], 1)
        q = self.ask(later=core.DAY)
        for target in (q.list, q.buttons["delete"]):
            target.setFocus()
            QTest.keyClick(target, KEY.Key_Return)
            self.assertIs(w.watcher.question, q)
        self.assertFalse(any(b.isDefault() or b.autoDefault() for b in q.buttons.values()))
        self.assertTrue(os.path.exists(a))
        q.close()
        self.after()

    def test_enter_chooses_the_blue_button_or_the_one_reached_with_tab(self):
        self.open()
        a, = self.arrive(1)
        QTest.keyClick(self.ask(), KEY.Key_Return)
        self.after()
        self.assertEqual(self.status(a), "temp")
        self.store.files[a].update(status="new", next_ask=0)
        q = self.ask()
        q.buttons["keep"].setFocus()
        QTest.keyClick(q.buttons["keep"], KEY.Key_Return)
        self.after()
        self.assertEqual(self.status(a), "keep")

    def test_bad_days_and_no_files_are_refused(self):
        self.open()
        a, = self.arrive(1)
        q = self.ask()
        for bad in ("", "abc", "0", "-3", "3651", "٣"):
            q.days.setText(bad)
            self.click(q, "temp")
            self.assertIn("1 to 3650", q.error.text())
        q.items[a].setCheckState(0, Qt.CheckState.Unchecked)
        self.click(q, "keep")
        self.assertIn("at least one", q.error.text())
        q.items[a].setCheckState(0, Qt.CheckState.Checked)
        q.days.setText("3")
        self.click(q, "temp")
        self.after()
        self.assertEqual(model.time_left(self.store.temporary()[0][1]), "3 days")

    def test_file_replaced_while_the_delete_question_is_open(self):
        w = self.open()
        a = self.file("a.txt")
        self.store.add([a], 1)
        q = self.ask(later=core.DAY)
        self.file("a.txt", content="something else under the same name")
        self.click(q, "delete")
        self.after()
        self.assertTrue(os.path.exists(a))
        self.assertIn("Not deleted", w.notice.text.text())

    def test_sixty_files_scroll_and_the_buttons_stay_visible(self):
        self.open()
        self.arrive(60)
        q = self.ask()
        pause(20)
        self.assertLess(q.height(), 700)
        for b in q.buttons.values():
            self.assertTrue(q.rect().contains(b.mapTo(q, b.rect().bottomRight())))
        self.assertGreater(q.list.verticalScrollBar().maximum(), 0)
        QTest.mouseClick(q.all, LEFT, NONE, QPoint(15, 15))
        self.assertEqual(q.ticked(), [])
        QTest.mouseClick(q.all, LEFT, NONE, QPoint(15, 15))
        self.assertEqual(len(q.ticked()), 60)
        q.close()
        self.after()

    def test_watching_runs_in_the_background_and_asks(self):
        w = self.open()
        self.arrive(2)
        w.watcher.tick()
        self.wait(lambda: w.watcher.question)
        w.watcher.question.close()
        self.after()


class Temporary(Base):
    def test_mark_list_change_and_keep(self):
        a = self.file("a.txt")
        self.file("b.txt")
        w = self.open()
        self.pick("a.txt")
        self.press(KEY.Key_T, CTRL)
        QTest.keyClicks(w.box.days, "1")
        QTest.keyClick(w.box.days, KEY.Key_Return)
        self.settle()
        self.assertAlmostEqual(self.row("a.txt").data(model.LEFT), core.DAY, delta=1)
        self.assertEqual(w.sidebar.badge, (1, True))
        w.go(TEMPORARY)
        self.settle()
        self.assertEqual(self.names(), ["a.txt"])
        self.assertIn("1 due within a day", w.status.text())
        self.pick("a.txt")
        QTest.mouseClick(w.tools["mark"], LEFT)
        QTest.mouseClick(w.box.presets["30"], LEFT)
        QTest.mouseClick(w.box.buttons["temp"], LEFT)
        self.settle()
        self.assertEqual(w.model.index(0, 1).data(), "30 days")
        self.pick("a.txt")
        QTest.mouseClick(w.tools["keep"], LEFT)
        self.settle()
        self.assertEqual((self.names(), self.store.files[a]["status"]), ([], "keep"))
        self.assertEqual(w.empty_heading.text(), "No temporary files")
        self.assertIsNone(w.sidebar.badge)

    def test_cancel_marks_nothing(self):
        self.file("a.txt")
        w = self.open()
        self.pick("a.txt")
        self.press(KEY.Key_T, CTRL)
        QTest.mouseClick(w.box.buttons["cancel"], LEFT)
        self.settle()
        self.assertEqual(self.store.temporary(), [])

    def test_time_left_wording(self):
        for seconds, text in ((-5, "now"), (60, "1 hour"), (5 * 3600, "5 hours"), (core.DAY, "1 day"),
                              (2 * core.DAY - 60, "2 days")):
            self.assertEqual(model.time_left(seconds), text)


class Sorting(Base):
    def test_preview_untick_approve_and_undo(self):
        for name in ("a.jpg", "b.pdf", "c.pdf", "d.zip"):
            self.file(name)
        w = self.open()
        self.store.add([os.path.join(self.dir, "b.pdf")], 4)
        QTest.mouseClick(w.tools["sort"], LEFT)
        self.settle()
        box = w.box
        self.assertEqual(len(box.ticked()), 4)
        self.assertEqual(self.names(), ["a.jpg", "b.pdf", "c.pdf", "d.zip"], "nothing has moved yet")
        box.moves[os.path.join(self.dir, "c.pdf")][1].setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(box.go.text(), "Move 3 files")
        QTest.mouseClick(box.go, LEFT)
        self.settle()
        self.assertEqual(self.names(), ["Archives", "Documents", "Images", "c.pdf"])
        self.assertEqual([p for p, _ in self.store.temporary()], [os.path.join(self.dir, "Documents", "b.pdf")])
        self.assertTrue(w.notice.isVisible())
        QTest.mouseClick(w.notice.action, LEFT)
        self.settle()
        self.assertEqual(self.names(), ["a.jpg", "b.pdf", "c.pdf", "d.zip"])
        self.assertEqual([p for p, _ in self.store.temporary()], [os.path.join(self.dir, "b.pdf")])

    def test_group_tick_by_month_and_cancel(self):
        os.utime(self.file("old.txt"), (1_600_000_000,) * 2)
        self.file("new.txt")
        w = self.open()
        w.sort()
        self.settle()
        QTest.mouseClick(w.box.ways["month"], LEFT)
        self.settle()
        group = w.box.list.topLevelItem(0)
        self.assertEqual(group.text(0), "2020-09")
        QTest.mouseClick(w.box.list.viewport(), LEFT, NONE, w.box.list.visualItemRect(group).center())
        self.assertEqual([os.path.basename(m.src) for m in w.box.ticked()], ["new.txt"])
        w.box.reject()
        self.settle()
        self.assertEqual(self.names(), ["new.txt", "old.txt"])

    def test_protected_folder_cannot_be_sorted(self):
        path = self.file("steamapps", "a.jpg")
        box = SortDialog(os.path.dirname(path), self.open().jobs)
        self.settle()
        self.assertFalse(box.go.isEnabled())
        self.assertIn("belongs to a program", box.empty.text())
        box.reject()


class Duplicates(Base):
    def test_scan_pick_and_one_copy_always_stays(self):
        a, b, c = (self.file(n, content="same" * 100) for n in ("a.txt", "b.txt", "c.txt"))
        self.file("other.txt", content="different")
        w = self.open(DUPLICATES)
        page = w.duplicates
        page.folders = [self.dir]
        page._chips()
        QTest.mouseClick(page.start, LEFT)
        self.settle()
        self.assertEqual([sorted(g) for g in page.groups], [[a, b, c]])
        self.assertEqual(page.ticked(), [], "nothing is ticked beforehand")
        for path in (a, b, c):
            page.items[path].setCheckState(0, Qt.CheckState.Checked)
        self.assertEqual(len(page.ticked()), 2)
        self.assertIn("One copy always stays", page.note.text())
        QTest.mouseClick(page.recycle, LEFT)
        QTest.mouseClick(w.box.yes, LEFT)
        self.settle()
        self.assertEqual(sorted(self.recycled), ["a.txt", "b.txt"])
        self.assertTrue(os.path.exists(c))
        self.assertEqual(page.groups, [])

    def test_says_whether_the_copies_are_in_the_same_folder(self):
        for folder in ("Folder 1", "Folder 2"):
            os.mkdir(os.path.join(self.dir, folder))
        first, second = (self.file(os.path.join(f, "photo.jpg"), content="photo" * 90) for f in ("Folder 1", "Folder 2"))
        self.file("a.txt", content="same" * 50)
        self.file("b.txt", content="same" * 50)
        w = self.open(DUPLICATES)
        page = w.duplicates
        page.folders = [self.dir]
        page._chips()
        QTest.mouseClick(page.start, LEFT)
        self.settle()
        heads = [page.list.topLevelItem(i).text(0) for i in range(page.list.topLevelItemCount())]
        self.assertEqual([h.split(", ")[-1] for h in heads], ["in 2 different folders", "in the same folder"])
        for path in (first, second):
            self.assertTrue(page.items[path].text(1).endswith(os.path.basename(os.path.dirname(path))))
            self.assertEqual(page.items[path].toolTip(1), os.path.dirname(path))

    def test_question_says_where_each_copy_is_and_which_folders_lose_theirs(self):
        os.mkdir(os.path.join(self.dir, "Folder 2"))
        self.file("a.txt", content="same" * 50)
        b = self.file("b.txt", content="same" * 50)
        c = self.file(os.path.join("Folder 2", "c.txt"), content="same" * 50)
        w = self.open(DUPLICATES)
        page = w.duplicates
        page.folders = [self.dir]
        page._chips()
        QTest.mouseClick(page.start, LEFT)
        self.settle()
        words = lambda: [x.text().strip("\u200e") for x in w.box.findChildren(QLabel) if x.text()]
        page._tick({b})
        QTest.mouseClick(page.recycle, LEFT)
        self.assertFalse(any("last cop" in x for x in words()), "another copy stays beside it")
        w.box.reject()
        page._tick({b, c})
        QTest.mouseClick(page.recycle, LEFT)
        text = words()
        self.assertLess(text.index("c.txt"), text.index("b.txt"), "the one that leaves its folder without a copy is first")
        self.assertTrue(text[text.index("c.txt") + 1].endswith("Folder 2"))
        self.assertTrue(any("1 of them is the last copy in its folder" in x for x in text), text)
        w.box.reject()

    def test_stop(self):
        w = self.open(DUPLICATES)
        page = w.duplicates
        page.folders = [self.dir]

        def slow(folders, progress, cancelled):
            while not cancelled():
                time.sleep(.01)
            return []

        with mock.patch("engine.find_duplicates", slow):
            page.toggle()
            self.assertEqual(page.start.text(), "Stop")
            page.toggle()
            self.settle()
        self.assertEqual((page.start.text(), page.empty.text()), ("Find duplicates", "Stopped."))


class Program(Base):
    def test_settings_page(self):
        w = self.open(SETTINGS)
        page = w.settings_page
        self.assertEqual(page.startup.tick.text(), "Off")
        for on in (True, False):
            QTest.mouseClick(page.startup.tick, LEFT, NONE, QPoint(15, 15))
            self.assertEqual(self.startup.on, on)
        QTest.mouseClick(page.keep.tick, LEFT, NONE, QPoint(15, 15))
        self.assertFalse(Settings(w.settings.path)["keep_watching"])

    def test_closing_hides_to_the_notification_area_and_says_so_once(self):
        w = self.open()
        w.tray, quits = mock.Mock(), []
        w.quitting.connect(lambda: quits.append(1))
        w.close()
        w.bring_up()
        self.assertTrue(w.isVisible())
        w.close()
        self.assertFalse(w.isVisible())
        self.assertEqual(w.tray.showMessage.call_count, 1)
        self.assertEqual(quits, [])
        w.settings.set("keep_watching", False)
        w.bring_up()
        w.close()
        self.assertEqual(quits, [1])

    def test_quitting_waits_for_a_copy_to_finish(self):
        w = self.open()
        quits, finish = [], []
        w.quitting.connect(lambda: quits.append(1))

        def copying():
            while not finish:
                time.sleep(.01)

        w.jobs.run("files", copying)
        w.quit()
        pause(150)
        self.assertEqual(quits, [])
        finish.append(1)
        self.wait(lambda: quits)

    def test_second_launch_message_shows_the_window(self):
        w = self.open()
        w.hide()
        message = wintypes.MSG(message=SHOW_MESSAGE)
        self.assertEqual(w.nativeEvent(b"windows_generic_MSG", ctypes.addressof(message)), (True, 0))
        self.assertTrue(w.isVisible())
        self.assertEqual(w.windowTitle(), "Organize")

    def test_icon_file(self):
        self.assertEqual(sorted(s.width() for s in theme.app_icon().availableSizes()), [16, 24, 32, 48, 64, 128, 256])
        with mock.patch.object(sys, "_MEIPASS", self.home, create=True):
            self.assertEqual(theme.icon_path(), os.path.join(self.home, "organize.ico"))
            self.assertTrue(theme.app_icon().isNull(), "a missing icon is not an error")

    def test_damaged_settings_file_gives_the_normal_settings(self):
        path = os.path.join(self.home, "settings.json")
        for text in ("{broken", '{"view": 7, "keep_watching": false}', "[]"):
            with open(path, "w") as f:
                f.write(text)
            self.assertEqual(Settings(path)["view"], "details")


if __name__ == "__main__":
    unittest.main()


class Organizing(Base):
    """The four steps, with main folders that are inside a temporary folder."""

    def setUp(self):
        super().setUp()
        self.place = {}
        for name in ("Desktop", "Downloads", "Documents", "Pictures", "Videos"):
            self.place[name] = os.path.join(self.home, name)
            os.mkdir(self.place[name])
        known = lambda: [("Home", "home", self.home)] + [(n, n.lower(), p) for n, p in self.place.items()]
        for where in ("ui.window.known_folders", "ui.navigation.known_folders"):
            patcher = mock.patch(where, known)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add(self, *names, where="Downloads"):
        for name in names:
            with open(os.path.join(self.place[where], name), "w", encoding="utf-8") as f:
                f.write(name)
        self.now = os.stat(self.place[where]).st_mtime + 3600  # long finished

    def inside(self, name):
        top = self.place[name]
        return sorted(os.path.relpath(os.path.join(folder, n), top) for folder, _, names in os.walk(top) for n in names)

    def page(self):
        self.open(ORGANIZE)
        return self.window.organize_page

    def click(self, widget):
        QTest.mouseClick(widget, LEFT)
        self.settle()

    def texts(self, widget):
        return [x.text() for x in widget.findChildren(QLabel) + widget.findChildren(QPushButton)
                if x.isVisibleTo(widget)]

    def test_the_four_steps(self):
        self.add("a.jpg", "b.pdf", "c.zip", "setup.exe")
        self.add("d.png", where="Desktop")
        page = self.page()
        self.assertEqual([c.text() for c in page.chips.values()], ["Downloads", "Desktop", "Documents"])
        self.assertEqual([c.stack.title for c in page.cards], ["Pictures", "PDFs and Office files", "Archives"])
        self.assertEqual(page.go.text(), "Organize 3 files")
        self.assertEqual(self.inside("Downloads"), ["a.jpg", "b.pdf", "c.zip", "setup.exe"], "nothing has moved yet")
        self.click(page.chips["Desktop"])
        self.assertEqual([c.stack.title for c in page.cards], ["Pictures"])
        self.click(page.chips["Downloads"])
        self.click(page.go)
        self.assertEqual(self.inside("Downloads"), ["Archives\\c.zip", "setup.exe"])
        self.assertEqual(self.inside("Pictures"), ["From Downloads\\a.jpg"])
        self.assertEqual(self.inside("Documents"), ["From Downloads\\b.pdf"])
        said = " ".join(self.texts(page.last))
        for words in ("3 files", "Pictures\\From Downloads", "Documents\\From Downloads", "Downloads\\Archives"):
            self.assertIn(words, said)
        self.assertEqual(page.cards, [])
        self.assertFalse(page.go.isVisible())
        self.click(page.back)
        self.assertEqual(self.inside("Downloads"), ["a.jpg", "b.pdf", "c.zip", "setup.exe"])
        self.assertEqual(self.inside("Pictures") + self.inside("Documents"), [])
        self.assertFalse(page.last.isVisible())
        self.assertEqual(len(page.cards), 3)

    def test_files_that_arrived_together_stay_here_later_ones_join_and_all_come_back(self):
        def arrive(*names):
            self.add(*names)
            for name in names:
                mark_from_internet(os.path.join(self.place["Downloads"], name))
            self.now += 3600

        first, second = ["Math 1.pdf", "Math 2.jpg", "Math 3.zip"], ["Math 4.pdf", "Math 5.jpg", "Math 6.mp4"]
        arrive(*first)
        page = self.page()
        self.click(page.go)
        self.assertEqual(self.inside("Downloads"), ["Math\\" + n for n in first])
        arrive(*second)
        self.window.refresh()
        self.settle()
        self.click(page.go)
        self.assertEqual(self.inside("Downloads"), ["Math\\" + n for n in first + second])
        self.click(page.back)
        self.assertEqual(self.inside("Downloads"), second + ["Math\\" + n for n in first])
        self.click(page.back)
        self.assertEqual(self.inside("Downloads"), first + second)
        self.assertFalse(os.path.exists(os.path.join(self.place["Downloads"], "Math")))

    def test_stack_that_arrived_together_can_be_taken_apart_and_put_together_again(self):
        self.add("a.jpg", "b.pdf", "c.zip")
        for name in ("a.jpg", "b.pdf", "c.zip"):
            mark_from_internet(os.path.join(self.place["Downloads"], name))
        self.now += 3600
        page = self.page()
        self.assertEqual([c.stack.why for c in page.cards], ["together"])
        self.assertFalse(page.rejoin.isVisible())
        self.click(page.cards[0].separate)
        self.assertEqual([c.stack.title for c in page.cards], ["Pictures", "PDFs and Office files", "Archives"])
        self.assertTrue(all(c.separate is None for c in page.cards))
        self.assertEqual(self.inside("Downloads"), ["a.jpg", "b.pdf", "c.zip"], "nothing has moved yet")
        self.click(page.rejoin)
        self.assertEqual([c.stack.why for c in page.cards], ["together"])
        self.assertFalse(page.rejoin.isVisible())
        self.click(page.cards[0].separate)
        self.add("new.mp4")
        self.window.refresh()
        self.settle()
        self.assertEqual(len(page.cards), 4, "a new file does not bring the stack back")
        self.click(page.go)
        self.assertEqual(self.inside("Downloads"), ["Archives\\c.zip"])
        self.assertEqual(self.inside("Pictures"), ["From Downloads\\a.jpg"])
        self.assertFalse(page.rejoin.isVisible())
        self.click(page.back)
        self.assertEqual(self.inside("Downloads"), ["a.jpg", "b.pdf", "c.zip", "new.mp4"])
        self.assertEqual(len(page.cards), 4, "still apart after putting everything back")

    def test_taking_apart_in_one_folder_says_nothing_in_another(self):
        for where in ("Downloads", "Desktop"):
            self.add("a.jpg", "b.pdf", "c.zip", where=where)
            for name in ("a.jpg", "b.pdf", "c.zip"):
                mark_from_internet(os.path.join(self.place[where], name))
            self.now += 3600
        page = self.page()
        self.click(page.cards[0].separate)
        self.click(page.chips["Desktop"])
        self.assertEqual([c.stack.why for c in page.cards], ["together"])
        self.assertFalse(page.rejoin.isVisible())

    def test_temporary_file_keeps_its_countdown_both_ways(self):
        self.add("a.jpg")
        page = self.page()
        self.store.add([os.path.join(self.place["Downloads"], "a.jpg")], 4)
        before = self.store.temporary()[0][1]
        self.click(page.go)
        self.assertEqual(self.store.temporary(), [(os.path.join(self.place["Pictures"], "From Downloads", "a.jpg"), before)])
        self.click(page.back)
        self.assertEqual(self.store.temporary(), [(os.path.join(self.place["Downloads"], "a.jpg"), before)])

    def test_can_be_put_back_after_a_restart(self):
        self.add("a.jpg")
        self.click(self.page().go)
        self.shut()
        page = self.page()
        self.assertTrue(page.last.isVisible())
        self.click(page.back)
        self.assertEqual(self.inside("Downloads"), ["a.jpg"])

    def test_organize_replaces_sort_in_the_three_folders_and_sort_stays_in_the_menu(self):
        self.add("a.jpg", where="Desktop")
        w = self.open()
        self.assertTrue(w.tools["sort"].isVisible())
        self.assertFalse(w.tools["organize"].isVisible())
        w.go(self.place["Desktop"])
        self.settle()
        self.assertFalse(w.tools["sort"].isVisible())
        self.pick("a.jpg")
        menu = w.context_menu(QPoint(300, 300))
        self.assertIn(w.do["sort"], menu.actions())
        self.assertIn(w.do["organize"], menu.actions())
        menu.close()
        self.click(w.tools["organize"])
        self.assertEqual((w.place, w.organize_page.name), (ORGANIZE, "Desktop"))
        self.assertEqual(len(w.organize_page.cards), 1)
        w.back()
        self.assertEqual(w.place, self.place["Desktop"])

    def test_file_opened_after_the_preview_stays_and_is_named(self):
        self.add("a.jpg", "b.jpg")
        page = self.page()
        with open(os.path.join(self.place["Downloads"], "a.jpg")):
            self.click(page.go)
            self.assertIn("a.jpg: It is open in another program.", self.window.notice.text.text())
        self.assertEqual(self.inside("Pictures"), ["From Downloads\\b.jpg"])
        self.assertTrue(page.again.isActive(), "looks again by itself once it may be closed")
        self.window.refresh()
        self.settle()
        self.click(page.go)
        self.assertEqual(self.inside("Downloads"), [])

    def test_what_stays_is_listed_with_the_reason(self):
        self.add("a.jpg", "setup.exe")
        page = self.page()
        self.assertEqual(page.stays.text(), "1 file stays here")
        self.assertFalse(page.reasons.isVisible())
        self.click(page.stays)
        self.assertIn("setup.exe", page.reasons.text())
        self.assertIn("does not move this kind of file", page.reasons.text())

    def test_all_names_of_a_stack_can_be_shown(self):
        self.add(*[f"photo {'abcdef'[i]}.jpg" for i in range(6)])
        card = self.page().cards[0]
        self.assertNotIn("photo f.jpg", card.names.text())
        self.click(card.more)
        self.assertIn("photo f.jpg", card.names.text())
        self.click(card.more)
        self.assertNotIn("photo f.jpg", card.names.text())

    def test_new_file_appears_by_itself(self):
        self.add("a.jpg")
        page = self.page()
        self.add("b.pdf")
        self.wait(lambda: len(page.cards) == 2)
        self.settle()

    def test_finished_download_appears_by_itself(self):
        self.add("a.jpg")
        self.now -= 3600
        with mock.patch("ui.organize.LOOK_AGAIN_MS", 50):
            page = self.page()
            self.assertEqual(page.cards, [])
            self.now += 3600
            self.wait(lambda: page.cards)
            self.settle()

    def test_nothing_to_organize_and_a_folder_of_a_program(self):
        page = self.page()
        self.assertIn("Nothing to organize", page.empty.text())
        self.assertFalse(page.go.isVisible())
        self.place["Desktop"] = os.path.join(self.home, "steamapps")
        os.mkdir(self.place["Desktop"])
        page.places.update(self.place)
        self.click(page.chips["Desktop"])
        self.assertIn("belongs to a program", page.empty.text())

    def test_folder_that_windows_moved_is_found_at_its_new_place(self):
        page = self.page()
        self.window.go(self.home)
        self.place["Downloads"] = os.path.join(self.home, "New place")
        os.mkdir(self.place["Downloads"])
        self.add("a.jpg")
        self.window.go(ORGANIZE)
        self.settle()
        self.assertEqual(len(page.cards), 1)

    def test_without_a_downloads_folder_the_next_one_is_shown(self):
        del self.place["Downloads"]
        self.add("a.jpg", where="Desktop")
        page = self.page()
        self.assertEqual((page.name, len(page.cards)), ("Desktop", 1))

    def test_folder_that_is_gone(self):
        page = self.page()
        os.rmdir(self.place["Desktop"])
        self.click(page.chips["Desktop"])
        self.assertIn("cannot be read", page.empty.text())

    def test_second_press_while_moving_does_nothing(self):
        self.add("a.jpg")
        page = self.page()
        QTest.mouseClick(page.go, LEFT)
        self.assertFalse(page.go.isEnabled())
        QTest.mouseClick(page.go, LEFT)
        self.settle()
        self.assertEqual(len(self.operations.steps), 1)

    def test_warns_before_files_are_uploaded(self):
        self.add("a.jpg")
        with mock.patch.dict(os.environ, {"OneDrive": self.place["Pictures"]}):
            page = self.page()
        self.assertTrue(page.uploads.isVisible())
        self.assertIn("OneDrive", page.uploads.text())

    def test_file_that_came_back_under_another_name_is_mentioned(self):
        self.add("a.jpg")
        page = self.page()
        self.click(page.go)
        self.add("a.jpg")
        self.click(page.back)
        self.assertEqual(self.inside("Downloads"), ["a (2).jpg", "a.jpg"])
        self.assertIn("a (2).jpg", self.window.notice.text.text())
