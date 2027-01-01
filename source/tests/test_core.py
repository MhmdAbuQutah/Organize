import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import core
from engine import Move
from core import ASK_AGAIN_AFTER, BATCH_QUIET, DAY, Store, recycle


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "dl")
        os.mkdir(self.dir)
        self.data = os.path.join(self.tmp.name, "state.json")
        self.old = self.write("already-there.txt")
        self.store = Store(self.data)
        # Real time here, because it is compared with when files were created.
        time.sleep(0.05)
        self.store.update([self.dir])
        time.sleep(0.05)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text="x", zone=3):
        """A file as a browser saves it: with the Windows mark saying where it came from."""
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        if zone is not None:
            with open(path + ":Zone.Identifier", "w") as f:
                f.write(f"[ZoneTransfer]\nZoneId={zone}\n")
        return path

    def download(self, *names, now=2000):
        paths = [self.write(n) for n in names]
        self.store.update([self.dir], now=now)
        return sorted(paths)


class Watching(Case):
    def new(self):
        return sorted(p for p, r in self.store.files.items() if r["status"] == "new")

    def test_new_file_is_picked_up_but_existing_one_is_not(self):
        paths = self.download("a.zip")
        self.assertEqual(self.new(), paths)

    def test_unfinished_downloads_are_ignored(self):
        self.download("movie.crdownload", "big.part")
        self.write("empty-placeholder.iso", "")
        self.store.update([self.dir], now=2001)
        self.assertEqual(self.new(), [])

    def test_only_files_from_the_internet_are_picked_up(self):
        self.write("made-here.txt", zone=None)
        self.write("from-local-network.txt", zone=1)
        web = self.write("from-web.txt")
        self.store.update([self.dir], now=2000)
        self.assertEqual(self.new(), [web])

    def test_subfolders_are_watched(self):
        p = self.write(os.path.join("Uni", "Year 1", "notes.pdf"))
        self.store.update([self.dir], now=2000)
        self.assertEqual(self.new(), [p])

    def test_program_game_and_hidden_folders_are_skipped(self):
        for folder in ("AppData", "node_modules", "SteamLibrary", "Games", "Program Files", ".git"):
            self.write(os.path.join(folder, "a.zip"))
        self.store.update([self.dir], now=2000)
        self.assertEqual(self.new(), [])

    def test_several_places_and_a_missing_one(self):
        other = os.path.join(self.tmp.name, "drive")
        p = self.write(os.path.join(other, "b.zip"))
        self.store.update([self.dir, other, os.path.join(self.tmp.name, "unplugged")], now=2000)
        self.assertEqual(self.new(), [p])

    def test_download_made_while_the_program_was_closed(self):
        p = self.write("a.zip")
        again = Store(self.data)
        again.update([self.dir], now=2000)
        self.assertEqual(again.files[p]["status"], "new")

    def test_moved_file_keeps_its_answer(self):
        kept, temp = self.download("kept.zip", "temp.zip")
        self.store.mark_keep([kept])
        self.store.mark_temp([temp], 4, now=3000)
        places = []
        for p in (kept, temp):
            places.append(os.path.join(self.dir, "Sorted", "renamed-" + os.path.basename(p)))
            os.makedirs(os.path.dirname(places[-1]), exist_ok=True)
            os.rename(p, places[-1])
        self.store.update([self.dir], now=3000)
        self.assertEqual(self.new(), [])
        self.assertEqual(self.store.files[places[0]]["status"], "keep")
        self.assertEqual(self.store.temporary(now=3000), [(places[1], 4 * DAY)])

    def test_file_on_an_unplugged_drive_is_not_forgotten(self):
        self.store.files["Q:\\usb\\a.zip"] = {"sig": [1, 1], "status": "temp", "next_ask": 5000}
        self.store.update([self.dir], now=3000)
        self.assertIn("Q:\\usb\\a.zip", self.store.files)

    def test_answers_from_the_previous_version_are_kept(self):
        a, b = self.write("a.zip"), self.write("b.zip")
        sig = lambda p: [os.stat(p).st_size, os.stat(p).st_mtime_ns]
        with open(self.data, "w") as f:
            json.dump({"folder": self.dir, "files": {
                a: {"sig": sig(a), "status": "temp", "seen": 1, "asked": 0, "next_ask": 9000},
                b: {"sig": sig(b), "status": "old", "seen": 1, "asked": 0, "next_ask": 1}}}, f)
        store = Store(self.data)
        store.update([self.dir])
        self.assertEqual({p: r["status"] for p, r in store.files.items()}, {a: "temp"})


class Asking(Case):
    def test_one_batch_after_downloads_go_quiet(self):
        paths = self.download("a.zip", "b.zip")
        self.assertEqual(self.store.due_batch(now=2001), [])
        self.assertEqual(self.store.due_batch(now=2000 + BATCH_QUIET), paths)

    def test_still_growing_file_restarts_the_quiet_period(self):
        self.download("a.zip", now=2000)
        self.write("a.zip", "more data")
        self.store.update([self.dir], now=2015)
        self.assertEqual(self.store.due_batch(now=2000 + BATCH_QUIET), [])

    def test_answered_files_are_not_asked_again(self):
        a, b = self.download("a.zip", "b.zip")
        self.store.mark_temp([a], 2, now=3000)
        self.store.mark_keep([b])
        self.assertEqual(self.store.due_batch(now=10**9), [])

    def test_two_unanswered_asks_go_to_want_to_keep(self):
        p = self.download("a.zip")
        self.store.unanswered(p, now=3000)
        again = 3000 + ASK_AGAIN_AFTER
        self.assertEqual(self.store.due_batch(now=again - 1), [])
        self.assertEqual(self.store.due_batch(now=again), p)
        self.store.unanswered(p, now=again)
        self.assertEqual(self.store.files[p[0]]["status"], "want_to_keep")
        self.assertEqual(self.store.due_batch(now=10**9), [])

    def test_kept_file_stays_kept_when_edited(self):
        p = self.download("notes.txt")
        self.store.mark_keep(p)
        self.write("notes.txt", "edited later")
        self.store.update([self.dir], now=5000)
        self.assertEqual(self.store.files[p[0]]["status"], "keep")

    def test_answers_survive_restart(self):
        p = self.download("a.zip")
        self.store.mark_keep(p)
        again = Store(self.data)
        again.update([self.dir], now=9000)
        self.assertEqual(again.files[p[0]]["status"], "keep")


class Expiry(Case):
    def temp(self, name="a.zip"):
        p = self.download(name)
        self.store.mark_temp(p, 2, now=3000)
        return p

    def test_due_only_after_its_days_and_nothing_is_deleted_by_itself(self):
        p = self.temp()
        self.assertEqual(self.store.due_expired(now=3000 + DAY), [])
        self.assertEqual(self.store.due_expired(now=3000 + 2 * DAY), p)
        self.store.update([self.dir], now=3000 + 9 * DAY)
        self.assertTrue(os.path.exists(p[0]))

    def test_ignored_reminder_comes_back_next_day(self):
        p = self.temp()
        due = 3000 + 2 * DAY
        self.store.snooze(p, now=due)
        self.assertEqual(self.store.due_expired(now=due + DAY - 1), [])
        self.assertEqual(self.store.due_expired(now=due + DAY), p)

    def test_approved_delete(self):
        p = self.temp()
        failed = self.store.delete_approved(p, lambda path: os.remove(path) or True)
        self.assertEqual(failed, [])
        self.assertFalse(os.path.exists(p[0]))

    def test_file_changed_after_marking_is_not_deleted(self):
        p = self.temp()
        self.write("a.zip", "different content")
        self.assertEqual(self.store.delete_approved(p, self.fail), p)
        self.assertTrue(os.path.exists(p[0]))

    def test_unmarked_file_is_never_deleted(self):
        p = self.download("b.zip")
        self.assertEqual(self.store.delete_approved(p, self.fail), p)
        self.assertTrue(os.path.exists(p[0]))

    def test_recycle_removes_the_file(self):
        p = self.write("organize-test-recycle.txt")
        self.assertTrue(recycle(p))
        self.assertFalse(os.path.exists(p))


class Adding(Case):
    """Files the user picks by hand, which may be anywhere on the computer."""

    def outside(self, name="report.pdf", text="x"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_added_file_is_tracked_where_it_is(self):
        p = self.outside()
        self.assertEqual(self.store.add([p], 3, now=3000), [])
        self.store.update([self.dir], now=3001)
        self.assertEqual(self.store.temporary(now=3000), [(p, 3 * DAY)])
        self.assertTrue(os.path.exists(p))

    def test_path_from_the_file_picker_matches_the_watched_file(self):
        self.store.add([self.old.replace(os.sep, "/")], 1, now=3000)
        self.assertEqual(self.store.temporary(now=3000), [(self.old, DAY)])

    def test_empty_file_can_be_added(self):
        p = self.write("empty.txt", "")
        self.store.add([p], 1, now=3000)
        self.store.update([self.dir], now=3001)
        self.assertEqual(self.store.temporary(now=3000), [(p, DAY)])

    def test_missing_file_is_refused(self):
        gone = os.path.join(self.tmp.name, "gone.txt")
        self.assertEqual(self.store.add([gone], 1), [gone])
        self.assertEqual(self.store.temporary(), [])

    def test_added_file_is_forgotten_once_it_is_gone(self):
        p = self.outside()
        self.store.add([p], 1, now=3000)
        os.remove(p)
        self.store.update([self.dir], now=3001)
        self.assertNotIn(p, self.store.files)

    def test_added_file_can_be_deleted_after_approval(self):
        p = self.outside()
        self.store.add([p], 1, now=3000)
        self.assertEqual(self.store.delete_approved([p], lambda path: os.remove(path) or True), [])
        self.assertFalse(os.path.exists(p))

    def test_changed_added_file_is_not_deleted(self):
        p = self.outside()
        self.store.add([p], 1, now=3000)
        self.outside(text="something else")
        self.assertEqual(self.store.delete_approved([p], self.fail), [p])

    def test_watching_another_folder_keeps_added_files(self):
        p = self.outside()
        self.store.add([p], 1, now=3000)
        other = os.path.join(self.tmp.name, "other")
        os.mkdir(other)
        self.store.update([other], now=3001)
        self.assertEqual(self.store.temporary(now=3000), [(p, DAY)])

    def test_list_has_only_temporary_files_soonest_first(self):
        a, b, c = self.download("a.zip", "b.zip", "c.zip")
        self.store.mark_temp([a], 5, now=3000)
        self.store.mark_temp([b], 1, now=3000)
        self.store.mark_keep([c])
        self.assertEqual([p for p, _ in self.store.temporary(now=3000)], [b, a])


class Relocating(Case):
    """Answers follow files that organize itself moves, also to another drive."""

    def moved(self, src, *to, text=None):
        """A move between drives: the file at the new place is another one for Windows."""
        dst = os.path.join(self.dir, *to)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        st = os.stat(src)
        with open(src) as f:
            content = f.read()
        self.write(dst, text or content)
        os.utime(dst, ns=(st.st_mtime_ns, st.st_mtime_ns))
        os.remove(src)
        return dst

    def test_answers_follow_a_move(self):
        kept, temp = self.download("kept.zip", "temp.zip")
        self.store.mark_keep([kept])
        self.store.mark_temp([temp], 4, now=3000)
        a, b = self.moved(kept, "sorted", "kept.zip"), self.moved(temp, "sorted", "temp.zip")
        self.store.relocate([Move(kept, a), Move(temp, b)])
        again = Store(self.data)
        again.update([self.dir], now=3000)
        self.assertEqual({p: r["status"] for p, r in again.files.items()}, {a: "keep", b: "temp"})
        self.assertEqual(again.temporary(now=3000), [(b, 4 * DAY)])
        self.assertEqual(again.delete_approved([b], lambda p: os.remove(p) or True), [])

    def test_folder_takes_the_answers_of_its_files_along(self):
        p, = self.download(os.path.join("f", "sub", "a.zip"))
        beside, = self.download("f2.zip")
        self.store.mark_keep([p])
        os.rename(os.path.join(self.dir, "f"), os.path.join(self.dir, "g"))
        self.store.relocate([Move(os.path.join(self.dir, "F"), os.path.join(self.dir, "g"))])
        self.assertEqual(sorted(self.store.files), sorted([beside, os.path.join(self.dir, "g", "sub", "a.zip")]))

    def test_other_results_and_untracked_files_are_ignored(self):
        p = self.download("a.zip")
        self.store.relocate([Move("", self.dir), Move(p[0], ""), Move(self.old, self.old + "2"), Move(p[0], "Q:\\no")])
        self.assertEqual(list(self.store.files), p)

    def test_changed_file_is_asked_about_again(self):
        p, = self.download("a.zip")
        self.store.mark_temp([p], 1, now=3000)
        b = self.moved(p, "b.zip", text="other content")
        self.store.relocate([Move(p, b)])
        self.assertEqual(self.store.delete_approved([b], self.fail), [b])
        self.store.update([self.dir], now=3000)
        self.assertEqual(self.store.files[b]["status"], "new")

    def test_scans_between_the_move_and_relocate_lose_nothing(self):
        kept, asked = self.download("kept.zip", "asked.zip")[::-1]
        self.store.mark_keep([kept])
        self.store.mark_temp([asked], 3, now=3000)
        a, b = self.moved(kept, "s", "kept.zip"), self.moved(asked, "s", "asked.zip")
        for now in (3001, 3002, 3003):
            self.store.update([self.dir], now=now)
        self.store.mark_keep([b])  # The user was asked about it at its new place.
        self.store.relocate([Move(kept, a), Move(asked, b)])
        self.assertEqual({p: r["status"] for p, r in self.store.files.items()}, {a: "keep", b: "keep"})


class TwoThreads(Case):
    def during_scan(self, action):
        """Run action while update() is between its scan and recording what it saw."""
        scanned, go_on, scan = threading.Event(), threading.Event(), core.scan

        def paused(*args):
            found = scan(*args)
            scanned.set()
            go_on.wait(5)
            return found
        with mock.patch("core.scan", paused):
            worker = threading.Thread(target=self.store.update, args=([self.dir],), kwargs={"now": 3000})
            worker.start()
            self.assertTrue(scanned.wait(5))
            started = time.monotonic()
            action()
            waited = time.monotonic() - started
            go_on.set()
            worker.join(5)
        self.assertLess(waited, 1, "the user waited for the scan")

    def statuses(self):
        return {p: r["status"] for p, r in self.store.files.items()}

    def test_answers_during_a_scan_are_kept(self):
        a, b, c = self.download("a.zip", "b.zip", "c.zip")

        def answer():
            self.store.mark_temp([a], 2, now=3000)
            self.store.mark_keep([b])
            self.store.unanswered([c], now=3000)
            self.store.temporary()
        self.during_scan(answer)
        self.assertEqual(self.statuses(), {a: "temp", b: "keep", c: "new"})
        self.assertEqual(self.store.files[c]["asked"], 1)

    def test_file_relocated_during_a_scan(self):
        a, = self.download("a.zip")
        b = os.path.join(self.dir, "b.zip")
        self.store.mark_keep([a])

        def move():
            os.rename(a, b)
            self.store.relocate([Move(a, b)])
        self.during_scan(move)
        self.assertEqual(self.statuses(), {b: "keep"})

    def test_untracked_file_moved_during_a_scan_is_found_at_its_new_place_only(self):
        a = self.write("a.zip")
        b = os.path.join(self.dir, "b.zip")
        self.during_scan(lambda: os.rename(a, b))
        self.assertEqual(self.statuses(), {})
        self.store.update([self.dir], now=3001)
        self.assertEqual(self.statuses(), {b: "new"})

    def test_file_changed_and_answered_during_a_scan(self):
        a, = self.download("a.zip")

        def add_again():
            self.write("a.zip", "newer content")
            self.store.add([a], 2, now=3000)
        self.during_scan(add_again)
        self.assertEqual(self.statuses(), {a: "temp"})

    def test_deleting_does_not_hold_up_other_answers(self):
        a, b = self.download("a.zip", "b.zip")
        self.store.mark_temp([a], 1, now=3000)

        def slow_delete(path):
            other = threading.Thread(target=self.store.mark_keep, args=([b],))
            other.start()
            other.join(3)
            self.assertFalse(other.is_alive())
            os.remove(path)
            return True
        self.assertEqual(self.store.delete_approved([a], slow_delete), [])
        self.assertEqual(self.statuses(), {b: "keep"})

    def test_saving_from_two_threads(self):
        paths = self.download(*(f"{n}.zip" for n in range(20)))
        errors = []

        def work(days):
            try:
                for n in range(60):
                    self.store.mark_temp(paths[days::2], days + 1 + n % 3, now=3000 + n)
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=work, args=(d,)) for d in (0, 1)]
        for t in threads:
            t.start()
        for n in range(10):
            self.store.update([self.dir], now=3000)
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(Store(self.data).files, self.store.files)


class InternetMark(Case):
    def test_read_again_only_for_a_while(self):
        p = self.write("made-here.txt", zone=None)
        clock = [100.0]
        with mock.patch("core.time.monotonic", lambda: clock[0]), \
                mock.patch("core.from_internet", wraps=core.from_internet) as read:
            self.store.update([self.dir])
            clock[0] += 5
            self.store.update([self.dir])
            self.assertEqual(read.call_count, 2)
            clock[0] += 120
            for _ in range(4):
                self.store.update([self.dir])
            self.assertEqual(read.call_count, 3)
            self.write("made-here.txt", "replaced by a download")
            self.store.update([self.dir])
        self.assertEqual(list(self.store.files), [p])

    def test_mark_written_shortly_after_the_file(self):
        p = self.write("a.zip", zone=None)
        self.store.update([self.dir])
        self.assertEqual(self.store.files, {})
        st = os.stat(p)
        with open(p + ":Zone.Identifier", "w") as f:
            f.write("[ZoneTransfer]\nZoneId=3\n")
        os.utime(p, ns=(st.st_mtime_ns, st.st_mtime_ns))
        self.store.update([self.dir])
        self.assertEqual(list(self.store.files), [p])


class RecycleBin(Case):
    def test_where_windows_would_delete_for_good_is_refused(self):
        p = self.write("a.txt")
        self.assertIsNone(core.recycle_problem(p))
        with mock.patch("core.drive_type", lambda p: 2):
            self.assertIn("Recycle Bin", core.recycle_problem(p))
            self.assertFalse(recycle(p))
        for settings in ({"NukeOnDelete": 1}, {"MaxCapacity": 0}):
            with mock.patch("core.bin_settings", lambda p: settings):
                self.assertIn("Recycle Bin", core.recycle_problem(p))
        self.assertIn("too long", core.recycle_problem(os.path.join(self.dir, "x" * 250)))
        self.assertTrue(os.path.exists(p))


if __name__ == "__main__":
    unittest.main()
