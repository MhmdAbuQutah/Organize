"""The windows of Organize, made with PySide6."""
import os
import sys


def run(argv, folders, data_path):
    """Opens the program and returns its exit code. "--background": start in the notification area."""
    from PySide6.QtWidgets import QApplication

    from core import Store
    from engine import Operations
    from . import theme
    from .jobs import Jobs
    from .settings import Settings
    from .window import Window

    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("Organize")
    app.setQuitOnLastWindowClosed(False)
    theme.apply(app)
    beside = os.path.dirname(os.path.abspath(data_path))
    window = Window(folders, Store(data_path), Operations(os.path.join(beside, "undo.jsonl")),
                    Settings(os.path.join(beside, "settings.json")), Jobs())
    window.quitting.connect(app.quit)
    window.winId()  # a second launch finds the window by its handle, even before it is first shown
    if "--background" not in argv or not window.tray:
        window.bring_up()
    window.watcher.tick()
    return app.exec()
