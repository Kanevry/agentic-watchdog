import json
import os
import time
import unittest
from unittest import mock

from agentic_watchdog import checks, environment
from agentic_watchdog.journal import Journal
from agentic_watchdog.leases import LeaseStore
from tests.environment_helpers import REAL_LOCATE, EnvironmentCase, absent, check, mounted, volume
from tests.helpers import GIB, measurement

BRAKE_15 = {"cheapest": 40, "budget": 25, "brake": 15}


class CanStart(EnvironmentCase):
    def ask(self, *args, need="5G", kind="build", **config):
        code, out, _ = self.cli("can-start", "--need", need, "--kind", kind, "--json",
                                "--config", self.environment_file(**config), *args)
        answer = json.loads(out)
        return code, answer["data"], answer

    def test_yes_names_the_volume(self):
        code, data, answer = self.ask()
        self.assertEqual((code, data["answer"], data["volume"], answer["ok"]), (0, "yes", "scratch", True))

    def test_no_when_the_reserve_would_be_touched(self):
        self.states["scratch"] = mounted(14)
        code, data, answer = self.ask()
        self.assertEqual((code, data["answer"], data["volume"], answer["ok"]), (11, "no", None, True))

    def test_exactly_the_reserve_left_is_enough(self):
        self.states["scratch"] = mounted(15)
        self.assertEqual(self.ask()[0], 0)

    def test_missing_volume_is_not_measurable(self):
        for state in ("unmounted", "unknown"):
            with self.subTest(state=state):
                self.states["scratch"] = absent(state)
                code, data, answer = self.ask()
                self.assertEqual((code, data["answer"], answer["ok"]), (3, "unknown", False))

    def test_wait_when_a_lease_holds_the_space(self):
        LeaseStore(self.path("state")).reserve("other", "build", 88 * GIB, 600, lambda active: "scratch")
        code, data, _ = self.ask()
        self.assertEqual((code, data["answer"]), (10, "wait"))
        self.assertGreater(data["own"]["rejected"][0]["wait_until"], time.time())

    def test_only_the_named_volume_counts(self):
        both = [volume(), volume("second")]
        self.states["second"] = mounted(1)
        code, data, _ = self.ask("--volume", "second", volumes=both)
        self.assertEqual((code, data["suggestion"]["volume"]), (11, "scratch"))
        self.assertEqual(self.ask(volumes=both)[0], 0)
        self.assertEqual(self.ask("--volume", "third", volumes=both)[0], 2)

    def test_room_elsewhere_is_a_suggestion_and_no_yes(self):
        """The agent works on the full disk. Room on another one does not help it there."""
        both = [volume(), volume("roomy")]
        self.states.update(scratch=mounted(5), roomy=mounted(500))
        code, data, _ = self.ask(volumes=both)
        self.assertEqual((code, data["answer"], data["volume"], data["path"]), (11, "no", None, None))
        self.assertEqual(data["workplace"]["volume"], "scratch")
        self.assertEqual((data["suggestion"]["volume"], data["suggestion"]["path"]), ("roomy", "/made-up/roomy"))
        code, out, _ = self.cli("can-start", "--need", "5G", "--kind", "build", "--config", self.environment_file(volumes=both))
        self.assertEqual(code, 11)
        self.assertIn("would fit on roomy at /made-up/roomy: start there and ask again with: awd can-start --need 5G --kind build --volume roomy --config ", out)
        self.assertEqual(self.ask("--volume", "roomy", volumes=both)[0], 0)
        code, data, _ = self.ask("--lease", "--owner", "me", volumes=both)
        self.assertEqual((code, data["lease"]), (11, None))

    def test_no_suggestion_if_the_refusal_is_not_about_space(self):
        both = [volume(), volume("roomy")]
        self.states.update(scratch=mounted(5), roomy=mounted(500))
        busy = check("raise SystemExit(12)", exit_map={"0": "yes", "12": "no_other"})
        self.assertIsNone(self.ask(volumes=both, checks=[busy])[1]["suggestion"])

    def test_undeclared_workplace_is_not_measurable(self):
        self.workplace = None
        code, data, _ = self.ask()
        self.assertEqual((code, data["volume"]), (3, None))
        self.assertIn("not declared", data["reasons"][0])
        self.assertEqual(data["suggestion"]["volume"], "scratch")

    def test_at_names_the_folder(self):
        self.assertEqual(self.ask("--at", "/made-up/scratch/x")[1]["workplace"],
                         {"at": "/made-up/scratch/x", "volume": "scratch"})
        self.assertEqual(self.ask()[1]["workplace"]["at"], os.getcwd())
        self.assertEqual(self.ask("--at", "/x", "--volume", "scratch")[0], 2)

    def test_the_folder_really_decides(self):
        """With the real search for the volume: the same call, different folders, different answers."""
        here = volume("here", path="/")
        gone = volume("gone", path=self.path("gone"))
        self.states = {"here": mounted(100, dev=os.stat(self.root).st_dev), "gone": absent()}
        os.symlink(self.path("gone", "code"), self.path("link"))
        os.makedirs(self.path("sub", "deep"))
        os.symlink(self.path("sub"), self.path("sub", "deep", "up"))
        with mock.patch.object(environment, "locate", REAL_LOCATE):
            for folder, name, expected in ((self.root, "here", 0), (self.path("gone", "x"), "gone", 3), (self.path("link", "x"), "gone", 3),
                                           (self.path("sub", "deep", "up", "..", "gone", "x"), "gone", 3)):
                with self.subTest(folder=folder):
                    code, data, _ = self.ask("--at", folder, volumes=[here, gone])
                    self.assertEqual((code, data["workplace"]["volume"]), (expected, name))
                    with mock.patch("os.getcwd", lambda: folder):
                        code, data, _ = self.ask(volumes=[here, gone])
                    self.assertEqual((code, data["workplace"]["volume"]), (expected, name))

    def test_below_the_brake_nothing_starts(self):
        # The brake is 15 GiB, the reserve only 10.
        self.states["scratch"] = mounted(18)
        self.assertEqual(self.ask()[0], 0)
        code, data, _ = self.ask(stage_gib=BRAKE_15)
        self.assertEqual(code, 11)
        self.assertIn("reserve of 15.0 GiB", data["own"]["rejected"][0]["reason"])

    def test_proposed_clean_up_means_wait(self):
        keep = self.text("keep.txt", "/made-up/precious\n")
        Journal(self.path("state")).append(measurement(time.time(), 18, {"A": 9}))
        self.states["scratch"] = mounted(18)
        here = {"keep_lists": [keep], "stage_gib": BRAKE_15}
        code, data, _ = self.ask(**here)
        self.assertEqual((code, data["own"]["rejected"][0]["code"]), (10, "after_cleanup"))
        self.assertEqual(self.ask(need="12G", **here)[0], 11)
        elsewhere = [volume(), volume("other", role="cold", path="/made-up/A")]
        self.states["other"] = mounted(1)
        self.assertEqual(self.ask(volumes=elsewhere, **here)[0], 11)

    def test_object_storage_alone_is_never_a_yes(self):
        self.states["scratch"] = mounted(1)
        store = [{"name": "bucket", "provider": "s3-compatible", "role": "cold"}]
        code, data, _ = self.ask(kind="archive", object_storage=store)
        self.assertEqual((code, data["volume"], data["suggestion"]), (11, None, None))

    def test_usage_errors(self):
        for args in (("--need", "much"), ("--need", "50"), ("--files", "0"), ("--ttl", "soon"), ("--lease",),
                     ("--lease", "--owner", "me", "--ttl", "30d")):
            with self.subTest(args=args):
                self.assertEqual(self.ask(*args)[0], 2)
        self.assertEqual(self.ask(volumes=[])[0], 2)

    def test_lease_is_taken_only_with_a_yes(self):
        code, data, _ = self.ask("--lease", "--owner", "me")
        self.assertEqual((code, data["lease"]["volume"], data["lease"]["size"]), (0, "scratch", 5 * GIB))
        code, data, _ = self.ask("--lease", "--owner", "me", need="200G")
        self.assertEqual((code, data["lease"]), (11, None))
        code, data, _ = self.ask("--lease", "--owner", "me", checks=[check("raise SystemExit(11)")])
        self.assertEqual((code, data["lease"]), (11, None))
        active, _ = LeaseStore(self.path("state")).snapshot()
        self.assertEqual(len(active), 1)

    def test_lease_respects_the_leases_of_others(self):
        LeaseStore(self.path("state")).reserve("other", "build", 88 * GIB, 600, lambda active: "scratch")
        code, data, _ = self.ask("--lease", "--owner", "me")
        self.assertEqual((code, data["lease"]), (10, None))

    def test_damaged_lease_file_is_not_measurable(self):
        os.makedirs(self.path("state"))
        self.text("state/leases.json", "{")
        self.assertEqual(self.ask()[0], 3)

    def test_strictest_answer_wins(self):
        for exit_code, expected in ((0, 0), (10, 10), (11, 11), (7, 3)):
            with self.subTest(exit_code=exit_code):
                code, data, _ = self.ask(checks=[check("raise SystemExit(%d)" % exit_code)])
                self.assertEqual(code, expected)
                self.assertEqual(data["checks"][0]["exit_code"], exit_code)
        self.states["scratch"] = mounted(1)
        self.assertEqual(self.ask(checks=[check("")])[0], 11)

    def test_required_check_without_answer_is_never_a_yes(self):
        for bad in (check("", argv=["/made-up/no-such-command"]), check("import time; time.sleep(60)", timeout_s=1)):
            with self.subTest(argv=bad["argv"]):
                code, data, _ = self.ask(checks=[bad, check("", name="second")])
                self.assertEqual((code, data["answer"], data["own"]["decision"]), (3, "unknown", "yes"))

    def test_not_measurable_shows_the_reason_of_the_check(self):
        for exit_map in ({"0": "yes"}, {"0": "yes", "3": "not_measurable"}):
            with self.subTest(exit_map=exit_map):
                c = check("print('disk is asleep'); raise SystemExit(3)", exit_map=exit_map)
                path = self.environment_file(checks=[c])
                code, _, err = self.cli("can-start", "--need", "5G", "--kind", "build", "--config", path)
                self.assertEqual(code, 3)
                self.assertIn("check house-check: unknown (disk is asleep", err)

    def test_optional_check_without_answer_is_a_warning(self):
        code, data, answer = self.ask(checks=[check("raise SystemExit(7)", required=False)])
        self.assertEqual((code, data["checks"][0]["answer"]), (0, "unknown"))
        self.assertIn("house-check", answer["warnings"][0])
        self.assertEqual(self.ask(checks=[check("raise SystemExit(11)", required=False)])[0], 11)

    def test_compare_shows_both_and_changes_nothing(self):
        code, data, _ = self.ask("--compare", checks=[check("raise SystemExit(10)"), check("", name="second")])
        self.assertEqual(code, 10)
        self.assertEqual([(r["check_answer"], r["own_answer"], r["relation"]) for r in data["compare"]],
                         [("wait", "yes", "looser"), ("yes", "yes", "same")])
        self.assertTrue(data["compare_failed"])

    def test_compare_looser_is_never_exit_0(self):
        for exit_code in (10, 11):
            for required in (True, False):
                with self.subTest(exit_code=exit_code, required=required):
                    c = check("raise SystemExit(%d)" % exit_code, required=required)
                    code, data, _ = self.ask("--compare", checks=[c])
                    self.assertEqual((code, data["compare_failed"]), (exit_code, True))

    def test_compare_stricter_names_the_reason(self):
        self.states["scratch"] = mounted(1)
        code, data, _ = self.ask("--compare", checks=[check("")])
        row = data["compare"][0]
        self.assertEqual((code, row["relation"], data["compare_failed"]), (11, "stricter", False))
        self.assertIn("scratch: needs 5.0 GiB", row["reasons"][0])
        self.assertEqual(data["reasons"], row["reasons"])

    def test_compare_without_an_answer_proves_nothing(self):
        code, data, _ = self.ask("--compare", checks=[check("raise SystemExit(7)")])
        self.assertEqual((code, data["compare"][0]["relation"]), (3, "no answer"))
        self.assertIn("nothing to compare", self.ask("--compare")[2]["warnings"][0])

    def test_reasons_name_the_check_that_refused(self):
        data = self.ask(checks=[check("print('too busy'); raise SystemExit(10)")])[1]
        self.assertEqual((data["reasons"], data["path"]), (["check house-check says wait: too busy"], None))
        data = self.ask()[1]
        self.assertEqual((data["reasons"], data["path"]), ([], "/made-up/scratch"))

    def test_config_writable_by_others_runs_nothing(self):
        marker = self.path("ran")
        path = self.environment_file(checks=[check("open(%r, 'w')" % marker)])
        os.chmod(path, 0o666)
        code, _, err = self.cli("can-start", "--need", "5G", "--kind", "build", "--config", path)
        self.assertEqual(code, 2)
        self.assertIn("writable by others", err)
        self.assertFalse(os.path.exists(marker))

    def test_text_output(self):
        path = self.environment_file(checks=[check("print('plenty')")])
        code, out, _ = self.cli("can-start", "--need", "5G", "--kind", "build", "--compare", "--config", path)
        self.assertEqual(code, 0)
        for part in ("yes: 5.0 GiB for build on scratch", "only for that volume, below /made-up/scratch", "scratch: fits, 95.0 GiB free", "house-check: yes (plenty)", "own answer for scratch is yes: same"):
            self.assertIn(part, out)


class Checks(EnvironmentCase):
    def run_one(self, code="", volume=None, **more):
        return checks.run_check(check(code, **more), {"need_bytes": 42, "kind": "build", "volume": volume})

    def test_placeholders_are_whole_arguments(self):
        c = check("import sys; print(sys.argv[1:])")
        c["argv"] += ["{need_bytes}", "{kind}", "{volume}", "; echo $HOME"]
        result = checks.run_check(c, {"need_bytes": 42, "kind": "build", "volume": "my disk"})
        self.assertEqual(result["first_line"], "['42', 'build', 'my disk', '; echo $HOME']")

    def test_placeholder_without_value_is_unknown(self):
        c = check("")
        c["argv"].append("{volume}")
        self.assertEqual(checks.run_check(c, {"need_bytes": 1, "kind": "build", "volume": None})["answer"], "unknown")

    def test_timeout_ends_the_check_and_its_children(self):
        beat = self.path("beat")
        child = "import time\nfor i in range(600):\n    open(%r, 'a').write('x')\n    time.sleep(0.1)" % beat
        code = "import subprocess, sys; subprocess.run([sys.executable, '-c', %r])" % child
        started = time.monotonic()
        result = self.run_one(code, timeout_s=3)
        self.assertEqual((result["answer"], result["reason"]), ("unknown", "no answer in time"))
        self.assertLess(time.monotonic() - started, 20)
        # The child of the check wrote a beat until now, and must have stopped.
        before = os.path.getsize(beat)
        time.sleep(1)
        self.assertGreater(before, 0)
        self.assertEqual(os.path.getsize(beat), before)

    def test_missing_command_is_unknown(self):
        self.assertEqual(self.run_one(argv=[self.path("nope")])["answer"], "unknown")

    def test_output_is_one_short_clean_line(self):
        line = self.run_one("print('\\x1b' + 'a' * 500); print('second')")["first_line"]
        self.assertEqual(len(line), checks.FIRST_LINE_LIMIT)
        self.assertNotIn("\x1b", line)
        self.assertNotIn("second", line)

    def test_first_line_is_the_reason(self):
        loud = "import sys; print('from stdout'); print('from stderr', file=sys.stderr); sys.exit(11)"
        for code, reason in ((loud, "from stdout"), ("raise SystemExit('from stderr')", "from stderr"),
                             ("raise SystemExit(11)", "exit code 11, without any output")):
            with self.subTest(code=code):
                result = self.run_one(code, exit_map={"1": "no", "11": "no"})
                self.assertEqual((result["answer"], result["reason"]), ("no", reason))

    def test_a_silent_code_still_shows_the_first_line(self):
        for code, reason in (("print('disk is asleep'); raise SystemExit(3)", "disk is asleep (exit code 3 is not in exit_map)"),
                             ("raise SystemExit(3)", "exit code 3 is not in exit_map")):
            with self.subTest(code=code):
                result = self.run_one(code)
                self.assertEqual((result["answer"], result["reason"]), ("unknown", reason))

    def test_a_check_can_say_not_measurable_on_purpose(self):
        for code, reason in (("print('disk is asleep'); raise SystemExit(3)", "disk is asleep"),
                             ("raise SystemExit(3)", "exit code 3, without any output")):
            with self.subTest(code=code):
                result = self.run_one(code, exit_map={"0": "yes", "3": "not_measurable"})
                self.assertEqual((result["answer"], result["reason"]), ("unknown", reason))

    def test_strictness_order(self):
        self.assertEqual(checks.strictest([]), "yes")
        self.assertEqual(checks.strictest(["yes", "unknown", "wait"]), "unknown")
        self.assertEqual(checks.strictest(["unknown", "no"]), "no")

    def test_config_folder_writable_by_others(self):
        path = self.environment_file()
        os.chmod(path, 0o600)
        self.assertIsNone(checks.config_file_problem(path))
        os.chmod(self.root, 0o777)
        self.assertIn("folder", checks.config_file_problem(path))


if __name__ == "__main__":
    unittest.main()
