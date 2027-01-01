"""Loads and validates the configuration of one machine (JSON). Touches none of the folders it names."""
import copy
import datetime
import json
import math
import os
import re

from . import NAME, environment
from .paths import NeverEnter, canonical, is_under

ENV_CONFIG = NAME.upper().replace("-", "_") + "_CONFIG"
DEFAULT_CONFIG = "~/.config/%s/config.json" % NAME

RUNS = ("quick", "full")
MODES = ("off", "watch", "propose")
PROCESS_KINDS = ("test", "build", "test-browser", "helper")  # every other kind of process is never up for ending
KINDS = ("worktree",) + PROCESS_KINDS
ENVIRONMENT_KEYS = {"volumes", "object_storage", "reserve_gib", "leases", "checks"}  # validated by environment.py

REQUIRED = {"machine", "volume", "stage_gib"}
DEFAULTS = {
    "swap": None,
    "state_dir": "~/.local/state/%s" % NAME,
    "keep_lists": [],
    "never_enter": [],
    "classes": [],
    "forecast_target_gib": 20,
    "unknown_gib_per_day": 5,
    "max_load": 14,
    "time_limit_s": {"quick": 2, "full": 300},
    "total_limit_s": {"quick": 4, "full": 1800},
    "cooldown_h": 24,
    "min_gain_gib": 0.1,
    "scoring": {
        "now_from": 75, "later_from": 50, "wait_h": 24, "wait_tight_h": 2, "tight_below_gib": 25,
        "recall_days": 7, "recall_penalty": 25, "quiet_days": 14, "penalty_lifted": {},
        "worktree": {"pushed": 50, "finished": 25, "long_unused": 25, "recently_unused": 10, "long_from_h": 24},
        "process": {"owner_gone": 50, "running_too_long": 25, "idle": 25, "idle_from_min": 30, "too_long_factor": 3,
                    "usual_min": {"test": 30, "build": 30, "test-browser": 60, "helper": 480}},
    },
}
CLASS_REQUIRED = {"name", "owner", "paths", "budget_gib", "run", "stage", "tool", "protects", "mode"}
CLASS_OPTIONAL = {"note", "hold", "off", "cooldown_h"}


class ConfigError(Exception):
    """The configuration cannot be used. The text is meant for people and lists every problem found."""


def load(path=None) -> dict:
    """Read, validate and complete the configuration. Raises ConfigError."""
    return validate(_read(os.path.expanduser(path or os.environ.get(ENV_CONFIG) or DEFAULT_CONFIG)))


# --- small checks, also for environment.py -----------------------------------------------------------------------------

def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0


def is_text(x):
    return isinstance(x, str) and bool(x.strip()) and x.isprintable()


def check_fields(d, required, optional, where, errors):
    """Report missing and unknown fields. True if every required field is there."""
    if not isinstance(d, dict):
        errors.append("%s: must be an object { ... }" % where)
        return False
    errors += ["%s: field '%s' is missing" % (where, f) for f in sorted(required - set(d))]
    errors += ["%s: unknown field '%s', maybe a typo" % (where, f) for f in sorted(set(d) - required - optional)]
    return required <= set(d)


def check_path(p, where, errors):
    """Check a literal path and return it with ~ resolved, or None."""
    if not is_text(p) or not (p.startswith("/") or p == "~" or p.startswith("~/")):
        errors.append("%s: path %r must be complete and start with / or ~/" % (where, p))
    elif re.search(r"[*?\[\]$]", p) or ".." in p.split("/"):
        errors.append("%s: path %r contains a wildcard or '..', only literal paths are allowed" % (where, p))
    else:
        return "/" + os.path.normpath(os.path.expanduser(p)).lstrip("/")
    return None


def _numbers(d, names, optional, where, errors):
    """An object whose required fields are all numbers."""
    if not check_fields(d, set(names), optional | {"note"}, where, errors):
        return False
    bad = [n for n in sorted(names) if not is_number(d[n])]
    errors += ["%s: '%s' must be a number, 0 or more" % (where, n) for n in bad]
    return not bad


def _date(x, where, errors):
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", x):
            raise ValueError
        datetime.date.fromisoformat(x)
    except (TypeError, ValueError):
        errors.append("%s must be a date YYYY-MM-DD" % where)


def _explained(d, texts, date, where, errors):
    """An object made of texts and one date: hold or off."""
    if check_fields(d, set(texts) | {date}, set(), where, errors):
        errors += ["%s: '%s' must be a text and not empty" % (where, t) for t in texts if not is_text(d[t])]
        _date(d[date], "%s: '%s'" % (where, date), errors)


# --- reading -----------------------------------------------------------------------------------------------------------

def _no_duplicates(pairs):
    d = {}
    for name, value in pairs:
        if name in d:
            raise ConfigError("Field '%s' appears twice in the same object" % name)
        d[name] = value
    return d


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f, object_pairs_hook=_no_duplicates)
    except FileNotFoundError:
        raise ConfigError("No configuration at %s. Name one with --config or $%s" % (path, ENV_CONFIG))
    except json.JSONDecodeError as e:
        raise ConfigError("%s is not valid JSON, line %d: %s" % (path, e.lineno, e.msg))
    except (OSError, UnicodeDecodeError, RecursionError) as e:
        raise ConfigError("%s is not readable: %s" % (path, e))


def _with_defaults(given, defaults):
    """Fill in what is missing, also inside nested objects. Wrong types stay as they are and are reported later."""
    if not isinstance(given, dict) or not isinstance(defaults, dict):
        return given
    out = copy.deepcopy(defaults)
    for name, value in given.items():
        out[name] = _with_defaults(value, defaults[name]) if name in defaults else value
    return out


# --- validation --------------------------------------------------------------------------------------------------------

def _class_paths(c, never, where, errors):
    if not isinstance(c["paths"], list) or not c["paths"]:
        errors.append("%s: 'paths' must be a list with at least one path" % where)
        return []
    out, home = [], canonical(os.path.expanduser("~"))
    for raw in c["paths"]:
        p = check_path(raw, where, errors)
        if p is None:
            continue
        if is_under(home, canonical(p)):
            errors.append("%s: path %r is too large for one class" % (where, raw))
        elif never and never.covers(p):
            errors.append("%s: path %r matches never_enter" % (where, raw))
        else:
            out.append(p)
    return out


def _class(c, number, never, errors):
    where = "class %d" % number
    if isinstance(c, dict) and is_text(c.get("name")):
        where = "class '%s'" % c["name"]
    if not check_fields(c, CLASS_REQUIRED, CLASS_OPTIONAL, where, errors):
        return None
    for f in ("name", "owner", "tool", "protects"):
        if not is_text(c[f]):
            errors.append("%s: '%s' must be a text and not empty" % (where, f))
    for f in ("budget_gib", "cooldown_h"):
        if f in c and not is_number(c[f]):
            errors.append("%s: '%s' must be a number, 0 or more" % (where, f))
    if c["run"] not in RUNS:
        errors.append("%s: 'run' must be quick or full" % where)
    if isinstance(c["stage"], (bool, float)) or c["stage"] not in (1, 2, 3):
        errors.append("%s: 'stage' must be 1, 2 or 3" % where)
    if c["mode"] not in MODES:
        errors.append("%s: 'mode' must be off, watch or propose. This version never cleans up by itself" % where)
    if "hold" in c:
        _explained(c["hold"], ("reason", "owner"), "until", where + ", hold", errors)
    if "off" in c:
        _explained(c["off"], ("reason",), "since", where + ", off", errors)
    elif c["mode"] == "off":
        errors.append("%s: mode off needs a field 'off' with reason and since" % where)
    return dict(c, paths=_class_paths(c, never, where, errors))


def _overlaps(classes, errors):
    names, places = set(), []
    for c in classes:
        name = str(c["name"])
        if name in names:
            errors.append("class '%s' appears twice" % name)
        names.add(name)
        for p in c["paths"]:
            a = canonical(p)
            errors += ["The paths of the classes '%s' and '%s' overlap: %s and %s" % (other, name, q, p)
                       for q, other in places if is_under(a, canonical(q)) or is_under(canonical(q), a)]
            places.append((p, name))


def _scoring(s, errors):
    groups = {"worktree", "process", "penalty_lifted"}
    plain = set(DEFAULTS["scoring"]) - groups
    if _numbers(s, plain, groups, "scoring", errors) and not s["now_from"] > s["later_from"] > 0:
        errors.append("scoring: now_from must be greater than later_from, and later_from greater than 0")
    if not isinstance(s, dict):
        return
    _numbers(s["worktree"], set(DEFAULTS["scoring"]["worktree"]), set(), "scoring, worktree", errors)
    process = s["process"]
    _numbers(process, set(DEFAULTS["scoring"]["process"]) - {"usual_min"}, {"usual_min"}, "scoring, process", errors)
    if isinstance(process, dict):
        _numbers(process["usual_min"], set(PROCESS_KINDS), set(), "scoring, usual_min", errors)
    lifted = s["penalty_lifted"]
    if check_fields(lifted, set(), set(KINDS), "scoring, penalty_lifted", errors):
        for kind, date in lifted.items():
            _date(date, "scoring, penalty_lifted: '%s'" % kind, errors)


def _never_enter(patterns, errors):
    """The compiled patterns, or None if they are not usable."""
    if not isinstance(patterns, list):
        errors.append("'never_enter' must be a list of patterns")
        return None
    bad = [p for p in patterns if not is_text(p) or p.endswith("/") or "//" in p or ".." in p.split("/")
           or p in ("~", "*") or (p.startswith("~") and not p.startswith("~/"))]
    errors += ["never_enter: pattern %r is not usable. Examples: 'private*', 'work/secret', '~/Documents'" % (p,) for p in bad]
    return None if bad else NeverEnter(patterns)


def validate(raw):
    """Return the completed configuration or raise ConfigError with every problem found."""
    errors = []
    if not check_fields(raw, REQUIRED, set(DEFAULTS) | ENVIRONMENT_KEYS | {"note"}, "configuration", errors):
        raise ConfigError("\n".join(errors))
    c = _with_defaults(raw, DEFAULTS)
    if not is_text(c["machine"]):
        errors.append("'machine' must be a name")
    c["volume"] = check_path(c["volume"], "volume", errors)
    c["state_dir"] = check_path(c["state_dir"], "state_dir", errors)
    if c["swap"] is not None:
        c["swap"] = check_path(c["swap"], "swap", errors)
    if isinstance(c["keep_lists"], list):
        c["keep_lists"] = [check_path(p, "keep_lists", errors) for p in c["keep_lists"]]
    else:
        errors.append("'keep_lists' must be a list of paths")
    for f in ("forecast_target_gib", "unknown_gib_per_day", "max_load", "cooldown_h", "min_gain_gib"):
        if not is_number(c[f]):
            errors.append("'%s' must be a number, 0 or more" % f)
    for f in ("time_limit_s", "total_limit_s"):
        _numbers(c[f], RUNS, set(), f, errors)
    s = c["stage_gib"]
    if _numbers(s, ("cheapest", "budget", "brake"), set(), "stage_gib", errors) and not s["cheapest"] > s["budget"] > s["brake"]:
        errors.append("stage_gib: cheapest must be greater than budget, and budget greater than brake")
    _scoring(c["scoring"], errors)
    never = _never_enter(c["never_enter"], errors)
    if not isinstance(c["classes"], list):
        errors.append("'classes' must be a list")
        c["classes"] = []
    found = [_class(x, i, never, errors) for i, x in enumerate(c["classes"], 1)]
    c["classes"] = [dict({"cooldown_h": c["cooldown_h"]}, **x) for x in found if x]
    _overlaps(c["classes"], errors)
    errors += environment.validate(c)
    if errors:
        raise ConfigError("\n".join(errors))
    return c
