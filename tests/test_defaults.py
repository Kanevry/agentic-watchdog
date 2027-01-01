"""The first answer on a machine where nobody has written a config. Made-up mounts only."""
import json
import os
import shlex
import unittest
from unittest import mock

from agentic_watchdog import config, environment
from tests.environment_helpers import absent, mounted
from tests.helpers import GIB, TempCase

MOUNTS = """/dev/a / ext4 rw 0 0
/dev/b /mnt/work ext4 rw 0 0
/dev/c /boot ext4 rw 0 0
share /workspace virtiofs rw 0 0
/dev/loop3 /mnt/image ext4 rw 0 0
"""
COMMANDS = {"can-start": ("--need", "5G", "--kind", "build"), "advise": ("--need", "5G", "--kind", "build"), "volumes": (), "status": (),
            "lease": ("list",)}


class ZeroConfig(TempCase):
    def setUp(self):
        super().setUp()
        self.mounts = MOUNTS
        self.states = {"/": mounted(100, dev=1), "/mnt/work": mounted(300, dev=2), "/workspace": mounted(200, dev=3),
                       "/mnt/image": mounted(400, dev=4)}
        made_up = mock.patch.multiple(
            environment, mount_table=lambda: self.mounts, disk_images=lambda: {}, resolve=self.resolve,
            live_state=lambda volumes: {v["name"]: self.states[v["path"]] for v in volumes})
        home = mock.patch.dict(os.environ, {"HOME": self.root})
        for patcher in (made_up, home, mock.patch("sys.platform", "linux")):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(config.ENV_CONFIG, None)

    def resolve(self, path):
        nearest = max((p for p in self.states if (path + "/").startswith(p.rstrip("/") + "/")), key=len)
        return {"real": path, "dev": self.states[nearest]["dev"]}

    def ask(self, command, *args):
        code, out, _ = self.cli(command, *args, "--json")
        answer = json.loads(out)
        return code, answer["data"], answer["warnings"]

    def can_start(self, at, need="5G", *args):
        return self.ask("can-start", "--need", need, "--kind", "build", "--at", at, *args)

    def test_yes_with_one_line_about_the_defaults(self):
        code, data, warnings = self.can_start("/home/me/app")
        self.assertEqual((code, data["answer"], data["volume"], data["path"]), (0, "yes", "/", "/"))
        self.assertEqual(len(warnings), 1)
        self.assertIn("No config file", warnings[0])
        self.assertIn("awd init", warnings[0])
        self.assertNotIn("\n", warnings[0])

    def test_no_and_a_better_place(self):
        self.states["/"] = mounted(12, dev=1)
        code, data, _ = self.can_start("/home/me/app")
        self.assertEqual((code, data["answer"], data["suggestion"]["volume"]), (11, "no", "/mnt/work"))
        self.assertEqual(self.ask("can-start", "--need", "5G", "--kind", "build", "--volume", "/mnt/work")[0], 0)

    def test_texts(self):
        args = ("can-start", "--need", "5G", "--kind", "build", "--at", "/home/me/app")
        self.assertEqual(self.cli(*args)[1].splitlines()[0], "yes: 5.0 GiB for build on /. This holds only for that volume")
        self.states["/"] = mounted(12, dev=1)
        lines = self.cli(*args)[1].splitlines()
        self.assertEqual(lines[0], "no: 5.0 GiB for build on /")
        self.assertEqual(lines[-1], "  would fit on /mnt/work: start there and ask again with: awd can-start --need 5G --kind build --volume /mnt/work")

    def test_next_call_is_complete_and_works(self):
        self.states["/"] = mounted(1, dev=1)
        self.states["/mnt/my disk"] = self.states.pop("/mnt/work")
        self.mounts = self.mounts.replace("/mnt/work", "/mnt/my\\040disk")
        given = ("--files", "7", "--lease", "--owner", "agent 7", "--purpose", "a build", "--ttl", "30m")
        code, data, _ = self.can_start("/home/me/app", "5G", *given)
        self.assertEqual(code, 11)
        words = shlex.split(data["suggestion"]["command"])
        self.assertEqual(words, ["awd", "can-start", "--need", "5G", "--kind", "build", "--volume", "/mnt/my disk"] + list(given))
        code, data, _ = self.ask(*words[1:])
        self.assertEqual((code, data["lease"]["owner"], data["lease"]["purpose"]), (0, "agent 7", "a build"))

    def test_reserve_is_10_gib_and_less_on_a_small_volume(self):
        for total, reserve in ((50, 5), (100, 10), (400, 10), (5000, 10)):
            with self.subTest(total=total):
                self.states["/"] = mounted(100, dev=1, total=total * GIB)
                root = self.ask("volumes")[1]["volumes"][0]
                self.assertEqual(root["available_bytes"], (100 - reserve) * GIB)

    def test_every_first_command_works_and_writes_nothing(self):
        for command, args in COMMANDS.items():
            with self.subTest(command=command):
                code, _, warnings = self.ask(command, *args)
                self.assertEqual(code, 0)
                self.assertEqual(sum("No config file" in w for w in warnings), 1)
                self.assertEqual(os.listdir(self.root), [])

    def test_leases_work(self):
        add = ("lease", "add", "--volume", "/mnt/work", "--owner", "me", "--purpose", "x", "--need")
        code, data, _ = self.ask(*add, "200G")
        self.assertEqual(code, 0)
        self.assertEqual(self.ask(*add, "100G")[0], 10)
        self.assertEqual(self.can_start("/mnt/work/x", "100G")[0], 10)
        self.assertEqual(self.ask("lease", "release", data["lease"]["id"], "--owner", "me")[0], 0)
        self.assertEqual(self.ask(*add, "100G")[0], 0)
        self.assertFalse(os.path.exists(self.path(".config")))

    def test_unusual_file_system_counts_only_for_the_own_folder(self):
        code, data, _ = self.can_start("/workspace/app")
        self.assertEqual((code, data["volume"]), (0, "/workspace"))
        self.assertEqual([v["path"] for v in self.ask("volumes")[1]["volumes"]], ["/", "/mnt/work", "/mnt/image"])

    def test_unknown_is_never_a_yes(self):
        self.states["/"] = dict(absent("unknown"), dev=None)
        self.assertEqual(self.can_start("/home/me")[0], 3)
        self.mounts = None
        self.assertEqual(self.can_start("/home/me")[0], 3)

    def test_shared_space_counts_once(self):
        self.states["/mnt/work"] = mounted(100, dev=2)  # the same numbers as /
        self.assertEqual(self.ask("lease", "add", "--volume", "/", "--owner", "a", "--purpose", "x", "--need", "40G")[0], 0)
        self.assertEqual(self.can_start("/mnt/work/x", "60G")[0], 10)

    def one_disk(self, **first):
        """One disk in two places. Everybody sees both, whichever folder he works in."""
        self.mounts = "/dev/a / ext4 rw 0 0\n/dev/b /first btrfs rw 0 0\n/dev/b /second btrfs rw 0 0\n"
        self.states = {"/": mounted(20, dev=1, total=40 * GIB), "/first": mounted(100, dev=2, **first), "/second": mounted(100, dev=2)}

    def test_answer_names_the_mount_point_of_the_folder(self):
        self.one_disk()
        for place in ("/first", "/second"):
            code, data, warnings = self.can_start(place + "/app")
            self.assertEqual((code, data["volume"], data["path"], len(warnings)), (0, place, place, 1))

    def test_two_agents_in_two_mount_points_of_one_disk(self):
        self.one_disk()
        code, data, _ = self.can_start("/first/app", "50G", "--lease", "--owner", "a")
        self.assertEqual((code, data["lease"]["volume"]), (0, "/first"))
        code, data, _ = self.can_start("/second/app", "50G", "--lease", "--owner", "b")
        self.assertEqual((code, data["lease"]), (10, None))

    def read_only_system(self):
        """The system is read-only, home is not, and both are on the same device."""
        self.mounts = "/dev/b / btrfs ro 0 0\n/dev/b /home btrfs rw 0 0\n/dev/b /var/home btrfs rw 0 0\n"
        self.states = {"/": mounted(100, dev=2, read_only=True), "/home": mounted(100, dev=2), "/var/home": mounted(100, dev=2)}

    def test_only_the_own_mount_point_decides_about_writing(self):
        self.read_only_system()
        code, data, _ = self.can_start("/home/me/app")
        self.assertEqual((code, data["volume"]), (0, "/home"))
        code, data, _ = self.can_start("/opt/app")
        self.assertEqual((code, data["workplace"]["volume"]), (11, "/"))
        self.assertIn("read-only", data["reasons"][0])

    def test_two_agents_in_two_homes_of_a_read_only_system(self):
        self.read_only_system()
        code, data, _ = self.can_start("/home/me/app", "50G", "--lease", "--owner", "a")
        self.assertEqual((code, data["lease"]["volume"]), (0, "/home"))
        code, data, _ = self.can_start("/var/home/me/app", "50G", "--lease", "--owner", "b")
        self.assertEqual((code, data["lease"]), (10, None))

    def test_only_the_own_mount_point_has_to_be_measurable(self):
        self.read_only_system()
        unknown = dict(absent("unknown"), dev=None)
        self.states["/"] = unknown
        self.assertEqual(self.can_start("/home/me/app")[0], 0)
        self.states["/home"] = unknown
        self.assertEqual(self.can_start("/home/me/app")[0], 3)

    def test_lease_still_counts_when_its_volume_gives_no_answer(self):
        """The lease is on the same device, but right now nobody can see that."""
        self.mounts = "/dev/b / ext4 rw 0 0\n/dev/b /home ext4 rw 0 0\n"
        self.states = {"/": mounted(100, dev=2), "/home": mounted(100, dev=2)}
        code, _, _ = self.ask("lease", "add", "--volume", "/", "--need", "50G", "--owner", "a", "--purpose", "x")
        self.assertEqual(code, 0)
        self.states["/"] = dict(absent("unknown"), dev=None)
        code, data, _ = self.can_start("/home/me/app", "50G", "--lease", "--owner", "b")
        self.assertEqual((code, data["lease"]), (10, None))
        self.assertIn("leases on / count here too, because it is not clear where they take their space", data["reasons"][0])
        self.assertEqual(self.can_start("/home/me/app", "5G")[0], 0)

    def image_based_system(self, *more):
        """The system is read-only. Its settings and its data are writable, on one device."""
        places = ("/etc", "/var") + more
        self.mounts = "/dev/b / btrfs ro 0 0\n" + "".join("/dev/b %s btrfs rw 0 0\n" % p for p in places)
        self.states = {p: mounted(100, dev=2) for p in places}
        self.states["/"] = mounted(100, dev=2, read_only=True)

    def test_folders_of_the_system_are_never_suggested(self):
        self.image_based_system("/home", "/etc/more", "/usr/more", "/var/lib", "/var/log")
        _, data, _ = self.ask("advise", "--need", "5G", "--kind", "build")
        self.assertEqual([t["name"] for t in data["targets"]], ["/home"])
        code, data, _ = self.can_start("/opt/app")
        self.assertEqual((code, data["suggestion"]["volume"]), (11, "/home"))
        code, data, _ = self.can_start("/home/me/app")
        self.assertEqual((code, data["volume"]), (0, "/home"))

    def test_own_folder_on_the_data_mount_of_the_system(self):
        self.image_based_system()
        code, data, _ = self.can_start("/var/home/me/app")
        self.assertEqual((code, data["volume"]), (0, "/var"))

    def test_answer_names_a_lease_on_a_volume_that_is_not_listed(self):
        self.image_based_system("/home")
        self.assertEqual(self.can_start("/var/x", "50G", "--lease", "--owner", "a")[1]["lease"]["volume"], "/var")
        code, data, _ = self.can_start("/home/me", "50G")
        self.assertEqual(code, 10)
        self.assertIn("leases on /var count here too", data["reasons"][0])

    def test_own_mount_points_below_var_stay_possible(self):
        self.image_based_system("/var/home", "/var/work")
        names = [t["name"] for t in self.ask("advise", "--need", "5G", "--kind", "build")[1]["targets"]]
        self.assertEqual(sorted(names), ["/var/home", "/var/work"])

    def test_disk_image_with_an_unknown_place_is_not_recommended(self):
        code, data, _ = self.can_start("/mnt/image/x")
        self.assertEqual(code, 3)
        self.assertIn("disk image", data["reasons"][0])
        self.assertNotIn("/mnt/image", [t["name"] for t in self.ask("advise", "--need", "5G", "--kind", "build")[1]["targets"]])

    def test_a_config_that_exists_is_never_skipped(self):
        folder = self.path(".config", "agentic-watchdog")
        os.makedirs(folder)
        file = os.path.join(folder, "config.json")
        for content in ("", "{}", "{"):
            with open(file, "w", encoding="utf-8") as f:
                f.write(content)
            for command, args in COMMANDS.items():
                with self.subTest(content=content, command=command):
                    self.assertEqual(self.ask(command, *args)[0], 2)
        os.replace(file, self.path("away"))
        os.symlink(self.path("nowhere"), file)
        self.assertEqual(self.can_start("/home/me")[0], 2)

    def test_a_named_config_that_is_missing_is_an_error(self):
        for command, args in COMMANDS.items():
            with self.subTest(command=command):
                self.assertEqual(self.ask(command, *args, "--config", self.path("no.json"))[0], 2)
                with mock.patch.dict(os.environ, {config.ENV_CONFIG: self.path("no.json")}):
                    self.assertEqual(self.ask(command, *args)[0], 2)

    def test_other_commands_still_need_a_config(self):
        for command in ("plan", "measure", "check-config"):
            with self.subTest(command=command):
                self.assertEqual(self.ask(command)[0], 2)


if __name__ == "__main__":
    unittest.main()
