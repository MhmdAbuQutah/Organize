"""Settings, kept in a small file beside the other data."""
import json
import os

from PySide6.QtCore import QObject, Signal

DEFAULTS = {"keep_watching": True, "show_hidden": False, "view": "details", "told_about_tray": False, "geometry": ""}


class Settings(QObject):
    changed = Signal(str)

    def __init__(self, path):
        super().__init__()
        self.path, self.values = path, dict(DEFAULTS)
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            self.values.update({k: v for k, v in saved.items() if type(v) is type(DEFAULTS.get(k))})
        except (OSError, ValueError, AttributeError):
            pass  # first run, or an unreadable file: the normal settings

    def __getitem__(self, name):
        return self.values[name]

    def set(self, name, value):
        if self.values[name] == value:
            return
        self.values[name] = value
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                json.dump(self.values, f, indent=1)
            os.replace(self.path + ".new", self.path)
        except OSError:
            pass
        self.changed.emit(name)
