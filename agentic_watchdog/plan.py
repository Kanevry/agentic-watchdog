"""Puts together what could be cleaned up, and why not. Only text, carries nothing out."""
import datetime
import os

from . import space
from .paths import canonical, is_under
from .space import GIB, HOUR

FRESH_H = 2          # older measurements are no basis for a plan
VALUE_IS_GOOD_H = 48  # so long the last successful value of a class counts
NO_GAIN = 3          # so many actions in a row without gain mean "broken or useless"


def _keep_list(path):
    """(protected paths, reason against any proposal or None)"""
    if not os.path.exists(path):
        return set(), "Keep list is missing: %s" % path
    if not os.path.isfile(path):
        return set(), "Keep list is not a file: %s" % path
    try:
        with open(path, encoding="utf-8") as f:
            lines = [line.strip() for line in f]
    except (OSError, UnicodeDecodeError):
        return set(), "Keep list is unreadable: %s" % path
    out = set()
    for number, line in enumerate(lines, 1):
        if not line or line.startswith("#"):
            continue
        if not line.startswith(("/", "~/")):
            return set(), "Keep list, line %d is not a complete path: %s" % (number, path)
        full = os.path.normpath(os.path.expanduser(line))
        out.update((canonical(full), canonical(os.path.realpath(full))))
    return out, None if out else "Keep list is empty: %s" % path


def read_keep_lists(paths):
    """All lists together: (protected paths, problems). Any problem means no proposal at all."""
    if not paths:
        return set(), ["No keep list is configured"]
    pairs = [_keep_list(p) for p in paths]
    return set().union(*(kept for kept, _ in pairs)), [problem for _, problem in pairs if problem]


def _value(entry, name):
    m = entry["classes"].get(name)
    return m if m and m["bytes"] is not None else None


def class_state(entries, name, now):
    """(last attempt, last successful value not older than 48 hours)"""
    attempt = good = None
    for e in space.measurements(entries):
        if name in e["classes"]:
            attempt = e["classes"][name]
            if now - e["t"] <= VALUE_IS_GOOD_H * HOUR and attempt["bytes"] is not None:
                good = attempt
    return attempt, good


def unknown_growth(entries, names, swap_tracked=True):
    """Loss of free space that no class and no swap explains, between two full runs 12 to 48 hours apart. None: not measurable."""
    full = [e for e in space.measurements(entries) if e["run"] == "full" and not e["partial"]]
    if not full:
        return None
    new = full[-1]
    old = space.nearest([e for e in full if 12 * HOUR <= new["t"] - e["t"] <= 48 * HOUR], new["t"] - 24 * HOUR, 24 * HOUR)
    if not old or (swap_tracked and (old["swap"] is None or new["swap"] is None)):
        return None
    growth, unclear = 0, []
    for n in names:
        a, b = _value(old, n), _value(new, n)
        if a and b and (a["fingerprint"], a["unreadable"]) == (b["fingerprint"], b["unreadable"]):
            growth += b["bytes"] - a["bytes"]
        else:
            unclear.append(n)
    lost = old["free"] - new["free"] - growth - (new["swap"] - old["swap"] if swap_tracked else 0)
    return {"bytes_per_day": lost * 24 * HOUR / (new["t"] - old["t"]), "includes_classes": unclear}


def _why_not(c, entries, config, protected, stage, now):
    """Why this class is no proposal right now, or None."""
    hold = c.get("hold")
    if hold and datetime.date.fromtimestamp(now) <= datetime.date.fromisoformat(hold["until"]):
        return "on hold until %s: %s (%s)" % (hold["until"], hold["reason"], hold["owner"])
    if any(is_under(canonical(p), kept) for p in c["paths"] for kept in protected):
        return "is on the keep list"
    actions = [e for e in entries if e["type"] == "action" and e["class"] == c["name"]]
    last = actions[-NO_GAIN:]
    if len(last) == NO_GAIN and all(a["gain"] < config["min_gain_gib"] * GIB for a in last):
        return "tool is broken or useless: %d times without measurable gain" % NO_GAIN
    if actions and now - actions[-1]["t"] < c["cooldown_h"] * HOUR:
        return "cooling down, last action %.0f hours ago" % ((now - actions[-1]["t"]) / HOUR)
    if c["mode"] == "watch":
        return "is only watched"
    return "only from stage %d on" % c["stage"] if c["stage"] > stage else None


def build(config, entries, now):
    """The plan. blocked: reasons against any proposal. measurable: false without a fresh measurement."""
    protected, blocked = read_keep_lists(config["keep_lists"])
    p = {"free_bytes": None, "stage": None, "measurable": False, "blocked": blocked, "proposals": [], "left_out": [],
         "enough": None, "unknown_growth": None}
    found = space.measurements(entries)
    if not found or now - found[-1]["t"] > FRESH_H * HOUR:
        blocked.append("There is no measurement from the last %d hours, measure first" % FRESH_H)
    if not found:
        return p
    p["measurable"] = now - found[-1]["t"] <= FRESH_H * HOUR
    p["free_bytes"], p["stage"] = found[-1]["free"], space.stage(found[-1]["free"], config["stage_gib"])
    growth = unknown_growth(entries, [c["name"] for c in config["classes"]], config["swap"] is not None)
    if growth and growth["bytes_per_day"] > config["unknown_gib_per_day"] * GIB:
        p["unknown_growth"] = growth
    candidates = []
    for c in config["classes"]:
        attempt, good = class_state(entries, c["name"], now)
        reason = None
        if c["mode"] == "off":
            reason = "is off, never entered"
        elif not good:
            reason = "not measurable (%s)" % (attempt or {}).get("reason", "no fresh value")
        if reason:
            p["left_out"].append({"class": c["name"], "reason": reason})
            continue
        over = good["bytes"] - c["budget_gib"] * GIB
        if over <= 0:
            continue
        reason = _why_not(c, entries, config, protected, p["stage"], now)
        if reason:
            p["left_out"].append({"class": c["name"], "reason": "%s over budget, but %s" % (space.gib(over), reason)})
        else:
            candidates.append((c["stage"], -over, c, bool(good["unreadable"])))
    if blocked or p["stage"] == 0:
        return p
    # Cheapest stage first, the largest excess first within it. Stop once it adds up to the top mark again.
    missing = config["stage_gib"]["cheapest"] * GIB - p["free_bytes"]
    for _, minus, c, at_least in sorted(candidates, key=lambda x: x[:2]):
        if missing <= 0:
            break
        kept = sum(any(is_under(k, canonical(q)) for q in c["paths"]) for k in protected)
        p["proposals"].append({"class": c["name"], "over_bytes": -minus, "at_least": at_least, "tool": c["tool"], "owner": c["owner"],
                               "protects": c["protects"], "kept_inside": kept})
        missing += minus
    p["enough"] = missing <= 0
    return p


def as_text(p):
    lines = ["Free: %s" % ("no measurement" if p["stage"] is None else "%s, %s" % (space.gib(p["free_bytes"]), space.STAGES[p["stage"]]))]
    if p["blocked"]:
        lines += ["No proposal, because:"] + ["  - " + b for b in p["blocked"]]
    elif p["stage"] and not p["proposals"]:
        lines.append("No proposal: no class over its budget may be proposed right now")
    for i, x in enumerate(p["proposals"], 1):
        lines.append("%d. %s: %s%s over budget. Tool: %s. Owner: %s" % (i, x["class"], "at least " if x["at_least"] else "",
                                                                       space.gib(x["over_bytes"]), x["tool"], x["owner"]))
        lines.append("   Stays: %s%s" % (x["protects"], ". Keep list entries inside: %d" % x["kept_inside"] if x["kept_inside"] else ""))
    if p["proposals"]:
        lines.append("On paper this is %s to get back to the top mark" % ("enough" if p["enough"] else "not enough"))
    if p["left_out"]:
        lines += ["Not proposed:"] + ["  - %s: %s" % (x["class"], x["reason"]) for x in p["left_out"]]
    if p["unknown_growth"]:
        g = p["unknown_growth"]
        lines.append("Something unknown grows by %s per day%s" % (space.gib(g["bytes_per_day"]), (
            ". This includes classes without comparable values: " + ", ".join(g["includes_classes"])) if g["includes_classes"] else ""))
    return "\n".join(lines)
