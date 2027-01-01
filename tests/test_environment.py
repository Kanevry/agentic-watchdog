import contextlib
import datetime
import io
import json
import os
import plistlib
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

from agentic_watchdog import config, detect, environment, units
from tests.environment_helpers import EnvironmentCase, check, mounted, volume
from tests.helpers import GIB, TempCase


class Validate(unittest.TestCase):
    def problems(self, **c):
        return "\n".join(environment.validate(c))

    def test_valid(self):
        store = {"name": "bucket", "provider": "s3-compatible", "role": "cold", "min_days": 30}
        self.assertEqual(self.problems(volumes=[volume()], object_storage=[store], checks=[check("")]), "")
        named = check("", exit_map={"0": "yes", "3": "not_measurable", "12": "no_other"}, volume="scratch")
        self.assertEqual(self.problems(volumes=[volume()], checks=[named]), "")
        self.assertEqual(self.problems(), "")

    def test_wrong_volumes(self):
        for more, expected in (
                ({"role": "warm"}, "role"), ({"kind": "tape"}, "kind"), ({"path": "relative"}, "absolute"),
                ({"reserve_gib": None}, "required"), ({"reserve_gib": -1}, "0 or more"), ({"write_mib_s": 0}, "above 0"),
                ({"write_mib_s": float("nan")}, "above 0"), ({"encrypted": "yes"}, "true"), ({"accepts": ["pets"]}, "list of"),
                ({"measured_on": "2030-02-31"}, "date"), ({"colour": "red"}, "unknown key"), ({"backed_by": "nobody"}, "another volume"),
                ({"kind": "image"}, "required for a disk image"), ({"pool": 3}, "non-empty string")):
            with self.subTest(more=more):
                self.assertIn(expected, self.problems(volumes=[volume(**more)]))
        self.assertIn("must be a list", self.problems(volumes={}))
        self.assertIn("must be an object", self.problems(volumes=["x"]))

    def test_watched_volume_must_be_declared(self):
        """Otherwise the brake would silently not count."""
        for watched, count in (("/made-up/scratch", 0), ("/made-up/scratch/", 0), ("/made-up", 1), ("/made-up/scratch/x", 1)):
            with self.subTest(watched=watched):
                self.assertEqual(len(environment.validate({"volume": watched, "volumes": [volume()]})), count)
        self.assertEqual(self.problems(volume="/"), "")
        self.assertEqual(self.problems(volume="/System/Volumes/Data", volumes=[volume(path="/")]), "")

    def test_names_and_paths_are_unique(self):
        text = self.problems(volumes=[volume(), volume(path="/made-up/scratch/")])
        self.assertIn("name: already used", text)
        self.assertIn("path: already used", text)

    def test_credentials_are_refused_without_their_value(self):
        for more in ({"secret_key": "hunter2"}, {"accessKey": "hunter2"}, {"api-token": "hunter2"},
                     {"note": "https://me:hunter2@example.org"}):
            with self.subTest(more=more):
                text = self.problems(volumes=[volume(**more)])
                self.assertIn("credential", text)
                self.assertNotIn("hunter2", text)

    def test_wrong_checks(self):
        for more, expected in (
                ({"argv": "df -k"}, "list of strings"), ({"argv": []}, "list of strings"), ({"argv": ["df"]}, "absolute path"),
                ({"argv": ["/bin/x", "--need={need_bytes}"]}, "whole argument"), ({"argv": ["/bin/x", "{home}"]}, "whole argument"),
                ({"argv": ["/bin/x", "--token=hunter2"]}, "credential"), ({"timeout_s": 0}, "above 0"), ({"timeout_s": 9999}, "or less"),
                ({"exit_map": {}}, "exit codes"), ({"exit_map": {"0": "maybe"}}, "yes, wait, no, no_other or not_measurable"), ({"exit_map": {"300": "no"}}, "255"),
                ({"volume": "nowhere"}, "name one of the volumes"), ({"volume": 1}, "non-empty string"),
                ({"required": "no"}, "true"), ({"shell": True}, "unknown key")):
            with self.subTest(more=more):
                text = self.problems(checks=[check("", **more)])
                self.assertIn(expected, text)
                self.assertNotIn("hunter2", text)

    def test_old_rates_are_reported(self):
        today = datetime.date(2030, 6, 30)
        for day, expected in (("2030-06-01", 0), ("2030-04-01", 0), ("2030-03-31", 1), (None, 1), ("2031-01-01", 1)):
            with self.subTest(day=day):
                c = {"volumes": [volume(write_mib_s=5, measured_on=day)]}
                self.assertEqual(len(environment.stale_warnings(c, today)), expected)
        self.assertEqual(environment.stale_warnings({"volumes": [volume()]}, today), [])


class LiveState(TempCase):
    def state(self, path):
        return environment.live_state([volume(path=path)], timeout=30)["scratch"]

    def test_root_is_mounted(self):
        state = self.state("/")
        self.assertEqual(state["state"], "mounted")
        self.assertGreater(state["total"], 0)

    def made_up_probe(self, flags):
        """The real probe with a made-up answer from the file system."""
        before = ("import os, sys, types\nsys.platform = 'linux'\n"
                  "os.statvfs = lambda path: types.SimpleNamespace(f_frsize=4096, f_bsize=1, f_blocks=100, f_bfree=50, "
                  "f_bavail=30, f_flag=%s)\n" % flags)
        return environment.live_state([volume(path="/")], timeout=30, command=lambda path: [
            sys.executable, "-I", "-S", "-c", before + environment._PROBE, path])["scratch"]

    def test_free_is_what_an_ordinary_user_can_write(self):
        state = self.made_up_probe("0")
        self.assertEqual((state["free"], state["total"], state["read_only"]), (30 * 4096, 100 * 4096, False))

    def test_read_only_is_seen(self):
        self.assertIs(self.made_up_probe("os.ST_RDONLY")["read_only"], True)

    def test_locate_finds_the_volume_of_a_folder(self):
        here = os.stat(self.root).st_dev
        volumes = [volume("home", path="/"), volume("disk", path="/made-up/disk"), volume("gone", path="/made-up/gone")]
        states = {"home": mounted(1, dev=here), "disk": mounted(1, dev=-1), "gone": {"state": "unmounted"}}
        for path, name in ((self.root, "home"), (self.path("not", "yet", "there"), "home"), ("/made-up/gone/x", "gone")):
            with self.subTest(path=path):
                self.assertEqual(environment.locate(path, volumes, states), (name, None))
        name, problem = environment.locate(self.root, volumes, dict(states, home=mounted(1, dev=-2)))
        self.assertIsNone(name)
        self.assertIn("does not declare", problem)

    def test_locate_sees_an_absent_volume_behind_a_link(self):
        """The link leads to a drive that is not there. Its folder must not count as the internal volume."""
        os.symlink("/made-up/gone/code", self.path("code"))
        here = os.stat(self.root).st_dev
        home, gone = volume("home", path="/"), volume("gone", path="/made-up/gone")
        states = {"home": mounted(1, dev=here), "gone": {"state": "unmounted"}}
        for parts in (("code",), ("code", "app", "x")):
            with self.subTest(parts=parts):
                self.assertEqual(environment.locate(self.path(*parts), [home, gone], states), ("gone", None))
                # Nobody declared that drive: still no answer for the internal volume.
                name, problem = environment.locate(self.path(*parts), [home], states)
                self.assertIsNone(name)
                self.assertIn("link", problem)

    def test_locate_goes_up_from_the_target_of_a_link(self):
        """link/../x is a neighbour of the target for the system, not of the link."""
        os.makedirs(self.path("sub"))
        os.makedirs(self.path("other"))
        os.symlink(self.path("sub"), self.path("other", "link"))
        volumes = [volume("home", path="/"), volume("gone", path=self.path("gone"))]
        states = {"home": mounted(1, dev=os.stat(self.root).st_dev), "gone": {"state": "unmounted"}}
        self.assertEqual(environment.locate(self.path("other", "link", "..", "gone", "x"), volumes, states), ("gone", None))

    def test_locate_names_the_mount_point_around_the_folder(self):
        """One device can be mounted in several places. The first of them is not always the one meant."""
        dev = os.stat(self.root).st_dev
        volumes = [volume("first", path="/made-up/first"), volume("around", path=self.root), volume("outer", path="/")]
        states = {v["name"]: mounted(1, dev=dev) for v in volumes}
        for order in (volumes, volumes[::-1]):
            self.assertEqual(environment.locate(self.path("x"), order, states), ("around", None))
        self.assertEqual(environment.locate(self.path("x"), volumes[:1], states), ("first", None))

    def test_locate_compares_folders_and_not_the_length_of_text(self):
        """The long macOS name of the internal volume covers every path, and must not win over the drive."""
        states = {"internal": mounted(1, dev=os.stat("/").st_dev), "work": {"state": "unmounted"}}
        volumes = [volume("internal", path="/System/Volumes/Data"), volume("work", path="/Volumes/Work")]
        for order in (volumes, volumes[::-1]):
            self.assertEqual(environment.locate("/Volumes/Work/x", order, states), ("work", None))

    def test_data_volume_is_asked_as_root_on_a_mac(self):
        """Both names have the same device number there, so the long one alone looks like a plain folder."""
        asked = []

        def command(path):
            asked.append(path)
            return [sys.executable, "-c", ""]
        for platform in ("darwin", "linux"):
            with mock.patch("sys.platform", platform):
                environment.live_state([volume(path="/System/Volumes/Data")], timeout=30, command=command)
        self.assertEqual(asked, ["/", "/System/Volumes/Data"])

    def test_pool_and_image_come_from_the_system_on_a_mac(self):
        for answer, pool, image in (({"APFSContainerReference": "disk3", "DeviceIdentifier": "disk3s1", "BusProtocol": "Fabric"}, "disk3", False),
                                    ({"DeviceIdentifier": "disk6s1", "BusProtocol": "Disk Image"}, "disk6s1", True), (None, None, False)):
            with self.subTest(answer=answer):
                before = ("import os, plistlib, subprocess, sys, types\nsys.platform = 'darwin'\n"
                          "subprocess.run = lambda *a, **k: types.SimpleNamespace(stdout=plistlib.dumps(%r) if %r else b'')\n" % (answer, answer))
                state = environment.live_state([volume(path="/")], timeout=30, command=lambda path: [
                    sys.executable, "-I", "-S", "-c", before + environment._PROBE, path])["scratch"]
                self.assertEqual((state["state"], state["pool"], state["image"]), ("mounted", pool, image))

    def test_half_an_answer_does_not_say_that_it_is_no_image(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch("sys.platform", "darwin"), mock.patch("sys.argv", ["x", "/made-up"]), \
                mock.patch.multiple(os, lstat=lambda p: types.SimpleNamespace(st_dev=len(p), st_ino=len(p), st_mode=0o040755),
                                    statvfs=lambda p: types.SimpleNamespace(f_frsize=1, f_bsize=1, f_blocks=9, f_bavail=5, f_flag=0)), \
                mock.patch("subprocess.run", lambda *a, **k: types.SimpleNamespace(stdout=plistlib.dumps({"DeviceIdentifier": "disk6"}))), \
                self.assertRaises(SystemExit):
            exec(environment._PROBE, {})
        state = json.loads(out.getvalue())
        self.assertEqual((state["state"], state["pool"], state["image"], state["unsure"]), ("mounted", "disk6", None, True))

    def test_locate_follows_links(self):
        """A link below a declared path leads to the volume it points to."""
        os.symlink(self.root, self.path("link"))
        states = {"scratch": mounted(1, dev=os.stat(self.root).st_dev)}
        self.assertEqual(environment.locate(self.path("link", "x"), [volume()], states), ("scratch", None))

    def test_mount_point_with_the_device_number_of_its_parent(self):
        """On Linux a part of a device can be mounted again below itself. Only the mount table shows that."""
        os.makedirs(self.path("my home"))
        listed = "/dev/a / btrfs ro 0 0\n/dev/a %s btrfs rw 0 0\n" % self.path("my home").replace(" ", "\\040")
        for platform, table, expected in (("linux", listed, "mounted"), ("linux", "/dev/a / btrfs ro 0 0\n", "unmounted"),
                                          ("darwin", listed, "unmounted")):
            with self.subTest(platform=platform, table=table):
                before = ("import builtins, io, sys\nsys.platform = %r\nreal = builtins.open\n"
                          "builtins.open = lambda p, *a, **k: io.StringIO(%r) if p == '/proc/self/mounts' else real(p, *a, **k)\n"
                          % (platform, table))
                state = environment.live_state([volume(path=self.path("my home"))], timeout=30, command=lambda path: [
                    sys.executable, "-I", "-S", "-c", before + environment._PROBE, path])["scratch"]
                self.assertEqual(state["state"], expected)

    def test_unreadable_mount_table_is_unknown(self):
        os.makedirs(self.path("home"))
        before = ("import builtins, sys\nsys.platform = 'linux'\n"
                  "def refuse(*args, **more):\n    raise PermissionError(13, 'not allowed')\nbuiltins.open = refuse\n")
        state = environment.live_state([volume(path=self.path("home"))], timeout=30, command=lambda path: [
            sys.executable, "-I", "-S", "-c", before + environment._PROBE, path])["scratch"]
        self.assertEqual((state["state"], state["free"]), ("unknown", None))

    def test_similar_names_are_different_mount_points(self):
        os.makedirs(self.path("a"))
        os.makedirs(self.path("ab"))
        dev = os.stat(self.root).st_dev
        volumes = [volume("a", path=self.path("a")), volume("root", path=self.root)]
        states = {v["name"]: mounted(1, dev=dev) for v in volumes}
        self.assertEqual(environment.locate(self.path("ab", "x"), volumes, states), ("root", None))
        states["a"] = {"state": "unmounted"}
        self.assertEqual(environment.locate(self.path("ab", "x"), volumes, states), ("root", None))
        before = ("import builtins, io, sys\nsys.platform = 'linux'\n"
                  "builtins.open = lambda *a, **k: io.StringIO(%r)\n" % ("/dev/a / ext4 rw 0 0\n/dev/a %s ext4 rw 0 0\n" % self.path("a")))
        state = environment.live_state([volume(path=self.path("ab"))], timeout=30, command=lambda path: [
            sys.executable, "-I", "-S", "-c", before + environment._PROBE, path])["scratch"]
        self.assertEqual(state["state"], "unmounted")

    def test_plain_folder_missing_path_and_link_are_not_the_volume(self):
        os.symlink("/", self.path("link"))
        for path in (self.root, self.path("gone"), self.path("link"), self.file("file")):
            with self.subTest(path=path):
                state = self.state(path)
                self.assertEqual((state["state"], state["free"]), ("unmounted", None))

    def test_hanging_mount_does_not_hang_us(self):
        sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
        started = time.monotonic()
        states = environment.live_state([volume("a"), volume("b")], timeout=1, command=lambda path: sleeper)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual({s["state"] for s in states.values()}, {"unknown"})

    def test_child_that_cannot_be_ended_is_left_alone(self):
        class Stuck:
            stdout = stderr = None

            def communicate(self, timeout):
                raise subprocess.TimeoutExpired("x", timeout)

            wait = communicate

            def kill(self):
                pass
        self.assertEqual(environment._collect(Stuck(), 0.1)["state"], "unknown")

    def test_broken_answer_is_unknown(self):
        for code in ("", "print('{}')", "print('[1]')", "raise SystemExit(1)"):
            with self.subTest(code=code):
                states = environment.live_state([volume()], timeout=30, command=lambda path: [sys.executable, "-c", code])
                self.assertEqual(states["scratch"]["state"], "unknown")


MAC = """/dev/disk1s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
/dev/disk1s5 on /System/Volumes/Data (apfs, local, journaled, nobrowse)
/dev/disk4s1 on /Volumes/Big Disk (exfat, local, nodev)
//someone@nas.example/share on /Volumes/share (smbfs, nodev, mounted by someone)
/dev/disk9 on /Volumes/Installer (hfs, local, read-only)
"""
LINUX = r"""overlay / overlay rw 0 0
proc /proc proc rw 0 0
/dev/sdb1 /mnt/big\040disk ext4 rw,relatime 0 0
/dev/sda2 /boot ext4 rw 0 0
/dev/sda1 /etc/hosts ext4 rw 0 0
nas.example:/x /mnt/nas nfs4 rw 0 0
"""


class Suggest(EnvironmentCase):
    def suggest(self, text, platform, **states):
        def live(volumes):
            return {v["name"]: states.get(v["name"], mounted(100)) for v in volumes}
        return detect.suggest(detect.parse_mounts(text, platform), live)

    def test_mac(self):
        c = self.suggest(MAC, "darwin")
        self.assertEqual([(v["name"], v["path"], v["role"], v["kind"]) for v in c["volumes"]], [
            ("internal", "/", "hot", "internal"), ("big-disk", "/Volumes/Big Disk", "bulk", "external"),
            ("share", "/Volumes/share", "cold", "network")])
        self.assertNotIn("nas.example", json.dumps(c))
        self.assertIsNone(c["volumes"][0]["write_mib_s"])
        self.assertEqual([v["reserve_gib"] for v in c["volumes"]], [10, 10, 10])
        config.validate(c)

    def test_linux(self):
        c = self.suggest(LINUX, "linux", hosts={"state": "unmounted", "total": None})
        self.assertEqual([(v["path"], v["role"]) for v in c["volumes"]],
                         [("/", "hot"), ("/mnt/big disk", "work"), ("/mnt/nas", "cold")])
        config.validate(c)

    def test_disk_image_gets_its_place_or_stays_incomplete(self):
        for place in ("internal", None):
            with self.subTest(place=place):
                states = {"big-disk": mounted(100, image=True)}
                c = detect.suggest(detect.parse_mounts(MAC, "darwin"),
                                   lambda volumes: {v["name"]: states.get(v["name"], mounted(100)) for v in volumes},
                                   lambda path, volumes, states: place)
                disk = c["volumes"][1]
                self.assertEqual((disk["kind"], disk["backed_by"]), ("image", place))
                if place:
                    config.validate(c)
                else:
                    self.assertIsNone(disk["role"])
                    with self.assertRaisesRegex(config.ConfigError, "backed_by"):
                        config.validate(c)

    def test_loop_device_is_a_disk_image(self):
        c = self.suggest("/dev/a / ext4 rw 0 0\n/dev/loop3 /mnt/image ext4 rw 0 0\n", "linux")
        self.assertEqual((c["volumes"][1]["kind"], c["volumes"][1]["backed_by"]), ("image", None))

    def test_small_disk_still_gives_a_valid_config(self):
        config.validate(self.suggest(LINUX, "linux", internal=mounted(1, total=8 * GIB)))


class Units(unittest.TestCase):
    def test_sizes(self):
        for text, expected in (("5G", 5 * GIB), ("5GiB", 5 * GIB), ("1.5t", 1536 * GIB), ("800M", 800 * 2 ** 20), ("42B", 42)):
            self.assertEqual(units.parse_size(text), expected)
        for text in ("", "0", "0G", "50", "1.5", "-5G", "5X", "nan", "5 G G"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                units.parse_size(text)

    def test_durations(self):
        self.assertEqual(units.parse_duration("2h"), 7200)
        for text in ("0m", "2", "soon"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                units.parse_duration(text)
        self.assertEqual([units.format_duration(s) for s in (None, 5, 600, 7200, 864000)],
                         ["unknown", "5 s", "10 min", "2.0 h", "10.0 days"])


if __name__ == "__main__":
    unittest.main()
