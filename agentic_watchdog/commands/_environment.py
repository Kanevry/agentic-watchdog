"""What the environment commands share."""
from __future__ import annotations

import datetime
import os
import time

from .. import checks, config as config_file, defaults, environment, plan
from ..config import ConfigError
from ..journal import Journal
from ..paths import canonical, is_under
from ..units import GIB


def _count(text):
    value = int(text)
    if value < 1:
        raise ValueError("must be 1 or more")
    return value


def add_work_arguments(parser):
    parser.add_argument("--need", required=True,
                        help="space needed with its unit, such as 800M, 5G or 1.5T (binary)")
    parser.add_argument("--kind", required=True, choices=environment.WORK_KINDS,
                        help="kind of work")
    parser.add_argument("--files", type=_count, metavar="N",
                        help="number of files, if known")


def load(args, with_checks=False):
    """(config, warnings), and make sure this command can work with it.

    Without any config file, the volumes of this machine are detected.
    """
    at = vars(args).get("at")
    config, warnings = defaults.load(args.config, [at] if at else [])
    if not config.get("volumes"):
        raise ConfigError("the config declares no volumes; "
                          "`init` prints a suggestion for this machine")
    if with_checks and config.get("checks"):
        path = (args.config or os.environ.get(config_file.ENV_CONFIG)
                or config_file.DEFAULT_CONFIG)
        problem = checks.config_file_problem(os.path.expanduser(path))
        if problem:
            raise ConfigError("checks are not run: " + problem)
    watched = _watched(config)
    if watched:
        # Below the brake no heavy work should start, whatever its reserve says.
        watched["reserve_gib"] = max(watched["reserve_gib"],
                                     config["stage_gib"]["brake"])
    return config, warnings


def _watched(config):
    """The declared volume that `status` and `plan` look at, or None."""
    place = canonical(config["volume"])
    return next((v for v in config["volumes"]
                 if canonical(environment.normal_path(v["path"])) == place), None)


def reclaimable(config):
    """Bytes that `plan` proposes to clean up: {volume name: bytes}.

    Classes stored on another declared volume do not count.
    """
    watched = _watched(config)
    if not watched or not config["classes"]:
        return {}
    others = [canonical(environment.normal_path(v["path"]))
              for v in config["volumes"] if v is not watched and v["path"] != "/"]
    here = {c["name"] for c in config["classes"]
            if not any(is_under(canonical(p), o) for p in c["paths"] for o in others)}
    entries, _ = Journal(config["state_dir"]).read()
    proposals = plan.build(config, entries, time.time())["proposals"]
    return {watched["name"]: sum(p["over_bytes"] for p in proposals
                                 if p["class"] in here)}


def find_volume(config, name):
    for volume in config["volumes"]:
        if volume["name"] == name:
            return volume
    raise ConfigError("no volume with this name in the config")


def live(config):
    """Live state of all volumes: only together they show who shares space."""
    return environment.live_state(config["volumes"])


def unasked_checks(config, command):
    """A warning if this command answers without the configured checks."""
    if not config.get("checks"):
        return []
    return ["`%s` did not ask the configured checks; before you start, ask "
            "`can-start --volume NAME`" % command]


def when(entry):
    if "wait_until" not in entry:
        return ""
    moment = datetime.datetime.fromtimestamp(entry["wait_until"])
    return ", at the latest " + moment.strftime("%Y-%m-%d %H:%M")
