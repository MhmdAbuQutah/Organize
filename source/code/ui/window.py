"""The main window: a file explorer with organizing built in."""
import ctypes
import os
import struct
from ctypes import wintypes

from PySide6.QtCore import (QByteArray, QFileSystemWatcher, QItemSelectionModel, QMimeData, QSize, Qt, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMenu, QSizePolicy, QSplitter, QStackedWidget, QSystemTrayIcon, QToolButton,
                               QVBoxLayout, QWidget)

from core import DAY
from . import shell, theme
from .model import FOLDER_COLUMNS, PATH, TEMPORARY_COLUMNS, FileModel, count, file_size, list_files, list_folder
from .navigation import DUPLICATES, ORGANIZE, SETTINGS, TEMPORARY, PathBar, Sidebar, known_folders
from .organize import FOLDERS, OrganizePage
from .pages import Confirm, DuplicatesPage, SettingsPage, SortDialog
from .questions import Question, Watcher, button, label
from .views import DetailsView, IconsView, paths_in

DROP_EFFECT = 'application/x-qt-windows-mime;value="Preferred DropEffect"'
COPY_EFFECT, MOVE_EFFECT = 5, 2  # what File Explorer writes and reads
SHOW_MESSAGE = ctypes.windll.user32.RegisterWindowMessageW("organize.show")
TITLES = {TEMPORARY: "Temporary files", DUPLICATES: "Duplicates", SETTINGS: "Settings", ORGANIZE: "Organize a folder"}


class Notice(QFrame):
    """One line at the bottom about what just happened, often with Undo."""

    def __init__(self):
        super().__init__()
        self.setObjectName("notice")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 6, 8, 6)
        self.text = label("", wrap=True)
        self.action = button("", "link")
        close = QToolButton()
        close.setIcon(theme.glyph("close", theme.MUTED))
        close.setIconSize(QSize(10, 10))
        close.setToolTip("Close")
        close.clicked.connect(self.hide)
        row.addWidget(self.text, 1)
        row.addWidget(self.action)
        row.addWidget(close)
        self.command = None
        self.action.clicked.connect(lambda _=False: self.command and self.command())
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.hide)
        self.hide()

    def say(self, text, action=None, command=None, bad=False):
        self.text.setText(text)
        self.command = command
        self.action.setText(action or "")
        self.action.setVisible(bool(action))
        self.setProperty("bad", "true" if bad else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.show()
        self.timer.start(30000 if bad else 15000)


class Window(QMainWindow):
    quitting = Signal()

    def __init__(self, folders, store, operations, settings, jobs, startup=None, clipboard=None, tray=True):
        super().__init__()
        self.folders, self.store, self.operations, self.settings, self.jobs = folders, store, operations, settings, jobs
        self.startup = startup or shell.Startup()
        self.clipboard = clipboard or QApplication.clipboard()
        self.place, self.history, self.future, self.wanted = None, [], [], []
        self.token, self.closing = 0, False
        self.setWindowTitle("Organize")
        self.setMinimumSize(860, 480)
        self.resize(1120, 720)
        if settings["geometry"]:
            self.restoreGeometry(QByteArray.fromBase64(settings["geometry"].encode()))

        self.model = FileModel(self)
        self.model.wants_icon.connect(self.read_icon)
        self.model.rename.connect(self.rename)
        self.files = QFileSystemWatcher(self)
        self.files.directoryChanged.connect(lambda _: self.soon.start())
        self.soon = QTimer(self, singleShot=True, interval=250)
        self.soon.timeout.connect(self.reload)

        self.watcher = Watcher(store, folders, operations, jobs, self)
        self.watcher.changed.connect(self.store_changed)
        self.watcher.problem.connect(self.problems)
        jobs.busy.connect(self.working)
        settings.changed.connect(self.setting_changed)

        self.build()
        self.make_actions()
        self.fill_commands()
        self.make_tray(tray)
        self.set_view(settings["view"])
        self.clipboard.dataChanged.connect(self.clipboard_changed)
        self.update_badge()
        self.go(os.path.expanduser("~"))

    # building

    def build(self):
        page = QWidget()
        page.setObjectName("page")
        self.setCentralWidget(page)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.top = QHBoxLayout()
        self.top.setContentsMargins(10, 8, 12, 8)
        self.top.setSpacing(2)
        outer.addLayout(self.top)

        self.sidebar = Sidebar()
        self.sidebar.chosen.connect(self.go)
        self.sidebar.dropped.connect(self.transfer)
        split = QSplitter()
        split.setHandleWidth(4)
        split.setChildrenCollapsible(False)
        split.addWidget(self.sidebar)
        content = QFrame()
        content.setObjectName("content")
        split.addWidget(content)
        split.setStretchFactor(1, 1)
        split.setSizes([220, 900])
        self.sidebar.setMinimumWidth(170)
        outer.addWidget(split, 1)

        inner = QVBoxLayout(content)
        inner.setContentsMargins(1, 1, 0, 0)
        inner.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("commands")
        self.commands = QHBoxLayout(bar)
        self.commands.setContentsMargins(10, 6, 10, 6)
        self.commands.setSpacing(2)
        self.command_bar = bar
        inner.addWidget(bar)

        self.details = DetailsView(self.model)
        self.icons = IconsView(self.model, self.details.selectionModel())
        self.pages = QStackedWidget()
        for view in (self.details, self.icons):
            self.pages.addWidget(view)
            view.activated.connect(lambda index: self.open())
            view.dropped.connect(self.transfer)
            view.customContextMenuRequested.connect(self.context_menu)
        self.details.selectionModel().selectionChanged.connect(lambda *_: self.update_actions())
        self.model.modelReset.connect(self.update_actions)
        known = {name: path for name, _, path in known_folders()}
        self.duplicates = DuplicatesPage(self.jobs, [known[n] for n in ("Downloads", "Documents", "Pictures", "Desktop")
                                                     if n in known])
        self.duplicates.delete.connect(self.delete_duplicates)
        self.duplicates.show_file.connect(self.reveal)
        self.organize_page = OrganizePage(self.jobs, self.operations, known)
        self.organize_page.organize.connect(self.organize_files)
        self.organize_page.put_back.connect(self.put_back)
        self.organize_page.open_folder.connect(self.go)
        self.organize_page.chosen.connect(self.watch_organized)
        self.settings_page = SettingsPage(self.settings, self.startup, self.folders)
        self.pages.addWidget(self.duplicates)
        self.pages.addWidget(self.settings_page)
        self.pages.addWidget(self.organize_page)
        inner.addWidget(self.pages, 1)

        self.empty = QWidget(self.pages)
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        box = QVBoxLayout(self.empty)
        box.setSpacing(8)
        box.addStretch(2)
        self.empty_picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.empty_heading = label("", "title")
        self.empty_text = label("", "muted", wrap=True)
        for widget in (self.empty_picture, self.empty_heading, self.empty_text):
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(widget)
        box.addStretch(3)
        self.empty.hide()

        self.notice = Notice()
        row = QHBoxLayout()
        row.setContentsMargins(10, 0, 10, 0)
        row.addWidget(self.notice)
        inner.addLayout(row)
        status = QHBoxLayout()
        status.setContentsMargins(14, 5, 14, 7)
        self.status = label("", "muted")
        self.activity = label("", "muted")
        status.addWidget(self.status, 1)
        status.addWidget(self.activity)
        inner.addLayout(status)

        self.pathbar = PathBar()
        self.pathbar.chosen.connect(self.typed)
        self.filter = QLineEdit()
        self.filter.setFixedSize(200, 34)
        self.filter.setClearButtonEnabled(True)
        self.filter.setPlaceholderText("Filter")
        self.filter.addAction(theme.glyph("search", theme.MUTED), QLineEdit.ActionPosition.LeadingPosition)
        self.filter.textChanged.connect(self.filter_changed)

    def action(self, name, text, symbol=None, keys=(), command=None):
        action = QAction(text, self)
        if symbol:
            action.setIcon(theme.glyph(symbol, theme.DANGER if name == "delete" else theme.TEXT))
        action.setShortcuts([QKeySequence(k) for k in keys])
        shown = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        action.setToolTip(text.rstrip("…") + (f" ({shown})" if shown else ""))
        action.triggered.connect(lambda _=False: (command or getattr(self, name))())
        self.addAction(action)
        self.do[name] = action
        return action

    def make_actions(self):
        self.do, add = {}, self.action
        add("back", "Back", "back", ["Alt+Left"])
        add("forward", "Forward", "forward", ["Alt+Right"])
        add("up", "Up", "up", ["Alt+Up"])
        add("refresh", "Refresh", "refresh", ["F5", "Ctrl+R"])
        add("open", "Open", "open")
        add("new_folder", "New folder", "new_folder", ["Ctrl+Shift+N"])
        add("cut", "Cut", "cut", ["Ctrl+X"])
        add("copy", "Copy", "copy", ["Ctrl+C"])
        add("paste", "Paste", "paste", ["Ctrl+V"])
        add("start_rename", "Rename", "rename", ["F2"])
        add("delete", "Delete", "delete", ["Del"])
        add("undo", "Undo", "undo", ["Ctrl+Z"])
        add("show", "Show in File Explorer", "show", (), self.show_outside)
        add("mark", "Mark as temporary…", "clock", ["Ctrl+T"])
        add("keep", "Keep", "keep")
        add("organize", "Organize this folder", "stacks")
        add("sort", "Sort this folder…", "sort")
        add("select_all", "Select all", None, ["Ctrl+A"])
        add("details_view", "List", "details", ["Ctrl+Shift+6"], lambda: self.set_view("details"))
        add("icons_view", "Icons", "icons", ["Ctrl+Shift+2"], lambda: self.set_view("icons"))
        add("edit_path", "Edit path", None, ["Ctrl+L", "Alt+D", "F4"], self.pathbar.start_typing)
        add("focus_filter", "Filter", None, ["Ctrl+F", "Ctrl+E", "F3"], self.focus_filter)
        add("leave", "Back", None, ["Backspace"], self.back)

    def tool(self, name, text=False):
        tool = QToolButton()
        tool.setDefaultAction(self.do[name])
        tool.setIconSize(QSize(16, 16))
        tool.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if text:
            tool.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            tool.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            tool.setMinimumHeight(32)
            action = self.do[name]
            space = lambda: tool.setText("  " + action.text().rstrip("…"))  # room after the symbol
            action.changed.connect(space)
            space()
        else:
            tool.setMinimumSize(34, 32)
        return tool

    def fill_commands(self):
        for name in ("back", "forward", "up", "refresh"):
            self.top.addWidget(self.tool(name))
        self.top.addSpacing(6)
        self.top.addWidget(self.pathbar, 1)
        self.top.addSpacing(8)
        self.top.addWidget(self.filter)

        def line():
            mark = QFrame()
            mark.setFixedSize(1, 20)
            mark.setStyleSheet(f"background: {theme.LINE}")
            self.commands.addSpacing(6)
            self.commands.addWidget(mark)
            self.commands.addSpacing(6)
            return mark

        self.tools = {}
        for name, text in (("new_folder", True), (None, 0), ("cut", False), ("copy", False), ("paste", False),
                           ("start_rename", False), ("delete", False), (None, 0), ("mark", True), ("keep", True),
                           ("organize", True), ("sort", True), ("show", True)):
            if name:
                self.tools[name] = self.tool(name, text)
                self.commands.addWidget(self.tools[name])
            else:
                self.tools["line" + str(len(self.tools))] = line()
        self.commands.addStretch()
        for name in ("undo", "details_view", "icons_view"):
            self.tools[name] = self.tool(name)
            self.commands.addWidget(self.tools[name])
        for name in ("details_view", "icons_view"):
            self.do[name].setCheckable(True)

    def make_tray(self, wanted):
        self.tray = None
        if not wanted or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = theme.app_icon()
        self.tray = QSystemTrayIcon(theme.glyph("folder", theme.ACCENT) if icon.isNull() else icon, self)
        self.tray.setToolTip("Organize: watching for new downloads")
        self.tray_menu = QMenu()
        self.tray_menu.addAction("Open Organize", self.bring_up)
        self.tray_menu.addAction("Temporary files", lambda: (self.bring_up(), self.go(TEMPORARY)))
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(self.tray_menu)
        reasons = (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick)
        self.tray.activated.connect(lambda reason: reason in reasons and self.bring_up())
        self.tray.messageClicked.connect(self.bring_up)
        self.tray.show()

    # going somewhere

    @property
    def view(self):
        return self.icons if self.settings["view"] == "icons" else self.details

    def is_folder(self):
        return bool(self.place) and not self.place.startswith("view:")

    def go(self, place, select=(), remember=True):
        if not place.startswith("view:"):
            place = os.path.normpath(place)
        if self.place and place != self.place:
            if remember:
                self.history.append(self.place)
                self.future.clear()
        changed = place != self.place
        self.place, self.wanted = place, list(select)
        if changed:
            self.filter.clear()
            if self.files.directories():
                self.files.removePaths(self.files.directories())
        title = TITLES.get(place)
        self.pathbar.show_path("" if title else place, title)
        self.sidebar.mark(place)
        page = {DUPLICATES: self.duplicates, SETTINGS: self.settings_page,
                ORGANIZE: self.organize_page}.get(place, self.view)
        self.pages.setCurrentWidget(page)
        self.command_bar.setVisible(page is self.view)
        self.filter.setEnabled(page is self.view)
        temporary = place == TEMPORARY
        for name, tool in self.tools.items():
            if name in ("new_folder", "cut", "copy", "paste", "start_rename") or name.startswith("line"):
                tool.setVisible(not temporary)
        self.tools["organize"].setVisible(bool(self.main_folder()))
        self.tools["sort"].setVisible(not temporary and not self.main_folder())
        self.tools["show"].setVisible(temporary)
        self.do["mark"].setText("Change days…" if temporary else "Mark as temporary…")
        if page is self.view:
            if changed:
                self.show_entries([], loading=True)
                self.view.setFocus()
            self.reload()
        else:
            self.empty.hide()
            self.status.setText("")
            if place == ORGANIZE:
                self.organize_page.places.update({name: path for name, _, path in known_folders()})
                self.organize_page.choose(self.organize_page.name)
        self.update_actions()

    def typed(self, text):
        path = os.path.expanduser(text)
        if len(path) == 2 and path[1] == ":":
            path += "\\"
        if self.is_folder() and not os.path.isabs(path):
            path = os.path.join(self.place, path)

        def look():
            return os.path.isdir(path), os.path.isfile(path), os.path.realpath(path)

        def found(answer):
            is_dir, is_file, real = answer
            if is_dir:
                self.go(real)
            elif is_file:
                self.reveal(real)
            else:
                self.notice.say(f"There is no folder called {path}", bad=True)

        self.jobs.run("folder", look, found)

    def reveal(self, path):
        """Opens the folder of a file with the file selected."""
        self.go(os.path.dirname(path), select=[path])

    def back(self):
        if self.history:
            self.future.append(self.place)
            self.go(self.history.pop(), remember=False)

    def forward(self):
        if self.future:
            self.history.append(self.place)
            self.go(self.future.pop(), remember=False)

    def up(self):
        if self.is_folder() and os.path.dirname(self.place) != self.place:
            self.go(os.path.dirname(self.place), select=[self.place])

    def refresh(self):
        self.model.own_icons.clear()
        self.sidebar.reload()
        self.reload()

    def reload(self):
        """Reads the open folder again, in the background."""
        if self.place == ORGANIZE:
            self.organize_page.look()
            return
        if self.place in (DUPLICATES, SETTINGS) or not self.place:
            return
        if self.view.state() == QAbstractItemView.State.EditingState:
            self.soon.start()  # do not pull the name away while it is being typed
            return
        self.token += 1
        token, place, hidden = self.token, self.place, self.settings["show_hidden"]
        if place == TEMPORARY:
            paths = [p for p, _ in self.store.temporary()]
            work = lambda: list_files(paths)
        else:
            work = lambda: list_folder(place, hidden)

        def done(entries):
            if token == self.token:
                self.show_entries(entries)
                if place != TEMPORARY and place not in self.files.directories():
                    self.files.addPath(place)

        def failed(error):
            if token != self.token:
                return
            if isinstance(error, FileNotFoundError) and os.path.dirname(place) != place and self.model.folder == place \
                    and not self.wanted:
                self.go(os.path.dirname(place), remember=False)  # the open folder was removed
                return
            self.show_entries([])
            self.say_empty("folder", "This folder cannot be opened",
                           "You do not have permission to see what is in it." if isinstance(error, PermissionError)
                           else "It is no longer there, or its drive is not connected.")

        self.jobs.run("folder", work, done, failed)

    def temporary(self):
        return {os.path.normcase(p): s for p, s in self.store.temporary()}

    def show_entries(self, entries, loading=False):
        """Fills the list, and keeps what was selected and the scroll position."""
        selected, current = self.selected(), self.view.currentIndex().data(PATH)
        bar = self.view.verticalScrollBar()
        scroll = bar.value()
        same_place = self.model.folder == (self.place if self.is_folder() else None) and not loading
        columns = TEMPORARY_COLUMNS if self.place == TEMPORARY else FOLDER_COLUMNS
        changed = self.model.show(columns, entries, self.temporary(), self.place if self.is_folder() else None)
        if changed or self.wanted:
            wanted = self.wanted if self.wanted and not loading else selected if same_place else []
            self.select(wanted, None if self.wanted else current)
            if same_place and not self.wanted:
                bar.setValue(scroll)
        if not loading:
            self.wanted = []
            self.say_nothing_here()
        self.update_actions()

    def select(self, paths, current=None):
        model, selection = self.model, self.details.selectionModel()
        rows = [r for r in map(model.row_of, paths) if r >= 0]
        flag = QItemSelectionModel.SelectionFlag
        selection.clearSelection()
        for row in rows:
            selection.select(model.index(row, 0), flag.Select | flag.Rows)
        row = model.row_of(current) if current else rows[0] if rows else -1
        if row >= 0:
            selection.setCurrentIndex(model.index(row, 0), flag.NoUpdate)
            if not current:
                self.view.scrollTo(model.index(row, 0))

    def say_nothing_here(self):
        if self.model.rows:
            self.empty.hide()
        elif self.model.filter:
            self.say_empty("search", "Nothing matches", f"No name here contains “{self.model.filter}”.")
        elif self.place == TEMPORARY:
            self.say_empty("clock", "No temporary files",
                           "When you download something, Organize asks if it is temporary or to keep.\n"
                           "Temporary files wait here until their time is up. Then you are asked before "
                           "anything is deleted.\n\nTo add a file yourself, right-click it in any folder and choose "
                           "Mark as temporary.")
        else:
            self.say_empty("folder", "This folder is empty", "Drop files here to add them.")

    def say_empty(self, symbol, heading, text):
        self.empty_picture.setPixmap(theme.glyph(symbol, "#9ab8d3").pixmap(QSize(48, 48), self.devicePixelRatioF()))
        self.empty_heading.setText(heading)
        self.empty_text.setText(text)
        self.empty.setGeometry(self.pages.rect().adjusted(40, 40, -40, 0))
        self.empty.show()
        self.empty.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.pages.rect().adjusted(40, 40, -40, 0))

    def filter_changed(self, text):
        selected = self.selected()
        self.model.set_filter(text.strip())
        self.select(selected)
        self.say_nothing_here()

    def focus_filter(self):
        self.filter.setFocus()
        self.filter.selectAll()

    def set_view(self, name):
        self.settings.set("view", name)
        for each in ("details", "icons"):
            self.do[each + "_view"].setChecked(each == name)
        if self.place not in (DUPLICATES, SETTINGS, ORGANIZE):
            self.pages.setCurrentWidget(self.view)
            self.view.setFocus()

    def setting_changed(self, name):
        if name == "show_hidden":
            self.reload()

    def read_icon(self, path):
        self.jobs.run("icons", lambda: shell.own_icon_index(path), lambda index: self.model.set_own_icon(path, index))

    # what is selected, and what can be done with it

    def selected(self):
        return [e.path for e in self.selected_entries()]

    def selected_entries(self):
        rows = {r for part in self.details.selectionModel().selection() for r in range(part.top(), part.bottom() + 1)}
        return [self.model.rows[r] for r in sorted(rows) if r < len(self.model.rows)]

    def update_actions(self):
        if not hasattr(self, "tools"):
            return
        entries, folder = self.selected_entries(), self.is_folder()
        listing = folder or self.place == TEMPORARY
        files = [e for e in entries if not e.is_dir]
        some, do = bool(entries) and listing, self.do
        do["back"].setEnabled(bool(self.history))
        do["leave"].setEnabled(bool(self.history))
        do["forward"].setEnabled(bool(self.future))
        do["up"].setEnabled(folder and os.path.dirname(self.place) != self.place)
        for name in ("open", "cut", "copy", "delete", "show"):
            do[name].setEnabled(some)
        do["start_rename"].setEnabled(some and len(entries) == 1)
        do["mark"].setEnabled(bool(files) and len(files) == len(entries) and listing)
        do["keep"].setEnabled(some and any(self.model.seconds(e) is not None for e in files))
        self.tools["keep"].setVisible(do["keep"].isEnabled() or self.place == TEMPORARY)
        do["new_folder"].setEnabled(folder)
        do["sort"].setEnabled(folder)
        do["organize"].setEnabled(bool(self.main_folder()))
        do["select_all"].setEnabled(listing)
        do["paste"].setEnabled(folder and bool(self.clipboard_files()))
        for name in ("details_view", "icons_view"):
            do[name].setEnabled(listing)
        undo = self.operations.undo_label()
        do["undo"].setEnabled(bool(undo))
        do["undo"].setToolTip(f"Undo: {undo} (Ctrl+Z)" if undo else "Nothing to undo")
        if listing:
            total = len(self.model.rows)
            text = count(total, "temporary file" if self.place == TEMPORARY else "item")
            soon = sum(s <= DAY for s in self.model.left.values()) if self.place == TEMPORARY else 0
            if soon:
                text += f", {soon} due within a day"
            if entries:
                size = sum(e.size for e in files)
                text += f"   ·   {len(entries)} selected" + (f", {file_size(size)}" if files else "")
            self.status.setText(text)

    def context_menu(self, position):
        menu, do = QMenu(self), self.do
        if self.view.indexAt(position).isValid():
            groups = [["open", "show"], ["cut", "copy"], ["mark", "keep"], ["start_rename", "delete"]]
        else:
            self.details.selectionModel().clearSelection()
            tidy = ["organize", "sort"] if self.main_folder() else ["sort"]
            groups = [["new_folder", "paste"], tidy, ["undo", "refresh"]] if self.is_folder() else [["refresh"]]
        for i, names in enumerate(groups):
            if i:
                menu.addSeparator()
            for name in names:
                if name != "keep" or do[name].isEnabled():
                    menu.addAction(do[name])
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self.view.viewport().mapToGlobal(position))
        return menu

    def select_all(self):
        self.view.selectAll()

    # doing things with files

    def open(self):
        entries = self.selected_entries()
        folders = [e for e in entries if e.is_dir]
        if len(entries) == 1 and folders:
            self.go(folders[0].path)
            return
        for e in entries:
            if not e.is_dir:
                try:
                    os.startfile(e.path, cwd=os.path.dirname(e.path))
                except OSError as error:
                    self.notice.say(f"Could not open {e.name}. {error.strerror or ''}", bad=True)

    def show_outside(self):
        if self.selected():
            shell.show_in_explorer(self.selected()[0])

    def cut(self):
        self.put_on_clipboard(MOVE_EFFECT)
        self.model.set_cut(self.selected())

    def copy(self):
        self.put_on_clipboard(COPY_EFFECT)
        self.model.set_cut([])

    def put_on_clipboard(self, effect):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in self.selected()])
        mime.setData(DROP_EFFECT, struct.pack("<I", effect))
        self.clipboard.setMimeData(mime)

    def clipboard_files(self):
        mime = self.clipboard.mimeData()
        return paths_in(mime) if mime and mime.hasUrls() else []

    def clipboard_changed(self):
        if not self.clipboard_files():
            self.model.set_cut([])
        self.update_actions()

    def paste(self):
        paths = self.clipboard_files()
        if not (self.is_folder() and paths):
            return
        data = bytes(self.clipboard.mimeData().data(DROP_EFFECT))
        move = len(data) >= 4 and struct.unpack("<I", data[:4])[0] & 3 == MOVE_EFFECT
        if move:
            self.clipboard.clear()
            self.model.set_cut([])
        self.transfer(paths, self.place, move)

    def transfer(self, paths, folder, move):
        """Copies or moves into a folder: paste and drop."""
        name = os.path.basename(folder) or folder
        work = self.operations.move_into if move else self.operations.copy_into
        self.run(lambda: work(paths, folder), f"{'Moving' if move else 'Copying'} {count(len(paths))}…",
                 lambda n: f"{'Moved' if move else 'Copied'} {count(n)} to {name}.", undo=move)

    def run(self, work, during, after, undo=False, then=None):
        """One file operation in the background, then the news about it."""
        self.during = during
        self.activity.setText(during)
        place = self.place

        def work_and_follow():
            result = work()
            self.store.relocate(result.done)
            return result

        def done(result):
            arrived = [m.dst for m in result.done if m.dst and os.path.dirname(m.dst) == self.place]
            if place == self.place and arrived:
                self.wanted = arrived
            text = after(len(result.done)) if result.done else ""
            if result.failed:
                self.problems(text.rstrip(".") or "Nothing was changed", result.failed)
            elif text:
                self.notice.say(text, "Undo" if undo else None, self.undo if undo else None)
            if then:
                then(result)
            self.update_badge()
            self.reload()
            self.update_actions()

        def failed(error):
            self.notice.say(f"That did not work. {getattr(error, 'strerror', None) or error}", bad=True)
            self.reload()

        self.jobs.run("files", work_and_follow, done, failed)

    def problems(self, title, failed):
        lines = [f"{os.path.basename(path) or path}: {reason}" for path, reason in failed[:3]]
        if len(failed) > 3:
            lines.append(f"and {count(len(failed) - 3, 'more item')}")
        undo = self.operations.undo_label() and title != "Nothing was changed" and title.startswith(("Moved", "Sorted"))
        self.notice.say(f"{title}. {count(len(failed))} could not be done.\n" + "\n".join(lines),
                        "Undo" if undo else None, self.undo if undo else None, bad=True)

    def working(self, lane, left):
        if lane == "files":
            self.activity.setText(getattr(self, "during", "Working…") if left else "")
            self.organize_page.set_working(bool(left))

    def undo(self):
        label_ = self.operations.undo_label()
        if label_:
            self.run(self.operations.undo, "Undoing…", lambda n: f"Undone: {label_}.")

    def start_rename(self):
        entries = self.selected_entries()
        if len(entries) == 1:
            index = self.model.index(self.model.row_of(entries[0].path), 0)
            self.view.setCurrentIndex(index)
            self.view.edit(index)

    def rename(self, path, name):
        self.run(lambda: self.operations.rename(path, name), "Renaming…", lambda n: f"Renamed to {name}.", undo=True)

    def new_folder(self):
        if not self.is_folder():
            return
        place = self.place

        def then(result):
            if result.done and self.place == place:
                self.rename_next = result.done[0].dst
                QTimer.singleShot(0, self, self._rename_new)

        self.run(lambda: self.operations.new_folder(place, "New folder"), "Making a folder…", lambda n: "", then=then)

    def _rename_new(self, tries=40):
        """Lets the user type the name as soon as the new folder is in the list."""
        row = self.model.row_of(self.rename_next)
        if row >= 0 and self.rename_next in self.selected():
            self.start_rename()
        elif tries:
            QTimer.singleShot(50, self, lambda: self._rename_new(tries - 1))

    def confirm(self, heading, detail, yes, files, then, places=False):
        box = Confirm(heading, detail, yes, self, files, places)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.accepted.connect(then)
        box.open()
        self.box = box

    def delete(self):
        paths = self.selected()
        if paths:
            one = os.path.basename(paths[0]) if len(paths) == 1 else count(len(paths))
            self.confirm(f"Delete {count(len(paths))}?" if len(paths) > 1 else "Delete this item?",
                         "Goes to the Recycle Bin, so you can still get it back." if len(paths) == 1 else
                         "They go to the Recycle Bin, so you can still get them back.", "Delete", paths,
                         lambda: self.run(lambda: self.operations.recycle(paths), f"Deleting {one}…",
                                          lambda n: f"{count(n)} moved to the Recycle Bin."))

    def delete_duplicates(self, groups, paths):
        last = self.duplicates.last_in_folder(paths)
        detail = "They go to the Recycle Bin. At least one copy of each file stays where it is."
        if last:
            detail += (f"\n\n{len(last)} of them "
                       f"{'is the last copy in its folder' if len(last) == 1 else 'are the last copies in their folders'}.")
        # Those come first, because only the first few are shown.
        self.confirm(f"Delete {count(len(paths), 'duplicate')}?", detail, "Delete",
                     sorted(paths, key=lambda p: p not in last),
                     lambda: self.run(lambda: self.operations.recycle_duplicates(groups, paths), "Deleting duplicates…",
                                      lambda n: f"{count(n, 'duplicate')} moved to the Recycle Bin.",
                                      then=lambda result: self.duplicates.remove([m.src for m in result.done])),
                     places=True)

    def sort(self):
        if self.is_folder():
            place, name = self.place, os.path.basename(self.place) or self.place
            box = SortDialog(place, self.jobs, self)
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            box.approved.connect(lambda moves: self.run(
                lambda: self.operations.move(moves, f"Sort {name}"), f"Moving {count(len(moves), 'file')}…",
                lambda n: f"Sorted {name}: {count(n, 'file')} moved.", undo=True))
            box.open()
            self.box = box

    # organizing one of the main folders

    def main_folder(self):
        """The name of the open folder if it can be organized into stacks."""
        return next((name for name in FOLDERS if self.is_folder() and name in self.organize_page.places and
                     os.path.normcase(self.organize_page.places[name]) == os.path.normcase(self.place)), None)

    def organize(self):
        name = self.main_folder()
        if name:
            self.organize_page.choose(name)
            self.go(ORGANIZE)

    def watch_organized(self):
        """New files in the folder appear in its stacks."""
        if self.files.directories():
            self.files.removePaths(self.files.directories())
        if self.place == ORGANIZE and os.path.isdir(self.organize_page.folder or ""):
            self.files.addPath(self.organize_page.folder)

    def organize_files(self, folder, moves):
        self.run(lambda: self.operations.organize(moves, folder), f"Organizing {count(len(moves), 'file')}…",
                 lambda n: f"Organized {count(n, 'file')}.")

    def put_back(self, folder):
        def then(result):
            if result.renamed:
                names = ", ".join(os.path.basename(p) for p in result.renamed[:3])
                more = len(result.renamed) - 3
                self.notice.say(f"{self.notice.text.text()}\nA new name, because the old one is taken: {names}"
                                + (f" and {count(more, 'more file')}" if more > 0 else ""), bad=bool(result.failed))

        self.run(lambda: self.operations.put_back(folder), "Putting everything back…",
                 lambda n: f"Put back {count(n, 'file')}.", then=then)

    # temporary files

    def mark(self):
        paths = [e.path for e in self.selected_entries() if not e.is_dir]
        if not paths:
            return
        changing = self.place == TEMPORARY
        box = Question("Organize", "How long do you still need it?" if len(paths) == 1 else
                       "How long do you still need them?", "When the time is up, you are asked whether to delete or keep. "
                       "Nothing is deleted without your approval.", paths,
                       [("Save" if changing else "Mark as temporary", "temp", "primary"), ("Cancel", "cancel", None)],
                       ask_days=True, parent=self, timeout=False)
        box.buttons["cancel"].clicked.disconnect()
        box.buttons["cancel"].clicked.connect(box.reject)
        box.setWindowModality(Qt.WindowModality.WindowModal)

        def answered(result):
            if result:
                _, files, days = result
                missing = self.store.add(files, days)
                if missing:
                    self.problems("Not marked", [(p, "It is no longer there.") for p in missing])
                self.store_changed()

        box.answered.connect(answered)
        box.show()
        box.days.setFocus()
        box.days.selectAll()
        self.box = box

    def keep(self):
        known = {os.path.normcase(p): p for p, _ in self.store.temporary()}
        paths = [known[os.path.normcase(p)] for p in self.selected() if os.path.normcase(p) in known]
        self.store.mark_keep(paths)
        self.store_changed()

    def store_changed(self):
        self.update_badge()
        self.sidebar.reload()
        if self.place == TEMPORARY:
            self.reload()
        elif self.is_folder():
            self.show_entries(self.model.entries)

    def update_badge(self):
        left = [s for _, s in self.store.temporary()]
        self.sidebar.set_badge((len(left), any(s <= DAY for s in left)) if left else None)

    # opening, closing and the notification area

    def nativeEvent(self, kind, message):
        if kind == b"windows_generic_MSG":
            if wintypes.MSG.from_address(int(message)).message == SHOW_MESSAGE:
                self.bring_up()
                return True, 0
        return False, 0

    def bring_up(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self.settings.set("geometry", bytes(self.saveGeometry().toBase64()).decode())
        if not self.closing and self.tray and self.settings["keep_watching"]:
            event.ignore()
            self.hide()
            if not self.settings["told_about_tray"]:
                self.settings.set("told_about_tray", True)
                self.tray.showMessage("Organize is still watching", "It asks about new downloads from here. "
                                      "To stop it, right-click this icon and choose Quit.", self.tray.icon(), 8000)
            return
        event.accept()
        self.quit()

    def quit(self):
        """Ends the program, after any copying or moving in progress is complete."""
        if not self.closing:
            self.closing = True
            self.watcher.close()
            self.duplicates.stop()
            self.hide()
            if self.tray:
                self.tray.setToolTip("Organize: finishing")
        if self.jobs.idle("files"):
            self.jobs.stopped = True
            if self.tray:
                self.tray.hide()
            self.quitting.emit()
        else:
            QTimer.singleShot(100, self, self.quit)
