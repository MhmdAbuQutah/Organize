"""Logic of Organize: which files are tracked and what to ask about them. No UI here."""
import ctypes
import functools
import json
import os
import re
import stat
import threading
import time
import winreg
from ctypes import wintypes

DAY = 86400
ASK_AGAIN_AFTER = 2 * DAY
MARK_DELAY = 60  # seconds after which a file without an internet mark is taken as not having one
BATCH_QUIET = 20  # seconds with no new download before a batch is asked about
PARTIAL = (".crdownload", ".part", ".partial", ".tmp", ".opdownload", ".download")
IGNORED_NAMES = ("desktop.ini", "thumbs.db")


# Folders whose files belong to Windows, programs or games.
SKIPPED_FOLDERS = {
    "appdata", "windows", "program files", "program files (x86)", "programdata", "node_modules",
    "__pycache__", "games", "my games", "saved games", "steamapps", "steamlibrary", "epic games",
    "xboxgames",
}
HIDDEN, ONLINE_ONLY = 0x2, 0x1000 | 0x400000  # Windows file attributes


def extended(path):
    """The form of a path that Windows accepts at any length."""
    path = os.path.abspath(path)
    if path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def scan(folders, cancelled=None):
    """Finished files in these folders and below: {path: stat}. Nothing when cancelled() says so."""
    found, waiting = {}, list(folders)
    while waiting:
        if cancelled and cancelled():
            return {}
        try:
            with os.scandir(waiting.pop()) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            name = e.name.lower()
            try:
                st = e.stat(follow_symlinks=False)
                if name.startswith(".") or st.st_file_attributes & HIDDEN or e.is_symlink():
                    continue
                if e.is_dir():
                    if name not in SKIPPED_FOLDERS and not e.is_junction():
                        waiting.append(e.path)
                    continue
            except OSError:
                continue
            if name.endswith(PARTIAL) or name in IGNORED_NAMES:
                continue
            # Browsers leave empty placeholders; reading online-only files would download them.
            if st.st_size and not st.st_file_attributes & ONLINE_ONLY:
                found[e.path] = st
    return found


def internet_mark(path):
    """(whether Windows has marked the file as coming from the internet, the website if the mark names it)"""
    try:
        with open(extended(path) + ":Zone.Identifier", encoding="utf-8", errors="replace") as f:
            text = f.read(4096)
    except OSError:
        return False, None
    site = re.search(r"^ReferrerUrl=https?://([^/\s:]+)", text, re.MULTILINE | re.IGNORECASE)
    return re.search(r"^ZoneId=[34]\b", text, re.MULTILINE) is not None, site and site[1].lower()


def from_internet(path):
    return internet_mark(path)[0]


def file_id(path):
    """Stays the same when a file is moved or renamed on its drive."""
    try:
        st = os.stat(extended(path))
    except OSError:
        return None
    return [st.st_dev, st.st_ino]


def signature(path):
    """[size, mtime] of a file, or None if it is not there."""
    try:
        st = os.stat(extended(path))
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns] if stat.S_ISREG(st.st_mode) else None


# status: new -> temp | keep | want_to_keep


def locked(method):
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return run


class Store:
    """The answers about files. Safe to use from a watching thread and the window at the same time:
    the lock is never held while folders are scanned or files are deleted."""

    def __init__(self, path):
        self.path = path
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.files, self.since = data["files"], data.get("since")
            # Earlier versions also listed the files that were there from the start.
            self.files = {p: r for p, r in self.files.items() if r["status"] != "old"}
        except FileNotFoundError:
            self.files, self.since = {}, None
        self.saved = None
        self.lock = threading.RLock()
        self.updating = threading.Lock()  # One scan at a time.
        self.dropped = {}  # Records of files that disappeared, in case relocate() says where they went.
        self.unmarked = {}  # path: (what the file was, when first seen, whether that is final)

    def save(self):
        with self.lock:
            text = json.dumps({"since": self.since, "files": self.files}, indent=1)
            if text == self.saved:
                return
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                f.write(text)
            for attempt in range(5):
                try:
                    os.replace(self.path + ".new", self.path)
                    break
                except PermissionError:  # An antivirus or backup program may be reading it.
                    if attempt == 4:
                        raise
                    time.sleep(0.02)
            self.saved = text

    def update(self, folders, now=None):
        """Record files downloaded since the first run. Older files are never asked about."""
        with self.updating:
            now = now or time.time()
            with self.lock:
                if self.since is None:
                    self.since = now
                known = set(self.files)
            current = scan(folders)
            marked = self.newly_marked([(p, st) for p, st in current.items()
                                        if p not in known and st.st_birthtime > self.since])
            looked = {p: signature(p) for p in known}
            with self.lock:
                # Answers may have been given since the scan, so what it saw is checked again here.
                self.follow_moved(current, [p for p, sig in looked.items() if not sig])
                for path, r in self.files.items():
                    if "id" not in r:
                        r["id"] = file_id(path)
                    if not looked.get(path) or looked[path] == r["sig"]:
                        continue
                    sig = signature(path)
                    if not sig or sig == r["sig"]:
                        continue
                    r["sig"] = sig
                    if r["status"] in ("new", "temp"):
                        # Still downloading, or a temporary file replaced by other content.
                        r.update(status="new", seen=now, asked=0, next_ask=now)
                for path in marked:
                    sig = signature(path)
                    if sig and path not in self.files:
                        self.files[path] = {"sig": sig, "id": file_id(path), "status": "new",
                                            "seen": now, "asked": 0, "next_ask": now}
                self.save()

    def newly_marked(self, files):
        """Those with an internet mark. One without is read again for a while, as the mark may come late."""
        marked, unmarked, now = [], {}, time.monotonic()
        for path, st in files:
            what = (st.st_size, st.st_mtime_ns, st.st_birthtime_ns)
            before = self.unmarked.get(path)
            if not before or before[0] != what:
                before = (what, now, False)
            if not before[2]:
                if from_internet(path):
                    marked.append(path)
                    continue
                before = (what, before[1], now - before[1] >= MARK_DELAY)
            unmarked[path] = before
        self.unmarked = unmarked
        return marked

    def follow_moved(self, current, missing):
        """Move records along with files that were moved or renamed, and drop deleted ones."""
        gone = [p for p in missing if p in self.files
                and not signature(p) and os.path.exists(os.path.splitdrive(p)[0] + os.sep)]
        if not gone:
            return
        by_id = {tuple(file_id(p) or ()): p for p in current if p not in self.files}
        for old in gone:
            r = self.files.pop(old)
            new = by_id.get(tuple(r.get("id") or (None,)))
            if new and signature(new) == r["sig"]:
                self.files[new] = r
            else:
                self.dropped[old] = r

    def relocate(self, moves):
        """Keep the answers of files that Organize moved, also between drives. moves: items with src
        and dst, files or folders. Call it soon after moving."""
        with self.lock:
            places = {os.path.normcase(p): p for p in (*self.dropped, *self.files)}
            for move in moves:
                if not (move.src and move.dst):
                    continue
                src, dst = os.path.abspath(move.src), os.path.abspath(move.dst)
                start = os.path.normcase(src)
                found = [start] if start in places else []
                if os.path.isdir(extended(dst)):
                    found += [p for p in places if p.startswith(start + os.sep)]
                for place in found:
                    old = places[place]
                    new = dst + old[len(src):]
                    sig = signature(new)
                    if not sig:
                        continue
                    del places[place]
                    late = old not in self.files
                    r = self.dropped.pop(old) if late else self.files.pop(old)
                    there = self.files.get(new)
                    if late and there and (there["status"] != "new" or there["asked"]):
                        continue  # Already answered at its new place.
                    # Drives store times with different precision.
                    if sig[0] == r["sig"][0] and abs(sig[1] - r["sig"][1]) <= 2 * 10**9:
                        r["sig"] = sig
                    r["id"] = file_id(new)
                    self.files[new] = r
                    places[os.path.normcase(new)] = new
            self.save()

    @locked
    def due_batch(self, now=None):
        """New files to ask about in one question, once downloads have gone quiet."""
        now = now or time.time()
        new = {p: r for p, r in self.files.items() if r["status"] == "new"}
        if any(not r["asked"] and now - r["seen"] < BATCH_QUIET for r in new.values()):
            return []
        return sorted(p for p, r in new.items() if r["next_ask"] <= now)

    @locked
    def mark_temp(self, paths, days, now=None):
        now = now or time.time()
        for p in paths:
            if p in self.files:
                due = now + days * DAY
                self.files[p].update(status="temp", next_ask=due)
        self.save()

    @locked
    def add(self, paths, days, now=None):
        """Track files picked by the user, wherever they are. Returns those not found."""
        now = now or time.time()
        missing, found = [], []
        for path in map(os.path.normpath, paths):
            sig = signature(path)
            if not sig:
                missing.append(path)
                continue
            self.files[path] = {"sig": sig, "id": file_id(path), "seen": now, "asked": 0}
            found.append(path)
        self.mark_temp(found, days, now)
        return missing

    @locked
    def temporary(self, now=None):
        """[(path, seconds until asked about)], soonest first."""
        now = now or time.time()
        return sorted(((p, r["next_ask"] - now) for p, r in self.files.items()
                       if r["status"] == "temp"), key=lambda item: (item[1], item[0]))

    @locked
    def mark_keep(self, paths):
        for p in paths:
            if p in self.files:
                self.files[p]["status"] = "keep"
        self.save()

    @locked
    def unanswered(self, paths, now=None):
        """Cancel or silence: ask once more in two days, then "want to keep"."""
        now = now or time.time()
        for p in paths:
            r = self.files.get(p)
            if r and r["status"] == "new":
                r["asked"] += 1
                r["next_ask"] = now + ASK_AGAIN_AFTER
                if r["asked"] >= 2:
                    r["status"] = "want_to_keep"
        self.save()

    @locked
    def due_expired(self, now=None):
        now = now or time.time()
        return sorted(p for p, r in self.files.items()
                      if r["status"] == "temp" and r["next_ask"] <= now)

    @locked
    def snooze(self, paths, now=None):
        """No answer about a due file: nothing is deleted, remind tomorrow."""
        now = now or time.time()
        for p in paths:
            if p in self.files:
                self.files[p]["next_ask"] = now + DAY
        self.save()

    def delete_approved(self, paths, delete):
        """Delete approved files with delete(path). Returns those left in place."""
        failed = []
        for p in paths:
            with self.lock:
                r = self.files.get(p)
                # Only exactly the file the user marked as temporary.
                approved = r and r["status"] == "temp" and signature(p) == r["sig"]
            if approved and delete(p):
                with self.lock:
                    self.files.pop(p, None)
            else:
                failed.append(p)
        self.save()
        return failed


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", wintypes.WORD),
                ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", wintypes.LPVOID),
                ("lpszProgressTitle", wintypes.LPCWSTR)]


def drive_type(path):
    return ctypes.windll.kernel32.GetDriveTypeW(os.path.splitdrive(path)[0] + os.sep)


def bin_settings(path):
    """Recycle Bin settings of the drive: NukeOnDelete and MaxCapacity in MB, if it has any yet."""
    volume, found = ctypes.create_unicode_buffer(60), {}
    drive = os.path.splitdrive(path)[0] + os.sep
    if ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(drive, volume, 60):
        key = (r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
               + "\\" + volume.value.rstrip("\\").rpartition("Volume")[2])
        for name in ("NukeOnDelete", "MaxCapacity"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                    found[name] = winreg.QueryValueEx(k, name)[0]
            except OSError:
                pass
    return found


def total_size(path):
    if not os.path.isdir(path):
        return os.path.getsize(path) if os.path.exists(path) else 0
    return sum(os.lstat(os.path.join(folder, name)).st_size
               for folder, _, names in os.walk(path) for name in names)


def recycle_problem(path):
    """Why the Recycle Bin would not take the item, so that Windows would delete it for good, or None."""
    path = os.path.abspath(path)
    DRIVE_FIXED = 3
    if len(path) >= 260:
        return "Its path is too long for the Recycle Bin."
    if drive_type(path) != DRIVE_FIXED:
        return "This drive has no Recycle Bin, so it would be deleted for good."
    settings = bin_settings(path)
    if settings.get("NukeOnDelete"):
        return "The Recycle Bin is turned off for this drive, so it would be deleted for good."
    try:
        if "MaxCapacity" in settings and total_size(path) >= settings["MaxCapacity"] << 20:
            return "It is too big for the Recycle Bin, so it would be deleted for good."
    except OSError:
        return "It cannot be read completely, so it is not certain that the Recycle Bin would take it."
    return None


def recycle(path):
    """Move a file or folder to the Recycle Bin. Never deletes for good."""
    if recycle_problem(path):
        return False
    # FO_DELETE; flags: silent, no confirmation, allow undo, warn before a permanent delete.
    op = SHFILEOPSTRUCTW(wFunc=3, pFrom=os.path.abspath(path) + "\0", fFlags=0x4 | 0x10 | 0x40 | 0x4000)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return result == 0 and not op.fAnyOperationsAborted and not os.path.exists(path)
