"""Organizing a folder: which loose files go together, and where. Only plans, touches nothing.

Every file is in one stack at most, and each stack goes to one folder, so what is shown is exactly
what is moved. Whatever is not clearly a personal file stays where it is.
"""
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field

import engine
from core import HIDDEN, IGNORED_NAMES, ONLINE_ONLY, PARTIAL, extended, internet_mark
from engine import KINDS, Move

GROUP = 3  # fewer files do not make a stack of their own
TOGETHER = 3 * 60  # seconds from one download to the next
UNPACKED = 10  # seconds around a program file in which other files may belong to it
CHANGING = 30  # seconds after which a file counts as finished

OFFICE, ARCHIVES = "PDFs and Office files", "Archives"
ENDINGS = {
    "Pictures": KINDS["Images"],
    "Videos": KINDS["Videos"].replace(" ts", ""),  # also the ending of program code
    "Documents": "pdf doc docx docm dot dotx dotm xls xlsx xlsm xlsb xlt xltx ppt pptx pptm pps ppsx pot potx",
    ARCHIVES: "zip rar 7z tar gz tgz bz2 xz zst iso img",
}
PLACE_OF = {"." + ending: place for place, endings in ENDINGS.items() for ending in endings.split()}
TITLES = {"Documents": OFFICE}
PROGRAM_PARTS = {"." + e for e in KINDS["Code"].split()} | {
    ".dll", ".ocx", ".sys", ".so", ".pyd", ".jar", ".lib", ".pak", ".dat", ".bin", ".ini", ".cfg", ".config", ".tex"}
COMPANION = re.compile(r"\.(srt|vtt|ass|ssa|sub|idx|[zr]\d\d|\d{3})$", re.IGNORECASE)


@dataclass
class Stack:
    title: str
    why: str  # together | similar | type
    target: str
    moves: list[Move]
    size: int


@dataclass
class Plan:
    folder: str
    stacks: list[Stack] = field(default_factory=list)
    staying: list[tuple[str, str]] = field(default_factory=list)  # (path, plain-English reason)
    protected: bool = False  # the folder belongs to a program, a game or Windows
    uploads: bool = False  # the files would leave this computer for OneDrive
    changing: bool = False  # some files may be finished or closed in a moment


@dataclass
class File:
    path: str
    name: str
    size: int
    born: float
    place: str | None
    site: str | None = None


def plan(name, places, now=None, apart=()):
    """Stacks for the loose files of places[name]. places: {"Downloads": path, ...}
    apart: paths of files that only happened to arrive together, as the user says."""
    now = now or time.time()
    folder = os.path.abspath(places[name])
    result = Plan(folder, protected=engine.is_protected(folder))
    if result.protected:
        return result
    files, every = loose_files(folder, result, now)
    stacks = []  # (title, why, place, folder name, whether an earlier folder may be used, files)

    def rest():
        used = {f.path for stack in stacks for f in stack[5]} | {path for path, _ in result.staying}
        return [f for f in files if f.path not in used]

    for title, folder_name, reuse, members in arrived_together(files, every, result, apart):
        stacks.append((title, "together", name, folder_name, reuse, members))  # stays in the folder itself
    missing = missing_places(places)
    result.staying += [(f.path, missing[f.place]) for f in rest() if f.place in missing]
    for title, folder_name, reuse, members in similar_names(rest()):
        if most(members):
            stacks.append((title, "similar", most(members), folder_name, reuse, members))
    left = rest()
    for place in ENDINGS:
        members = [f for f in left if f.place == place]
        if members:
            stacks.append((TITLES.get(place, place), "type", place, None, True, members))

    planned, reused = set(), set()
    for title, why, place, folder_name, reuse, members in stacks:
        target = base(name, place, folder, places, bool(folder_name))
        if folder_name:
            target = free_folder(os.path.join(target, folder_name), reuse, planned - reused)
            planned.add(os.path.normcase(target))
            if reuse:
                reused.add(os.path.normcase(target))
        moves = []
        for f in members:
            for dst in engine.names(os.path.join(target, f.name)):
                if os.path.normcase(dst) not in planned and not os.path.lexists(extended(dst)):
                    break
            planned.add(os.path.normcase(dst))
            moves.append(Move(f.path, dst))
        result.stacks.append(Stack(title, why, target, moves, sum(f.size for f in members)))
        result.uploads |= in_onedrive(target) and not in_onedrive(folder)
    result.staying.sort(key=lambda item: item[0].casefold())
    return result


# Which files


def missing_places(places):
    """{place: why nothing can go there}"""
    missing = {}
    for place in ("Pictures", "Videos", "Documents"):
        path = places.get(place)
        if not path or not os.path.isdir(extended(path)):
            missing[place] = f"The {place} folder cannot be found."
        elif engine.is_protected(path):
            missing[place] = f"The {place} folder belongs to a program, so nothing is put there."
    return missing


def loose_files(folder, result, now):
    """(files that may move, every loose file). The reasons of the others are added to result."""
    with os.scandir(extended(folder)) as it:
        entries = sorted(it, key=lambda e: e.name.lower())
    unfinished = any(e.name.lower().endswith(PARTIAL) for e in entries)
    files, every = [], []
    companions = {os.path.splitext(e.name)[0].casefold(): e.name for e in entries if COMPANION.search(e.name)}
    for e in entries:
        name = e.name.lower()
        try:
            st = e.stat(follow_symlinks=False)
            if not e.is_file(follow_symlinks=False) or st.st_file_attributes & HIDDEN:
                continue
        except OSError:
            continue
        if name.startswith((".", "~$")) or name in IGNORED_NAMES:
            continue
        stem, ending = os.path.splitext(name)
        f = File(os.path.join(folder, e.name), e.name, st.st_size, st.st_birthtime, PLACE_OF.get(ending))
        every.append(f)
        if name.endswith(PARTIAL) or unfinished and not st.st_size:
            why, result.changing = "It is still downloading.", True
        elif not f.place:
            why = "Organize does not move this kind of file."
        elif abs(now - max(st.st_mtime, st.st_birthtime)) < CHANGING:
            why, result.changing = "It was changed just now, so it may not be finished.", True
        elif st.st_file_attributes & ONLINE_ONLY:
            why = "It is only online. Moving it could download it."
        elif stem.casefold() in companions:
            why = f"It belongs with {companions[stem.casefold()]}, which stays."
        else:
            why = engine.problem(f.path)
            if not why:
                why = engine.in_use(f.path)
                result.changing |= bool(why)
        if why:
            result.staying.append((f.path, why))
        else:
            files.append(f)
    parts = [f.born for f in every if os.path.splitext(f.name)[1].lower() in PROGRAM_PARTS]
    free = []
    for f in files:
        if any(abs(f.born - part) <= UNPACKED for part in parts):
            result.staying.append((f.path, PROGRAM))
        else:
            free.append(f)
    return free, every


PROGRAM = "It arrived with files that may belong to a program."


# Which files go together


def arrived_together(files, every, result, apart):
    """Downloads that followed each other closely. Files without an internet mark do not count:
    copying from a phone or another computer gives them all the same time."""
    movable, held = {f.path for f in files}, {path for path, why in result.staying if why == PROGRAM}
    groups = []
    for f in sorted(every, key=lambda f: f.born):
        zone, f.site = internet_mark(f.path)
        if not zone:
            continue
        for group in reversed(groups):
            if f.born - group["last"] <= TOGETHER and (not f.site or not group["site"] or f.site == group["site"]):
                break
        else:
            group = {"files": [], "site": None}
            groups.append(group)
        group["files"].append(f)
        group["last"], group["site"] = f.born, group["site"] or f.site
    for group in groups:
        members = [f for f in group["files"] if f.path in movable]
        if any(f.path in held for f in group["files"]):
            result.staying += [(f.path, PROGRAM) for f in members]
            continue
        members = [f for f in members if f.path not in apart]
        if len(members) >= GROUP:
            day = time.localtime(members[0].born)
            shared = {key for key, _ in map(name_key, (f.name for f in members))}
            if len(shared) == 1 and None not in shared:
                words = name_key(members[0].name)[1]
                yield words, words, True, members
            else:
                yield "Arrived together", time.strftime("Arrived %Y-%m-%d", day), False, members


def similar_names(files):
    groups = {}
    for f in files:
        key, words = name_key(f.name)
        if key:
            groups.setdefault(key, []).append((words, f))
    for members in groups.values():
        if len(members) >= GROUP:
            words = members[0][0]
            yield words, words, True, [f for _, f in members]


LETTERS = r"(?:[^\W\d_]|[\u0300-\u036f\u0610-\u061a\u0640\u064b-\u065f\u0670'’])+"
TOKEN = re.compile(rf"{LETTERS}|\d+")
SAME_LETTER = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "\u0640": None, "'": None, "’": None})
COUNTERS = {"v", "ver", "version", "part", "rev", "no", "copy", "نسخه", "الجزء", "جزء"}
COPY_OF = (["copy", "of"], ["نسخه", "من"])
# Names that cameras, phones and programs give to anything.
GENERAL = {
    "img", "image", "images", "photo", "photos", "pic", "picture", "pictures", "screenshot", "screen shot",
    "screenshots", "screen recording", "recording", "whatsapp image", "whatsapp video", "whatsapp", "telegram",
    "img wa", "vid wa", "video", "videos", "vid", "movie", "clip", "dsc", "dscn", "dscf", "pxl", "mvimg", "gopr",
    "snapchat", "instagram", "facebook", "fb img", "received", "download", "downloads", "file", "files", "document",
    "documents", "doc", "docx", "pdf", "scan", "scanned", "scanned document", "camscanner", "untitled", "unnamed",
    "new", "book", "presentation", "workbook", "attachment", "output", "export", "final", "page", "slide",
    "صوره", "صور", "ملف", "ملفات", "مستند", "مستندات", "وثيقه", "لقطه شاشه", "لقطه الشاشه", "فيديو", "تنزيل", "مسح",
    "بدون عنوان", "جديد", "صوره واتساب", "واتساب", "عرض تقديمي", "مرفق",
}


def simple(word):
    """Without what people write differently: capitals, accents and vowel marks, forms of alef."""
    word = word.casefold().translate(SAME_LETTER)
    return "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))


def name_key(name):
    """(what the names of a series share, the same as written here), or (None, None)."""
    stem = unicodedata.normalize("NFC", os.path.splitext(name)[0])
    words = []
    for token in TOKEN.finditer(stem):
        if token.group().isdecimal():
            if words:
                break  # What comes after the number differs from one to the next.
            continue
        if simple(token.group()):
            words.append((simple(token.group()), token))
    for start in COPY_OF:
        if [w for w, _ in words[:2]] == start:
            words = words[2:]
    while words and words[-1][0] in COUNTERS:
        words.pop()
    key = " ".join(w for w, _ in words)
    if len(key) < 3 or key in GENERAL:
        return None, None
    shown = stem[words[0][1].start():words[-1][1].end()].replace("_", " ").replace("\u0640", "")[:60].strip(" .")
    if engine.name_problem(shown) or shown.lower() in engine.PROTECTED:
        return None, None
    return key, shown


# Where they go


def most(members):
    """The place of most of them. Archives have none of their own; a tie goes to Documents."""
    votes = [f.place for f in members if f.place != ARCHIVES]
    if not votes:
        return None
    best = max(map(votes.count, votes))
    winners = {place for place in votes if votes.count(place) == best}
    return winners.pop() if len(winners) == 1 else "Documents"


def base(name, place, folder, places, grouped):
    if place == ARCHIVES:
        return os.path.join(folder, ARCHIVES)
    if place == name:  # What arrived together, and Documents in Documents.
        return folder if grouped else os.path.join(folder, OFFICE)
    return os.path.join(os.path.abspath(places[place]), f"From {name}")


def free_folder(path, reuse, planned):
    for target in engine.names(path, is_folder=True):
        if os.path.normcase(target) not in planned and (
                not os.path.lexists(extended(target)) or reuse and os.path.isdir(extended(target))):
            return target


def in_onedrive(path):
    roots = {os.environ.get(name) for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")} - {None, ""}
    return any(engine.inside(os.path.realpath(path), os.path.realpath(root)) for root in roots)
