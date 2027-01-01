import json
import time
import unittest

from agentic_watchdog import plan
from agentic_watchdog.journal import Journal
from tests.helpers import HOUR, NOW, TempCase, a_class, measurement


def action(hours_ago, gain):
    return {"type": "action", "t": NOW - hours_ago * HOUR, "class": "A", "gain": gain}


class Plan(TempCase):
    def setUp(self):
        super().setUp()
        self.keep = self.text("keep.txt", "# a comment, valid until 2020-01-01\n/made-up/elsewhere\n")

    def build(self, classes, free, sizes, more=(), **config):
        return plan.build(self.config(*classes, **config), list(more) + [measurement(NOW - 60, free, sizes)], NOW)

    def names(self, p):
        return [x["class"] for x in p["proposals"]]

    def reasons(self, p):
        return {x["class"]: x["reason"] for x in p["left_out"]}

    def test_cheap_classes_first_and_the_largest_excess_first(self):
        classes = [a_class("A"), a_class("B"), a_class("C", stage=2)]
        self.assertEqual(self.names(self.build(classes, 30, {"A": 2, "B": 5, "C": 99})), ["B", "A"])
        self.assertEqual(self.names(self.build(classes, 20, {"A": 2, "B": 5, "C": 99})), ["B", "A", "C"])

    def test_stops_when_it_is_enough(self):
        p = self.build([a_class("A"), a_class("B")], 38, {"A": 2, "B": 5})
        self.assertEqual((self.names(p), p["enough"]), (["B"], True))

    def test_enough_room_means_no_proposal(self):
        p = self.build([a_class()], 41, {"A": 50})
        self.assertEqual((p["stage"], self.names(p)), (0, []))

    def test_unusable_keep_list_blocks_everything(self):
        with open(self.path("binary"), "wb") as f:
            f.write(b"/a\xff\xfe\n")
        for word, lists in (("missing", [self.path("gone")]), ("empty", [self.text("empty", "# nothing\n")]),
                            ("line 1", [self.text("bad", "no path\n")]), ("not a file", [self.root]),
                            ("unreadable", [self.path("binary")]), ("configured", [])):
            with self.subTest(word=word):
                p = self.build([a_class()], 10, {"A": 50}, keep_lists=[self.keep] + lists if lists else [])
                self.assertEqual(self.names(p), [])
                self.assertIn(word, " ".join(p["blocked"]))

    def test_keep_entries_protect_and_never_expire(self):
        self.text("keep.txt", "# 1999-01-01, only until 2001\n/made-up/A\n/made-up/B/one\n")
        p = self.build([a_class("A"), a_class("B")], 10, {"A": 50, "B": 50})
        self.assertEqual((self.names(p), p["proposals"][0]["kept_inside"]), (["B"], 1))
        self.assertIn("keep list", self.reasons(p)["A"])

    def test_reasons_to_leave_a_class_out(self):
        off = {"mode": "off", "off": {"reason": "private", "since": "2027-01-01"}}
        hold = {"reason": "moving", "owner": "me", "until": "2099-01-01"}
        gib = 2 ** 30
        for more, size, actions, word in (
                ({"mode": "watch"}, 50, [], "only watched"), (off, 50, [], "never entered"), ({"hold": hold}, 50, [], "moving"),
                ({}, None, [], "not measurable"), ({"stage": 3}, 50, [], "stage 3"), ({}, 50, [action(2, 9 * gib)], "cooling down"),
                ({}, 50, [action(90, 0), action(60, 0), action(30, 0)], "broken or useless")):
            with self.subTest(word=word):
                p = self.build([a_class(**more)], 20, {"A": size}, actions)
                self.assertEqual(self.names(p), [])
                self.assertIn(word, self.reasons(p)["A"])

    def test_action_with_gain_long_ago_is_no_obstacle(self):
        self.assertEqual(self.names(self.build([a_class()], 10, {"A": 50}, [action(30, 2 ** 34)])), ["A"])

    def test_old_or_no_measurement_blocks(self):
        c = self.config(a_class())
        for entries in ([], [measurement(NOW - 5 * HOUR, 10, {"A": 50})]):
            p = plan.build(c, entries, NOW)
            self.assertEqual((p["measurable"], self.names(p), len(p["blocked"])), (False, [], 1))

    def test_unknown_growth(self):
        old = measurement(NOW - 24 * HOUR, 60, {"A": 0})
        self.assertIsNotNone(self.build([a_class()], 50, {"A": 0}, [old])["unknown_growth"])
        self.assertIsNone(self.build([a_class()], 56, {"A": 0}, [old])["unknown_growth"])
        self.assertIsNone(self.build([a_class()], 50, {"A": 10}, [old])["unknown_growth"])

    def test_text_says_at_least(self):
        e = measurement(NOW, 10, {"A": 5})
        e["classes"]["A"]["unreadable"] = 3
        self.assertIn("A: at least 4.0 GiB over budget", plan.as_text(plan.build(self.config(a_class()), [e], NOW)))

    def test_command_codes(self):
        c = self.config_file(self.raw(a_class()))
        self.assertEqual(self.cli("plan", "--config", c)[0], 3)
        Journal(self.path("state")).append(measurement(time.time(), 10, {"A": 50}))
        code, out, _ = self.cli("plan", "--config", c, "--json")
        self.assertEqual((code, json.loads(out)["data"]["proposals"][0]["class"]), (0, "A"))
        self.text("keep.txt", "")
        code, out, _ = self.cli("plan", "--config", c)
        self.assertEqual(code, 11)
        self.assertIn("Keep list is empty", out)


if __name__ == "__main__":
    unittest.main()
