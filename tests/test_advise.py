import unittest

from agentic_watchdog import advise as rules
from agentic_watchdog.advise import advise, estimate_seconds
from tests.environment_helpers import absent, lease, mounted, volume
from tests.helpers import GIB

STORE = {"name": "bucket", "provider": "s3-compatible", "role": "cold"}


class Advise(unittest.TestCase):
    def ask(self, kind, *volumes, need=5, states=None, leases=(), stores=(), **more):
        states = states or {v["name"]: mounted(500, pool=v["name"]) for v in volumes}
        return advise(need * GIB, kind, {"volumes": list(volumes), "object_storage": list(stores)}, states, list(leases), **more)

    def names(self, *args, **more):
        return [t["name"] for t in self.ask(*args, **more)["targets"]]

    def codes(self, *args, **more):
        return {r["name"]: r["code"] for r in self.ask(*args, **more)["rejected"]}

    def test_active_work_never_goes_to_cold_or_object_storage(self):
        for kind in ("worktree", "build", "deps", "cache", "temp"):
            with self.subTest(kind=kind):
                answer = self.ask(kind, volume(role="cold", accepts=[kind]), stores=[STORE])
                self.assertEqual((answer["decision"], answer["targets"]), ("no", []))
                self.assertEqual({r["code"] for r in answer["rejected"]}, {"active_on_cold"})

    def test_ranking_follows_the_role(self):
        volumes = [volume(r, role=r) for r in ("hot", "work", "bulk", "cold")]
        self.assertEqual(self.names("worktree", *volumes), ["work", "hot", "bulk"])
        self.assertEqual(self.names("archive", *volumes), ["cold", "bulk", "work", "hot"])
        self.assertEqual(self.names("media", *volumes), ["bulk", "cold", "work", "hot"])

    def test_faster_target_first_and_unmeasured_last(self):
        volumes = [volume("a"), volume("b", write_mib_s=10), volume("c", write_mib_s=100)]
        self.assertEqual(self.names("cache", *volumes), ["c", "b", "a"])

    def test_small_files_on_fat_or_slow_network(self):
        for more in ({"filesystem": "exfat"}, {"filesystem": "FAT32"}, {"kind": "network"}, {"kind": "network", "small_files_s": 2}):
            with self.subTest(more=more):
                v = volume(role="bulk", **more)
                self.assertEqual(self.codes("worktree", v), {"scratch": "small_files"})
                packed = self.ask("archive", v, need=1, files=40000)["targets"][0]
                self.assertTrue(packed["pack_first"])
                self.assertIn("pack", packed["notes"][0])
        self.assertEqual(self.codes("worktree", volume(kind="network", small_files_s=900)), {})

    def test_many_large_files_need_no_packing(self):
        self.assertFalse(self.ask("media", volume(role="bulk", filesystem="exfat"), need=50, files=5000)["targets"][0]["pack_first"])

    def test_fat32_cannot_hold_a_large_single_file(self):
        v = volume(role="bulk", filesystem="vfat")
        self.assertEqual(self.codes("archive", v, files=1), {"scratch": "file_too_large"})
        self.assertEqual(self.codes("archive", v, files=1, need=3), {})

    def test_config_accepts_and_rejects(self):
        self.assertEqual(self.codes("build", volume(accepts=["cache"])), {"scratch": "not_accepted"})
        self.assertEqual(self.codes("build", volume(rejects=["build"])), {"scratch": "rejects_kind"})

    def test_absent_volume_is_named_and_not_counted(self):
        for state in ("unmounted", "unknown"):
            with self.subTest(state=state):
                answer = self.ask("build", volume(), states={"scratch": absent(state)})
                self.assertEqual((answer["decision"], answer["rejected"][0]["code"]), ("unknown", state))
        self.assertEqual(self.ask("build", volume(), states={"other": mounted(1)})["decision"], "unknown")

    def test_read_only_volume(self):
        self.assertEqual(self.codes("build", volume(), states={"scratch": mounted(500, read_only=True)}), {"scratch": "read_only"})

    def test_leases_count_before_the_reserve(self):
        held = [lease(40, 100), lease(40, 200), lease(40, 300, volume="other")]
        states = {"scratch": mounted(100, pool="scratch"), "other": mounted(300, pool="other")}
        other = volume("other", role="cold")
        self.assertEqual(self.ask("build", volume(), other, states=states, leases=held, need=10)["targets"][0]["free_after"], 10 * GIB)
        waiting = self.ask("build", volume(), other, states=states, leases=held, need=50)
        self.assertEqual((waiting["decision"], waiting["rejected"][0]["wait_until"]), ("wait", 100))
        self.assertEqual(self.ask("build", volume(), other, states=states, leases=held, need=90)["rejected"][0]["wait_until"], 200)
        self.assertEqual(self.ask("build", volume(), other, states=states, leases=held, need=91)["decision"], "no")

    def test_proposed_clean_up_means_wait(self):
        more = {"states": {"scratch": mounted(12)}, "need": 5}
        self.assertEqual(self.ask("build", volume(), reclaimable={"scratch": 3 * GIB}, **more)["decision"], "wait")
        self.assertEqual(self.ask("build", volume(), reclaimable={"scratch": 2 * GIB}, **more)["decision"], "no")

    def test_volumes_of_one_pool_share_reserve_and_leases(self):
        a, b = volume("a", reserve_gib=10), volume("b", reserve_gib=20)
        same = {"a": mounted(60, pool="p"), "b": mounted(60, pool="p")}
        held = [lease(30, 100, volume="b")]
        self.assertEqual(self.codes("build", a, b, states=same, leases=held, need=15), {"a": "leased", "b": "leased"})
        apart = {"a": mounted(60, pool="p"), "b": mounted(60, pool="q")}
        self.assertEqual(self.names("build", a, b, states=apart, leases=held, need=15), ["a"])

    def test_one_device_is_one_space_whatever_the_numbers_say(self):
        """Two looks at a busy device can differ. Different `pool` texts do not split it either."""
        for more in ({}, {"pool": "x"}):
            a, b = volume("a", **more), volume("b", **(more and {"pool": "y"}))
            states = {"a": mounted(60, dev=7), "b": mounted(50, dev=7)}
            with self.subTest(more=more):
                self.assertEqual(self.codes("build", a, b, states=states, leases=[lease(30, 100, volume="b")], need=15)["a"], "leased")

    def test_lease_on_a_volume_that_gives_no_answer_counts_everywhere(self):
        a, b = volume("a", filesystem="ext4"), volume("b", filesystem="ext4")
        for state, code in (("unknown", "leased"), ("unmounted", None)):
            with self.subTest(state=state):
                states = {"a": mounted(60), "b": absent(state)}
                self.assertEqual(self.codes("build", a, b, states=states, leases=[lease(40, 100, volume="b")], need=15).get("a"), code)

    def test_lease_on_an_image_counts_everywhere_if_its_place_is_unclear(self):
        home, disk, image = volume("home", filesystem="ext4"), volume("disk", filesystem="ext4"), volume("image", kind="image", backed_by="disk")
        held = [lease(40, 100, volume="image")]
        for place in (absent("unknown"), absent("unmounted")):
            with self.subTest(place=place["state"]):
                states = {"home": mounted(60), "disk": place, "image": mounted(400)}
                self.assertEqual(self.codes("build", home, disk, image, states=states, leases=held, need=15)["home"], "leased")
        alone = volume("image", kind="image")
        states = {"home": mounted(60), "image": mounted(400)}
        answer = self.ask("build", home, alone, states=states, leases=held, need=15)
        self.assertEqual((answer["decision"], {r["name"]: r["code"] for r in answer["rejected"]}), ("wait", {"home": "leased", "image": "unknown"}))

    def datasets(self, filesystem, **pool):
        """Two parts of one pool. Each reports a size of its own, and the same free space."""
        volumes = [volume(n, path=p, filesystem=filesystem, **({"pool": pool[n]} if n in pool else {})) for n, p in (("root", "/"), ("home", "/home"))]
        return volumes, {"root": mounted(100, total=500 * GIB), "home": mounted(100, total=300 * GIB)}

    def test_startup_disk_without_an_answer_carries_a_warning(self):
        disk = volume("disk", path="/")
        for more, count in (({"unsure": True, "image": False}, 1), ({"image": False, "pool": "disk3"}, 0)):
            self.assertEqual(len(rules.sharing_warnings([disk], {"disk": mounted(60, **more)})), count)

    def test_leases_count_on_both_if_they_may_share_their_space(self):
        for filesystem in ("zfs", "btrfs", "apfs"):
            volumes, states = self.datasets(filesystem)
            for asked, held in (("root", "home"), ("home", "root")):
                with self.subTest(filesystem=filesystem, asked=asked):
                    answer = self.ask("build", *volumes, states=states, leases=[lease(80, 100, volume=held)], need=50, only=asked)
                    self.assertEqual(answer["decision"], "wait")
                    self.assertIn("leases on %s count here too" % held, answer["rejected"][0]["reason"])
                    self.assertEqual(self.ask("build", *volumes, states=states, need=50, only=asked)["decision"], "yes")
        volumes, states = self.datasets("ext4")
        self.assertEqual(self.ask("build", *volumes, states=states, leases=[lease(80, 100, volume="home")], need=50, only="root")["decision"], "yes")

    def test_two_leases_in_places_that_may_share(self):
        volumes, states = self.datasets("zfs")
        volumes.append(volume("data", filesystem="zfs"))
        states["data"] = mounted(100, total=900 * GIB)
        held = [lease(30, 100, volume="home"), lease(30, 200, volume="data")]
        self.assertEqual(self.ask("build", *volumes, states=states, leases=held, need=30, only="root")["decision"], "yes")
        answer = self.ask("build", *volumes, states=states, leases=held, need=31, only="root")
        self.assertEqual((answer["decision"], answer["rejected"][0]["wait_until"]), ("wait", 100))

    def test_higher_reserve_counts_if_they_may_share(self):
        volumes, states = self.datasets("zfs")
        volumes[1]["reserve_gib"] = 40
        self.assertEqual(self.ask("build", *volumes, states=states, need=61, only="root")["decision"], "no")
        self.assertEqual(self.ask("build", *volumes, states=states, need=60, only="root")["decision"], "yes")

    def test_only_a_pool_for_both_keeps_them_apart(self):
        held = [lease(80, 100, volume="home")]
        for pool, decision, warnings in (({"root": "a", "home": "b"}, "yes", 0), ({"root": "a", "home": "a"}, "wait", 0),
                                         ({"root": "a"}, "wait", 1), ({"home": "b"}, "wait", 1)):
            with self.subTest(pool=pool):
                volumes, states = self.datasets("zfs", **pool)
                self.assertEqual(self.ask("build", *volumes, states=states, leases=held, need=50, only="root")["decision"], decision)
                self.assertEqual(len(rules.sharing_warnings(volumes, states)), warnings)

    def test_image_on_a_volume_that_may_share(self):
        volumes, states = self.datasets("zfs")
        volumes.append(volume("image", filesystem="ext4", kind="image", backed_by="home"))
        states["image"] = mounted(400)
        answer = self.ask("build", *volumes, states=states, leases=[lease(80, 100, volume="image")], need=50, only="root")
        self.assertEqual(answer["decision"], "wait")

    def test_who_needs_no_answer_from_the_system(self):
        """Without one, only disks are in doubt. A `pool` in the config settles it."""
        silent = mounted(60, unsure=True)
        for more, decision in (({}, "unknown"), ({"pool": "mine"}, "yes"), ({"kind": "network", "filesystem": "smbfs"}, "no"),
                               ({"filesystem": "AppleVirtIOFS"}, "yes")):
            with self.subTest(more=more):
                answer = self.ask("build", volume(**more), states={"scratch": silent}, files=1, need=15 if decision != "no" else 55)
                self.assertEqual(answer["decision"], decision)

    def test_same_numbers_count_as_the_same_space(self):
        a, b = volume("a"), volume("b")
        held = [lease(40, 100, volume="b")]
        alike = {"a": mounted(60), "b": mounted(59.9)}
        self.assertEqual(self.codes("build", a, b, states=alike, leases=held, need=15)["a"], "leased")
        self.assertEqual(rules.sharing_warnings([a, b], alike), [])  # settled: they count as shared
        # An explicit key settles it.
        a, b = volume("a", pool="one"), volume("b", pool="two")
        self.assertEqual(self.names("build", a, b, states=alike, leases=held, need=15), ["a"])
        self.assertEqual(rules.sharing_warnings([a, b], alike), [])
        a, b = volume("a", pool="one"), volume("b", pool="one")
        self.assertEqual(self.names("build", a, b, states={"a": mounted(60), "b": mounted(62)}, leases=held, need=15), [])

    def test_leases_from_an_unclear_place_count_everywhere(self):
        a, gone = volume("a"), volume("gone")
        states = {"a": mounted(60, pool="p"), "gone": absent("unknown")}
        for name in ("gone", "renamed"):
            with self.subTest(name=name):
                self.assertEqual(self.codes("build", a, gone, states=states, leases=[lease(40, 100, volume=name)], need=15)["a"],
                                 "leased")

    def test_image_and_its_place_in_one_pool(self):
        """The same `pool` on both must not hide the small volume below the image."""
        for names in ({"pool": "a"}, {}):
            image = volume("image", kind="image", backed_by="disk", **names)
            disk = volume("disk", role="bulk", filesystem="exfat", **names)
            detected = {} if names else {"pool": "p"}
            states = {"image": mounted(400, **detected), "disk": mounted(20, **detected)}
            with self.subTest(names=names):
                self.assertEqual(self.codes("build", image, disk, states=states, need=300)["image"], "no_space")
                self.assertEqual(self.names("build", image, disk, states=states, need=5), ["image"])
                away = dict(states, disk=absent())
                self.assertEqual(self.codes("build", image, disk, states=away, need=5)["image"], "unmounted")

    def test_no_sharing_warning_for_an_image_and_its_place(self):
        image, disk = volume("image", kind="image", backed_by="disk"), volume("disk")
        states = {"image": mounted(400), "disk": mounted(20), "other": mounted(70)}
        self.assertEqual(rules.sharing_warnings([image, disk], states), [])
        self.assertEqual(len(rules.sharing_warnings([image, disk, volume("other")], states)), 1)

    def test_detected_image_without_a_declared_place_is_unknown(self):
        answer = self.ask("build", volume(), states={"scratch": mounted(400, image=True)})
        self.assertEqual(answer["decision"], "unknown")
        self.assertIn("disk image", answer["rejected"][0]["reason"])

    def test_second_copy_in_the_same_pool_is_no_second_place(self):
        cold, bulk = volume("cold", role="cold"), volume("bulk", role="bulk")
        states = {"cold": mounted(500, pool="p"), "bulk": mounted(500, pool="p")}
        self.assertEqual(self.names("archive", cold, bulk, states=states, only_copy=True), ["bulk"])

    def test_image_cannot_hold_more_than_the_volume_below_it(self):
        image = volume("image", kind="image", backed_by="disk")
        disk = volume("disk", role="bulk", filesystem="exfat")
        states = {"image": mounted(500), "disk": mounted(12)}
        self.assertEqual(self.codes("build", image, disk, states=states)["image"], "no_space")
        self.assertEqual(self.codes("build", image, disk, states=dict(states, disk=absent()))["image"], "unmounted")
        states["disk"] = mounted(20)
        self.assertEqual(self.codes("media", disk, image, states=states, leases=[lease(8, 50, volume="image")])["disk"], "leased")

    def test_backup_prefers_encrypted(self):
        plain, closed = volume("plain", role="cold"), volume("closed", role="bulk", encrypted=True)
        targets = self.ask("backup", plain, closed)["targets"]
        self.assertEqual([t["name"] for t in targets], ["closed", "plain"])
        self.assertTrue(any("encrypt before" in n for n in targets[1]["notes"]))

    def test_only_copy_needs_a_second_place(self):
        cold, bulk = volume("cold", role="cold"), volume("bulk", role="bulk")
        self.assertEqual(self.codes("archive", cold, only_copy=True), {"cold": "only_copy"})
        self.assertEqual(self.ask("archive", cold, only_copy=True)["decision"], "no")
        first = self.ask("archive", cold, bulk, only_copy=True)["targets"][0]
        self.assertIn("only copy: also keep one on bulk", first["notes"])
        self.assertIn("never keep the only copy here", self.ask("archive", cold)["targets"][0]["notes"])

    def test_object_storage_is_listed_but_proves_nothing(self):
        store = dict(STORE, cost_per_gib_month=0.01, min_days=90, egress_cost_per_gib=0.02)
        answer = self.ask("archive", stores=[store], need=100)
        self.assertEqual(answer["decision"], "unknown")
        target = answer["targets"][0]
        self.assertEqual(target["cost"], {"per_month": 1.0, "minimum": 3.0, "read_back": 2.0})
        self.assertIsNone(target["free_after"])

    def test_duration(self):
        v = volume(write_mib_s=10, small_files_s=100)
        self.assertEqual(estimate_seconds(v, GIB, None), 102.4)
        self.assertEqual(estimate_seconds(v, GIB, 1000), 112.4)
        self.assertIsNone(estimate_seconds(volume(), GIB, None))
        self.assertIsNone(estimate_seconds(volume(write_mib_s=10), GIB, 1000))


if __name__ == "__main__":
    unittest.main()
