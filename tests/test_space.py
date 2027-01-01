import os
import stat
import unittest

from agentic_watchdog import space
from agentic_watchdog.journal import Journal
from tests.helpers import GIB, HOUR, NOW, TempCase, measurement


class Stage(unittest.TestCase):
    def test_limits_belong_to_the_better_stage(self):
        limits = {"cheapest": 40, "budget": 25, "brake": 15}
        for free, want in ((41, 0), (40, 0), (39.9, 1), (25, 1), (24.9, 2), (15, 2), (14.9, 3), (0, 3)):
            self.assertEqual(space.stage(free * GIB, limits), want, free)


class Forecast(unittest.TestCase):
    def test_the_worse_rate_counts(self):
        f = space.forecast([measurement(NOW - 24 * HOUR, 54), measurement(NOW - 8 * HOUR, 46), measurement(NOW, 30)], 20)
        self.assertEqual((f["trend"], f["loss_per_hour"]["24h"] / GIB, f["loss_per_hour"]["8h"] / GIB), ("shrinking", 1, 2))
        self.assertAlmostEqual(f["hours"], 5)

    def test_other_trends(self):
        old = measurement(NOW - 8 * HOUR, 30)
        self.assertEqual(space.forecast([old, measurement(NOW, 31)], 20)["trend"], "not shrinking")
        self.assertEqual(space.forecast([old, measurement(NOW, 19)], 20)["trend"], "already below")

    def test_too_little_history_is_not_measurable(self):
        for entries in ([], [measurement(NOW, 30)], [measurement(NOW - 4 * HOUR, 60), measurement(NOW, 30)],
                        [{"type": "measurement", "t": NOW}]):
            f = space.forecast(entries, 20)
            self.assertEqual((f["trend"], f["hours"]), ("not measurable", None))


class JournalFile(TempCase):
    def test_appends_and_reads_back_in_time_order(self):
        j = Journal(self.path("state"))
        self.assertEqual(j.read(), ([], 0))
        j.append({"type": "x", "t": 2})
        j.append({"type": "x", "t": 1})
        self.assertEqual([e["t"] for e in j.read()[0]], [1, 2])
        self.assertEqual(stat.S_IMODE(os.stat(j.path).st_mode), 0o600)

    def test_a_cut_off_line_costs_only_itself(self):
        j = Journal(self.path("state"))
        j.append({"type": "x", "t": 1})
        with open(j.path, "ab") as f:
            f.write(b'{"type": "x", "t"')
        j.append({"type": "x", "t": 3})
        entries, broken = j.read()
        self.assertEqual(([e["t"] for e in entries], broken), ([1, 3], 1))


if __name__ == "__main__":
    unittest.main()
