import json
import os
import stat
import tempfile
import time
import unittest
from unittest import mock

import core
import engine
from engine import Move, Operations


class Case(unittest.TestCase):
    def setUp(self):
        # The extended form, so that the long paths made here can be removed again.
        self.tmp = tempfile.TemporaryDirectory(dir=engine.extended(os.path.realpath(tempfile.gettempdir())))
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name.removeprefix("\\\\?\\")

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def write(self, *parts, text="x", zone=None, when=None):
        path = self.path(*parts)
        os.makedirs(engine.extended(os.path.dirname(path)), exist_ok=True)
        with open(engine.extended(path), "w", encoding="utf-8") as f:
            f.write(text)
        if zone:
            with open(path + ":Zone.Identifier", "w") as f:
                f.write(f"[ZoneTransfer]\nZoneId={zone}\n")
        if when:
            seconds = time.mktime(when + (12, 0, 0, 0, 0, -1))
            os.utime(path, (seconds, seconds))
        return path

    def tree(self, *parts):
        """Every file below a folder with its text, to show that nothing was lost or changed."""
        top, found = engine.extended(self.path(*parts)), {}
        for folder, _, names in os.walk(top):
            for name in names:
                full = os.path.join(folder, name)
                with open(full, encoding="utf-8") as f:
                    found[os.path.relpath(full, top)] = f.read()
        return found


class Protected(Case):
    def test_program_and_game_folders_and_what_is_in_them(self):
        for path in (r"C:\Windows", r"C:\Windows\System32\a.dll", r"C:\Program Files\App\a.exe",
                     r"D:\SteamLibrary\steamapps\common\Game\mod.pak", r"D:\Games\Skyrim\data.esp",
                     r"C:\ProgramData\x", os.path.expanduser(r"~\AppData\Roaming\x.json"),
                     os.path.expanduser(r"~\.ssh\id"), r"c:\PROGRAM FILES (x86)\a"):
            self.assertTrue(engine.is_protected(path), path)

    def test_ordinary_places_are_not(self):
        for path in (os.path.expanduser(r"~\Downloads\a.zip"), os.path.expanduser("~"), "D:\\",
                     r"D:\Work\flutter-app\windows\main.cpp", r"D:\Games notes\a.txt", self.path("a.txt")):
            self.assertFalse(engine.is_protected(path), path)

    def test_a_game_folder_inside_the_temp_folder_is_still_protected(self):
        self.assertTrue(engine.is_protected(self.path("Games", "a.txt")))


class Kinds(Case):
    def test_kinds(self):
        for name, kind in {"a.JPG": "Images", "a.mkv": "Videos", "a.mp3": "Music", "a.pdf": "Documents",
                           "a.zip": "Archives", "a.msi": "Installers", "a.py": "Code", "a.xyz": "Other",
                           "noextension": "Other", "a.tar.gz": "Archives"}.items():
            self.assertEqual(engine.kind(name), kind, name)


class PlanSort(Case):
    def test_by_type_plans_only_files_directly_in_the_folder_and_touches_nothing(self):
        self.write("a.jpg")
        self.write("صورة.png")
        self.write("sub", "deep.pdf")
        before = self.tree()
        plan = engine.plan_sort(self.root, "type")
        self.assertEqual(sorted(plan, key=lambda m: m.src),
                         [Move(self.path("a.jpg"), self.path("Images", "a.jpg")),
                          Move(self.path("صورة.png"), self.path("Images", "صورة.png"))])
        self.assertEqual(self.tree(), before)
        self.assertNotIn("Images", os.listdir(self.root))

    def test_by_month(self):
        a = self.write("a.txt", when=(2026, 3, 9))
        self.assertEqual(engine.plan_sort(self.root, "month"), [Move(a, self.path("2026-03", "a.txt"))])

    def test_taken_name_is_shown_in_the_plan(self):
        a = self.write("a.jpg")
        self.write("Images", "A.JPG")
        self.assertEqual(engine.plan_sort(self.root, "type"), [Move(a, self.path("Images", "a (2).jpg"))])

    def test_unfinished_hidden_and_system_files_stay(self):
        self.write("a.crdownload")
        self.write("b.iso", text="")
        self.write("b.iso.part")
        self.write("desktop.ini")
        self.write(".hidden.txt")
        self.assertEqual(engine.plan_sort(self.root, "type"), [])

    def test_protected_folder_has_no_plan(self):
        self.write("Games", "a.jpg")
        self.assertEqual(engine.plan_sort(self.path("Games"), "type"), [])

    def test_unknown_way_to_sort_is_an_error(self):
        with self.assertRaises(ValueError):
            engine.plan_sort(self.root, "size")

    def test_file_named_like_the_start_of_an_unfinished_one_is_still_sorted(self):
        a = self.write("a")
        self.write("apple.crdownload")
        self.assertEqual(engine.plan_sort(self.root, "type"), [Move(a, self.path("Other", "a"))])


class Working(Case):
    """Operations in a folder "here", with a folder "usb" that can act as another drive."""

    def setUp(self):
        super().setUp()
        self.journal = self.path("data", "undo.jsonl")
        self.ops = Operations(self.journal)
        os.mkdir(self.path("to"))
        os.mkdir(self.path("usb"))

    def other_drive(self):
        """Make Windows refuse a plain rename to or from "usb", as it does between drives."""
        usb, rename = self.path("usb"), os.rename

        def between(src, dst):
            plain = [p.removeprefix("\\\\?\\") for p in (src, dst)]
            if engine.inside(plain[0], usb) != engine.inside(plain[1], usb):
                raise OSError(0, "not the same drive", src, 17, dst)
            rename(src, dst)
        patch = mock.patch("engine.os.rename", between)
        patch.start()
        self.addCleanup(patch.stop)

    def files(self):
        """Everything except the undo record."""
        return {k: v for k, v in self.tree().items() if not k.startswith("data")}

    def ok(self, result):
        self.assertEqual(result.failed, [])
        return [m.dst for m in result.done]

    def refused(self, result, words, path=None):
        """Nothing done, one reason given."""
        self.assertEqual(result.done, [])
        self.assertEqual(len(result.failed), 1, result.failed)
        self.assertIn(words, result.failed[0][1])
        if path:
            self.assertEqual(result.failed[0][0], path)


class Moving(Working):
    def test_move_into_a_folder(self):
        a = self.write("a.txt", text="hello")
        result = self.ops.move_into([a], self.path("to"))
        self.assertEqual(result.done, [Move(a, self.path("to", "a.txt"))])
        self.assertEqual(self.tree("to"), {"a.txt": "hello"})
        self.assertFalse(os.path.exists(a))

    def test_taken_names_get_numbers_and_nothing_is_overwritten(self):
        self.write("to", "a.txt", text="first")
        sources = [self.write("x", "a.txt", text="second"), self.write("y", "A.txt", text="third")]
        self.ok(self.ops.move_into(sources, self.path("to")))
        self.assertEqual(self.tree("to"), {"a.txt": "first", "a (2).txt": "second", "A (3).txt": "third"})

    def test_name_taken_at_the_last_moment_is_not_overwritten(self):
        a = self.write("a.txt", text="mine")
        rename, calls = os.rename, []

        def late(src, dst):
            if not calls:
                self.write("to", "a.txt", text="someone else")
            calls.append(dst)
            rename(src, dst)
        with mock.patch("engine.os.rename", late):
            self.ok(self.ops.move_into([a], self.path("to")))
        self.assertEqual(self.tree("to"), {"a.txt": "someone else", "a (2).txt": "mine"})

    def test_folder_with_a_taken_name_is_not_merged(self):
        self.write("to", "v1.2", "old.txt", text="old")
        self.write("v1.2", "new.txt", text="new")
        self.ok(self.ops.move_into([self.path("v1.2")], self.path("to")))
        self.assertEqual(self.tree("to"), {"v1.2\\old.txt": "old", "v1.2 (2)\\new.txt": "new"})

    def test_one_failure_does_not_stop_the_rest(self):
        a, b, c = (self.write(n) for n in ("a.txt", "b.txt", "c.txt"))
        gone = self.path("gone.txt")
        with open(b):
            result = self.ops.move_into([a, gone, b, c], self.path("to"))
        self.assertEqual([m.src for m in result.done], [a, c])
        self.assertEqual([p for p, _ in result.failed], [gone, b])
        self.assertIn("no longer there", result.failed[0][1])
        self.assertIn("open in another program", result.failed[1][1])
        self.assertTrue(os.path.exists(b))

    def test_arabic_and_very_long_names(self):
        deep = ["مجلد طويل " * 8 + str(n) for n in range(4)]
        a = self.write(*deep, "ملف " * 50 + ".txt", text="نص")
        self.assertGreater(len(a), 400)
        taken = self.write("to", os.path.basename(a), text="taken")
        self.ok(self.ops.move_into([a], self.path("to")))
        self.assertEqual(sorted(self.tree("to").values()), ["taken", "نص"])
        self.assertTrue(os.path.exists(engine.extended(taken)))
        self.ok(self.ops.undo())
        self.assertTrue(os.path.exists(engine.extended(a)))

    def test_longest_possible_name_is_shortened_to_fit_a_number(self):
        name = "n" * 251 + ".txt"
        a = self.write(name, text="new")
        self.write("to", name, text="old")
        self.ok(self.ops.move_into([a], self.path("to")))
        self.assertEqual(self.tree("to"), {name: "old", "n" * 247 + " (2).txt": "new"})

    def test_folder_into_itself_or_below(self):
        self.write("f", "sub", "a.txt")
        before = self.tree()
        for target in (self.path("f"), self.path("f", "sub"), self.path("F", "SUB")):
            self.refused(self.ops.move_into([self.path("f")], target), "into itself")
            self.refused(self.ops.copy_into([self.path("f")], target), "into itself")
        self.assertEqual(self.tree(), before)

    def test_move_to_where_it_already_is(self):
        self.refused(self.ops.move_into([self.write("a.txt")], self.root), "already in this folder")
        self.assertIsNone(self.ops.undo_label())

    def test_target_folder_missing(self):
        a = self.write("a.txt")
        self.refused(self.ops.move_into([a], self.path("nowhere")), "folder is no longer there")
        self.refused(self.ops.copy_into([a], self.path("nowhere")), "folder is no longer there")

    def test_folder_made_for_a_failed_move_is_removed_again(self):
        a = self.write("a.txt")
        with open(a):
            self.refused(self.ops.move([Move(a, self.path("new", "sub", "a.txt"))], "Sort"), "open in another")
        self.assertFalse(os.path.exists(self.path("new")))

    def test_bad_names_never_reach_windows(self):
        a = self.write("a.txt", text="keep")
        for name in ("", "a:b.txt", "a/b.txt", "..", "a?.txt", "CON", "nul.txt", "a.", "a ", "x" * 256, "a\nb"):
            self.assertEqual(len(self.ops.rename(a, name).failed), 1, name)
            self.assertEqual(len(self.ops.new_folder(self.root, name).failed), 1, name)
        self.refused(self.ops.move([Move(a, self.path("to", "a.txt:hidden"))], "x"), "name")
        self.assertEqual(self.tree(), {"a.txt": "keep"})


class Refusing(Working):
    def test_nothing_in_a_protected_folder_is_moved_renamed_or_recycled(self):
        a = self.write("Games", "Skyrim", "a.txt")
        for path in (a, self.path("Games")):
            with mock.patch("core.recycle", side_effect=AssertionError):
                for result in (self.ops.move_into([path], self.path("to")), self.ops.rename(path, "b"),
                               self.ops.recycle([path]), self.ops.move([Move(path, self.path("to", "b"))], "x")):
                    self.refused(result, "game", path)
        self.assertTrue(os.path.exists(a))

    def test_folder_holding_a_protected_folder(self):
        self.write("stuff", "deep", "SteamLibrary", "a.txt")
        with mock.patch("core.recycle", side_effect=AssertionError):
            self.refused(self.ops.recycle([self.path("stuff")]), "SteamLibrary")
        self.refused(self.ops.move_into([self.path("stuff")], self.path("to")), "SteamLibrary")

    def test_nothing_is_moved_into_a_protected_folder_but_copying_is_allowed(self):
        a = self.write("a.txt")
        os.mkdir(self.path("Games"))
        self.refused(self.ops.move_into([a], self.path("Games")), "game")
        self.ok(self.ops.copy_into([a], self.path("Games")))
        self.assertTrue(os.path.exists(a))

    def test_drives_and_the_users_own_main_folders(self):
        home = os.path.expanduser("~")
        for path in ("C:\\", "C:\\Users", home, *(os.path.join(home, n) for n in ("Downloads", "documents", "Desktop"))):
            if os.path.exists(path):
                self.assertTrue(engine.problem(path), path)

    def test_folder_holding_the_undo_record(self):
        os.makedirs(self.path("data"))
        self.refused(self.ops.move_into([self.path("data")], self.path("to")), "Organize itself")


class BetweenDrives(Working):
    def setUp(self):
        super().setUp()
        self.other_drive()

    def test_file_keeps_its_content_dates_and_internet_mark(self):
        a = self.write("a.zip", text="data", zone=3, when=(2025, 2, 3))
        before = os.stat(a)
        b, = self.ok(self.ops.move_into([a], self.path("usb")))
        after = os.stat(b)
        self.assertTrue(core.from_internet(b))
        self.assertEqual((after.st_mtime_ns, after.st_birthtime_ns), (before.st_mtime_ns, before.st_birthtime_ns))
        self.assertEqual(self.tree("usb"), {"a.zip": "data"})
        self.assertFalse(os.path.exists(a))

    def test_read_only_and_hidden_file(self):
        a = self.write("a.txt")
        core.ctypes.windll.kernel32.SetFileAttributesW(a, 0x1 | 0x2)
        b, = self.ok(self.ops.move_into([a], self.path("usb")))
        self.assertFalse(os.path.exists(a))
        self.assertEqual(os.stat(b).st_file_attributes & 0x3, 0x3)
        os.chmod(b, stat.S_IWRITE)

    def test_folder_with_everything_in_it(self):
        self.write("f", "a.txt", text="1")
        self.write("f", "sub", "ملف.txt", text="2")
        os.makedirs(self.path("f", "empty"))
        self.write("usb", "f", "other.txt", text="other")
        before = self.tree("f")
        self.assertEqual(self.ok(self.ops.move_into([self.path("f")], self.path("usb"))), [self.path("usb", "f (2)")])
        self.assertEqual(self.tree("usb", "f (2)"), before)
        self.assertTrue(os.path.isdir(self.path("usb", "f (2)", "empty")))
        self.assertFalse(os.path.exists(self.path("f")))

    def test_locked_original_leaves_everything_as_it_was(self):
        self.write("f", "a.txt")
        locked = self.write("f", "z.txt")
        before = self.files()
        with open(locked):
            self.refused(self.ops.move_into([self.path("f")], self.path("usb")), "open in another")
        self.assertEqual(self.files(), before)
        self.assertEqual(os.listdir(self.path("usb")), [])

    def test_copy_that_breaks_off_halfway(self):
        for name in ("a.txt", "b.txt", "c.txt"):
            self.write("f", name)
        before, copy = self.files(), engine.copy_file

        def full_disk(src, dst, flush):
            if src.endswith("b.txt"):
                with open(dst, "w") as f:
                    f.write("half")
                raise OSError(0, "disk full", src, 112)
            copy(src, dst, flush)
        with mock.patch("engine.copy_file", full_disk):
            for action in (self.ops.move_into, self.ops.copy_into):
                self.refused(action([self.path("f")], self.path("usb")), "not enough space")
        self.assertEqual(self.files(), before)
        self.assertEqual(os.listdir(self.path("usb")), [])

    def test_original_changed_while_it_was_copied(self):
        a = self.write("a.txt", text="old")
        copy = engine.copy_file

        def edited(src, dst, flush):
            copy(src, dst, flush)
            self.write("a.txt", text="edited meanwhile")
        with mock.patch("engine.copy_file", edited):
            self.refused(self.ops.move_into([a], self.path("usb")), "changed")
        self.assertEqual(self.files(), {"a.txt": "edited meanwhile"})

    def test_original_that_will_not_go_is_reported_and_the_complete_copy_stays(self):
        self.write("f", "a.txt", text="1")
        self.write("f", "b.txt", text="2")
        remove = os.remove

        def stuck(path):
            if path.endswith("f\\b.txt") and "usb" not in path:
                raise PermissionError(13, "denied", path, 5)
            remove(path)
        with mock.patch("engine.os.remove", stuck):
            result = self.ops.move_into([self.path("f")], self.path("usb"))
        self.assertEqual(result.done, [Move(self.path("f"), self.path("usb", "f"))])
        self.assertEqual(result.failed[0][0], self.path("f"))
        self.assertIn("copied completely", result.failed[0][1])
        self.assertEqual(self.tree("usb", "f"), {"a.txt": "1", "b.txt": "2"})
        self.assertEqual(self.tree("f"), {"b.txt": "2"})

    def test_file_added_to_the_original_folder_meanwhile_is_not_lost(self):
        self.write("f", "a.txt")
        copy = engine.copy_file

        def adding(src, dst, flush):
            copy(src, dst, flush)
            self.write("f", "late.txt", text="late")
        with mock.patch("engine.copy_file", adding):
            self.ops.move_into([self.path("f")], self.path("usb"))
        self.assertEqual(self.tree("f"), {"late.txt": "late"})

    def test_folder_with_a_link_in_it_is_refused(self):
        self.write("real", "a.txt")
        os.mkdir(self.path("f"))
        import _winapi
        _winapi.CreateJunction(self.path("real"), self.path("f", "link"))
        self.addCleanup(os.rmdir, self.path("f", "link"))
        self.refused(self.ops.move_into([self.path("f")], self.path("usb")), "link")
        self.assertEqual(self.tree("real"), {"a.txt": "x"})

    def test_undo_brings_it_back(self):
        a = self.write("a.zip", text="data", zone=3)
        self.ok(self.ops.move_into([a], self.path("usb")))
        self.assertEqual(self.ok(self.ops.undo()), [a])
        self.assertTrue(core.from_internet(a))
        self.assertEqual(os.listdir(self.path("usb")), [])


class Copying(Working):
    def test_copy_keeps_the_original_and_the_mark(self):
        a = self.write("a.zip", text="data", zone=3)
        b, = self.ok(self.ops.copy_into([a], self.path("to")))
        self.assertEqual(self.tree(), {"a.zip": "data", "to\\a.zip": "data"})
        self.assertTrue(core.from_internet(b))
        self.assertIsNone(self.ops.undo_label())

    def test_copy_in_the_same_folder(self):
        a = self.write("a.txt")
        self.write("f", "b.txt")
        self.assertEqual(self.ok(self.ops.copy_into([a, self.path("f")], self.root)),
                         [self.path("a (2).txt"), self.path("f (2)")])

    def test_folders_and_missing_files(self):
        self.write("f", "sub", "a.txt")
        result = self.ops.copy_into([self.path("gone"), self.path("f")], self.path("to"))
        self.assertEqual(len(result.failed), 1)
        self.assertEqual(self.tree("to"), {"f\\sub\\a.txt": "x"})


class Renaming(Working):
    def test_rename_and_undo(self):
        a = self.write("a.txt")
        self.assertEqual(self.ok(self.ops.rename(a, "ب.txt")), [self.path("ب.txt")])
        self.assertEqual(self.ops.undo_label(), 'Rename "a.txt"')
        self.assertEqual(self.ok(self.ops.undo()), [a])

    def test_taken_name(self):
        self.write("b.txt", text="b")
        self.ok(self.ops.rename(self.write("a.txt", text="a"), "b.txt"))
        self.assertEqual(self.tree(), {"b.txt": "b", "b (2).txt": "a", "data\\undo.jsonl": mock.ANY})

    def test_only_upper_and_lower_case(self):
        a = self.write("a.txt")
        self.ok(self.ops.rename(a, "A.txt"))
        self.assertIn("A.txt", os.listdir(self.root))
        self.ok(self.ops.undo())
        self.assertIn("a.txt", os.listdir(self.root))

    def test_same_name_does_nothing(self):
        self.refused(self.ops.rename(self.write("a.txt"), "a.txt"), "already")

    def test_new_folder(self):
        self.assertEqual(self.ops.new_folder(self.root, "جديد").done, [Move("", self.path("جديد"))])
        self.assertEqual(self.ok(self.ops.new_folder(self.root, "جديد")), [self.path("جديد (2)")])


class Undoing(Working):
    def sorted(self, *names):
        for name in names:
            self.write(name, text=name)
        self.ok(self.ops.move(engine.plan_sort(self.root, "type"), "Sort Downloads"))

    def test_sort_and_undo_leave_the_folder_as_it_was(self):
        self.sorted("a.jpg", "b.pdf", "c.jpg")
        self.assertEqual(self.ops.undo_label(), "Sort Downloads (3 files)")
        self.assertIn("Images\\a.jpg", self.files())
        self.ok(self.ops.undo())
        self.assertEqual(self.files(), {n: n for n in ("a.jpg", "b.pdf", "c.jpg")})
        self.assertFalse(os.path.exists(self.path("Images")))
        self.assertIsNone(self.ops.undo_label())

    def test_survives_restart_and_a_half_written_record(self):
        self.sorted("a.jpg", "b.pdf")
        with open(self.journal, "a", encoding="utf-8") as f:
            f.write('{"op": "half')
        self.ops = Operations(self.journal)
        self.assertEqual(self.ops.undo_label(), "Sort Downloads (2 files)")
        self.write("c.txt")
        self.ok(self.ops.rename(self.path("c.txt"), "d.txt"))
        self.ops = Operations(self.journal)
        self.assertEqual(self.ops.undo_label(), 'Rename "c.txt"')
        self.ok(self.ops.undo())
        self.ops = Operations(self.journal)
        self.ok(self.ops.undo())
        self.assertEqual(sorted(self.files()), ["a.jpg", "b.pdf", "c.txt"])
        self.assertIsNone(Operations(self.journal).undo_label())

    def test_unreadable_record_does_not_stop_the_program(self):
        for text in ("not json\n[1]\n{}\n", "\0" * 50):
            self.write("data", "undo.jsonl", text=text)
            self.assertIsNone(Operations(self.journal).undo_label())

    def test_changed_and_vanished_files_are_skipped_with_a_reason(self):
        self.sorted("a.jpg", "b.pdf", "c.zip")
        self.write("Images", "a.jpg", text="edited since")
        os.remove(self.path("Documents", "b.pdf"))
        result = self.ops.undo()
        self.assertEqual(self.ok(engine.Result(result.done)), [self.path("c.zip")])
        reasons = dict(result.failed)
        self.assertIn("changed", reasons[self.path("Images", "a.jpg")])
        self.assertIn("no longer there", reasons[self.path("Documents", "b.pdf")])
        self.assertEqual(self.files(), {"Images\\a.jpg": "edited since", "c.zip": "c.zip"})
        self.assertIsNone(self.ops.undo_label())

    def test_undo_never_overwrites(self):
        self.sorted("a.jpg")
        self.write("a.jpg", text="new one")
        self.refused(self.ops.undo(), "another file")
        self.assertEqual(self.files(), {"a.jpg": "new one", "Images\\a.jpg": "a.jpg"})

    def test_a_different_file_under_the_same_name_is_not_moved(self):
        self.sorted("a.jpg")
        moved = self.path("Images", "a.jpg")
        st = os.stat(moved)
        os.rename(moved, self.path("Images", "elsewhere.jpg"))
        self.write("Images", "a.jpg", text="A.JPG")
        os.utime(moved, ns=(st.st_mtime_ns, st.st_mtime_ns))
        self.refused(self.ops.undo(), "changed")

    def test_locked_file_can_be_undone_later(self):
        self.sorted("a.jpg", "b.pdf")
        with open(self.path("Images", "a.jpg")):
            result = self.ops.undo()
        self.assertEqual(len(result.done), 1)
        self.assertIn("open in another", result.failed[0][1])
        self.ops = Operations(self.journal)
        self.assertEqual(self.ops.undo_label(), "Sort Downloads (1 file)")
        self.assertEqual(self.ok(self.ops.undo()), [self.path("a.jpg")])

    def test_original_folder_is_made_again(self):
        a = self.write("old", "a.txt")
        self.ok(self.ops.move_into([a], self.path("to")))
        os.rmdir(self.path("old"))
        self.assertEqual(self.ok(self.ops.undo()), [a])

    def test_folder_made_by_sorting_stays_when_something_else_is_in_it(self):
        self.sorted("a.jpg")
        self.write("Images", "mine.jpg", text="mine")
        self.ok(self.ops.undo())
        self.assertEqual(self.files(), {"a.jpg": "a.jpg", "Images\\mine.jpg": "mine"})

    def test_moved_folder_comes_back_with_what_was_added_to_it(self):
        self.write("f", "a.txt")
        self.ok(self.ops.move_into([self.path("f")], self.path("to")))
        self.assertEqual(self.ops.undo_label(), "Move to to (1 item)")
        self.write("to", "f", "b.txt")
        self.ok(self.ops.undo())
        self.assertEqual(self.tree("f"), {"a.txt": "x", "b.txt": "x"})

    def test_nothing_is_moved_when_undo_cannot_be_recorded(self):
        a = self.write("a.txt")
        self.write("blocked")
        ops = Operations(self.path("blocked", "undo.jsonl"))
        self.refused(ops.move_into([a], self.path("to")), "undo")
        self.assertTrue(os.path.exists(a))

    def test_nothing_to_undo(self):
        result = self.ops.undo()
        self.assertEqual((result.done, result.failed), ([], []))

    def test_large_sort_is_quick_and_its_record_stays_small(self):
        for n in range(1500):
            self.write(f"{n}.txt")
        started = time.monotonic()
        self.ok(self.ops.move(engine.plan_sort(self.root, "type"), "Sort"))
        self.ok(self.ops.undo())
        self.assertLess(time.monotonic() - started, 15)
        Operations(self.journal)
        self.assertLess(os.path.getsize(self.journal), 1000)


class PuttingBack(Working):
    """Organizing is undone as a whole, whatever happened in between."""

    def organize(self, *names, folder="here"):
        moves = [Move(self.write(folder, name, text=name), self.path("to", "From here", name)) for name in names]
        self.ok(self.ops.organize(moves, self.path(folder)))

    def moved(self, name):
        return self.path("to", "From here", name)

    def put_back(self):
        return self.ops.put_back(self.path("here"))

    def test_everything_comes_back_after_a_restart_and_other_work(self):
        self.organize("a.jpg", "b.pdf")
        self.write("c.txt")
        self.ok(self.ops.rename(self.path("c.txt"), "d.txt"))
        self.ops = Operations(self.journal)
        last = self.ops.organized(self.path("here"))
        self.assertEqual([os.path.basename(m["dst"]) for m in last.moved.values()], ["a.jpg", "b.pdf"])
        self.assertAlmostEqual(last.when, time.time(), delta=60)
        self.ok(self.put_back())
        self.assertEqual(self.files(), {"here\\a.jpg": "a.jpg", "here\\b.pdf": "b.pdf", "d.txt": "x"})
        self.assertFalse(os.path.exists(self.path("to", "From here")))
        self.assertIsNone(self.ops.organized(self.path("here")))
        self.assertEqual(self.ops.undo_label(), 'Rename "c.txt"')

    def test_each_folder_has_its_own_and_the_latest_comes_first(self):
        self.organize("a.jpg")
        self.organize("b.jpg")
        self.organize("other.jpg", folder="there")
        self.ok(self.put_back())
        self.assertEqual(sorted(self.tree("here")), ["b.jpg"])
        self.ok(self.ops.put_back(self.path("HERE")))
        self.assertEqual(sorted(self.tree("here")), ["a.jpg", "b.jpg"])
        self.assertEqual(sorted(self.tree("there")), [])
        result = self.put_back()
        self.assertEqual((result.done, result.failed), ([], []))

    def test_is_not_forgotten_after_many_other_operations(self):
        self.organize("a.jpg")
        self.write("c0.txt")
        for i in range(Operations.REMEMBERED + 5):
            self.ok(self.ops.rename(self.path(f"c{i}.txt"), f"c{i + 1}.txt"))
        self.ops = Operations(self.journal)
        self.ok(self.put_back())
        self.assertEqual(sorted(self.tree("here")), ["a.jpg"])

    def test_edited_file_comes_back_as_it_is_now(self):
        self.organize("a.docx")
        with open(self.moved("a.docx"), "w") as f:
            f.write("edited")
        self.ok(self.put_back())
        self.assertEqual(self.tree("here"), {"a.docx": "edited"})

    def test_file_saved_the_way_word_does_it_comes_back(self):
        self.organize("a.docx")
        new = self.write("to", "From here", "~new.tmp", text="saved by Word")
        before = core.file_id(self.moved("a.docx"))
        engine.windows(engine.kernel32.ReplaceFileW(self.moved("a.docx"), new, None, 0, None, None), new)
        self.assertNotEqual(core.file_id(self.moved("a.docx")), before)
        self.ok(self.put_back())
        self.assertEqual(self.tree("here"), {"a.docx": "saved by Word"})

    def test_undo_does_the_same(self):
        self.organize("a.docx")
        self.write("to", "From here", "a.docx", text="edited")
        self.ok(self.ops.undo())
        self.assertEqual(self.tree("here"), {"a.docx": "edited"})

    def test_taken_name_gets_a_number(self):
        self.organize("a.jpg")
        self.write("here", "a.jpg", text="new one")
        self.assertEqual(self.ok(self.put_back()), [self.path("here", "a (2).jpg")])
        self.assertEqual(self.tree("here"), {"a.jpg": "new one", "a (2).jpg": "a.jpg"})

    def test_another_file_under_that_name_and_files_moved_since_stay(self):
        self.organize("a.jpg", "b.jpg", "c.jpg")
        os.rename(self.moved("a.jpg"), self.path("to", "a.jpg"))
        os.rename(self.moved("b.jpg"), self.path("to", "b.jpg"))
        other = self.write("to", "From here", "b.jpg", text="other")
        handle = engine.kernel32.CreateFileW(other, engine.GENERIC_WRITE, 7, None, engine.OPEN_EXISTING, 0, None)
        engine.kernel32.SetFileTime(handle, engine.file_time(10**18), None, None)
        engine.kernel32.CloseHandle(handle)
        result = self.put_back()
        self.assertEqual([m.dst for m in result.done], [self.path("here", "c.jpg")])
        reasons = dict(result.failed)
        self.assertIn("moved, renamed or deleted", reasons[self.moved("a.jpg")])
        self.assertIn("different file", reasons[other])
        self.assertIsNone(self.ops.organized(self.path("here")))

    def test_file_in_use_or_on_a_missing_drive_can_be_put_back_later(self):
        self.organize("a.jpg", "b.jpg")
        with open(self.moved("a.jpg")):
            self.assertEqual(len(self.put_back().done), 1)
        with mock.patch("engine.drive_is_there", return_value=False), \
                mock.patch("engine.os.path.lexists", return_value=False):
            self.refused(self.put_back(), "not connected")
        self.ops = Operations(self.journal)
        self.ok(self.put_back())
        self.assertEqual(sorted(self.tree("here")), ["a.jpg", "b.jpg"])

    def test_any_passing_problem_leaves_the_way_back_open(self):
        self.organize("a.jpg")
        for code, words in ((112, "not enough space"), (21, "not connected"), (5, "denied")):
            with mock.patch("engine.move_item", side_effect=OSError(0, "no", "a.jpg", code)):
                self.refused(self.put_back(), words)
        with mock.patch("engine.make_folders", side_effect=engine.Refused("The drive is not connected.")):
            self.refused(self.put_back(), "not connected")
        self.ops = Operations(self.journal)
        self.ok(self.put_back())
        self.assertEqual(sorted(self.tree("here")), ["a.jpg"])

    def test_between_drives(self):
        self.other_drive()
        moves = [Move(self.write("here", "a.mp4", zone=3), self.path("usb", "From here", "a.mp4"))]
        self.ok(self.ops.organize(moves, self.path("here")))
        self.assertEqual(sorted(self.tree("here")), [])
        self.ok(self.put_back())
        self.assertEqual(sorted(self.tree("here")), ["a.mp4"])
        self.assertTrue(core.from_internet(self.path("here", "a.mp4")))

    def test_what_was_recorded_by_the_version_before_still_works(self):
        a = self.write("a.txt")
        self.ok(self.ops.move_into([a], self.path("to")))
        with open(self.journal, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f]
        for line in lines:
            for name in ("organized", "when", "born"):
                line.pop(name, None)
        self.write("data", "undo.jsonl", text="".join(json.dumps(line) + "\n" for line in lines))
        self.ops = Operations(self.journal)
        self.assertEqual(self.ok(self.ops.undo()), [a])


class Recycling(Working):
    def setUp(self):
        super().setUp()
        self.recycled = []
        patch = mock.patch("core.recycle", lambda p: self.recycled.append(p) or os.remove(p) or True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_recycle(self):
        a = self.write("a.txt")
        self.assertEqual(self.ops.recycle([a, self.path("gone")]).done, [Move(a, "")])
        self.assertEqual(self.recycled, [a])

    def test_file_that_windows_would_delete_for_good_is_refused(self):
        a = self.write("a.txt")
        with mock.patch("core.recycle_problem", lambda p: "No Recycle Bin."):
            self.refused(self.ops.recycle([a]), "No Recycle Bin", a)
        self.assertEqual(self.recycled, [])

    def test_open_file(self):
        a = self.write("a.txt")
        with mock.patch("core.recycle", lambda p: False):
            self.refused(self.ops.recycle([a]), "did not")

    def test_duplicates_leave_one_copy(self):
        a, b, c = (self.write(n, text="same") for n in "abc")
        self.assertEqual([m.src for m in self.ops.recycle_duplicates([[a, b, c]], [a, b]).done], [a, b])
        self.assertTrue(os.path.exists(c))

    def test_duplicates_are_checked_again_just_before(self):
        a, b = self.write("a", text="same"), self.write("b", text="same")
        both = self.ops.recycle_duplicates([[a, b]], [a, b])
        self.assertEqual((len(both.done), len(both.failed)), (0, 2))
        self.write("b", text="SAME")
        self.refused(self.ops.recycle_duplicates([[a, b]], [a]), "identical")
        os.remove(b)
        self.refused(self.ops.recycle_duplicates([[a, b]], [a]), "identical")
        self.refused(self.ops.recycle_duplicates([], [a]), "identical")
        self.assertEqual(self.recycled, [])


class Duplicates(Case):
    def find(self, *folders, **options):
        return engine.find_duplicates(list(folders) or [self.root], **options)

    def test_only_identical_files_are_grouped(self):
        big = "x" * 200_000
        a, b = self.write("a.bin", text=big + "1"), self.write("sub", "b.bin", text=big + "1")
        self.write("c.bin", text=big + "2")
        self.write("d.bin", text="2" + big)
        self.write("e.txt", text="alone")
        for name in ("empty1", "empty2"):
            self.write(name, text="")
        self.assertEqual(self.find(), [[a, b]])

    def test_overlapping_folders_and_hard_links_are_not_duplicates(self):
        self.write("sub", "a.txt")
        os.link(self.path("sub", "a.txt"), self.path("same.txt"))
        self.assertEqual(self.find(self.root, self.path("sub"), self.path("SUB")), [])

    def test_protected_folders_are_left_out(self):
        for parts in (("a",), ("Games", "b"), ("Games", "c")):
            self.write(*parts)
        self.assertEqual(self.find(), [])
        self.assertEqual(self.find(self.path("Games")), [])

    def test_biggest_waste_first(self):
        for name in ("s1", "s2"):
            self.write(name, text="ab")
        for name in ("b1", "b2"):
            self.write(name, text="abcdef")
        self.assertEqual([os.path.basename(g[0]) for g in self.find()], ["b1", "s1"])

    def test_cancel_and_progress(self):
        for n in range(4):
            self.write(f"{n}", text="same")
        seen = []
        self.assertEqual(len(self.find(progress=seen.append, cancelled=lambda: False)), 1)
        self.assertTrue(seen and all(isinstance(s, str) for s in seen))
        self.assertEqual(self.find(cancelled=lambda: True), [])
        answers = iter([False] * 3)
        self.assertEqual(self.find(cancelled=lambda: next(answers, True)), [])


if __name__ == "__main__":
    unittest.main()
