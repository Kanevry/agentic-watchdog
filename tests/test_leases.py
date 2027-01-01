import json
import os
import stat
import subprocess
import sys
import unittest

from agentic_watchdog.leases import LeaseDenied, LeaseError, LeaseStore
from tests.helpers import GIB, TempCase

# One of two processes that want the last 5 bytes at the same moment.
RACER = """
import sys, time
from agentic_watchdog.leases import LeaseStore
def choose(active):
    time.sleep(0.5)
    return "scratch" if sum(x["size"] for x in active) + 5 <= 5 else None
print("ready", flush=True)
sys.stdin.readline()
lease = LeaseStore(sys.argv[1], lock_timeout=60).reserve(sys.argv[2], "build", 5, 600, choose)
print("got" if lease else "none")
"""


class Leases(TempCase):
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        self.store = LeaseStore(self.path("state"), clock=lambda: self.now)

    def add(self, owner="me", ttl=60):
        return self.store.reserve(owner, "build", 5 * GIB, ttl, lambda active: "scratch")

    def test_add_list_release(self):
        lease = self.add()
        self.assertEqual(self.store.snapshot(), ([lease], []))
        self.assertEqual(self.store.release(lease["id"], "me"), lease)
        self.assertEqual(self.store.snapshot(), ([], []))

    def test_only_the_owner_releases(self):
        lease = self.add()
        for lease_id, owner in ((lease["id"], "other"), ("nope", "me")):
            with self.subTest(owner=owner), self.assertRaises(LeaseDenied):
                self.store.release(lease_id, owner)
        self.assertEqual(len(self.store.snapshot()[0]), 1)

    def test_expired_leases_are_reported_then_forgotten(self):
        self.add()
        self.now += 60
        active, expired = self.store.snapshot()
        self.assertEqual((len(active), len(expired)), (0, 1))
        seen = []
        self.store.reserve("b", "build", 1, 60, lambda a: seen.append(a) or "scratch")
        self.assertEqual(seen, [[]])
        self.assertEqual(len(self.store.snapshot()[1]), 1)
        self.now += 2 * 86400
        self.add()
        self.assertEqual(self.store.snapshot()[1], [])

    def test_nothing_is_written_without_a_volume(self):
        self.assertIsNone(self.store.reserve("me", "build", 1, 60, lambda active: None))
        self.assertFalse(os.path.exists(self.store.path))

    def test_bad_requests(self):
        for owner, size, ttl in (("", 1, 60), (None, 1, 60), ("a\nb", 1, 60), ("me", 0, 60), ("me", 1, 0), ("me", 1, 8 * 86400)):
            with self.subTest(owner=owner, size=size, ttl=ttl), self.assertRaises(ValueError):
                self.store.reserve(owner, "build", size, ttl, lambda active: "scratch")

    def test_damaged_file_is_not_an_empty_one(self):
        self.add()
        negative = json.dumps({"version": 1, "leases": [dict(self.store.snapshot()[0][0], size=-5)]})
        endless = json.dumps({"version": 1, "leases": [dict(self.store.snapshot()[0][0], expires_at=float("nan"))]})
        for content in (negative, endless, "", "{", "[]", '{"version": 1, "leases": [{}]}', '{"version": 9, "leases": []}'):
            self.text("state/leases.json", content)
            with self.subTest(content=content):
                with self.assertRaises(LeaseError):
                    self.store.snapshot()
                with self.assertRaises(LeaseError):
                    self.add()

    def test_folder_is_private(self):
        self.add()
        self.assertEqual(stat.S_IMODE(os.stat(self.path("state")).st_mode), 0o700)

    def test_held_lock_gives_up(self):
        def choose(active):
            with self.assertRaisesRegex(LeaseError, "another process holds the lease lock"):
                LeaseStore(self.path("state"), lock_timeout=0.1).release("x", "me")
            seen.append(True)
            return None
        seen = []
        self.store.reserve("me", "build", 1, 60, choose)
        self.assertEqual(seen, [True])

    def test_two_processes_do_not_both_get_the_last_space(self):
        racers = [subprocess.Popen([sys.executable, "-c", RACER, self.path("state"), name], text=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE) for name in ("a", "b")]
        for racer in racers:
            self.assertEqual(racer.stdout.readline(), "ready\n")
        for racer in racers:
            racer.stdin.write("go\n")
            racer.stdin.flush()
        answers = [racer.communicate(timeout=60)[0].strip() for racer in racers]
        self.assertEqual(sorted(answers), ["got", "none"])
        self.assertEqual(len(LeaseStore(self.path("state")).snapshot()[0]), 1)


if __name__ == "__main__":
    unittest.main()
