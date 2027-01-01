"""Starts organize as a normal Windows app: one window per data file, and errors go to a log
next to the data file, because a windowed program has no console to print them to."""
import argparse
import ctypes
import hashlib
import io
import logging
import logging.handlers
import mmap
import os
import sys
import threading
import time
import traceback
from ctypes import wintypes

import core

APP_ID = "organize.app"
RUNNING = "organize.app.running"  # the installer looks for this name, see organize.iss
WINDOW_TITLE = "organize"
WAIT_FOR_WINDOW = 20  # seconds; the first launch may still be starting
ALREADY_EXISTS = 183

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenMutexW.restype = wintypes.HANDLE
kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
WindowVisitor = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def message(text):
    MB_ICONINFORMATION, MB_SETFOREGROUND = 0x40, 0x10000
    user32.MessageBoxW(None, text, "organize", MB_ICONINFORMATION | MB_SETFOREGROUND)


class ErrorLog:
    """At most two files of 200 KB, the older one named organize.log.1."""

    def __init__(self, path):
        self.path, self.last, self.handler = path, None, None

    def write(self, error):
        text = "".join(traceback.format_exception(error)).rstrip()
        if text == self.last:  # A failing timer would repeat it every few seconds.
            return
        self.last = text
        try:
            if not self.handler:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                self.handler = logging.handlers.RotatingFileHandler(
                    self.path, maxBytes=200_000, backupCount=1, encoding="utf-8")
                self.handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            self.handler.handle(logging.makeLogRecord({"msg": text}))
        except OSError:
            pass

    def close(self):
        if self.handler:
            self.handler.close()


def install_hooks(log):
    """Errors in Qt slots arrive at sys.excepthook, those in threads at threading.excepthook."""
    def unexpected(kind, error, trace):
        log.write(error if error else kind())
        sys.__excepthook__(kind, error, trace)

    sys.excepthook = unexpected
    threading.excepthook = lambda args: unexpected(args.exc_type, args.exc_value, args.exc_traceback)


class Instance:
    """One running program per data file: two would overwrite each other's answers."""

    def __init__(self, data_path):
        place = os.path.normcase(os.path.realpath(data_path))
        self.name = "organize-" + hashlib.sha256(place.encode("utf-8", "surrogatepass")).hexdigest()[:24]
        self.mutex = self.process = None

    def acquire(self):
        """Whether this is the first. Windows lets go by itself when the program ends or crashes."""
        mutex = kernel32.CreateMutexW(None, False, self.name)
        if not mutex or ctypes.get_last_error() == ALREADY_EXISTS:
            if mutex:
                kernel32.CloseHandle(mutex)
            return False
        self.mutex = mutex
        self.process = mmap.mmap(-1, 8, tagname=self.name + "-process")
        self.process[:] = os.getpid().to_bytes(8, "little")
        return True

    def running_process(self):
        with mmap.mmap(-1, 8, tagname=self.name + "-process") as shared:
            return int.from_bytes(shared[:], "little")

    def release(self):
        if self.mutex:
            self.process.close()
            kernel32.CloseHandle(self.mutex)
            self.mutex = None


def main_windows(process):
    """Windows of this process titled "organize", also hidden ones. File Explorer may show that title too."""
    found = []

    def visit(window, _):
        owner, title = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        user32.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        if owner.value == process:
            user32.GetWindowTextW(wintypes.HWND(window), title, 64)
            if title.value == WINDOW_TITLE:
                found.append(window)
        return True
    if process:
        user32.EnumWindows(WindowVisitor(visit), 0)
    return found


def show_running(process):
    """Ask the running program to show its window. False while it has none."""
    windows = main_windows(process)
    if windows:
        user32.AllowSetForegroundWindow(process)
    for window in windows:
        user32.PostMessageW(window, user32.RegisterWindowMessageW("organize.show"), 0, 0)
    return bool(windows)


def my_folders():
    """The user's own folder, and any other built-in drives."""
    home = os.path.expanduser("~")
    DRIVE_FIXED = 3
    own = {home[0].upper(), os.environ.get("SystemDrive", "C:")[0].upper()}
    return [home] + [f"{letter}:\\" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                     if letter not in own and core.drive_type(f"{letter}:\\") == DRIVE_FIXED]


def read_arguments(argv):
    """(options, the rest for Qt and the window). Raises SystemExit, with its text in args[1]."""
    parser = argparse.ArgumentParser(prog="organize", description="File explorer that keeps downloads organized.")
    parser.add_argument("--folder", help="watch only this folder")
    parser.add_argument("--data", help="file for the answers", default=os.path.join(
        os.path.expanduser("~"), ".organize", "state.json"))
    parser.add_argument("--background", action="store_true", help="start in the notification area")
    written, streams = io.StringIO(), (sys.stdout, sys.stderr)
    sys.stdout = sys.stderr = written
    try:
        options, rest = parser.parse_known_args(argv[1:])
        unknown = [a for a in rest if a.startswith("--")]
        if unknown:  # A misspelled --data must not open the usual data file.
            parser.error("unknown option: " + " ".join(unknown))
    except SystemExit as stop:
        raise SystemExit(stop.code, written.getvalue()) from None
    finally:
        sys.stdout, sys.stderr = streams
    return options, argv[:1] + rest + ["--background"] * options.background


def main(argv):
    try:
        options, rest = read_arguments(argv)
    except SystemExit as stop:
        message(stop.args[1])
        return stop.args[0]
    data = os.path.abspath(options.data)
    folders = [os.path.abspath(options.folder)] if options.folder else my_folders()

    instance = Instance(data)
    give_up = time.monotonic() + WAIT_FOR_WINDOW
    while not instance.acquire():
        if options.background or show_running(instance.running_process()):
            return 0
        if time.monotonic() > give_up:
            message("organize is already running, but its window does not respond.")
            return 1
        time.sleep(0.1)

    kernel32.CreateMutexW(None, False, RUNNING)  # Windows closes it when the program ends.
    log = ErrorLog(os.path.join(os.path.dirname(data), "organize.log"))
    install_hooks(log)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    try:
        import ui
        return ui.run(rest, folders, data)
    except Exception as error:
        log.write(error)
        message(f"organize had to close because of an unexpected error.\n\n{error}\n\nDetails: {log.path}")
        return 1
    finally:
        log.close()
        instance.release()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
