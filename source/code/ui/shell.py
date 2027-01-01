"""What comes from Windows itself: file icons, type names, drives and starting with Windows."""
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

from PySide6.QtGui import QIcon, QImage, QPixmap

OWN_ICON = {".exe", ".lnk", ".ico", ".url", ".scr", ".cpl", ".msc"}  # these differ from file to file
DIRECTORY, NORMAL = 0x10, 0x80
ICON_INDEX, TYPE_NAME, BY_NAME_ONLY = 0x4000, 0x400, 0x10


class FileInfo(ctypes.Structure):
    _fields_ = [("hIcon", wintypes.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wintypes.DWORD),
                ("szDisplayName", wintypes.WCHAR * 260), ("szTypeName", wintypes.WCHAR * 80)]


shell32 = ctypes.WinDLL("shell32")
user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32")
ole32 = ctypes.WinDLL("ole32")
shell32.SHGetFileInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(FileInfo), wintypes.UINT, wintypes.UINT]
shell32.SHGetFileInfoW.restype = ctypes.c_size_t
user32.DestroyIcon.argtypes = [wintypes.HICON]


def _ask(path, attributes, flags):
    info = FileInfo()
    shell32.SHGetFileInfoW(path, attributes, ctypes.byref(info), ctypes.sizeof(info), flags)
    return info


# Windows keeps every icon in numbered lists, one list per size.
_lists, _icons, _generic, _types = None, {}, {}, {}


def _image_lists():
    global _lists
    if _lists is None:
        ole32.CoInitialize(None)
        guid = (ctypes.c_byte * 16)()
        ole32.CLSIDFromString(ctypes.c_wchar_p("{46EB5926-582E-4017-9FDF-E8998DAA0950}"), ctypes.byref(guid))
        _lists = []
        for size in (1, 0, 2, 4):  # small, large, extra large, jumbo
            pointer = ctypes.c_void_p()
            if shell32.SHGetImageList(size, ctypes.byref(guid), ctypes.byref(pointer)) == 0 and pointer:
                _lists.append(pointer)
    return _lists


def icon_at(index):
    """The QIcon for a number in the system lists. Only for the window's thread."""
    if index not in _icons:
        icon = QIcon()
        for image_list in _image_lists():
            table = ctypes.cast(image_list, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            get_icon = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, wintypes.UINT,
                                          ctypes.POINTER(wintypes.HICON))(table[10])
            handle = wintypes.HICON()
            if get_icon(image_list, index, 1, ctypes.byref(handle)) == 0 and handle:
                image = QImage.fromHICON(handle.value)
                user32.DestroyIcon(handle)
                if not image.isNull():
                    icon.addPixmap(QPixmap.fromImage(image))
        _icons[index] = icon
    return _icons[index]


def generic_icon(name, is_dir=False):
    """The icon for this kind of file. Does not touch the file."""
    key = "\\" if is_dir else os.path.splitext(name)[1].lower()
    if key not in _generic:
        _generic[key] = _ask("folder" if is_dir else "x" + key, DIRECTORY if is_dir else NORMAL,
                             ICON_INDEX | BY_NAME_ONLY).iIcon
    return icon_at(_generic[key])


def own_icon_index(path):
    """The number of this very file's or folder's icon. Slow: reads the file."""
    ole32.CoInitialize(None)
    return _ask(path, 0, ICON_INDEX).iIcon


def type_name(name, is_dir=False):
    key = "\\" if is_dir else os.path.splitext(name)[1].lower()
    if key not in _types:
        text = "File folder" if is_dir else _ask("x" + key, NORMAL, TYPE_NAME | BY_NAME_ONLY).szTypeName
        if not text or ".AssocFile." in text:  # some programs register no readable name
            text = f"{key[1:].upper()} File" if key else "File"
        _types[key] = text
    return _types[key]


def drives():
    """[(path, label)] of built-in and removable drives that have something in them."""
    found = []
    for path in os.listdrives():
        if kernel32.GetDriveTypeW(path) not in (2, 3):
            continue
        name = ctypes.create_unicode_buffer(261)
        if kernel32.GetVolumeInformationW(path, name, 261, None, None, None, None, 0):
            found.append((path, f"{name.value or 'Local Disk'} ({path[:2]})"))
    return found


def show_in_explorer(path):
    subprocess.Popen(f'explorer /select,"{path}"')


class Startup:
    """The "Start with Windows" setting, kept where Windows looks for it."""
    KEY, NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "organize"

    @staticmethod
    def command():
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}" --background'
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        python = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        return f'"{python}" "{os.path.join(root, "app.py")}" --background'

    def enabled(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
                return winreg.QueryValueEx(key, self.NAME)[0].casefold() == self.command().casefold()
        except OSError:
            return False

    def set(self, on):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY) as key:
            if on:
                winreg.SetValueEx(key, self.NAME, 0, winreg.REG_SZ, self.command())
            else:
                try:
                    winreg.DeleteValue(key, self.NAME)
                except FileNotFoundError:
                    pass
