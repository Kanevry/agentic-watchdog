"""Locks first, then points. The tables here are the rule in readable form."""
import copy
import itertools
import json
import unittest

from agentic_watchdog import score
from agentic_watchdog.config import DEFAULTS, PROCESS_KINDS
from agentic_watchdog.score import LATER, NOW, STAYS
from tests import helpers
from tests.helpers import TempCase

RULES = DEFAULTS["scoring"]


def worktree(**more):
    """A worktree that may go: all pushed, merged, unused for two days."""
    f = {"on_keep_list": False, "all_pushed": True, "all_committed": True, "irreplaceable_ignored_files": False, "in_use": False,
         "hours_since_change": 48, "change": "merged"}
    f.update(more)
    return f


def process(**more):
    """A process that may go: owner proven gone, running far too long, doing nothing."""
    f = {"on_keep_list": False, "in_use": False, "owner_gone": True, "running_min": 6000, "idle_min": 60, "open_connection": False}
    f.update(more)
    return f


class Score(unittest.TestCase):
    def test_worktree_table(self):
        for change, hours, points, verdict in (("merged", 48, 100, NOW), ("closed", 24.5, 100, NOW), ("merged", 24, 85, NOW),
                                               ("open", 48, 75, NOW), ("none", 48, 75, NOW), ("open", 3, 60, LATER)):
            with self.subTest(change=change, hours=hours):
                v = score.score("worktree", worktree(change=change, hours_since_change=hours), RULES)
                self.assertEqual((v["points"], v["verdict"]), (points, verdict))
                self.assertEqual(sum(r["points"] for r in v["reasons"]), points)

    def test_process_table(self):
        for more, points, verdict in (({}, 100, NOW), ({"running_min": 5}, 75, NOW), ({"running_min": 5, "open_connection": True}, 50, LATER),
                                      ({"owner_gone": False}, 50, STAYS)):
            for kind in PROCESS_KINDS:
                with self.subTest(more=more, kind=kind):
                    v = score.score(kind, process(**more), RULES)
                    self.assertEqual((v["points"], v["verdict"]), (points, verdict))

    def test_every_lock_beats_any_points(self):
        rules = copy.deepcopy(RULES)
        rules["worktree"]["pushed"] = rules["process"]["owner_gone"] = 9999
        locks = [("worktree", worktree(**{k: x})) for k, x in (
            ("on_keep_list", True), ("all_pushed", False), ("all_committed", False), ("irreplaceable_ignored_files", True),
            ("in_use", True), ("hours_since_change", 1.99))]
        locks += [("test", process(on_keep_list=True)), ("test", process(in_use=True)), ("test", process(owner_gone=False))]
        for (kind, facts), free in itertools.product(locks, (None, 0, 100)):
            with self.subTest(facts=facts, free=free):
                v = score.score(kind, facts, rules, free_gib=free)
                self.assertEqual((v["verdict"], len(v["locks"]), v["wait_h"]), (STAYS, 1, None))

    def test_every_missing_or_odd_fact_means_it_stays(self):
        for kind, make in (("worktree", worktree), ("build", process)):
            for name in make():
                without = make()
                del without[name]
                for facts in [without] + [make(**{name: x}) for x in (None, "maybe", float("nan"), -1)]:
                    with self.subTest(kind=kind, name=name, value=facts.get(name, "missing")):
                        v = score.score(kind, facts, RULES)
                        self.assertEqual((v["verdict"], v["points"], v["measurable"]), (STAYS, None, False))

    def test_missing_parent_process_is_no_evidence(self):
        """Services and helpers are started without a parent on purpose. Only a proven end of the owner counts."""
        facts = process(parent_alive=False)
        del facts["owner_gone"]
        v = score.score("helper", facts, RULES)
        self.assertEqual((v["verdict"], v["points"], v["measurable"]), (STAYS, None, False))
        gone = score.score("helper", process(), RULES)
        for alive in (True, False):
            self.assertEqual(score.score("helper", process(parent_alive=alive), RULES), gone)

    def test_other_kinds_always_stay(self):
        for kind in ("database", "session", "", "Worktree"):
            self.assertEqual(score.score(kind, process(), RULES)["verdict"], STAYS)

    def test_short_wait_only_when_space_is_tight(self):
        for free, hours in ((None, 24), (100, 24), (25, 24), (24.9, 2)):
            self.assertEqual(score.score("worktree", worktree(change="open", hours_since_change=3), RULES, free)["wait_h"], hours)

    def test_penalty_after_something_was_brought_back(self):
        recall = {"type": "recall", "t": helpers.NOW, "kind": "worktree", "t_removed": helpers.NOW - 3600}
        self.assertEqual(score.penalty([recall], "worktree", RULES), 25)
        self.assertEqual(score.penalty([recall], "test", RULES), 0)
        self.assertEqual(score.penalty([recall], "worktree", dict(RULES, penalty_lifted={"worktree": "2099-01-01"})), 0)
        v = score.score("worktree", worktree(change="open"), RULES, penalty=25)
        self.assertEqual((v["points"], v["verdict"]), (50, LATER))


class Command(TempCase):
    def run_json(self, facts, kind="worktree", **config):
        self.text("keep.txt", "/made-up/elsewhere\n")
        code, out, _ = self.cli("score", "--config", self.config_file(self.raw(**config)), "--json",
                                stdin=json.dumps({"name": "x", "kind": kind, "facts": facts}))
        return code, json.loads(out)["data"]

    def test_codes(self):
        for facts, want in ((worktree(), 0), (worktree(change="open", hours_since_change=3), 10), (worktree(in_use=True), 11), ({}, 3)):
            self.assertEqual(self.run_json(facts)[0], want, facts)

    def test_unusable_keep_list_is_a_lock(self):
        code, data = self.run_json(worktree(), keep_lists=[])
        self.assertEqual((code, data["verdict"]), (11, STAYS))

    def test_bad_input_is_code_2(self):
        c = self.config_file(self.raw())
        for text in ("", "[]", "{}", '{"name": 1, "kind": "test", "facts": {}}'):
            self.assertEqual(self.cli("score", "--config", c, stdin=text)[0], 2, text)
        self.assertEqual(self.cli("score", self.path("gone.json"), "--config", c)[0], 2)


if __name__ == "__main__":
    unittest.main()
