# Used by build.ps1, which passes: --icon <file> [--onefile]
import argparse
import os

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

options = argparse.ArgumentParser()
options.add_argument("--icon", required=True)
options.add_argument("--onefile", action="store_true")
options = options.parse_args()
with open(os.path.join(SPECPATH, "version.txt")) as f:
    VERSION = (*map(int, f.read().split(".")), 0)

a = Analysis(
    ["../code/app.py"],
    datas=[(options.icon, ".")],
    excludes=["tkinter", "unittest", "pydoc", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick"],
)

# Parts of Qt that come along but are for web, 3D, video, PDF, touch keyboards and other languages.
UNUSED = ("opengl32sw", "qt6network", "qt6qml", "qt6quick", "qt6virtualkeyboard", "qt6pdf", "qt6svg", "qt6opengl",
          "d3dcompiler", "\\translations\\", "\\networkinformation\\", "\\tls\\", "\\platforminputcontexts\\",
          "\\generic\\", "\\iconengines\\", "qpdf", "qsvg", "qwebp", "qtiff", "qicns", "qtga", "qwbmp",
          "qminimal", "qdirect2d")


def used(item):
    name = "\\" + os.path.normpath(item[0]).lower()
    return not ("pyside6" in name and any(part in name for part in UNUSED))


a.binaries = [item for item in a.binaries if used(item)]
a.datas = [item for item in a.datas if used(item)]

version = VSVersionInfo(
    ffi=FixedFileInfo(filevers=VERSION, prodvers=VERSION),
    kids=[StringFileInfo([StringTable("040904B0", [
        StringStruct("FileDescription", "Organize"), StringStruct("ProductName", "Organize"),
        StringStruct("OriginalFilename", "Organize.exe"),
        StringStruct("FileVersion", ".".join(map(str, VERSION))),
        StringStruct("ProductVersion", ".".join(map(str, VERSION)))])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])])])

common = dict(name="Organize", icon=options.icon, version=version, console=False, upx=False)
if options.onefile:
    EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, **common)
else:
    COLLECT(EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, **common), a.binaries, a.datas,
            name="App", upx=False)
