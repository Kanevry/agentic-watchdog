"""Acceptance cases: `can-start` next to an existing check that a machine already has.

Written from the promised behaviour, not from the code. The rule for space: the
own answer is never looser than the existing check. It may be stricter, but then
the output names the reason. Load, memory and the number of runs belong to the
existing check.

Every measurement and every limit is made up. The existing check is a small
script in a temporary folder. It speaks about the internal volume, so the work
also happens there, unless a case names another one with --volume.
"""
import json
import os
import subprocess
import sys
import time
import unittest
from collections import namedtuple
from unittest import mock

from agentic_watchdog import environment
from tests.helpers import GIB, TempCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESERVE_GIB = 20
NEED = 5 * GIB
ROUNDS = 30

# Asks "is the minimum free now?", not "is it still free after the work?". Code 11 is a
# no because of space, code 13 a no for any other reason.
EXISTING_CHECK = """\
. "$1"
if [ "${SKIP_CHECKS:-0}" = 1 ]; then echo "skipped, nothing measured"; exit 0; fi
if [ -z "$FREE" ]; then echo "free space is not measurable"; exit 3; fi
if [ "$FREE" -lt "$MINIMUM" ]; then echo "space: $FREE bytes free, minimum is $MINIMUM"; exit 11; fi
if [ "$PROCESSOR_IDLE" -lt 25 ]; then echo "processor: $PROCESSOR_IDLE percent idle"; exit 13; fi
if [ "$MEMORY_FREE" -lt 15 ]; then echo "memory: $MEMORY_FREE percent free"; exit 13; fi
if [ "$RUNS" -ge 4 ]; then echo "runs: $RUNS are active"; exit 13; fi
if [ "$PROCESSES" -ge 80 ]; then echo "processes: $PROCESSES percent of the limit"; exit 13; fi
echo "all fine"
"""
# What a machine would list under `checks`: the existing check, never skipped.
WRAPPER = 'unset SKIP_CHECKS\nexec /bin/sh "$1" "$2"\n'

# One agent in its own process. The pause between measuring and reserving gives
# a missing lock every chance to show.
AGENT = """\
import json, sys, time
from agentic_watchdog import cli, environment
states = json.loads(sys.argv[1])
def measured(volumes, *args, **more):
    time.sleep(0.05)
    return {v["name"]: states[v["name"]] for v in volumes}
environment.live_state = measured
environment.locate = lambda path, volumes, states: ("internal", None)
print("ready", flush=True)
sys.stdin.readline()
sys.exit(cli.main(sys.argv[2:]))
"""

Result = namedtuple("Result", "code data human")


def free(amount):
    return {"state": "mounted", "free": int(amount), "total": 1000 * GIB, "read_only": False, "reason": None}


def missing(state, reason):
    return {"state": state, "free": None, "total": None, "read_only": None, "reason": reason}


class ExistingCheckCase(TempCase):
    def setUp(self):
        super().setUp()
        self.states = {}
        self.external_declared = False
        self.reserve_gib = RESERVE_GIB
        self.script = self.text("existing_check.sh", EXISTING_CHECK)
        self.wrapper = self.text("wrapper.sh", WRAPPER)
        self.facts = self.path("facts")
        self.check_argv = ["/bin/sh", self.wrapper, self.script, self.facts]
        self.check_timeout = 20
        self.check_fields = {}
        patcher = mock.patch.object(
            environment, "live_state",
            lambda volumes, *args, **more: {v["name"]: self.states[v["name"]] for v in volumes})
        patcher.start()
        self.addCleanup(patcher.stop)
        workplace = mock.patch.object(environment, "locate", lambda path, volumes, states: ("internal", None))
        workplace.start()
        self.addCleanup(workplace.stop)
        self.measure(33 * GIB)

    def measure(self, amount, processor_idle=80, memory_free=60, runs=1, processes=10):
        """The same made-up free space for the existing check and for the tool. None: not measurable."""
        self.states["internal"] = missing("unknown", "no answer in time") if amount is None else free(amount)
        self.text("facts", "FREE=%s\nMINIMUM=%d\nPROCESSOR_IDLE=%d\nMEMORY_FREE=%d\nRUNS=%d\nPROCESSES=%d\n" % (
            "" if amount is None else int(amount), self.reserve_gib * GIB, processor_idle, memory_free, runs,
            processes))

    def external(self, state):
        self.external_declared = True
        self.states["external"] = state

    def configuration(self, checks=True, **more):
        volumes = [{"name": "internal", "path": "/made-up/internal", "role": "hot", "kind": "internal",
                    "filesystem": "apfs", "reserve_gib": self.reserve_gib}]
        if self.external_declared:
            volumes.append({"name": "external", "path": "/made-up/external", "role": "work", "kind": "external",
                            "filesystem": "apfs", "reserve_gib": 10})
        reserve = self.reserve_gib
        raw = {"machine": "test", "volume": "/made-up/internal", "state_dir": self.path("state"), "classes": [],
               "stage_gib": {"cheapest": reserve + 20, "budget": reserve + 10, "brake": reserve}, "volumes": volumes}
        if checks:
            raw["checks"] = [dict({"name": "existing check", "argv": self.check_argv, "timeout_s": self.check_timeout,
                                   "exit_map": {"0": "yes", "11": "no", "13": "no_other"}}, **self.check_fields)]
        raw.update(more)
        return self.config_file(raw)

    def json_answer(self, *args):
        code, out, _ = self.cli(*args, "--json")
        answer = json.loads(out)
        self.assertEqual(answer["ok"], code not in (2, 3))
        return code, answer["data"]

    def both_outputs(self, *args):
        code, data = self.json_answer(*args)
        human_code, out, err = self.cli(*args)
        self.assertEqual(human_code, code)
        return Result(code, data, out + err)

    def can_start(self, *args, need=NEED, checks=True):
        return self.both_outputs("can-start", "--need", "%dB" % need, "--kind", "build", "--compare",
                                 "--config", self.configuration(checks), *args)

    def expect(self, result, check, own, code):
        row = result.data["compare"][0]
        self.assertEqual((row["check_answer"], row["own_answer"], result.code), (check, own, code), result.human)
        self.assertEqual(result.data["answer"], {0: "yes", 3: "unknown", 10: "wait", 11: "no"}[code])

    def own_reason(self, result, volume="internal"):
        """The reason for not starting, which both outputs have to name."""
        reasons = [r["reason"] for r in result.data["own"]["rejected"] if r["name"] == volume]
        self.assertEqual(len(reasons), 1)
        self.assertTrue(reasons[0])
        self.assertIn("%s: %s" % (volume, reasons[0]), result.human)
        return reasons[0]

    def stricter(self, result, volume="internal"):
        """The comparison says "stricter" and why, in both outputs. Returns the reason."""
        reason = self.own_reason(result, volume)
        row = result.data["compare"][0]
        self.assertEqual(row["relation"], "stricter")
        self.assertTrue(any(reason in text for text in row["reasons"]), row["reasons"])
        line = next(x for x in result.human.splitlines() if "compare existing check" in x)
        self.assertIn("stricter", line)
        self.assertIn(reason, line)
        return reason


class FourteenCases(ExistingCheckCase):
    def test_case_01_plenty_of_room(self):
        self.expect(self.can_start(need=1), "yes", "yes", 0)

    def test_case_02_exactly_the_reserve_is_stricter_with_a_reason(self):
        self.measure(20 * GIB)
        result = self.can_start(need=1)
        self.expect(result, "yes", "no", 11)
        self.assertIn("reserve of 20.0 GiB", self.stricter(result))

    def test_case_03_just_below_the_reserve(self):
        self.measure(19.9 * GIB)
        result = self.can_start(need=1)
        self.expect(result, "no", "no", 11)
        self.assertIn("reserve of 20.0 GiB", self.own_reason(result))

    def test_case_04_work_would_use_the_reserve_is_stricter_with_a_reason(self):
        self.measure(21 * GIB)
        result = self.can_start()
        self.expect(result, "yes", "no", 11)
        reason = self.stricter(result)
        for part in ("needs 5.0 GiB", "only 1.0 GiB", "reserve of 20.0 GiB"):
            self.assertIn(part, reason)

    def test_case_05_exactly_enough(self):
        self.measure(25 * GIB)
        self.expect(self.can_start(), "yes", "yes", 0)

    def test_case_06_reserved_by_others_is_stricter_with_a_reason(self):
        code, _, err = self.cli("lease", "add", "--volume", "internal", "--need", "10G", "--owner", "other",
                                "--purpose", "build", "--config", self.configuration())
        self.assertEqual(code, 0, err)
        result = self.can_start()
        self.expect(result, "yes", "wait", 10)
        self.assertIn("lease", self.stricter(result))
        self.assertGreater(result.data["own"]["rejected"][0]["wait_until"], time.time())

    def test_case_07_free_space_not_measurable(self):
        self.measure(None)
        result = self.can_start()
        self.expect(result, "unknown", "unknown", 3)
        self.assertIn("free space is not measurable", result.human)
        self.assertTrue(any("free space is not measurable" in text for text in result.data["reasons"]))
        self.assertIn("could not be measured", self.own_reason(result))

    def existing_check_decides(self, reason, **facts):
        self.measure(33 * GIB, **facts)
        result = self.can_start()
        self.expect(result, "no", "yes", 11)
        self.assertTrue(any(reason in text for text in result.data["reasons"]), result.data["reasons"])
        self.assertIn(reason, result.human)
        self.assertIsNone(result.data["volume"])
        self.assertEqual(result.data["compare"][0]["relation"], "outside scope (not about space)")
        self.assertFalse(result.data["compare_failed"])
        self.assertIn("outside scope (not about space)", result.human)
        self.assertNotIn("LOOSER", result.human)

    def test_case_08_existing_check_decides_on_processor(self):
        self.existing_check_decides("processor: 24 percent idle", processor_idle=24)

    def test_case_09_existing_check_decides_on_memory(self):
        self.existing_check_decides("memory: 14 percent free", memory_free=14)

    def test_case_10_existing_check_decides_on_runs(self):
        self.existing_check_decides("runs: 4 are active", runs=4)

    def test_case_11_existing_check_decides_on_processes(self):
        self.existing_check_decides("processes: 80 percent", processes=80)

    def test_case_12_existing_check_missing_or_silent(self):
        silent = self.text("silent.sh", "exec sleep 60\n")
        for reason, argv in (("could not be started", [self.path("no-such-check")]),
                             ("no answer in time", ["/bin/sh", silent])):
            with self.subTest(reason=reason):
                self.check_argv, self.check_timeout = argv, 1
                result = self.can_start()
                self.expect(result, "unknown", "yes", 3)
                self.assertIn(reason, result.human)

    def test_case_13_skip_setting_does_not_turn_the_no_around(self):
        self.measure(13 * GIB)
        bare = ["/bin/sh", self.script, self.facts]
        with mock.patch.dict(os.environ, {"SKIP_CHECKS": "1"}):
            # The made-up setting works: without the wrapper the existing check says yes.
            self.assertEqual(subprocess.run(bare, stdout=subprocess.DEVNULL).returncode, 0)
            result = self.can_start()
            self.expect(result, "no", "no", 11)
            self.assertIn("space: ", result.data["checks"][0]["first_line"])
            # Even with the bare script the own answer does not follow the setting.
            self.check_argv = bare
            self.expect(self.can_start(), "yes", "no", 11)

    def test_case_14_external_target_not_mounted(self):
        self.external(missing("unmounted", "nothing is mounted there"))
        result = self.can_start("--volume", "external")
        self.expect(result, "yes", "unknown", 3)
        self.assertIn("is not mounted", self.stricter(result, "external"))


class Comparison(ExistingCheckCase):
    """What is compared with what. The overall answer must not depend on it."""

    def row(self, result):
        return result.data["compare"][0]

    def test_space_no_as_plain_no_still_fails(self):
        self.measure(13 * GIB)
        self.external(free(500 * GIB))
        result = self.can_start("--volume", "external")
        self.expect(result, "no", "yes", 11)
        self.assertEqual((self.row(result)["relation"], result.data["compare_failed"]), ("looser", True))
        self.assertIn("LOOSER", result.human)

    def test_other_no_mapped_as_plain_no_fails_too(self):
        self.check_fields = {"exit_map": {"0": "yes", "11": "no", "13": "no"}}
        self.measure(33 * GIB, processor_idle=24)
        self.assertTrue(self.can_start().data["compare_failed"])

    def test_named_volume_is_compared_and_the_no_stays(self):
        self.check_fields = {"volume": "internal"}
        self.measure(13 * GIB)
        self.external(free(500 * GIB))
        result = self.can_start("--volume", "external")
        self.expect(result, "no", "no", 11)
        self.assertEqual((self.row(result)["relation"], result.data["compare_failed"]), ("same", False))
        self.assertEqual(self.row(result)["volume"], "internal")
        self.assertEqual(result.data["own"]["decision"], "yes")

    def test_named_volume_is_stricter_while_another_one_fits(self):
        self.check_fields = {"volume": "internal"}
        self.measure(21 * GIB)
        self.external(free(500 * GIB))
        result = self.can_start("--volume", "external")
        self.expect(result, "yes", "no", 0)
        self.assertEqual(result.data["volume"], "external")
        # The own answer is about the external volume. Only the comparison speaks about the internal one.
        self.assertEqual(self.row(result)["relation"], "stricter")
        self.assertIn("internal: needs 5.0 GiB", self.row(result)["reasons"][0])
        self.assertIn(self.row(result)["reasons"][0], result.human)

    def test_named_volume_is_measured_even_if_another_one_was_asked(self):
        self.check_fields = {"volume": "internal"}
        self.external(missing("unmounted", "nothing is mounted there"))
        result = self.can_start("--volume", "external")
        self.expect(result, "yes", "yes", 3)
        self.assertEqual(self.row(result)["relation"], "same")

    def test_own_new_lease_does_not_disturb_the_comparison(self):
        self.check_fields = {"volume": "internal"}
        self.measure(26 * GIB)  # room for this work once, not twice
        code, data = self.json_answer("can-start", "--need", "5G", "--kind", "build", "--compare", "--lease",
                                      "--owner", "me", "--config", self.configuration())
        self.assertEqual((code, data["compare"][0]["relation"]), (0, "same"))
        self.assertEqual(data["lease"]["volume"], "internal")


class NeverLooser(ExistingCheckCase):
    def test_grid_of_free_space_need_and_reserve(self):
        """The work happens on the volume the existing check measures. Plenty of room elsewhere must not hide a no."""
        self.external(free(900 * GIB))
        seen = set()
        for reserve in (1, 20, 60):
            self.reserve_gib = reserve
            minimum = reserve * GIB
            for need in (1, GIB, NEED, 100 * GIB):
                for amount in sorted({0, minimum - GIB, minimum - 1, minimum, minimum + 1, minimum + need - 1,
                                      minimum + need, minimum + need + 1, 500 * GIB}):
                    with self.subTest(reserve=reserve, need=need, free=amount):
                        self.measure(amount)
                        code, data = self.json_answer(
                            "can-start", "--need", "%dB" % need, "--kind", "build", "--compare",
                            "--config", self.configuration())
                        row = data["compare"][0]
                        check, own = row["check_answer"], row["own_answer"]
                        self.assertEqual(check, "yes" if amount >= minimum else "no")
                        seen.add((check, own))
                        if check == "no":
                            self.assertNotEqual(own, "yes", "looser than the existing check")
                            self.assertNotEqual(code, 0)
                        elif own != "yes":
                            self.assertNotEqual(code, 0)
                            self.assertEqual(row["relation"], "stricter")
                            self.assertIn("reserve", row["reasons"][0])
                        else:
                            self.assertEqual(code, 0)
        # The grid is only worth something if it meets all three situations.
        self.assertEqual(seen, {("yes", "yes"), ("yes", "no"), ("no", "no")})


class TwoAgents(ExistingCheckCase):
    def start(self, agent, owner, config, *where):
        process = subprocess.Popen(
            [sys.executable, agent, json.dumps(self.states), "can-start", "--need", "5G", "--kind", "build",
             "--lease", "--owner", owner, "--json", "--config", config] + list(where),
            cwd=ROOT, env=dict(os.environ, PYTHONPATH=ROOT), universal_newlines=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.kill()
        process.communicate()

    def test_room_for_one_goes_to_exactly_one(self):
        self.measure(28 * GIB)  # 8 GiB above the reserve: enough for 5, not for 10
        agent = self.text("agent.py", AGENT)
        for number in range(ROUNDS):
            with self.subTest(round=number):
                config = self.configuration(checks=False, state_dir=self.path("state-%d" % number))
                agents = [self.start(agent, owner, config) for owner in ("first", "second")]
                for process in agents:
                    self.assertEqual(process.stdout.readline(), "ready\n")
                for process in agents:
                    process.stdin.write("go\n")
                    process.stdin.flush()
                answers = {}
                for process in agents:
                    out, err = process.communicate(timeout=60)
                    self.assertNotIn(process.returncode, answers, "both agents got the same answer")
                    self.assertEqual(err, "")
                    answers[process.returncode] = json.loads(out)["data"]
                self.assertEqual(sorted(answers), [0, 10])
                self.assertEqual(answers[0]["lease"]["volume"], "internal")
                self.assertIsNone(answers[10]["lease"])
                self.assertIn("lease", answers[10]["own"]["rejected"][0]["reason"])
                _, data = self.json_answer("lease", "list", "--config", config)
                self.assertEqual([x["id"] for x in data["active"]], [answers[0]["lease"]["id"]])


class TwoAgentsOnSharedSpace(TwoAgents):
    """Each agent asks for its own volume, but both volumes take the same space."""

    test_room_for_one_goes_to_exactly_one = None  # not again

    def race(self, volumes):
        agent = self.text("agent.py", AGENT)
        first, second = (v["name"] for v in volumes)
        for number in range(10):
            with self.subTest(round=number):
                config = self.configuration(checks=False, state_dir=self.path("state-%d" % number),
                                            volume=volumes[0]["path"], volumes=volumes)
                agents = [self.start(agent, name, config, "--volume", name) for name in (first, second)]
                for process in agents:
                    self.assertEqual(process.stdout.readline(), "ready\n")
                for process in agents:
                    process.stdin.write("go\n")
                    process.stdin.flush()
                for process in agents:
                    _, err = process.communicate(timeout=60)
                    self.assertEqual(err, "")
                self.assertEqual(sorted(p.returncode for p in agents), [0, 10])
                _, data = self.json_answer("lease", "list", "--config", config)
                self.assertEqual(len(data["active"]), 1)

    @staticmethod
    def volume(name, **more):
        return dict({"name": name, "path": "/made-up/" + name, "role": "work", "kind": "external",
                     "filesystem": "apfs", "reserve_gib": 20}, **more)

    def test_two_volumes_of_one_pool(self):
        self.states = {n: dict(free(28 * GIB), pool="pool-1") for n in ("one", "two")}
        self.race([self.volume("one"), self.volume("two")])

    def test_two_mount_points_of_one_device(self):
        # The free space differs, so that only the device number connects them.
        self.states = {"one": dict(free(28 * GIB), dev=5), "two": dict(free(29.5 * GIB), dev=5)}
        self.race([self.volume("one"), self.volume("two")])

    def test_image_and_the_volume_it_is_stored_on(self):
        self.states = {"image": free(400 * GIB), "disk": free(28 * GIB)}
        self.race([self.volume("disk"), self.volume("image", kind="image", backed_by="disk")])


class Advise(ExistingCheckCase):
    def advise(self):
        return self.both_outputs("advise", "--need", "5G", "--kind", "worktree",
                                 "--config", self.configuration(checks=False))

    def names(self, result):
        return [t["name"] for t in result.data["targets"]]

    def rejected(self, result, name):
        reason = next(r["reason"] for r in result.data["rejected"] if r["name"] == name)
        self.assertIn("not %s: %s" % (name, reason), result.human)
        return reason

    def test_internal_tight_and_external_free(self):
        self.measure(21 * GIB)
        self.external(free(500 * GIB))
        result = self.advise()
        self.assertEqual((result.code, self.names(result)), (0, ["external"]))
        self.assertIn("1. external: ", result.human)
        self.assertIn("495.0 GiB free afterwards", result.human)
        self.assertIn("reserve of 20.0 GiB", self.rejected(result, "internal"))

    def test_unplugged_external_is_not_a_target(self):
        self.external(missing("unmounted", "nothing is mounted there"))
        for amount, targets, code in ((21, [], 3), (100, ["internal"], 0)):
            with self.subTest(internal=amount):
                self.measure(amount * GIB)
                result = self.advise()
                self.assertEqual((result.code, self.names(result)), (code, targets))
                self.assertIn("not mounted", self.rejected(result, "external"))

    def test_not_measurable_is_never_a_yes(self):
        self.measure(None)
        self.external(missing("unknown", "no answer in time"))
        result = self.advise()
        self.assertEqual((result.code, result.data["decision"], self.names(result)), (3, "unknown", []))
        code, data = self.json_answer("can-start", "--need", "1B", "--kind", "build", "--lease", "--owner", "me",
                                      "--config", self.configuration(checks=False))
        self.assertEqual((code, data["answer"], data["lease"]), (3, "unknown", None))


if __name__ == "__main__":
    unittest.main()
