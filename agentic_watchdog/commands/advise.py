"""`advise`: rank the storage targets for a piece of work."""
from __future__ import annotations

from .. import advise as rules
from .. import environment, leases, units
from ..output import NOT_MEASURABLE, USAGE, add_common_arguments, emit, fail
from . import _environment as shared


def register(subparsers):
    parser = subparsers.add_parser(
        "advise", help="tell where work or data belongs, and why not elsewhere",
        description="Ranks the declared targets. Durations come from the rates "
        "in the config. Object storage is not contacted.")
    shared.add_work_arguments(parser)
    parser.add_argument("--only-copy", action="store_true",
                        help="this data exists nowhere else")
    add_common_arguments(parser)


def run(args) -> int:
    config, warnings = shared.load(args)
    try:
        need = units.parse_size(args.need)
    except ValueError as error:
        return fail("advise", str(error), as_json=args.json, code=USAGE)
    try:
        active, expired = leases.LeaseStore(config["state_dir"]).snapshot()
    except leases.LeaseError as error:
        return fail("advise", str(error), as_json=args.json, code=NOT_MEASURABLE)
    states = shared.live(config)
    data = rules.advise(need, args.kind, config, states, active,
                        files=args.files, only_copy=args.only_copy)
    data.update(need_bytes=need, kind=args.kind, files=args.files)
    warnings += (shared.unasked_checks(config, "advise")
                + rules.sharing_warnings(config["volumes"], states)
                + environment.stale_warnings(config))
    if expired:
        warnings.append("%d expired lease(s) ignored" % len(expired))
    # Object storage is not checked, so alone it is no yes.
    code = rules.EXIT_CODES[data["decision"]]
    return emit("advise", data, as_json=args.json, ok=code != NOT_MEASURABLE,
                warnings=warnings, text=_text(data), code=code)


def _text(data):
    lines = [] if data["decision"] == rules.YES else [
        "no measured target fits: %s" % data["decision"]]
    for number, t in enumerate(data["targets"], 1):
        facts = ["takes " + units.format_duration(t["duration_s"])
                 if t["duration_s"] is not None else "duration unknown"]
        if t["measured"]:
            facts.append("%s free afterwards" % units.format_size(t["free_after"]))
        if t["cost"]:
            facts.append("costs %.2f per month" % t["cost"]["per_month"])
        lines.append("%d. %s: %s" % (number, t["name"], ", ".join(facts)))
        lines += ["   - " + note for note in t["notes"]]
    for r in data["rejected"]:
        lines.append("not %s: %s%s%s" % (
            r["name"], r["reason"], shared.when(r),
            "; " + r["suggestion"] if r["suggestion"] else ""))
    return "\n".join(lines)
