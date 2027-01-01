"""measure: look at free space and the configured classes, and write one line to the journal."""
import os

from .. import config, measure, space
from ..config import ConfigError
from ..journal import Journal
from ..output import NOT_MEASURABLE, OK, add_common_arguments, emit

BEFORE_IS_VALID_H = 6


def register(subparsers):
    p = subparsers.add_parser("measure", help="measure classes and write one line to the journal")
    add_common_arguments(p)
    which = p.add_mutually_exclusive_group()
    which.add_argument("--full", action="store_true", help="all classes, at low priority (default: only the quick ones)")
    which.add_argument("--only", metavar="CLASS", help="a single class")
    phase = p.add_mutually_exclusive_group()
    phase.add_argument("--before", metavar="CLASS", help="call right before a clean-up of this class")
    phase.add_argument("--after", metavar="CLASS", help="call right after it: records what the clean-up really gained")


def _open_before(entries, name, now):
    """The measurement taken before a clean-up of this class that has no result yet, or None."""
    for e in reversed(entries):
        if now - e["t"] > BEFORE_IS_VALID_H * space.HOUR or (e["type"] == "action" and e.get("class") == name):
            return None
        if e.get("before") == name:
            return e
    return None


def _class_text(m):
    if m["bytes"] is None:
        return "not measurable (%s)" % m["reason"]
    text = "%s, %d files" % (space.gib(m["bytes"]), m["files"])
    return "at least %s, %d places not readable" % (text, m["unreadable"]) if m["unreadable"] else text


def run(args) -> int:
    c = config.load(args.config)
    names = {x["name"]: x["mode"] for x in c["classes"]}
    for name in (args.only, args.before, args.after):
        if name is not None and name not in names:
            raise ConfigError("There is no class '%s'. Known: %s" % (name, ", ".join(names) or "none"))
    if args.only and names[args.only] == "off":
        raise ConfigError("Class '%s' is off, it is never entered" % args.only)
    thorough = args.full or args.only is not None
    if thorough:
        os.nice(10)
    e = measure.run(c, "full" if thorough else "quick", args.only)
    if args.before:
        e["before"] = args.before
    lines = ["Free: %s, swap: %s, load %.1f, took %.1f s" % (space.gib(e["free"]), space.gib(e["swap"]), e["load"], e["duration_s"])]
    lines += ["  %s: %s" % (n, _class_text(m)) for n, m in e["classes"].items()]
    warnings = ["%s: not measurable (%s)" % (n, m["reason"]) for n, m in e["classes"].items() if m["bytes"] is None]
    code = NOT_MEASURABLE if args.only and e["classes"][args.only]["bytes"] is None else OK
    data = {"measurement": e, "action": None, "stored": True}
    try:
        journal = Journal(c["state_dir"])
        if args.after:
            before = _open_before(journal.read()[0], args.after, e["t"])
            if before:
                data["action"] = {"type": "action", "t": e["t"], "class": args.after, "free_before": before["free"],
                                  "free_after": e["free"], "gain": e["free"] - before["free"]}
                lines.append("Gain of %s: %s, seen in free space" % (args.after, space.gib(data["action"]["gain"], True)))
            else:
                warnings.append("No open 'measure --before %s' in the last %d hours, so no gain was recorded"
                                % (args.after, BEFORE_IS_VALID_H))
        journal.append(e)
        if data["action"]:
            journal.append(data["action"])
    except OSError as problem:  # a full disk must not hide the result
        code, data["stored"] = NOT_MEASURABLE, False
        warnings.append("The journal could not be written: %s" % problem)
    return emit("measure", data, as_json=args.json, ok=code == OK, warnings=warnings, text="\n".join(lines), code=code)
