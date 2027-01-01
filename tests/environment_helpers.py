"""Made-up volumes and states for the environment tests."""
import sys
from unittest import mock

from agentic_watchdog import environment
from tests.helpers import GIB, TempCase

REAL_LOCATE = environment.locate  # the commands get a made-up one, see EnvironmentCase


def volume(name="scratch", role="work", **more):
    v = {"name": name, "path": "/made-up/" + name, "role": role, "kind": "external",
         "filesystem": "apfs", "reserve_gib": 10}
    v.update(more)
    return v


def mounted(free_gib, **more):
    s = {"state": "mounted", "free": int(free_gib * GIB), "total": 1000 * GIB, "read_only": False, "reason": None}
    s.update(more)
    return s


def absent(state="unmounted", reason="nothing there"):
    return {"state": state, "free": None, "total": None, "read_only": None, "reason": reason}


def lease(size_gib, expires_at, volume="scratch", **more):
    x = {"id": "x%d" % expires_at, "owner": "a", "purpose": "build", "volume": volume,
         "size": int(size_gib * GIB), "created_at": 0, "expires_at": expires_at}
    x.update(more)
    return x


def check(code, name="house-check", **more):
    """A check that is a small Python program."""
    c = {"name": name, "argv": [sys.executable, "-c", code], "timeout_s": 20,
         "exit_map": {"0": "yes", "10": "wait", "11": "no"}}
    c.update(more)
    return c


class EnvironmentCase(TempCase):
    """Commands run with injected volume states, never with real volumes.

    `workplace` is the volume that holds the current folder.
    """

    def setUp(self):
        super().setUp()
        self.states = {"scratch": mounted(100)}
        self.workplace = "scratch"
        for name, made_up in (
                ("live_state", lambda volumes: {v["name"]: self.states[v["name"]] for v in volumes}),
                ("locate", lambda path, volumes, states: (self.workplace, None if self.workplace else "not declared"))):
            patcher = mock.patch.object(environment, name, made_up)
            patcher.start()
            self.addCleanup(patcher.stop)

    def environment_file(self, **more):
        volumes = more.setdefault("volumes", [volume()])
        more.setdefault("volume", volumes[0]["path"] if volumes else self.root)
        more.setdefault("stage_gib", {"cheapest": 40, "budget": 25, "brake": 10})
        return self.config_file(self.raw(**more))
