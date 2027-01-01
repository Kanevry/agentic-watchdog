"""Shared helpers. Every test works in a temporary folder with made-up files only."""
import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from agentic_watchdog import cli, config

GIB = 2 ** 30
HOUR = 3600.0
NOW = 1_800_000_000.0


def a_class(name="A", **more):
    c = {"name": name, "owner": "team", "paths": ["/made-up/" + name], "budget_gib": 1, "run": "full", "stage": 1,
         "tool": "tool " + name, "protects": "nothing", "mode": "propose"}
    c.update(more)
    return c


def measurement(t, free, classes=None, run="full", swap=0, **more):
    """A journal entry. classes: name -> GiB, or None for not measurable."""
    found = {n: ({"bytes": None, "files": None, "reason": "time limit"} if g is None else
                 {"bytes": int(g * GIB), "files": 1, "unreadable": 0, "skipped": 0, "fingerprint": "f"})
             for n, g in (classes or {}).items()}
    e = {"type": "measurement", "t": t, "run": run, "partial": False, "free": int(free * GIB),
         "swap": None if swap is None else int(swap * GIB), "classes": found}
    e.update(more)
    return e


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def file(self, *parts, kib=64):
        p = self.path(*parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(os.urandom(kib * 1024))
            f.flush()
            os.fsync(f.fileno())
        return p

    def text(self, name, content):
        p = self.path(name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        return p

    def raw(self, *classes, **more):
        os.makedirs(self.path("vm"), exist_ok=True)
        r = {"machine": "test", "volume": self.root, "swap": self.path("vm"), "state_dir": self.path("state"),
             "keep_lists": [self.path("keep.txt")], "stage_gib": {"cheapest": 40, "budget": 25, "brake": 15},
             "max_load": 1000, "time_limit_s": {"quick": 5, "full": 5}, "total_limit_s": {"quick": 10, "full": 10},
             "classes": copy.deepcopy(list(classes) or [a_class()])}
        r.update(more)
        return r

    def config_file(self, raw):
        return self.text("config.json", json.dumps(raw))

    def config(self, *classes, **more):
        return config.load(self.config_file(self.raw(*classes, **more)))

    def cli(self, *args, stdin=""):
        """Run the command line in this process: (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()
