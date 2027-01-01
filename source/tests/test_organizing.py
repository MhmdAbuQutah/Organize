"""The stacks: which files go together and where, before anything moves."""
import os
import time
from unittest import mock

import engine
import organizing
from organizing import ARCHIVES, OFFICE
from test_engine import Case

NOW = time.mktime((2027, 1, 1, 12, 0, 0, 0, 0, -1))
HOUR, DAY = 3600, 86400


class Stacks(Case):
    """Downloads, Desktop, Documents, Pictures and Videos inside a temporary folder."""

    def setUp(self):
        super().setUp()
        self.places = {name: self.path(name) for name in ("Downloads", "Desktop", "Documents", "Pictures", "Videos")}
        for folder in self.places.values():
            os.mkdir(folder)
        self.hours = 0

    def add(self, name, born=None, site=None, zone=None, text="x", where="Downloads"):
        """A loose file. Without born, it arrived hours away from every other file."""
        path = self.write(where, name, text=text)
        if zone or site:
            with open(path + ":Zone.Identifier", "w") as f:
                f.write(f"[ZoneTransfer]\nZoneId={zone or 3}\n" + (f"ReferrerUrl={site}\n" if site else ""))
        self.hours += 1
        self.date(path, NOW - DAY * 30 - self.hours * HOUR if born is None else born)
        return path

    def date(self, path, seconds):
        handle = engine.kernel32.CreateFileW(path, engine.GENERIC_WRITE, 7, None, engine.OPEN_EXISTING, 0, None)
        when = engine.file_time(int(seconds * 10**9))
        engine.windows(engine.kernel32.SetFileTime(handle, when, None, when), path)
        engine.kernel32.CloseHandle(handle)

    def plan(self, name="Downloads"):
        return organizing.plan(name, self.places, now=NOW)

    def where(self, plan=None):
        """{file name: folder it goes to, seen from the temporary folder}"""
        plan = plan or self.plan()
        found = {}
        for stack in plan.stacks:
            for move in stack.moves:
                self.assertEqual(os.path.dirname(move.dst), stack.target)
                found[os.path.basename(move.src)] = os.path.relpath(stack.target, self.root)
        return found

    def why(self, name, plan=None):
        """Why this file stays."""
        reasons = {os.path.basename(p): reason for p, reason in (plan or self.plan()).staying}
        self.assertIn(name, reasons)
        return reasons[name]


class ByType(Stacks):
    def test_each_kind_goes_to_its_own_place_and_nothing_is_touched(self):
        for name in ("a.JPG", "b.mp4", "c.pdf", "d.docx", "e.xlsx", "f.pptx", "g.zip"):
            self.add(name)
        before = self.tree()
        self.assertEqual(self.where(), {
            "a.JPG": "Pictures\\From Downloads", "b.mp4": "Videos\\From Downloads",
            **dict.fromkeys(("c.pdf", "d.docx", "e.xlsx", "f.pptx"), "Documents\\From Downloads"),
            "g.zip": "Downloads\\Archives"})
        self.assertEqual(self.tree(), before)
        self.assertFalse(os.path.exists(self.path("Pictures", "From Downloads")))

    def test_each_file_is_in_one_stack_with_one_folder(self):
        for name in ("a.jpg", "b.jpg", "c.pdf", "d.docx"):
            self.add(name)
        self.assertEqual([(s.title, s.why, len(s.moves)) for s in self.plan().stacks],
                         [("Pictures", "type", 2), (OFFICE, "type", 2)])

    def test_desktop_and_documents(self):
        for where in ("Desktop", "Documents"):
            for name in ("a.jpg", "b.pdf", "c.zip"):
                self.add(name, where=where)
        self.assertEqual(self.where(self.plan("Desktop")), {
            "a.jpg": "Pictures\\From Desktop", "b.pdf": "Documents\\From Desktop", "c.zip": "Desktop\\" + ARCHIVES})
        self.assertEqual(self.where(self.plan("Documents")), {
            "a.jpg": "Pictures\\From Documents", "b.pdf": "Documents\\" + OFFICE, "c.zip": "Documents\\" + ARCHIVES})

    def test_anything_else_and_subfolders_stay(self):
        names = ("setup.exe", "shortcut.lnk", "song.mp3", "notes.txt", "main.ts", "data.xyz", "no ending")
        for name in names:
            self.add(name)
        self.write("Downloads", "Trip", "a.jpg")
        plan = self.plan()
        self.assertEqual(plan.stacks, [])
        self.assertEqual(sorted(os.path.basename(p) for p, _ in plan.staying), sorted(names))

    def test_unfinished_changing_empty_and_hidden_files_stay(self):
        self.add("film.mp4.crdownload")
        self.add("film.mp4", text="")
        self.add("just now.pdf", born=NOW - 5)
        self.add("this moment.pdf", born=NOW + 0.5)
        self.add("~$open.docx")
        engine.kernel32.SetFileAttributesW(self.add("hidden.jpg"), 2)
        plan = self.plan()
        self.assertEqual(plan.stacks, [])
        self.assertIn("download", self.why("film.mp4.crdownload", plan))
        self.assertIn("just", self.why("just now.pdf", plan))
        self.assertTrue(plan.changing)

    def test_date_far_in_the_future_does_not_hold_a_file_back(self):
        self.add("a.pdf", born=NOW + DAY * 900)
        self.assertIn("a.pdf", self.where())

    def test_file_open_in_a_program_stays_and_is_named(self):
        path = self.add("open.docx")
        with open(path):
            plan = self.plan()
        self.assertIn("open in another program", self.why("open.docx", plan))
        self.assertTrue(plan.changing)
        self.assertIn("open.docx", self.where())

    def test_file_that_is_only_online_stays(self):
        self.add("cloud.jpg")
        with mock.patch("organizing.ONLINE_ONLY", 0xFFFFFFFF):
            self.assertIn("online", self.why("cloud.jpg"))

    def test_taken_name_gets_a_number_in_the_plan(self):
        self.add("a.jpg")
        self.write("Pictures", "From Downloads", "A.jpg")
        self.assertEqual(os.path.basename(self.plan().stacks[0].moves[0].dst), "a (2).jpg")

    def test_missing_destination_leaves_the_files(self):
        self.add("a.jpg")
        self.add("b.pdf")
        del self.places["Pictures"]
        plan = self.plan()
        self.assertEqual(list(self.where(plan)), ["b.pdf"])
        self.assertIn("Pictures", self.why("a.jpg", plan))

    def test_folder_of_a_program_is_left_alone(self):
        self.places["Downloads"] = self.path("steamapps")
        self.write("steamapps", "a.jpg")
        plan = self.plan()
        self.assertEqual((plan.stacks, plan.protected), ([], True))

    def test_says_when_files_would_go_to_onedrive(self):
        self.add("a.jpg")
        self.assertFalse(self.plan().uploads)
        with mock.patch.dict(os.environ, {"OneDrive": self.places["Pictures"]}):
            self.assertTrue(self.plan().uploads)
            self.add("b.pdf", where="Desktop")
            self.assertFalse(self.plan("Desktop").uploads)


class Together(Stacks):
    def test_different_types_that_arrived_together_share_one_folder(self):
        for i, name in enumerate(("slides.pptx", "photo.jpg", "extra.zip", "reading.pdf")):
            self.add(name, born=NOW - DAY + i * 20, zone=3)
        self.add("other.pdf", zone=3)
        where = self.where()
        self.assertEqual(where.pop("other.pdf"), "Documents\\From Downloads")
        self.assertEqual(set(where.values()), {"Downloads\\Arrived 2026-12-31"})

    def test_stays_in_the_organized_folder_whatever_the_types(self):
        for names in (("a.jpg", "b.png", "c.jpg"), ("d.zip", "e.rar", "f.7z"), ("g.jpg", "h.mp4", "i.pdf")):
            with self.subTest(names=names):
                for i, name in enumerate(names):
                    self.add(name, born=NOW - DAY + i, zone=3)
                where = self.where()
                self.assertEqual({where[n] for n in names}, {"Downloads\\Arrived 2026-12-31"})
                for name in names:
                    os.remove(self.path("Downloads", name))

    def test_on_the_desktop_and_in_documents_too(self):
        for where in ("Desktop", "Documents"):
            for i, name in enumerate(("a.jpg", "b.pdf", "c.zip")):
                self.add(name, born=NOW - DAY + i, zone=3, where=where)
            self.assertEqual(set(self.where(self.plan(where)).values()), {where + "\\Arrived 2026-12-31"})

    def test_does_not_need_the_other_folders(self):
        for i, name in enumerate(("a.jpg", "b.pdf", "c.mp4")):
            self.add(name, born=NOW - DAY + i, zone=3)
        self.add("alone.jpg")
        del self.places["Pictures"]
        plan = self.plan()
        self.assertEqual(sorted(self.where(plan)), ["a.jpg", "b.pdf", "c.mp4"])
        self.assertIn("Pictures", self.why("alone.jpg", plan))

    def test_is_not_uploaded_to_onedrive(self):
        for i, name in enumerate(("a.jpg", "b.jpg", "c.jpg")):
            self.add(name, born=NOW - DAY + i, zone=3)
        with mock.patch.dict(os.environ, {"OneDrive": self.places["Pictures"]}):
            self.assertFalse(self.plan().uploads)

    def test_up_to_three_minutes_from_one_download_to_the_next(self):
        for i, name in enumerate(("a.jpg", "b.pdf", "c.zip")):
            self.add(name, born=NOW - DAY + i * 179, zone=3)
        for i, name in enumerate(("d.jpg", "e.pdf", "f.zip")):
            self.add(name, born=NOW - DAY * 3 + i * 182, zone=3)
        self.assertEqual([(s.why, len(s.moves)) for s in self.plan().stacks],
                         [("together", 3), ("type", 1), ("type", 1), ("type", 1)])

    def test_files_the_user_wants_apart_are_sorted_like_all_others(self):
        for i, name in enumerate(("Math 1.pdf", "a.jpg", "b.zip")):
            self.add(name, born=NOW - DAY + i, zone=3)
        for i, name in enumerate(("x.jpg", "y.pdf", "z.mp4")):
            self.add(name, born=NOW - DAY * 2 + i, zone=3)
        self.add("Math 2.pdf")
        self.add("Math 3.pdf")
        apart = {self.path("Downloads", n) for n in ("Math 1.pdf", "a.jpg", "b.zip")}
        where = self.where(organizing.plan("Downloads", self.places, now=NOW, apart=apart))
        self.assertEqual(where, {
            **dict.fromkeys(("Math 1.pdf", "Math 2.pdf", "Math 3.pdf"), "Documents\\From Downloads\\Math"),
            "a.jpg": "Pictures\\From Downloads", "b.zip": "Downloads\\Archives",
            **dict.fromkeys(("x.jpg", "y.pdf", "z.mp4"), "Downloads\\Arrived 2026-12-30")})

    def test_wanting_files_apart_does_not_take_them_away_from_a_program(self):
        for i, name in enumerate(("page.html", "a.png", "b.png", "c.png")):
            self.add(name, born=NOW - DAY + i * 8, zone=3)
        apart = {self.path("Downloads", n) for n in ("a.png", "b.png", "c.png")}
        self.assertEqual(organizing.plan("Downloads", self.places, now=NOW, apart=apart).stacks, [])

    def test_two_files_are_not_enough(self):
        for i, name in enumerate(("a.jpg", "b.pdf")):
            self.add(name, born=NOW - DAY + i, zone=3)
        self.assertEqual(self.where(), {"a.jpg": "Pictures\\From Downloads", "b.pdf": "Documents\\From Downloads"})

    def test_copied_files_have_the_same_time_but_did_not_arrive_together(self):
        for i, name in enumerate(("a.jpg", "b.pdf", "c.mp4")):
            self.add(name, born=NOW - DAY + i)
        self.assertEqual({s.why for s in self.plan().stacks}, {"type"})

    def test_different_websites_at_the_same_time_are_kept_apart(self):
        for i, letter in enumerate("abc"):
            self.add(f"{letter}1.pdf", born=NOW - DAY + i, site="https://school.example/x")
            self.add(f"{letter}2.jpg", born=NOW - DAY + i, site="https://photos.example/y")
        stacks = self.plan().stacks
        self.assertEqual([len(s.moves) for s in stacks], [3, 3])
        self.assertEqual(len({s.target for s in stacks}), 2)

    def test_two_groups_on_one_day_do_not_mix_also_not_with_an_earlier_one(self):
        self.write("Downloads", "Arrived 2026-12-31", "old.pdf")
        for start in (0, 5 * HOUR):
            for i in range(3):
                self.add(f"{'abcdef'[i + bool(start) * 3]}.pdf", born=NOW - DAY - 6 * HOUR + start + i, zone=3)
        self.assertEqual(sorted(os.path.basename(s.target) for s in self.plan().stacks),
                         ["Arrived 2026-12-31 (2)", "Arrived 2026-12-31 (3)"])

    def test_installer_in_between_stays_and_the_rest_goes(self):
        for i, name in enumerate(("a.jpg", "setup.exe", "b.pdf", "c.pdf")):
            self.add(name, born=NOW - DAY + i, zone=3)
        plan = self.plan()
        self.assertEqual(sorted(self.where(plan)), ["a.jpg", "b.pdf", "c.pdf"])
        self.why("setup.exe", plan)


class ProgramParts(Stacks):
    def test_files_unpacked_with_a_program_stay_with_it(self):
        for i, name in enumerate(("tool.exe", "tool.dll", "logo.png", "manual.pdf")):
            self.add(name, born=NOW - DAY + i)
        self.add("mine.png")
        plan = self.plan()
        self.assertEqual(list(self.where(plan)), ["mine.png"])
        self.assertIn("program", self.why("logo.png", plan))

    def test_whole_group_stays_when_part_of_it_belongs_to_a_program(self):
        for i, name in enumerate(("page.html", "a.png", "b.png", "c.png")):
            self.add(name, born=NOW - DAY + i * 8, zone=3)
        self.assertEqual(self.plan().stacks, [])

    def test_film_with_subtitles_and_archive_in_pieces_are_not_separated(self):
        for name in ("Film.mp4", "film.srt", "big.zip", "big.z01", "other.mp4"):
            self.add(name)
        plan = self.plan()
        self.assertEqual(list(self.where(plan)), ["other.mp4"])
        self.assertIn("film.srt", self.why("Film.mp4", plan))


class SimilarNames(Stacks):
    def group(self, *names):
        """Folder names of the stacks these files make because of their names."""
        for name in names:
            self.add(name)
        return sorted(os.path.basename(s.target) for s in self.plan().stacks if s.why == "similar")

    def test_same_words_before_a_number(self):
        self.assertEqual(self.group("Physics Lecture 1.pdf", "physics_lecture-02 waves.pdf", "Physics Lecture 10.pptx",
                                    "Physics.pdf"), ["Physics Lecture"])
        self.assertEqual(self.where()["Physics.pdf"], "Documents\\From Downloads")

    def test_arabic(self):
        self.assertEqual(self.group("محاضرة الأحياء ١.pdf", "محاضرة الاحياء 2.pdf", "مُحاضرة الأحيـــاء (3).pdf"),
                         ["محاضرة الأحياء"])

    def test_short_arabic_word(self):
        self.assertEqual(self.group("درس 1.pdf", "درس 2.pdf", "درس 3.pdf"), ["درس"])

    def test_copies_of_one_file(self):
        self.assertEqual(self.group("Invoice.pdf", "Invoice (1).pdf", "Invoice - Copy.pdf", "نسخة من Invoice.pdf"),
                         ["Invoice"])

    def test_number_in_front_and_version(self):
        self.assertEqual(self.group("1- Report v1.docx", "2- Report v2.docx", "Report v3.docx"), ["Report"])

    def test_general_names_and_codes_are_no_group(self):
        names = []
        for start in ("IMG_", "IMG-2026010{}-WA", "Screenshot ", "WhatsApp Image 2026-01-0{} at 1", "صورة ", "ملف ",
                      "لقطة شاشة ", "Document", "download (", "2026-01-0{} ", "v", "a"):
            names += [start.format(i) + f"{i}" + (")" if "(" in start else "") + ".jpg" for i in (1, 2, 3)]
        self.assertEqual(self.group(*names), [])
        self.assertEqual(set(self.where().values()), {"Pictures\\From Downloads"})

    def test_only_partly_the_same_words_are_no_group(self):
        self.assertEqual(self.group("Invoice March.pdf", "Invoice April.pdf", "Invoice May.pdf", "Math 1.pdf",
                                    "Mathew 2.pdf", "Math exam 3.pdf"), [])

    def test_two_are_not_enough(self):
        self.assertEqual(self.group("Math 1.pdf", "Math 2.pdf"), [])

    def test_later_ones_join_the_folder_made_before(self):
        self.write("Documents", "From Downloads", "Math", "Math 1.pdf")
        self.assertEqual(self.group("Math 2.pdf", "Math 3.pdf", "Math 4.pdf"), ["Math"])

    def test_a_file_with_that_name_is_in_the_way(self):
        self.write("Documents", "From Downloads", "Math")
        self.assertEqual(self.group("Math 2.pdf", "Math 3.pdf", "Math 4.pdf"), ["Math (2)"])

    def test_arrived_together_comes_first(self):
        for i in range(3):
            self.add(f"Math {i}.pdf", born=NOW - DAY + i, zone=3)
        self.add("Math 7.pdf")
        plan = self.plan()
        self.assertEqual([(s.why, len(s.moves)) for s in plan.stacks], [("together", 3), ("type", 1)])

    def test_name_that_windows_reserves(self):
        self.assertNotIn("CON", self.group("con 1.pdf", "con 2.pdf", "con 3.pdf"))

    def test_group_that_arrived_together_is_named_after_its_files_and_a_later_one_joins(self):
        self.write("Downloads", "Math", "Math 9.pdf")
        for start in (0, 5):
            for i in range(start, start + 3):
                self.add(f"Math {i}.pdf", born=NOW - DAY * (start + 1) + i, zone=3)
        self.assertEqual(set(self.where().values()), {"Downloads\\Math"})

    def test_different_types_go_where_most_of_them_belong(self):
        self.assertEqual(self.group("Trip 1.jpg", "Trip 2.png", "Trip 3.pdf", "Trip 4.zip", "Trip 5.zip", "Trip 6.zip"),
                         ["Trip"])
        self.assertEqual(set(self.where().values()), {"Pictures\\From Downloads\\Trip"})

    def test_a_tie_goes_to_documents(self):
        self.group("Trip 1.jpg", "Trip 2.png", "Trip 3.mp4", "Trip 4.mkv")
        self.assertEqual(set(self.where().values()), {"Documents\\From Downloads\\Trip"})

    def test_archives_alone_go_to_the_archives(self):
        self.assertEqual(self.group("Trip 1.zip", "Trip 2.zip", "Trip 3.zip"), [])
        self.assertEqual(set(self.where().values()), {"Downloads\\Archives"})

    def test_name_of_a_game_folder_is_not_used(self):
        self.assertEqual(self.group("Games 1.pdf", "Games 2.pdf", "Games 3.pdf"), [])


class Size(Stacks):
    def test_two_thousand_files_are_planned_quickly(self):
        for i in range(2000):
            self.write("Downloads", f"{i} {'abc'[i % 3]}.pdf", zone=3)
        started = time.monotonic()
        plan = organizing.plan("Downloads", self.places, now=time.time() + HOUR)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(sum(len(s.moves) for s in plan.stacks), 2000)
