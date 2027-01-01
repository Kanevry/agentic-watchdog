import os
import unittest
from unittest import mock

from agentic_watchdog import config
from agentic_watchdog.config import ConfigError
from agentic_watchdog.paths import NeverEnter
from tests.helpers import TempCase, a_class


class Config(TempCase):
    def problems(self, raw):
        with self.assertRaises(ConfigError) as e:
            config.load(self.config_file(raw))
        return str(e.exception)

    def test_minimal_file_gets_defaults(self):
        c = config.load(self.config_file({"machine": "m", "volume": "/", "stage_gib": {"cheapest": 3, "budget": 2, "brake": 1}}))
        self.assertEqual((c["cooldown_h"], c["scoring"]["now_from"], c["keep_lists"], c["classes"]), (24, 75, [], []))

    def test_partial_scoring_keeps_the_other_defaults(self):
        c = self.config(scoring={"process": {"usual_min": {"test": 5}}})
        self.assertEqual(c["scoring"]["process"]["usual_min"], {"test": 5, "build": 30, "test-browser": 60, "helper": 480})
        self.assertEqual(config.DEFAULTS["scoring"]["process"]["usual_min"]["test"], 30)

    def test_default_path_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {config.ENV_CONFIG: self.config_file(self.raw())}):
            self.assertEqual(config.load()["machine"], "test")

    def test_missing_broken_and_duplicate(self):
        with self.assertRaisesRegex(ConfigError, "No configuration"):
            config.load(self.path("nope.json"))
        with self.assertRaisesRegex(ConfigError, "not valid JSON, line 1"):
            config.load(self.text("broken.json", "{"))
        with self.assertRaisesRegex(ConfigError, "appears twice"):
            config.load(self.text("twice.json", '{"machine": "a", "machine": "b"}'))

    def test_every_problem_is_listed_at_once(self):
        text = self.problems(self.raw(a_class(mode="apply", stage=True, run="daily"), max_load=-1))
        for part in ("'mode'", "'stage'", "'run'", "'max_load'"):
            self.assertIn(part, text)

    def test_bad_values(self):
        for more, part in (({"typo": 1}, "unknown field 'typo'"), ({"volume": "relative"}, "start with /"),
                           ({"keep_lists": "x"}, "keep_lists"), ({"never_enter": ["a/"]}, "never_enter"),
                           ({"never_enter": "x"}, "never_enter"), ({"time_limit_s": 3}, "time_limit_s"),
                           ({"stage_gib": {"cheapest": 1, "budget": 2, "brake": 3}}, "cheapest must be greater"),
                           ({"scoring": {"now_from": 10}}, "now_from must be greater"), ({"scoring": 1}, "scoring"),
                           ({"scoring": {"penalty_lifted": {"worktree": "soon"}}}, "YYYY-MM-DD"), ({"classes": 1}, "classes")):
            with self.subTest(more=more):
                self.assertIn(part, self.problems(self.raw(**more)))

    def test_bad_class_paths(self):
        for path, part in (("~", "too large"), ("/", "too large"), ("/System/Volumes/Data", "too large"), ("x", "start with /"),
                           ("/a/*", "wildcard"), ("/a/../b", "wildcard"), ("/a/Secret-1/b", "never_enter")):
            with self.subTest(path=path):
                self.assertIn(part, self.problems(self.raw(a_class(paths=[path]), never_enter=["secret*"])))

    def test_overlap_and_double_names(self):
        text = self.problems(self.raw(a_class(paths=["/x/y"]), a_class(paths=["/X/y/z"])))
        self.assertIn("overlap", text)
        self.assertIn("appears twice", text)

    def test_off_needs_a_reason(self):
        self.assertIn("reason and since", self.problems(self.raw(a_class(mode="off"))))
        self.config(a_class(mode="off", off={"reason": "private", "since": "2027-01-01"}))


class Patterns(TempCase):
    def test_table(self):
        for pattern, path, hit in (
                ("private*", "/a/Private-stuff", True), ("private*", "/a/private/b", False), ("private", "/a/privately", False),
                ("work/secret", "/a/work/secret", True), ("work/secret", "/a/secret", False), ("work/*", "/a/work/x", True),
                ("/a/b", "/a/b", True), ("/a/b", "/x/a/b", False), ("/a/*", "/a/b", True), ("/a/*", "/a/b/c", False),
                ("/a/b", "/System/Volumes/Data/a/b", True), ("caf\u00e9", "/a/cafe\u0301", True), ("~/x", "/x", False)):
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(NeverEnter([pattern])(path), hit)

    def test_covers_looks_at_every_parent(self):
        self.assertTrue(NeverEnter(["private"]).covers("/a/private/b/c"))
        self.assertFalse(NeverEnter(["private"]).covers("/a/b/c"))

    def test_home_and_symlinked_parents_are_resolved(self):
        self.assertTrue(NeverEnter(["~/x"])(os.path.expanduser("~/x")))
        os.makedirs(self.path("real", "x"))
        os.symlink(self.path("real"), self.path("link"))
        for pattern in ("link/x", "link/x*"):
            self.assertTrue(NeverEnter([self.path(pattern)])(self.path("real", "x")), pattern)


if __name__ == "__main__":
    unittest.main()
