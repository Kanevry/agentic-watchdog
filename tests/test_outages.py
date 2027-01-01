"""When a source of facts fails, a wait, a no or an unknown must never turn into a yes.

Made-up machines. The probe, the detection and the decision are the real
code; only the system calls below them are made up. Each source can be silent
or give a useless answer, alone or together with a second one. Without a config
the machine is looked at twice, and the sources can fail at only one of them.

The table compares with the same code without an outage. So it cannot see a yes
that is wrong there already, and it knows only the failures listed here.
"""
import contextlib
import io
import itertools
import json
import os
import plistlib
import types
import unittest
from unittest import mock

from agentic_watchdog import advise, config, environment
from agentic_watchdog.commands import _environment as shared
from tests.environment_helpers import lease
from tests.helpers import GIB, TempCase

PROBE = compile(environment._PROBE, "probe", "exec")
REAL_OPEN = open
SILENT, USELESS, LIE = "silent", "useless", "lie"


def disk(path, dev, free, total, filesystem, **more):
    return dict({"path": path, "dev": dev, "free": free, "total": total, "filesystem": filesystem, "options": "rw"}, **more)


# / and /home are one device, and so is the read-only /frozen. /data is another disk.
LINUX = [disk("/", 2, 100, 1000, "ext4"), disk("/home", 2, 100, 1000, "ext4"), disk("/frozen", 2, 100, 1000, "ext4", options="ro"),
         disk("/data", 3, 120, 2000, "ext4")]
# / and Sibling share a container, and Sibling has a limit of its own. One image is stored on Stick, one on /.
MAC = [disk("/", 1, 100, 1000, "apfs", pool="disk3"), disk("/Volumes/Sibling", 2, 95, 200, "apfs", pool="disk3"),
       disk("/Volumes/Stick", 3, 90, 2000, "exfat", pool="disk6s1"),
       disk("/Volumes/Image", 4, 400, 600, "apfs", pool="disk5", file="/Volumes/Stick/a.image"),
       disk("/Volumes/Inner", 5, 300, 500, "apfs", pool="disk7", file="/Users/me/b.image")]
# Two parts of one pool, each with a size of its own.
ZFS = [disk("/", 2, 100, 500, "zfs"), disk("/home", 3, 100, 300, "zfs"), disk("/data", 4, 120, 2000, "ext4")]
RESERVES = {"/": 10, "/home": 40, "/Volumes/Sibling": 40}


class Machine:
    def __init__(self, platform, disks):
        self.platform, self.disks, self.faults, self.look = platform, {d["path"]: d for d in disks}, [{}, {}], 0

    def fault(self, source, path=None):
        now = self.faults[self.look]
        return now.get((source, path)) or now.get((source, None))

    def table(self):
        kind = self.fault("mounts")
        if kind:
            return None if kind == SILENT else ""
        line = "/dev/x on %s (%s, %s)\n" if self.platform == "darwin" else "/dev/x %s %s %s 0 0\n"
        return "".join(line % (d["path"], d["filesystem"], d["options"]) for d in self.disks.values())

    def lstat(self, path):
        around = max((p for p in self.disks if (path + "/").startswith(p.rstrip("/") + "/")), key=len)
        return types.SimpleNamespace(st_dev=self.disks[around]["dev"], st_ino=hash(path), st_mode=0o040755)

    def statvfs(self, path):
        kind, d = self.fault("statfs", path), self.disks[path]
        if kind == SILENT:
            raise OSError(5, "no answer")
        free = 2 ** 64 // 4096 - 5 if kind == USELESS else d["free"] * GIB // 4096
        return types.SimpleNamespace(f_frsize=4096, f_bsize=4096, f_blocks=d["total"] * GIB // 4096, f_bavail=free,
                                     f_flag=os.ST_RDONLY if d["options"] == "ro" else 0)

    def diskutil(self, argv, **more):
        kind, d = self.fault("diskutil", argv[-1]), self.disks[argv[-1]]
        answer = plistlib.dumps({} if kind == USELESS else {"DeviceIdentifier": d["pool"], "BusProtocol": "Disk Image" if "file" in d and kind != LIE else "USB"})
        return types.SimpleNamespace(stdout=b"" if kind == SILENT else answer)

    def output_of(self, argv, timeout=None):
        if argv[0] == "/sbin/mount":
            table = self.table()
            return None if table is None else table.encode()
        kind = self.fault("hdiutil")
        images = [{"image-path": d["file"], "system-entities": [{"mount-point": p}]} for p, d in self.disks.items() if "file" in d]
        return None if kind == SILENT else plistlib.dumps({"images": [] if kind else images})

    def resolve(self, path):
        return None if self.fault("resolve") else {"real": path, "dev": self.lstat(path).st_dev}

    def open(self, path, *args, **more):
        if path != "/proc/self/mounts":
            return REAL_OPEN(path, *args, **more)
        table = self.table()
        if table is None:
            raise OSError(5, "no answer")
        return io.StringIO(table)

    def probe(self, path):
        out = io.StringIO()
        with mock.patch("sys.argv", ["probe", path]), contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            exec(PROBE, {})
        answer = json.loads(out.getvalue())
        return {k: answer.get(k) for k in environment._STATE_KEYS}

    def live_state(self, volumes):
        with mock.patch.multiple(os, lstat=self.lstat, statvfs=self.statvfs), mock.patch("subprocess.run", self.diskutil):
            return {v["name"]: self.probe(v["path"]) for v in volumes}


class Outages(TempCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"HOME": self.root})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(config.ENV_CONFIG, None)

    def written(self, machine, images_declared=True):
        volumes = []
        for path, d in machine.disks.items():
            v = {"name": path, "path": path, "role": "work", "kind": "external", "filesystem": d["filesystem"],
                 "reserve_gib": RESERVES.get(path, 10)}
            if "file" in d and images_declared:
                v.update(kind="image", backed_by="/Volumes/Stick" if "Stick" in d["file"] else "/")
            volumes.append(v)
        return self.config_file(self.raw(volumes=volumes, volume="/", swap=None, classes=[],
                                         stage_gib={"cheapest": 30, "budget": 20, "brake": 10}))

    def answers(self, machine, path, faults):
        """{(folder, lease on, need): decision}, with the faults of the first and of the second look."""
        machine.faults, found = faults, {}
        args = types.SimpleNamespace(config=path, at=None)
        with mock.patch.multiple(environment, live_state=machine.live_state, output_of=machine.output_of, resolve=machine.resolve), \
                mock.patch("sys.platform", machine.platform), mock.patch("builtins.open", machine.open):
            for place in machine.disks:
                machine.look = 0
                try:
                    with mock.patch("os.getcwd", lambda: place):
                        loaded, _ = shared.load(args)
                except (OSError, config.ConfigError):
                    continue  # exit 3 or 2
                machine.look = 1
                states = shared.live(loaded)
                name, _ = environment.locate(place, loaded["volumes"], states)
                for on, need in itertools.product((None, *machine.disks), (50, 70, 300)):
                    held = [lease(50, 100, volume=on)] if on else []
                    found[place, on, need] = name and advise.advise(
                        need * GIB, "build", loaded, states, held, only=name, files=1)["decision"]
        return found

    def single_faults(self, machine):
        sources = [("mounts", None), ("resolve", None)] + [("statfs", p) for p in machine.disks]
        if machine.platform == "darwin":
            sources += [("hdiutil", None), ("diskutil", None)] + [("diskutil", p) for p in machine.disks]
        return [{s: k} for s in sources for k in (SILENT, USELESS)]

    def check(self, platform, disks, path=lambda machine: None):
        machine = Machine(platform, disks)
        path = path(machine)
        healthy = self.answers(machine, path, [{}, {}])
        self.assertLessEqual({advise.YES, advise.WAIT, advise.NO}, set(healthy.values()))
        single, wrong = self.single_faults(machine), {}
        pairs = [{**a, **b} for a, b in itertools.combinations(single, 2) if not set(a) & set(b)]
        for fault in single + pairs:
            looks = [[fault, fault]]
            if path is None and len(fault) == 1:
                looks += [[fault, {}], [{}, fault]]
            for faults in looks:
                for question, answer in self.answers(machine, path, faults).items():
                    if answer == advise.YES != healthy[question]:
                        wrong.setdefault(str(faults), (question, healthy[question]))
        self.assertEqual(len(wrong), 0, "%d outages give a wrong yes, such as\n%s" % (
            len(wrong), "\n".join("%s: %s" % x for x in list(wrong.items())[:12])))

    def test_linux_without_a_config(self):
        self.check("linux", LINUX)

    def test_linux_with_a_config(self):
        self.check("linux", LINUX, self.written)

    def test_parts_of_a_pool(self):
        self.check("linux", ZFS)
        self.check("linux", ZFS, self.written)

    def test_mac_without_a_config(self):
        self.check("darwin", MAC)

    def test_mac_with_a_config(self):
        self.check("darwin", MAC, self.written)

    def test_mac_with_a_config_that_calls_an_image_external(self):
        self.check("darwin", MAC, lambda machine: self.written(machine, images_declared=False))

    def test_one_tool_is_enough_to_recognise_an_image(self):
        """The image shows 400 GiB free, the stick below it has only 90."""
        machine = Machine("darwin", MAC)
        for kind in (SILENT, LIE):
            fault = {("diskutil", "/Volumes/Image"): kind}
            with self.subTest(kind=kind):
                answers = self.answers(machine, None, [fault, fault])
                self.assertEqual(answers["/Volumes/Image", None, 50], advise.YES)
                self.assertEqual(answers["/Volumes/Image", None, 300], advise.NO)

    def test_startup_disk_still_gets_an_answer(self):
        """A sandbox can forbid both tools for good. The startup disk is no image, so work there stays possible."""
        machine = Machine("darwin", MAC)
        for path in (None, self.written(machine)):
            for kind in (SILENT, USELESS):
                fault = {("diskutil", None): kind, ("hdiutil", None): kind}
                with self.subTest(path=path, kind=kind):
                    answers = self.answers(machine, path, [fault, fault])
                    self.assertEqual(answers["/", None, 50], advise.YES)
                    self.assertEqual(answers["/Volumes/Image", None, 50], advise.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
