"""May this go? Hard locks first, points second. Plain arithmetic: facts in, verdict out. Carries nothing out.

Locks and kinds are fixed here, points and thresholds come from the configuration.
A missing or unusable fact means "not measurable", and the thing stays."""
import time

from .config import KINDS, PROCESS_KINDS, is_number

STAYS, LATER, NOW = "stays", "may go after waiting", "may go now"
QUIET_H = 2  # changed more recently than this is a lock, even when space is tight
CHANGES = {"merged": "change is merged", "closed": "change is closed", "open": None, "none": None}
DAY = 86400


def _yes_no(x):
    return isinstance(x, bool)


WORKTREE_FACTS = {"on_keep_list": _yes_no, "all_pushed": _yes_no, "all_committed": _yes_no, "irreplaceable_ignored_files": _yes_no,
                  "in_use": _yes_no, "hours_since_change": is_number, "change": lambda x: isinstance(x, str) and x in CHANGES}
PROCESS_FACTS = {"on_keep_list": _yes_no, "in_use": _yes_no, "owner_gone": _yes_no, "running_min": is_number, "idle_min": is_number,
                 "open_connection": _yes_no}


def _verdict(locks, reasons, rules, free_gib, penalty, measurable=True):
    v = {"verdict": STAYS, "points": None, "wait_h": None, "measurable": measurable, "locks": locks, "reasons": []}
    if reasons is None:
        return v
    total = sum(points for _, points in reasons)
    off = min(total, penalty)
    if off:
        reasons = reasons + [("something like this was brought back too soon", -off)]
    v.update(points=total - off, reasons=[{"text": text, "points": points} for text, points in reasons])
    if locks:
        return v
    if v["points"] >= rules["now_from"]:
        v.update(verdict=NOW, wait_h=0)
    elif v["points"] >= rules["later_from"]:
        tight = free_gib is not None and free_gib < rules["tight_below_gib"]
        v.update(verdict=LATER, wait_h=rules["wait_tight_h" if tight else "wait_h"])
    return v


def _worktree(f, r):
    hours = f["hours_since_change"]
    locks = [text for locked, text in (
        (f["on_keep_list"], "is on the keep list"),
        (not f["all_pushed"], "something is not pushed"),
        (not f["all_committed"], "something is not committed"),
        (f["irreplaceable_ignored_files"], "holds an ignored file that cannot be made again"),
        (f["in_use"], "a program or session works in it"),
        (hours < QUIET_H, "changed within the last %d hours" % QUIET_H)) if locked]
    reasons = []
    if f["all_pushed"] and f["all_committed"]:
        reasons.append(("everything is on the server", r["pushed"]))
    if CHANGES[f["change"]]:
        reasons.append((CHANGES[f["change"]], r["finished"]))
    if hours > r["long_from_h"]:
        reasons.append(("unused for more than %g hours" % r["long_from_h"], r["long_unused"]))
    elif hours >= QUIET_H:
        reasons.append(("unused for %g hours" % round(hours, 1), r["recently_unused"]))
    return locks, reasons


def _process(kind, f, r):
    locks = [text for locked, text in ((f["on_keep_list"], "is on the keep list"), (f["in_use"], "a session works with it"),
                                       (not f["owner_gone"], "nobody has shown that its owner is gone")) if locked]
    reasons = []
    if f["owner_gone"]:  # a missing parent process says nothing: services are started that way on purpose
        reasons.append(("its owner is gone", r["owner_gone"]))
    if f["running_min"] > r["usual_min"][kind] * r["too_long_factor"]:
        reasons.append(("running much longer than usual", r["running_too_long"]))
    if f["idle_min"] >= r["idle_from_min"] and not f["open_connection"]:
        reasons.append(("%g minutes without work and without a connection" % r["idle_from_min"], r["idle"]))
    return locks, reasons


def score(kind, facts, rules, free_gib=None, penalty=0):
    """The verdict for one thing. rules is "scoring" from the configuration."""
    if kind not in KINDS:
        return _verdict(["this kind is never up for removal"], None, rules, free_gib, penalty)
    facts = facts if isinstance(facts, dict) else {}
    wanted = PROCESS_FACTS if kind in PROCESS_KINDS else WORKTREE_FACTS
    missing = ["not measurable: %s" % name for name, usable in wanted.items() if not usable(facts.get(name))]
    if missing:
        return _verdict(missing, None, rules, free_gib, penalty, measurable=False)
    locks, reasons = _process(kind, facts, rules["process"]) if kind in PROCESS_KINDS else _worktree(facts, rules["worktree"])
    return _verdict(locks, reasons, rules, free_gib, penalty)


def penalty(entries, kind, rules):
    """Points off for a kind that was brought back too soon after removal. Stays until a person sets a later day in penalty_lifted."""
    lifted = rules["penalty_lifted"].get(kind, "")
    early = any(e["type"] == "recall" and e.get("kind") == kind and e["t"] - e["t_removed"] <= rules["recall_days"] * DAY
                and time.strftime("%Y-%m-%d", time.localtime(e["t"])) >= lifted for e in entries)
    return rules["recall_penalty"] if early else 0


def as_text(name, v):
    what = "may go after %g hours" % v["wait_h"] if v["verdict"] == LATER else v["verdict"]
    points = "no points" if v["points"] is None else "%g points" % v["points"]
    why = ["lock: " + lock for lock in v["locks"]] + ["%s %+g" % (r["text"], r["points"]) for r in v["reasons"]]
    return "%s: %s, %s (%s)" % (name, what, points, "; ".join(why) or "nothing speaks for it")
