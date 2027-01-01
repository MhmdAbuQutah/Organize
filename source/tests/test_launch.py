"""Tests of app.py. The launches use a small stand-in for ui/, throwaway data and no real windows
of other programs."""
import ctypes
import glob
import io
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

import app

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "code")
PYTHONW = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
user32 = ctypes.windll.user32

# Runs app.main() without a console, with this instead of the real ui/.
STAND_IN = """
import ctypes, os, sys, types
sys.path.insert(0, {here!r})
import app
app.message = lambda text: note("message " + text)
app.RUNNING = os.environ.get("ORGANIZE_RUNNING", app.RUNNING)
def note(text):
    with open({notes!r} + f".{{os.getpid()}}", "a", encoding="utf-8") as f:
        f.write(text + "\\n")
def run(argv, folders, data_path):
    {body}
ui = types.ModuleType("ui")
ui.run = run
sys.modules["ui"] = ui
code = app.main(sys.argv)
note(f"exit {{code}}")
"""
WINDOW = """
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QWidget
    class Main(QWidget):
        def nativeEvent(self, kind, message):
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == ctypes.windll.user32.RegisterWindowMessageW("organize.show"):
                note("show")
                QTimer.singleShot(0, qt.quit)
            return False, 0
    qt = QApplication(argv)
    w = Main()
    w.setWindowTitle(app.WINDOW_TITLE)
    w.winId()
    note("ready")
    QTimer.singleShot(15000, qt.quit)
    return qt.exec()
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.data = os.path.join(self.tmp.name, "data", "state.json")
        self.notes = os.path.join(self.tmp.name, "notes.txt")
        self.log = os.path.join(self.tmp.name, "data", "organize.log")

    def read(self, path):
        if path == self.notes:  # one file per process: at the same moment they could overwrite each other
            return "".join(self.read(p) for p in glob.glob(glob.escape(path) + ".*"))
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def launch(self, body, *args, data=None, env={}):
        """Start app.py as the packaged app starts: no console, so no sys.stdout or stderr."""
        script = os.path.join(self.tmp.name, f"{len(os.listdir(self.tmp.name))}.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(STAND_IN.format(here=HERE, notes=self.notes, body=textwrap.dedent(body).replace("\n", "\n    ")))
        # The user's own folder is a throwaway too, in case a default is used by mistake.
        process = subprocess.Popen([PYTHONW, script, "--data", data or self.data, "--folder", self.tmp.name, *args],
                                   env={**os.environ, "USERPROFILE": self.tmp.name,
                                        "QT_QPA_PLATFORM": "windows", **env})  # test_ui.py turns real windows off
        self.addCleanup(process.wait, 5)
        self.addCleanup(process.kill)
        return process

    def wait(self, text, count=1):
        until = time.monotonic() + 10
        while self.read(self.notes).count(text) < count:
            self.assertLess(time.monotonic(), until, f"no {text!r} in {self.read(self.notes)!r}")
            time.sleep(0.03)


class Arguments(Case):
    def called(self, *args):
        """(exit code, what ui.run was given, messages shown)"""
        ui, shown = mock.Mock(), []
        ui.run.return_value = 0
        with mock.patch.dict(sys.modules, ui=ui), mock.patch("app.message", shown.append), \
                mock.patch.dict(os.environ, USERPROFILE=self.tmp.name), mock.patch("app.install_hooks"):
            code = app.main(["app", *args])
        return code, ui.run.call_args and ui.run.call_args.args, shown

    def test_everything_is_passed_on(self):
        code, given, _ = self.called("--data", self.data, "--folder", self.tmp.name, "--background")
        self.assertEqual(code, 0)
        self.assertEqual(given, (["app", "--background"], [self.tmp.name], self.data))

    def test_defaults(self):
        _, given, _ = self.called()
        self.assertEqual(given[0], ["app"])
        self.assertEqual(given[1][0], self.tmp.name)
        self.assertEqual(given[2], os.path.join(self.tmp.name, ".organize", "state.json"))

    def test_wrong_arguments_are_explained_without_a_console(self):
        for args in (["--data"], ["--foldr", "x"]):
            with mock.patch("sys.stderr", None), mock.patch("sys.stdout", None):
                code, given, shown = self.called(*args)
            self.assertEqual((code, given), (2, None))
            self.assertIn(args[0], shown[0])

    def test_help_without_a_console(self):
        with mock.patch("sys.stderr", None), mock.patch("sys.stdout", None):
            code, given, shown = self.called("--help")
        self.assertEqual((code, given), (0, None))
        self.assertIn("--folder", shown[0])


class Instance(Case):
    def test_one_per_data_file(self):
        first = app.Instance(self.data)
        self.addCleanup(first.release)
        self.assertTrue(first.acquire())
        same = app.Instance(os.path.join(self.tmp.name, "DATA", ".", "State.json"))
        self.assertFalse(same.acquire())
        self.assertEqual(same.running_process(), os.getpid())
        other = app.Instance(self.data + "2")
        self.addCleanup(other.release)
        self.assertTrue(other.acquire())
        first.release()
        self.assertTrue(same.acquire())
        same.release()


class Log(Case):
    def test_errors_are_written_and_the_file_stays_small(self):
        log = app.ErrorLog(self.log)
        for n in range(3000):
            try:
                raise ValueError(f"number {n} " + "x" * 200)
            except ValueError as error:
                log.write(error)
        log.close()
        self.assertIn("number 2999", self.read(self.log))
        self.assertIn("test_launch.py", self.read(self.log))
        self.assertLess(sum(os.path.getsize(os.path.join(self.tmp.name, "data", f))
                            for f in os.listdir(os.path.dirname(self.log))), 600_000)

    def test_the_same_error_again_and_again_is_written_once(self):
        log = app.ErrorLog(self.log)
        for _ in range(5):
            log.write(ValueError("same"))
        log.close()
        self.assertEqual(self.read(self.log).count("ValueError: same"), 1)

    def test_log_that_cannot_be_written_does_not_stop_the_program(self):
        with open(os.path.join(self.tmp.name, "file"), "w"):
            pass
        with mock.patch("sys.stderr", io.StringIO()):
            app.ErrorLog(os.path.join(self.tmp.name, "file", "organize.log")).write(ValueError("x"))


class Launch(Case):
    def test_second_launch_shows_the_first_and_exits(self):
        first = self.launch(WINDOW)
        self.wait("ready")
        background = self.launch(WINDOW, "--background")
        self.assertEqual(background.wait(8), 0)
        self.assertNotIn("show", self.read(self.notes))
        self.assertIsNone(first.poll())
        # The first one stops itself as soon as it has been asked to show its window.
        second = self.launch(WINDOW)
        self.wait("show")
        self.assertEqual((first.wait(8), second.wait(8)), (0, 0))
        self.assertEqual(self.read(self.notes).count("ready"), 1)

    def test_installer_can_tell_that_it_is_running(self):
        def running():
            SYNCHRONIZE = 0x100000
            handle = app.kernel32.OpenMutexW(SYNCHRONIZE, False, name)
            app.kernel32.CloseHandle(handle)
            return bool(handle)
        name = app.RUNNING + ".test"  # the usual one may be held by the user's own organize
        first = self.launch(WINDOW, env={"ORGANIZE_RUNNING": name})
        self.wait("ready")
        self.assertTrue(running())
        first.kill()
        until = time.monotonic() + 5  # pythonw.exe of a venv starts a second process, which ends a moment later
        while running() and time.monotonic() < until:
            time.sleep(0.03)
        self.assertFalse(running())

    def test_other_data_file_runs_beside_it(self):
        self.launch(WINDOW)
        self.wait("ready")
        self.launch(WINDOW, data=self.data + "2")
        self.wait("ready", 2)

    def test_errors_without_a_console_are_logged(self):
        process = self.launch("""
            import threading
            note("no console" if sys.stdout is None and sys.stderr is None else "console")
            t = threading.Thread(target=lambda: 1 / 0); t.start(); t.join()
            sys.excepthook(KeyError, KeyError("from a slot"), None)
            raise RuntimeError("could not open")
            """)
        process.wait(8)
        notes, log = self.read(self.notes), self.read(self.log)
        self.assertIn("no console", notes)
        self.assertIn("exit 1", notes)
        self.assertIn("message Organize had to close", notes)
        for text in ("ZeroDivisionError", "from a slot", "could not open"):
            self.assertIn(text, log)

    def test_own_identity_on_the_taskbar(self):
        self.launch("""
            found = ctypes.c_wchar_p()
            ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(found))
            note("identity " + str(found.value))
            return 0
            """)
        self.wait("identity " + app.APP_ID)


if __name__ == "__main__":
    unittest.main()
