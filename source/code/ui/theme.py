"""Colours, style sheet and symbols: light, calm, close to Windows 11."""
import os
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap

BACK, CARD, LINE = "#f3f3f3", "#ffffff", "#e3e3e3"
TEXT, MUTED, FAINT = "#1b1b1b", "#5d5d5d", "#a0a0a0"
ACCENT, ACCENT_DARK, SELECTED, HOVER = "#0f6cbd", "#0c5a9e", "#cfe6fa", "#eef5fc"
DANGER, SOON_BACK, SOON_TEXT = "#c42b1c", "#fff1c9", "#6b4400"

# Code points shared by Segoe Fluent Icons (Windows 11) and Segoe MDL2 Assets (Windows 10).
GLYPHS = {
    "back": 0xE72B, "forward": 0xE72A, "up": 0xE74A, "refresh": 0xE72C, "search": 0xE721,
    "cut": 0xE8C6, "copy": 0xE8C8, "paste": 0xE77F, "rename": 0xE8AC, "delete": 0xE74D,
    "new_folder": 0xE8F4, "details": 0xE8FD, "icons": 0xECA5, "undo": 0xE7A7, "clock": 0xE823,
    "sort": 0xE8CB, "duplicates": 0xF413, "settings": 0xE713, "home": 0xE80F, "open": 0xE8E5,
    "show": 0xEC50, "keep": 0xE73E, "close": 0xE711, "chevron": 0xE76C, "more": 0xE712,
    "desktop": 0xE7F4, "downloads": 0xE896, "documents": 0xE8A5, "pictures": 0xE91B,
    "videos": 0xE714, "music": 0xE8D6, "drive": 0xEDA2, "folder": 0xE8B7, "add": 0xE710,
    "stacks": 0xE81E,
}


def glyph_font(pixels):
    family = "Segoe Fluent Icons"
    if family not in QFontDatabase.families():
        family = "Segoe MDL2 Assets"
    font = QFont(family)
    font.setPixelSize(pixels)
    return font


_glyphs = {}


def glyph(name, color=TEXT):
    """A symbol as an icon, drawn at several sizes so that it stays sharp on any screen."""
    if (name, color) not in _glyphs:
        icon = QIcon()
        for mode, ink in ((QIcon.Mode.Normal, color), (QIcon.Mode.Disabled, "#b4b4b4")):
            for size in (16, 20, 24, 28, 32, 40, 48, 64):
                pixmap = QPixmap(size, size)
                pixmap.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pixmap)
                painter.setFont(glyph_font(size))
                painter.setPen(QColor(ink))
                painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, chr(GLYPHS[name]))
                painter.end()
                icon.addPixmap(pixmap, mode)
        _glyphs[name, color] = icon
    return _glyphs[name, color]


def icon_path():
    """organize.ico: inside the packaged program, otherwise in the project folder."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "organize.ico")


def app_icon():
    return QIcon(icon_path())  # an empty icon if the file is missing


def draw_check(painter, rect, state, enabled=True):
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    box = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)
    on = state != Qt.CheckState.Unchecked
    fill = QColor((ACCENT if enabled else "#bdbdbd") if on else CARD)
    painter.setPen(QPen(fill if on else QColor("#868686" if enabled else "#c8c8c8"), 1))
    painter.setBrush(fill)
    painter.drawRoundedRect(box, 3.5, 3.5)
    if on:
        painter.setPen(QPen(QColor("white"), box.width() / 9, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        at = lambda x, y: QPointF(box.x() + box.width() * x, box.y() + box.height() * y)
        if state == Qt.CheckState.Checked:
            painter.drawPolyline([at(.24, .52), at(.43, .70), at(.77, .32)])
        else:
            painter.drawLine(at(.27, .5), at(.73, .5))
    painter.restore()


STYLE = f"""
* {{ color: {TEXT}; outline: none; }}
QMainWindow, #page {{ background: {BACK}; }}
#card, QDialog {{ background: {CARD}; }}
#footer {{ background: {BACK}; border-top: 1px solid {LINE}; }}
#content {{ background: {CARD}; border: 1px solid {LINE}; border-top-left-radius: 8px; border-right: 0; border-bottom: 0; }}
#commands {{ border: 0; border-bottom: 1px solid {LINE}; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-family: "Segoe UI Semibold"; font-size: 20px; }}
QLabel[role="heading"] {{ font-family: "Segoe UI Semibold"; font-size: 14px; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="error"] {{ color: {DANGER}; }}
QToolTip {{ background: {CARD}; color: {TEXT}; border: 1px solid #c8c8c8; padding: 4px 6px; }}

QPushButton {{ background: #fdfdfd; border: 1px solid #d0d0d0; border-bottom-color: #b9b9b9; border-radius: 5px;
  padding: 6px 16px; min-height: 18px; }}
QPushButton:hover {{ background: #f4f4f4; }}
QPushButton:pressed {{ background: #ebebeb; color: {MUTED}; }}
QPushButton:focus {{ border: 2px solid {TEXT}; padding: 5px 15px; }}
QPushButton:disabled {{ background: #f5f5f5; color: {FAINT}; border-color: #e0e0e0; }}
QPushButton[kind="primary"] {{ background: {ACCENT}; color: white; border-color: {ACCENT}; border-bottom-color: #0a4d87; }}
QPushButton[kind="primary"]:hover {{ background: #1a75c5; }}
QPushButton[kind="primary"]:pressed {{ background: {ACCENT_DARK}; }}
QPushButton[kind="primary"]:focus {{ border-color: {TEXT}; }}
QPushButton[kind="primary"]:disabled {{ background: #c4c4c4; border-color: #c4c4c4; color: white; }}
QPushButton[kind="danger"] {{ background: {CARD}; color: {DANGER}; border-color: {DANGER}; }}
QPushButton[kind="danger"]:hover {{ background: {DANGER}; color: white; }}
QPushButton[kind="danger"]:focus {{ border-color: {TEXT}; }}
QPushButton[kind="danger"]:disabled {{ color: {FAINT}; border-color: #e0e0e0; }}
QPushButton[kind="chip"] {{ padding: 5px 12px; }}
QPushButton[kind="chip"]:checked {{ background: #e3f0fb; border: 2px solid {ACCENT}; padding: 4px 11px; color: {ACCENT_DARK};
  font-family: "Segoe UI Semibold"; }}
QPushButton[kind="chip"]:checked:focus {{ border-color: {TEXT}; }}
QPushButton[kind="link"] {{ background: transparent; border: 0; color: {ACCENT}; padding: 5px 8px; font-family: "Segoe UI Semibold"; }}
QPushButton[kind="link"]:hover {{ background: #dcebf8; }}

QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 5px 7px; }}
QToolButton:hover {{ background: #e9e9e9; }}
QToolButton:pressed, QToolButton:checked {{ background: #dfdfdf; }}
QToolButton:focus {{ border-color: {MUTED}; }}
QToolButton:disabled {{ color: {FAINT}; }}
QToolButton#crumb {{ padding: 3px 5px; }}
QToolButton#crumb:hover {{ background: #ececec; }}
QToolButton::menu-indicator {{ image: none; }}

QLineEdit, #pathbar {{ background: {CARD}; border: 1px solid #d6d6d6; border-bottom-color: #a5a5a5; border-radius: 5px; }}
QLineEdit {{ padding: 5px 8px; selection-background-color: {ACCENT}; selection-color: white; }}
QLineEdit:focus {{ border-bottom: 2px solid {ACCENT}; padding-bottom: 4px; }}
#pathbar QLineEdit {{ border: 0; background: transparent; }}
#rename {{ padding: 1px 3px; border: 1px solid {ACCENT}; border-radius: 3px; }}

QAbstractItemView {{ background: {CARD}; border: 0; }}
#sidebar {{ background: {BACK}; }}
QHeaderView {{ background: {CARD}; }}
QHeaderView::section {{ background: {CARD}; color: {MUTED}; border: 0; border-right: 1px solid {LINE};
  border-bottom: 1px solid {LINE}; padding: 7px 8px; }}
QHeaderView::section:hover {{ background: #f5f5f5; }}
QHeaderView::section:last {{ border-right: 0; }}

QMenu {{ background: #fbfbfb; border: 1px solid #d0d0d0; padding: 4px; }}
QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 4px; }}
QMenu::icon {{ padding-left: 10px; }}
QMenu::item:selected {{ background: #ececec; }}
QMenu::item:disabled {{ color: {FAINT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle {{ background: #b9b9b9; border-radius: 3px; margin: 3px; }}
QScrollBar::handle:vertical {{ min-height: 30px; }}
QScrollBar::handle:horizontal {{ min-width: 30px; }}
QScrollBar::handle:hover {{ background: #8c8c8c; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}
#notice {{ background: #e8f2fb; border: 1px solid #c0dbf2; border-radius: 6px; }}
#notice[bad="true"] {{ background: #fdf0ee; border-color: #f0c4be; }}
#stacks, #stacks > QWidget > QWidget {{ background: {CARD}; }}
#row {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 6px; }}
QProgressBar {{ background: #dcdcdc; border: 0; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
"""


def apply(app):
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    font = QFont("Segoe UI")
    font.setPixelSize(13)
    app.setFont(font)
    palette = QPalette()
    for role, color in ((QPalette.ColorRole.Window, BACK), (QPalette.ColorRole.Base, CARD),
                        (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.WindowText, TEXT),
                        (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Button, CARD),
                        (QPalette.ColorRole.Highlight, ACCENT), (QPalette.ColorRole.HighlightedText, "#ffffff"),
                        (QPalette.ColorRole.PlaceholderText, "#767676"), (QPalette.ColorRole.Accent, ACCENT)):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    app.setWindowIcon(app_icon())
