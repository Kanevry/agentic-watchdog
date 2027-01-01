import json
import os
import unittest
from unittest import mock

from agentic_watchdog import measure, space
from agentic_watchdog.journal import Journal
from agentic_watchdog.paths import NeverEnter
from tests.helpers import GIB, TempCase, a_class

OFF = {"mode": "off", "off": {"reason": "private", "since": "2027-01-01"}}


class MeasureClass(TempCase):
    def measure(self, *paths, **more):
        args = {"device": os.stat(self.root).st_dev, "time_limit": 5, "max_load": 1000}
        args.update(more)
        return measure.measure_class(list(paths) or [self.path("a")], **args)

    def blocks(self, p):
        return os.lstat(p).st_blocks * 512

    def assertNotMeasurable(self, m, word):
        self.assertEqual((m["bytes"], m["files"]), (None, None))
        self.assertIn(word, m["reason"])

    def test_real_blocks_and_number_of_files(self):
        want = self.blocks(self.file("a", "x")) + self.blocks(self.file("a", "b", "y"))
        m = self.measure()
        self.assertEqual((m["bytes"], m["files"]), (want, 2))

    def test_holes_do_not_count(self):
        os.makedirs(self.path("a"))
        with open(self.path("a", "sparse"), "wb") as f:
            f.seek(200 * 2 ** 20)
            f.write(b"x")
        self.assertLess(self.measure()["bytes"], 200 * 2 ** 20)

    def test_hard_link_counts_once(self):
        p = self.file("a", "x")
        os.link(p, self.path("a", "y"))
        m = self.measure()
        self.assertEqual((m["bytes"], m["files"]), (self.blocks(p), 1))

    def test_symlinks_are_not_followed(self):
        p = self.file("a", "x")
        self.file("outside", "big", kib=512)
        os.symlink(self.path("outside"), self.path("a", "link"))
        os.symlink(self.path("outside", "big"), self.path("a", "link2"))
        self.assertEqual(self.measure()["bytes"], self.blocks(p))

    def test_everything_unclear_is_not_measurable(self):
        self.file("a", "x")
        os.symlink(self.path("a"), self.path("link"))
        self.assertNotMeasurable(self.measure(time_limit=0), "time limit")
        self.assertNotMeasurable(self.measure(max_load=14, load=lambda: (50.0, 0, 0)), "load")
        self.assertNotMeasurable(self.measure(self.path("gone")), "missing")
        self.assertNotMeasurable(self.measure(self.path("link")), "symlink")
        self.assertNotMeasurable(self.measure(self.path("a", "x")), "not a folder")
        self.assertNotMeasurable(self.measure(device=-1), "another volume")

    def test_time_limit_in_the_middle_of_a_folder(self):
        for i in range(600):
            self.file("a", "f%d" % i, kib=0)
        clock = iter([0, 0] + [99] * 999)
        self.assertNotMeasurable(self.measure(clock=lambda: next(clock)), "time limit")

    def test_never_enter_is_skipped_and_counted(self):
        p = self.file("a", "x")
        for parts in (("Private-1", "y"), ("work", "secret", "y"), ("private.txt",)):
            self.file("a", *parts)
        m = self.measure(never=NeverEnter(["private*", "work/secret"]))
        self.assertEqual((m["bytes"], m["skipped"]), (self.blocks(p), 3))

    @unittest.skipIf(os.geteuid() == 0, "root may read everything")
    def test_unreadable_folder(self):
        self.file("a", "x")
        self.file("a", "closed", "y")
        os.chmod(self.path("a", "closed"), 0)
        self.addCleanup(os.chmod, self.path("a", "closed"), 0o700)
        self.assertEqual(self.measure()["unreadable"], 1)
        self.assertNotMeasurable(self.measure(self.path("a", "closed")), "not readable")


class Run(TempCase):
    def test_quick_takes_only_quick_classes_and_full_takes_all(self):
        self.file("q", "x")
        self.file("f", "x")
        c = self.config(a_class("Q", paths=[self.path("q")], run="quick"), a_class("F", paths=[self.path("f")]))
        self.assertEqual(list(measure.run(c, "quick")["classes"]), ["Q"])
        full = measure.run(c, "full")
        self.assertEqual((list(full["classes"]), full["swap"]), (["Q", "F"], 0))

    def test_total_time_limit(self):
        self.file("a", "x")
        c = self.config(a_class(paths=[self.path("a")]), total_limit_s={"full": 0})
        self.assertIsNone(measure.run(c, "full")["classes"]["A"]["bytes"])

    def test_entry_holds_no_paths(self):
        self.file("a", "file-name")
        text = json.dumps(measure.run(self.config(a_class(paths=[self.path("a")])), "full"))
        self.assertNotIn(self.root, text)
        self.assertNotIn("file-name", text)

    def test_class_that_is_off_and_never_enter_are_never_touched(self):
        for name in ("open", "closed"):
            self.file(name, "x")
        self.file("open", "off-limits", "y")
        c = self.config(a_class("Closed", paths=[self.path("closed")], run="quick", **OFF),
                        a_class("Open", paths=[self.path("open")]), never_enter=["off-limits"])
        touched = []

        def spy(real):
            def call(path, *a, **k):
                touched.append(str(path))
                return real(path, *a, **k)
            return call
        with mock.patch.object(os, "scandir", spy(os.scandir)), mock.patch.object(os, "lstat", spy(os.lstat)), \
                mock.patch.object(os, "stat", spy(os.stat)), mock.patch.object(os, "listdir", spy(os.listdir)):
            runs = [measure.run(c, "quick"), measure.run(c, "full"), measure.run(c, "full", "Closed")]
        self.assertEqual([list(e["classes"]) for e in runs], [[], ["Open"], []])
        self.assertIn(self.path("open"), touched)
        self.assertEqual([p for p in touched if p.startswith((self.path("closed"), self.path("open", "off-limits")))], [])

    def test_swap_that_cannot_be_read_is_not_zero(self):
        self.assertIsNone(measure.swap_used(self.path("gone")))
        self.assertIsNone(measure.swap_used(None))


class Command(TempCase):
    def setUp(self):
        super().setUp()
        nice = mock.patch.object(os, "nice")
        nice.start()
        self.addCleanup(nice.stop)
        self.file("a", "x")
        self.file_path = self.config_file(self.raw(a_class(paths=[self.path("a")]), a_class("Gone", paths=[self.path("gone")]),
                                                   a_class("Closed", **OFF)))

    def run_json(self, *args):
        code, out, _ = self.cli("measure", *args, "--config", self.file_path, "--json")
        return code, json.loads(out)

    def test_result_is_stored(self):
        code, answer = self.run_json("--full")
        self.assertEqual((code, answer["ok"]), (0, True))
        self.assertIn("Gone", answer["warnings"][0])
        entries, _ = Journal(self.path("state")).read()
        self.assertEqual(entries, [answer["data"]["measurement"]])

    def test_codes_for_a_single_class(self):
        for name, want in (("A", 0), ("Gone", 3), ("Closed", 2), ("Nonsense", 2)):
            self.assertEqual(self.run_json("--only", name)[0], want, name)

    def test_gain_is_what_free_space_shows(self):
        with mock.patch.object(space, "free", lambda v: 10 * GIB):
            self.run_json("--before", "A")
        with mock.patch.object(space, "free", lambda v: 12 * GIB):
            self.assertEqual(self.run_json("--after", "A")[1]["data"]["action"]["gain"], 2 * GIB)
            answer = self.run_json("--after", "A")[1]
        self.assertIsNone(answer["data"]["action"])
        self.assertIn("no gain was recorded", answer["warnings"][0])

    def test_journal_that_cannot_be_written_does_not_hide_the_result(self):
        self.text("state", "a file in the way")
        code, answer = self.run_json()
        self.assertEqual((code, answer["ok"], answer["data"]["stored"]), (3, False, False))
        self.assertIsInstance(answer["data"]["measurement"]["free"], int)


if __name__ == "__main__":
    unittest.main()
