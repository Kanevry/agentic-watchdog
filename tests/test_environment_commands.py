import json
import os
import time
import unittest
from unittest import mock

from agentic_watchdog import config, environment
from tests.environment_helpers import EnvironmentCase, absent, check, mounted, volume
from tests.helpers import GIB


class Commands(EnvironmentCase):
    def json(self, *args, **more):
        code, out, _ = self.cli(*args, "--json", "--config", self.environment_file(**more))
        return code, json.loads(out)

    def test_volumes(self):
        self.states["gone"] = absent()
        code, answer = self.json("volumes", volumes=[volume(), volume("gone")])
        first, second = answer["data"]["volumes"]
        self.assertEqual((code, first["free_bytes"], first["available_bytes"]), (0, 100 * GIB, 90 * GIB))
        self.assertEqual((second["state"], second["free_bytes"], second["available_bytes"]), ("unmounted", None, None))
        self.assertTrue(any("gone is unmounted" in w for w in answer["warnings"]))

    def test_volumes_text(self):
        code, out, _ = self.cli("volumes", "--config", self.environment_file())
        self.assertEqual(code, 0)
        self.assertIn("scratch (work, external): 100.0 GiB free, 90.0 GiB usable, write speed not measured", out)

    def test_advise(self):
        code, answer = self.json("advise", "--need", "5G", "--files", "40000", "--kind", "worktree")
        self.assertEqual((code, answer["data"]["targets"][0]["name"]), (0, "scratch"))
        self.states["scratch"] = mounted(1)
        self.assertEqual(self.json("advise", "--need", "5G", "--kind", "worktree")[0], 11)
        self.states["scratch"] = absent("unknown")
        self.assertEqual(self.json("advise", "--need", "5G", "--kind", "worktree")[0], 3)
        self.assertEqual(self.json("advise", "--need", "lots", "--kind", "worktree")[0], 2)

    def test_advise_and_lease_say_that_checks_were_not_asked(self):
        checks = [check("raise SystemExit(11)")]
        for args in (("advise", "--need", "5G", "--kind", "build"),
                     ("lease", "add", "--volume", "scratch", "--need", "5G", "--owner", "me", "--purpose", "build")):
            with self.subTest(args=args):
                _, answer = self.json(*args, checks=checks)
                self.assertTrue(any("did not ask the configured checks" in w and "can-start --volume" in w
                                    for w in answer["warnings"]), answer["warnings"])
                self.assertEqual(self.json(*args)[1]["warnings"], [])

    def test_advise_with_unchecked_storage_only_is_no_yes(self):
        self.states["scratch"] = mounted(1)
        store = [{"name": "bucket", "provider": "s3-compatible", "role": "cold"}]
        code, answer = self.json("advise", "--need", "5G", "--kind", "archive", object_storage=store)
        self.assertEqual((code, [t["name"] for t in answer["data"]["targets"]]), (3, ["bucket"]))

    def test_warning_and_shared_space_never_contradict(self):
        """Several mount points of one file system: they count as shared, so nothing is unclear about them."""
        names = ("scratch", "twin", "third")
        volumes = [volume(n, filesystem="btrfs") for n in names]
        self.states.update({n: mounted(100) for n in names})
        _, answer = self.json("volumes", volumes=volumes)
        self.assertEqual(answer["data"]["volumes"][0]["shares_space_with"], ["twin", "third"])
        self.assertEqual(answer["warnings"], [])
        # One with other numbers stays unclear, and is not shown as shared.
        self.states["third"] = mounted(300)
        _, answer = self.json("volumes", volumes=volumes)
        self.assertEqual(answer["data"]["volumes"][0]["shares_space_with"], ["twin"])
        self.assertEqual(len(answer["warnings"]), 1)
        self.assertIn(": scratch, third;", answer["warnings"][0])  # twin is settled, scratch stands for both

    def test_volumes_text_says_read_only_and_promises_no_room(self):
        self.states["scratch"] = mounted(100, read_only=True)
        path = self.environment_file()
        line = self.cli("volumes", "--config", path)[1].splitlines()[0]
        self.assertIn("scratch (work, external): read-only, 100.0 GiB free but not usable", line)
        self.assertNotIn("90.0 GiB", line)

    def test_volumes_names_shared_space(self):
        self.states.update(scratch=mounted(100, pool="p"), twin=mounted(100, pool="p"))
        _, answer = self.json("volumes", volumes=[volume(), volume("twin")])
        self.assertEqual(answer["data"]["volumes"][0]["shares_space_with"], ["twin"])

    def test_incomplete_journal_line_is_not_a_crash(self):
        self.text_in_state('{"type": "measurement", "t": %f, "free": 1}\n' % time.time())
        keep = self.text("keep.txt", "/made-up/precious\n")
        code, answer = self.json("plan", keep_lists=[keep])
        self.assertEqual((code, answer["ok"]), (3, False))
        self.assertIn("unreadable", answer["warnings"][0])

    def text_in_state(self, line):
        os.makedirs(self.path("state"))
        self.text("state/journal.jsonl", line)

    def test_advise_text_names_reasons(self):
        path = self.environment_file(volumes=[volume(), volume("attic", role="cold")])
        self.states["attic"] = mounted(100)
        code, out, _ = self.cli("advise", "--need", "5G", "--kind", "build", "--config", path)
        self.assertEqual(code, 0)
        self.assertIn("1. scratch: duration unknown", out)
        self.assertIn("not attic: active work does not belong on cold storage", out)

    def test_lease_round_trip(self):
        add = ("lease", "add", "--volume", "scratch", "--owner", "me", "--purpose", "build", "--need")
        code, answer = self.json(*add, "80G")
        self.assertEqual(code, 0)
        lease_id = answer["data"]["lease"]["id"]
        code, answer = self.json(*add, "20G")
        self.assertEqual((code, answer["data"]["lease"]), (10, None))
        self.assertEqual(self.json(*add, "200G")[0], 11)
        self.assertEqual(len(self.json("lease", "list")[1]["data"]["active"]), 1)
        self.assertEqual(self.json("lease", "release", lease_id, "--owner", "other")[0], 2)
        self.assertEqual(self.json("lease", "release", lease_id, "--owner", "me")[0], 0)
        self.assertEqual(self.json("lease", "list")[1]["data"]["active"], [])

    def test_lease_usage_errors(self):
        add = ("lease", "add", "--owner", "me", "--purpose", "x", "--need", "1G", "--volume")
        self.assertEqual(self.json(*add, "nowhere")[0], 2)
        self.assertEqual(self.json(*add, "scratch", "--ttl", "never")[0], 2)
        self.assertEqual(self.json("lease")[0], 2)

    def test_init_prints_a_usable_config(self):
        self.states["internal"] = mounted(100)
        with mock.patch.object(environment, "mount_table", lambda: "/dev/a / ext4 rw 0 0\n"), mock.patch("sys.platform", "linux"):
            code, out, err = self.cli("init")
        self.assertEqual(code, 0)
        self.assertEqual(config.validate(json.loads(out))["volumes"][0]["path"], "/")
        self.assertIn("guessed", err)
        with mock.patch.object(environment, "mount_table", lambda: None):
            self.assertEqual(self.cli("init")[0], 3)


if __name__ == "__main__":
    unittest.main()
