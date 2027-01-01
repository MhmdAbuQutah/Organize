"""File operations of Organize: sorting, moving, copying, undo and duplicates. No UI here.

Everything may be called from a worker thread. Losing a file is the worst thing that can happen
here, so nothing is ever overwritten, and an original is removed only once its copy is complete.
"""
import ctypes
import functools
import hashlib
import json
import os
import stat
import tempfile
import threading
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field

import core
from core import HIDDEN, IGNORED_NAMES, PARTIAL, SKIPPED_FOLDERS, extended

# Folder names that belong to programs and games wherever they are. The two development folders
# are only skipped when watching: moving a project that contains them is harmless.
PROTECTED = SKIPPED_FOLDERS - {"windows", "node_modules", "__pycache__"} | {
    "windowsapps", "riot games", "ea games", "gog games", "gog galaxy", "ubisoft", "curseforge",
    "$recycle.bin", "system volume information"}
# These names are also used for ordinary folders, so they count only at the top of a drive.
PROTECTED_AT_TOP = {"windows", "windows.old", "recovery", "boot", "perflogs", "msocache"}

KINDS = {
    "Images": "jpg jpeg jfif png gif bmp webp svg ico tif tiff heic heif avif raw cr2 nef arw dng psd",
    "Videos": "mp4 mkv avi mov wmv webm m4v mpg mpeg flv 3gp ts",
    "Music": "mp3 wav flac aac ogg m4a wma opus aiff mid midi",
    "Documents": "pdf doc docx docm dotx odt rtf txt md xls xlsx xlsm xlsb ods csv ppt pptx pptm pps ppsx odp "
                 "epub mobi azw3 pages numbers key one tex vsdx xps srt",
    "Archives": "zip rar 7z tar gz tgz bz2 xz zst cab iso img",
    "Installers": "exe msi msix msixbundle appx appxbundle apk",
    "Code": "py ipynb js mjs jsx tsx html htm css scss json xml yml yaml toml c h cpp hpp cs java kt go rs rb "
            "php swift lua sql sh bat cmd ps1 r m vue dart blood",
}
KIND_OF = {"." + ending: name for name, endings in KINDS.items() for ending in endings.split()}


@dataclass(frozen=True)
class Move:
    src: str
    dst: str


@dataclass
class Result:
    done: list[Move] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (path, plain-English reason)
    renamed: list[str] = field(default_factory=list)  # put back, but under another name than before


def real(path):
    """Where the item itself is, with links in the folders above it resolved."""
    path = os.path.abspath(path)
    folder, name = os.path.split(path)
    return os.path.join(os.path.realpath(folder), name) if name else path


def inside(path, folder):
    """Whether path is the folder or somewhere below it."""
    path, folder = os.path.normcase(path), os.path.normcase(folder).rstrip(os.sep)
    return path == folder or path.startswith(folder + os.sep)


@functools.cache
def main_folders():
    """(temporary folder, user's own folder, folders Windows expects to stay where they are)"""
    temp, home = os.path.realpath(tempfile.gettempdir()), os.path.realpath(os.path.expanduser("~"))
    fixed = [home] + [os.path.join(place, name) for place in {home, os.environ.get("OneDrive") or home}
                      for name in ("", "Desktop", "Downloads", "Documents", "Pictures", "Music", "Videos")]
    for number in (0x10, 0x05, 0x0D, 0x0E, 0x27):  # desktop, documents, music, videos, pictures
        found = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, number, None, 0, found) == 0:
            fixed.append(found.value)
    return temp, home, {os.path.normcase(os.path.realpath(f)) for f in fixed}


def is_protected(path):
    """In a game, program, Windows or other system folder, or such a folder itself."""
    path = real(path)
    # The temporary folder is inside AppData, but what is in it does not belong to a program.
    temp, home, _ = main_folders()
    below_temp = inside(path, temp)
    start = temp if below_temp else os.path.splitdrive(path)[0]
    parts = [p for p in os.path.normcase(path)[len(start):].split(os.sep) if p]
    if PROTECTED.intersection(parts):
        return True
    if below_temp or not parts:
        return False
    if parts[0] in PROTECTED_AT_TOP:
        return True
    # Folders such as .ssh and .vscode in the user's own folder are settings of programs.
    below_home = os.path.normcase(path)[len(home):].split(os.sep)
    return inside(path, home) and len(below_home) > 1 and below_home[1].startswith(".")


def kind(path):
    return KIND_OF.get(os.path.splitext(path)[1].lower(), "Other")


def names(path, is_folder=False):
    """The path itself, then "name (2).ext", "name (3).ext" and so on."""
    yield path
    folder, name = os.path.split(path)
    stem, ending = (name, "") if is_folder else os.path.splitext(name)
    number = 2
    while True:
        end = f" ({number}){ending}"
        while stem and too_long(stem + end):
            stem = stem[:-1]
        yield os.path.join(folder, stem + end)
        number += 1


def too_long(name):
    return len(name.encode("utf-16-le", "surrogatepass")) > 255 * 2


def plan_sort(folder, by):
    """Where each file directly in the folder would go. Touches nothing."""
    if by not in ("type", "month"):
        raise ValueError(f"unknown way to sort: {by}")
    folder = os.path.abspath(folder)
    if is_protected(folder):
        return []
    with os.scandir(extended(folder)) as it:
        entries = sorted(it, key=lambda e: e.name.lower())
    unfinished = any(e.name.lower().endswith(PARTIAL) for e in entries)
    plan, planned = [], set()
    for e in entries:
        name = e.name.lower()
        if name.startswith(".") or name in IGNORED_NAMES or name.endswith(PARTIAL):
            continue
        try:
            st = e.stat(follow_symlinks=False)
            if not e.is_file(follow_symlinks=False) or st.st_file_attributes & HIDDEN:
                continue
            # A browser may keep an empty "a.iso" next to the unfinished "a.iso.part".
            if unfinished and not st.st_size:
                continue
        except OSError:
            continue
        group = kind(name) if by == "type" else time.strftime("%Y-%m", time.localtime(max(st.st_mtime, 0)))
        for target in names(os.path.join(folder, group, e.name)):
            if os.path.normcase(target) not in planned and not os.path.lexists(extended(target)):
                break
        planned.add(os.path.normcase(target))
        plan.append(Move(os.path.join(folder, e.name), target))
    return plan


# Moving and copying one item


class Refused(Exception):
    """The reason, in plain English, for leaving an item alone."""


class Gone(Refused):
    """The file to put back is not there any more, so there is no point in trying again."""


REASONS = {
    2: "It is no longer there.", 3: "It is no longer there.", 5: "Windows denied access to it.",
    19: "The drive is write-protected.", 21: "The drive is not connected.", 32: "It is open in another program.",
    33: "It is open in another program.", 39: "There is not enough space on the drive.",
    80: "Another file already has that name.", 112: "There is not enough space on the drive.",
    123: "Windows does not allow that name.", 183: "Another file already has that name.",
    206: "The name is too long.", 1167: "The drive is not connected.",
}
DIFFERENT_DRIVE, IN_USE = 17, (32, 33)
PROTECTED_REASON = "It is in a program, game or system folder, so it is left alone."


def reason(error):
    if isinstance(error, Refused):
        return str(error)
    return REASONS.get(getattr(error, "winerror", None)) or error.strerror or str(error)


def name_problem(name):
    """Why Windows cannot use this name, or None."""
    if not name.strip():
        return "The name is empty."
    if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name):
        return 'A name cannot contain < > : " / \\ | ? *'
    if name[-1] in ". ":
        return "A name cannot end with a dot or a space."
    first = name.split(".")[0].strip().upper()
    if first in ("CON", "PRN", "AUX", "NUL") or first[:3] in ("COM", "LPT") and first[3:] in tuple("123456789¹²³"):
        return "Windows reserves that name."
    return "The name is too long." if too_long(name) else None


def problem(path):
    """Why this item may not be moved, renamed or recycled, or None."""
    if os.path.basename(path)[-1:] in (".", " "):
        return "Its name ends with a dot or a space, which Windows cannot handle reliably."
    path = os.path.abspath(path)
    if not os.path.lexists(extended(path)):
        return REASONS[2]
    if is_protected(path):
        return PROTECTED_REASON
    place = os.path.normcase(real(path))
    _, home, fixed = main_folders()
    if place in fixed or inside(home, place) or os.path.dirname(place) == place:
        return "Windows needs this folder where it is."
    waiting = [extended(path)] if is_real_folder(path) else []
    while waiting:
        try:
            with os.scandir(waiting.pop()) as it:
                folders = [e for e in it if e.is_dir(follow_symlinks=False) and not e.is_junction()]
        except OSError as error:
            return f"A folder in it cannot be read: {reason(error)}"
        for e in folders:
            if e.name.lower() in PROTECTED:
                return f"It contains a program or game folder ({e.name}), so it is left alone."
            waiting.append(e.path)
    return None


def is_link(path):
    return os.path.islink(path) or os.path.isjunction(path)


def is_real_folder(path):
    path = extended(path)
    return os.path.isdir(path) and not is_link(path)


def make_folders(folder):
    """Create a folder and those above it. Returns the new ones, outermost first."""
    missing, made = [], []
    while not os.path.isdir(extended(folder)):
        missing.append(folder)
        if os.path.dirname(folder) == folder:
            raise Refused("The drive is not connected.")
        folder = os.path.dirname(folder)
    try:
        for folder in reversed(missing):
            if name_problem(os.path.basename(folder)):
                raise Refused(name_problem(os.path.basename(folder)))
            os.mkdir(extended(folder))
            made.append(folder)
    except (OSError, Refused):
        remove_empty(made)
        raise
    return made


def remove_empty(folders):
    for folder in reversed(folders):
        try:
            os.rmdir(extended(folder))  # Windows refuses when anything is in it.
        except OSError:
            pass


def below(top, relative):
    return os.path.join(top, relative) if relative else top


def contents(top):
    """(folders, {file: signature}) relative to top, outer folders first. Raises if anything is unreadable."""
    if is_link(top):
        raise Refused("It is a link, which cannot be copied safely.")
    if not os.path.isdir(top):
        return [], {"": core.signature(top)}
    folders, files = [""], {}
    for folder in folders:
        with os.scandir(below(top, folder)) as it:
            for e in it:
                relative = os.path.join(folder, e.name)
                if e.is_symlink() or e.is_junction():
                    raise Refused(f"It contains a link ({e.name}), which cannot be copied safely.")
                if e.is_dir():
                    folders.append(relative)
                else:
                    files[relative] = core.signature(e.path)
    return folders, files


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
kernel32.SetFileTime.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 3
NO_HANDLE = wintypes.HANDLE(-1).value
GENERIC_WRITE, DELETE, OPEN_EXISTING, FOLDERS_TOO, READ_ONLY = 0x40000000, 0x10000, 3, 0x02000000, 0x1


def windows(success, path):
    if not success:
        code = ctypes.get_last_error()
        raise OSError(0, ctypes.FormatError(code).strip(), path, code)


def in_use(path):
    """Why the file could not be moved right now, or None. Changes nothing."""
    handle = kernel32.CreateFileW(extended(path), DELETE, 0x7, None, OPEN_EXISTING, 0, None)
    try:
        windows(handle != NO_HANDLE, path)
    except OSError as error:
        return reason(error)
    kernel32.CloseHandle(handle)
    return None


def born(path):
    try:
        return os.stat(path).st_birthtime_ns
    except OSError:
        return None


def drive_is_there(path):
    return os.path.exists(os.path.splitdrive(path)[0] + os.sep)


def file_time(nanoseconds):
    value = nanoseconds // 100 + 116444736000000000
    return ctypes.byref(wintypes.FILETIME(value & 0xFFFFFFFF, value >> 32))


def copy_dates(src, dst, flush=False):
    """Creation and change dates. Creation counts: the watcher takes newly created files for downloads."""
    st, attributes = os.stat(src), os.stat(dst).st_file_attributes
    if attributes & READ_ONLY:
        windows(kernel32.SetFileAttributesW(dst, attributes & ~READ_ONLY), dst)
    handle = kernel32.CreateFileW(dst, GENERIC_WRITE, 0x1, None, OPEN_EXISTING, FOLDERS_TOO, None)
    windows(handle != NO_HANDLE, dst)
    try:
        if flush:
            windows(kernel32.FlushFileBuffers(handle), dst)
        windows(kernel32.SetFileTime(handle, file_time(st.st_birthtime_ns), None, file_time(st.st_mtime_ns)), dst)
    finally:
        kernel32.CloseHandle(handle)
        if attributes & READ_ONLY:
            kernel32.SetFileAttributesW(dst, attributes)


def copy_file(src, dst, flush):
    """Copy one file with its internet mark, never onto an existing one. flush: wait until it is on the drive."""
    windows(kernel32.CopyFileW(src, dst, True), src)
    copy_dates(src, dst, flush)


def remove_file(path):
    attributes = os.stat(path).st_file_attributes
    if attributes & READ_ONLY:
        kernel32.SetFileAttributesW(path, attributes & ~READ_ONLY)
    try:
        os.remove(path)
    except OSError:
        kernel32.SetFileAttributesW(path, attributes)
        raise


def remove_folder(path):
    try:
        os.chmod(path, stat.S_IWRITE)
        os.rmdir(path)
    except OSError:
        pass  # Something is still in it.


def discard(copy, folders, files):
    """Remove a copy made here. The originals are untouched at this point."""
    for relative in files:
        try:
            remove_file(below(copy, relative))
        except OSError:
            pass
    for relative in reversed(folders):
        remove_folder(below(copy, relative))


def place(src, dst, is_folder, exact):
    """Rename to dst, or to the next free name. Windows refuses a taken name, so nothing is overwritten."""
    for target in names(dst, is_folder):
        try:
            if os.path.lexists(extended(target)):
                raise FileExistsError(17, "taken", target, 183)
            os.rename(src, extended(target))
            return target
        except FileExistsError:
            if exact:
                raise


def copy_item(src, dst, exact=False, flush=False):
    """Copy a file or folder under a working name first, so a half-finished copy never looks real.
    Returns (final path, folders, files)."""
    src = extended(src)
    folders, files = contents(src)
    working = extended(os.path.join(os.path.dirname(dst), f".organize-copy-{uuid.uuid4().hex[:12]}"))
    try:
        for relative in folders:
            os.mkdir(below(working, relative))
        for relative, before in files.items():
            original, copy = below(src, relative), below(working, relative)
            copy_file(original, copy, flush)
            if not before or core.signature(original) != before or os.stat(copy).st_size != before[0]:
                raise Refused("It changed while it was being copied.")
        for relative in reversed(folders):
            copy_dates(below(src, relative), below(working, relative))
            attributes = os.stat(below(src, relative)).st_file_attributes
            kernel32.SetFileAttributesW(below(working, relative), attributes & 0x7)
        return place(working, dst, bool(folders), exact), folders, files
    except (OSError, Refused):
        discard(working, folders, files)
        raise


def move_item(src, dst, exact=False):
    """Returns (final path, whether the original is completely gone)."""
    is_folder = is_real_folder(src)
    if os.path.normcase(src) == os.path.normcase(dst):
        os.rename(extended(src), extended(dst))  # Only upper and lower case differ.
        return dst, True
    try:
        return place(extended(src), dst, is_folder, exact), True
    except OSError as error:
        if error.winerror != DIFFERENT_DRIVE:
            raise
    final, folders, files = copy_item(src, dst, exact, flush=True)
    removed = 0
    try:
        for relative in files:  # Nothing is removed unless everything can be.
            handle = kernel32.CreateFileW(extended(below(src, relative)), DELETE, 0x7, None, OPEN_EXISTING, 0, None)
            windows(handle != NO_HANDLE, src)
            kernel32.CloseHandle(handle)
        for relative, before in files.items():
            original = extended(below(src, relative))
            try:
                if core.signature(original) != before:
                    raise Refused("It changed while it was being moved.")
                remove_file(original)
                removed += 1
            except (OSError, Refused):
                if not removed and len(files) == 1:
                    raise
    except (OSError, Refused):
        discard(extended(final), folders, files)
        raise
    for relative in reversed(folders):
        remove_folder(extended(below(src, relative)))
    return final, not os.path.lexists(extended(src))


# Operations on many items, and undo


@dataclass
class Step:
    """One operation that can be undone."""
    label: str
    counted: bool
    moved: dict = field(default_factory=dict)  # number: {"src", "dst", "sig", "id", "born"}
    made: list = field(default_factory=list)  # folders created for it
    organized: str | None = None  # the folder that was organized, if this is not an ordinary move
    when: float = 0

    def title(self):
        if not self.counted:
            return self.label
        word = "file" if all(m["sig"] for m in self.moved.values()) else "item"
        return f"{self.label} ({len(self.moved)} {word}{'' if len(self.moved) == 1 else 's'})"


class Operations:
    """Runs one operation at a time. What was moved is written down at once, one line per item,
    so it can be undone even after the program was stopped halfway."""
    REMEMBERED = 50

    def __init__(self, journal_path):
        self.journal = os.path.abspath(journal_path)
        self.lock = threading.RLock()
        self.steps = {}
        self.load()

    def load(self):
        try:
            with open(self.journal, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            return
        for line in lines:
            try:
                item = json.loads(line)
                if "label" in item:
                    self.steps[item["op"]] = Step(str(item["label"]), bool(item["counted"]),
                                                  organized=item.get("organized"), when=float(item.get("when", 0)))
                elif "undone" in item:
                    self.steps[item["op"]].moved.pop(item["undone"], None)
                elif "made" in item:
                    self.steps[item["op"]].made.append(str(item["made"]))
                else:
                    moved = {"src": str(item["src"]), "dst": str(item["dst"]), "sig": item["sig"], "id": item["id"],
                             "born": item.get("born")}
                    self.steps[item["op"]].moved[item["n"]] = moved
            except (ValueError, KeyError, TypeError):
                continue  # Cut off when the program was stopped.
        steps = [(op, s) for op, s in self.steps.items() if s.moved]
        # Ordinary work must not push out the way back to a folder as it was before organizing.
        recent = {op for organized in (True, False)
                  for op, s in [item for item in steps if bool(item[1].organized) == organized][-self.REMEMBERED:]}
        self.steps = {op: s for op, s in steps if op in recent}
        kept = [line for op, step in self.steps.items() for line in self.as_lines(op, step)]
        if kept != lines:
            try:
                with open(self.journal + ".new", "w", encoding="utf-8") as f:
                    f.writelines(line + "\n" for line in kept)
                os.replace(self.journal + ".new", self.journal)
            except OSError:
                pass

    @staticmethod
    def first_line(op, step):
        extra = {"organized": step.organized, "when": step.when} if step.organized else {}
        return {"op": op, "label": step.label, "counted": step.counted, **extra}

    @classmethod
    def as_lines(cls, op, step):
        yield json.dumps(cls.first_line(op, step))
        for folder in step.made:
            yield json.dumps({"op": op, "made": folder})
        for number, moved in step.moved.items():
            yield json.dumps({"op": op, "n": number, **moved})

    def write(self, *items):
        os.makedirs(os.path.dirname(self.journal), exist_ok=True)
        with open(self.journal, "a", encoding="utf-8") as f:
            f.writelines(json.dumps(item) + "\n" for item in items)

    def checked(self, src, dst):
        """Absolute paths of a move that may be made. Raises Refused."""
        wrong = name_problem(os.path.basename(dst)) or problem(src)
        if wrong:
            raise Refused(wrong)
        src, dst = os.path.abspath(src), os.path.abspath(dst)
        place, target = real(src), real(dst)  # Asking Windows is the slowest part of a move.
        if inside(self.journal, place):
            raise Refused("Organize itself keeps its data in it.")
        if place == target:
            raise Refused("It is already there under that name.")
        if is_protected(dst):
            raise Refused("Nothing is moved into program, game or system folders.")
        self.not_into_itself(place, target)
        return src, dst

    @staticmethod
    def not_into_itself(place, target):
        """Both as real() gives them."""
        if inside(target, place) and os.path.normcase(target) != os.path.normcase(place):
            raise Refused("A folder cannot be put into itself.")

    def move(self, moves, label, counted=True):
        with self.lock:
            return self.run(list(moves), label, counted)

    def organize(self, moves, folder):
        """Like move, but put_back() can undo it as a whole at any later time."""
        with self.lock:
            return self.run(list(moves), f"Organize {os.path.basename(folder) or folder}", True, os.path.abspath(folder))

    def run(self, moves, label, counted=True, organized=None):
        result, op = Result(), uuid.uuid4().hex[:12]
        step = Step(label, counted, organized=organized, when=time.time())
        for number, move in enumerate(moves):
            made = []
            try:
                src, dst = self.checked(move.src, move.dst)
                if not step.moved and not step.made:
                    try:
                        self.write(self.first_line(op, step))
                    except OSError:
                        raise Refused("It could not be recorded for undo, so it was not moved.") from None
                made = make_folders(os.path.dirname(dst))
                final, complete = move_item(src, dst)
            except (OSError, Refused) as error:
                remove_empty(made)
                result.failed.append((move.src, reason(error)))
                continue
            result.done.append(Move(move.src, final))
            if not complete:
                result.failed.append((move.src, "It was copied completely, but part of the original could not be "
                                                "removed and is still in the old place."))
            where = extended(final)
            entry = {"src": src, "dst": final, "sig": core.signature(where), "id": core.file_id(where),
                     "born": born(where)}
            step.moved[number] = entry
            step.made += made
            self.steps[op] = step
            try:
                self.write(*({"op": op, "made": folder} for folder in made), {"op": op, "n": number, **entry})
            except OSError:
                result.failed += [(m.src, "Stopped, because moves can no longer be recorded for undo.")
                                  for m in moves[number + 1:]]
                break
        return result

    def move_into(self, paths, folder):
        with self.lock:
            paths, folder = list(paths), os.path.abspath(folder)
            if not os.path.isdir(extended(folder)):
                return Result(failed=[(p, "The target folder is no longer there.") for p in paths])
            staying = [p for p in paths if os.path.normcase(real(os.path.dirname(os.path.abspath(p)))) ==
                       os.path.normcase(real(folder)) and os.path.lexists(extended(p)) and not problem(p)]
            result = self.run([Move(p, os.path.join(folder, os.path.basename(os.path.abspath(p))))
                               for p in paths if p not in staying],
                              f"Move to {os.path.basename(folder) or folder}")
            result.failed += [(p, "It is already in this folder.") for p in staying]
            return result

    def copy_into(self, paths, folder):
        with self.lock:
            result, folder = Result(), os.path.abspath(folder)
            for path in paths:
                try:
                    if not os.path.isdir(extended(folder)):
                        raise Refused("The target folder is no longer there.")
                    if not os.path.lexists(extended(path)):
                        raise Refused(REASONS[2])
                    src = os.path.abspath(path)
                    dst = os.path.join(folder, os.path.basename(src))
                    if name_problem(os.path.basename(dst)):  # A whole drive has no name to copy it under.
                        raise Refused(name_problem(os.path.basename(dst)))
                    self.not_into_itself(real(src), real(dst))
                    result.done.append(Move(path, copy_item(src, dst)[0]))
                except (OSError, Refused) as error:
                    result.failed.append((path, reason(error)))
            return result

    def rename(self, path, new_name):
        if name_problem(new_name):
            return Result(failed=[(path, name_problem(new_name))])
        full = os.path.abspath(path)
        return self.move([Move(path, os.path.join(os.path.dirname(full), new_name))],
                         f'Rename "{os.path.basename(full)}"', counted=False)

    def new_folder(self, parent, name):
        """The new folder is done[0].dst."""
        with self.lock:
            try:
                if name_problem(name):
                    raise Refused(name_problem(name))
                for target in names(os.path.join(os.path.abspath(parent), name), is_folder=True):
                    try:
                        os.mkdir(extended(target))
                        return Result(done=[Move("", target)])
                    except FileExistsError:
                        continue
            except (OSError, Refused) as error:
                return Result(failed=[(os.path.join(parent, name), reason(error))])

    def recycle(self, paths):
        """Recycle Bin only. What Windows would delete for good is refused."""
        with self.lock:
            result = Result()
            for path in paths:
                full = os.path.abspath(path)
                wrong = problem(path) or core.recycle_problem(full)
                if not wrong and inside(self.journal, real(full)):
                    wrong = "Organize itself keeps its data in it."
                if not wrong and os.path.isdir(full) and is_link(full):
                    wrong = "It is a link to another folder, so it is left alone."
                if not wrong and not core.recycle(full):
                    wrong = "Windows did not move it to the Recycle Bin. It may be open in another program."
                if wrong:
                    result.failed.append((path, wrong))
                else:
                    result.done.append(Move(path, ""))
            return result

    def recycle_duplicates(self, groups, paths):
        """Recycle the picked copies, each only while an identical copy that was not picked is there."""
        with self.lock:
            result, picked = Result(), {os.path.normcase(os.path.abspath(p)) for p in paths}
            for path in paths:
                same = os.path.normcase(os.path.abspath(path))
                others = [p for group in groups if same in [os.path.normcase(os.path.abspath(g)) for g in group]
                          for p in group if os.path.normcase(os.path.abspath(p)) not in picked]
                if any(identical(path, p) for p in others):
                    one = self.recycle([path])
                    result.done += one.done
                    result.failed += one.failed
                else:
                    result.failed.append((path, "No identical copy would be left, so it stays."))
            return result

    def undo_label(self):
        steps = list(self.steps.values())
        return steps[-1].title() if steps else None

    def last_organized(self, folder):
        """(number, step) of the last time this folder was organized and not put back, or (None, None)"""
        folder = os.path.normcase(os.path.abspath(folder))
        return next(((op, step) for op, step in reversed(list(self.steps.items()))
                     if step.organized and os.path.normcase(step.organized) == folder), (None, None))

    def organized(self, folder):
        return self.last_organized(folder)[1]

    def put_back(self, folder):
        """Undo the last time this folder was organized, also when other things were done since."""
        with self.lock:
            op, _ = self.last_organized(folder)
            return self.undo(op) if op else Result()

    @staticmethod
    def check_same(moved):
        """Raises Refused unless this is the file that was organized. It may have been edited since."""
        where = extended(moved["dst"])
        if not os.path.lexists(where):
            if not drive_is_there(moved["dst"]):
                raise Refused("The drive is not connected.")
            raise Gone("It was moved, renamed or deleted since, so there is nothing to put back.")
        # Programs such as Word save a new file in place of the old one, and give it the old creation date.
        if moved["id"] != core.file_id(where) and (not moved["born"] or moved["born"] != born(where)):
            raise Gone("A different file has this name now, so it stays.")

    @staticmethod
    def check_unchanged(moved):
        src, dst = moved["src"], moved["dst"]
        where = extended(dst)
        if moved["sig"] != core.signature(where) or moved["id"] != core.file_id(where):
            raise Refused("It has changed since, so it stays where it is.")
        if os.path.lexists(extended(src)) and os.path.normcase(src) != os.path.normcase(dst):
            raise Refused("There is another file in its old place.")

    def undo(self, op=None):
        """Move everything of the last operation back. Files that are in use can be tried again."""
        with self.lock:
            result = Result()
            if not self.steps:
                return result
            op = op or list(self.steps)[-1]
            step = self.steps[op]
            for number, moved in reversed(list(step.moved.items())):
                src, dst = moved["src"], moved["dst"]
                again = False
                made = []
                try:
                    if step.organized:
                        self.check_same(moved)
                    self.checked(dst, src)
                    if not step.organized:
                        self.check_unchanged(moved)
                    made = make_folders(os.path.dirname(src))
                    final, complete = move_item(dst, src, exact=not step.organized)
                    result.done.append(Move(dst, final))
                    if os.path.basename(final) != os.path.basename(src):
                        result.renamed.append(final)
                    if not complete:
                        result.failed.append((dst, "It was copied back completely, but part of it is still here too."))
                except (OSError, Refused) as error:
                    remove_empty(made)
                    result.failed.append((dst, reason(error)))
                    again = not isinstance(error, Gone) if step.organized else getattr(error, "winerror", None) in IN_USE
                if not again:
                    del step.moved[number]
                    try:
                        self.write({"op": op, "undone": number})
                    except OSError:
                        pass  # After a restart it is skipped, because it is no longer there.
            remove_empty(step.made)
            if not step.moved:
                del self.steps[op]
            return result


# Duplicates

CHUNK = 1 << 20


def identical(a, b):
    """Whether two different files have the same content right now."""
    a, b = extended(a), extended(b)
    try:
        if os.path.samefile(a, b) or os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as x, open(b, "rb") as y:
            while True:
                left, right = x.read(CHUNK), y.read(CHUNK)
                if left != right:
                    return False
                if not left:
                    return True
    except OSError:
        return False


def find_duplicates(folders, progress=None, cancelled=None):
    """Groups of byte-identical files, most wasted space first. Nothing is changed.
    Empty, hidden, online-only and protected files are left out. Returns [] when cancelled."""
    progress, cancelled = progress or (lambda text: None), cancelled or (lambda: False)
    progress("Looking for files...")
    found = core.scan([os.path.realpath(f) for f in folders if not is_protected(f)], cancelled)
    protected = {folder: is_protected(folder) for folder in {os.path.dirname(p) for p in found}}
    files = {}
    for path, st in found.items():
        if not protected[os.path.dirname(path)]:
            files[os.path.normcase(path)] = (path, st.st_size)

    def split(groups, key):
        smaller = []
        for group in groups:
            by_key = {}
            for path in group:
                if cancelled():
                    return []
                value = key(path)
                if value is not None:
                    by_key.setdefault(value, []).append(path)
            smaller += [g for g in by_key.values() if len(g) > 1]
        return smaller

    def digest(path, limit=None):
        before, total = core.signature(extended(path)), hashlib.blake2b()
        try:
            with open(extended(path), "rb") as f:
                while data := f.read(min(CHUNK, limit or CHUNK)):
                    total.update(data)
                    if limit:
                        break
                    if cancelled():
                        return None
        except OSError:
            return None
        return total.digest() if before and core.signature(extended(path)) == before else None

    sizes = {path: size for path, size in files.values()}
    groups = split([list(sizes)], sizes.get)
    # Two names of one file on the drive take no extra space.
    seen = set()
    unique = lambda path: None if (i := tuple(core.file_id(extended(path)) or ())) in seen else seen.add(i) or 0
    groups = split(groups, unique)
    groups = split(groups, lambda path: digest(path, 64 * 1024))
    count, number = sum(map(len, groups)), 0

    def whole(path):
        nonlocal number
        number += 1
        progress(f"Comparing {number} of {count}: {os.path.basename(path)}")
        return digest(path)
    groups = split(groups, whole)
    if cancelled():
        return []
    return sorted((sorted(g) for g in groups), key=lambda g: (-sizes[g[0]] * (len(g) - 1), g))
