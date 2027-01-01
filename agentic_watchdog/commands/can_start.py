"""`can-start`: is there room for this work right now?"""
from __future__ import annotations

import os
import shlex

from .. import advise as advice_rules
from .. import checks, environment, leases, units
from ..output import NOT_MEASURABLE, USAGE, add_common_arguments, emit, fail
from . import _environment as shared

NAME = "can-start"


def register(subparsers):
    parser = subparsers.add_parser(
        NAME, help="tell whether work of a given size can start now",
        description="The answer is about the volume of the current folder. A "
        "yes holds only there. Runs the checks from the config first, the "
        "strictest answer wins. It reads and advises only, and it cannot know "
        "what other programs will write next.",
        epilog="Exit codes: 0 yes, 2 usage or config error, 3 not measurable, "
        "10 wait, 11 no.")
    shared.add_work_arguments(parser)
    place = parser.add_mutually_exclusive_group()
    place.add_argument("--at", metavar="PATH",
                       help="folder the work writes to (default: current folder)")
    place.add_argument("--volume", metavar="NAME",
                       help="ask about this volume instead; without a config "
                       "file its name is its mount point")
    parser.add_argument("--compare", action="store_true",
                        help="show whether the own answer is the same, "
                        "stricter or looser than each check")
    parser.add_argument("--lease", action="store_true",
                        help="reserve the space if the answer is yes")
    parser.add_argument("--owner", help="who holds the lease")
    parser.add_argument("--purpose", help="what the lease is for")
    parser.add_argument("--ttl", default="2h", help="lease time (default 2h)")
    add_common_arguments(parser)


def run(args) -> int:
    config, warnings = shared.load(args, with_checks=True)
    if args.volume is not None:
        shared.find_volume(config, args.volume)
    try:
        need = units.parse_size(args.need)
        ttl = units.parse_duration(args.ttl)
        purpose = args.purpose or args.kind
        if args.lease:
            leases.check_request(args.owner, purpose, need, ttl)
    except ValueError as error:
        return fail(NAME, str(error), as_json=args.json, code=USAGE)

    results = checks.run_checks(config.get("checks"), need, args.kind,
                                args.volume)
    checked, more = checks.combine(results)
    warnings += more
    at = None
    if args.volume is None:
        at = os.getcwd()
        if args.at:
            at = os.path.join(at, os.path.expanduser(args.at))
    store = leases.LeaseStore(config["state_dir"])
    proposed = shared.reclaimable(config)

    facts = {}

    def advise(volume):
        return advice_rules.advise(need, args.kind, config, facts["states"],
                                   facts["leases"], files=args.files,
                                   only=volume, reclaimable=proposed)

    def own_answer(active):
        states = shared.live(config)
        place, problem = (args.volume, None) if at is None else (
            environment.locate(at, config["volumes"], states))
        facts.update(states=states, leases=active, place=place)
        return advise(place) if place else advice_rules.no_workplace(
            "%s: %s" % (at, problem))

    lease = None
    try:
        if args.lease and checked == advice_rules.YES:
            seen = []

            def choose(active):
                seen.append(own_answer(active))
                fits = seen[0]["decision"] == advice_rules.YES
                return facts["place"] if fits else None

            lease = store.reserve(args.owner, purpose, need, ttl, choose)
            own = seen[0]
        else:
            active, _ = store.snapshot()
            own = own_answer(active)
        _, expired = store.snapshot()
    except leases.LeaseError as error:
        return fail(NAME, str(error), as_json=args.json, code=NOT_MEASURABLE)

    if expired:
        warnings.append("%d expired lease(s) ignored" % len(expired))
    place = facts["place"]
    warnings += advice_rules.sharing_warnings(config["volumes"], facts["states"])
    warnings += environment.stale_warnings(config)
    answer = checks.strictest([checked, own["decision"]])
    chosen = place if answer == advice_rules.YES else None
    suggestion = None
    if own["decision"] != advice_rules.YES and all(r["about_space"] for r in results):
        suggestion = _suggestion(advise(None), place, args)
    own_reasons = advice_rules.reasons(own)
    data = {"answer": answer, "need_bytes": need, "kind": args.kind,
            "workplace": {"at": at, "volume": place}, "volume": chosen,
            "path": shared.find_volume(config, chosen)["path"] if chosen else None,
            "reasons": own_reasons + [_check_reason(r) for r in results
                                      if r["answer"] != advice_rules.YES],
            "suggestion": suggestion, "own": own, "checks": results, "lease": lease}
    if args.compare:
        # Same facts as above, from before an own new lease.
        data["compare"] = [_compare(r, r["volume"] or place,
                                    advise(r["volume"]) if r["volume"] else own)
                           for r in results]
        # A looser own answer is a failure. The check is stricter and counts,
        # so the exit code is never 0 in that case.
        data["compare_failed"] = any(
            row["relation"] == "looser" for row in data["compare"])
        if not results:
            warnings.append("nothing to compare: the config has no checks")
    code = advice_rules.EXIT_CODES[answer]
    return emit(NAME, data, as_json=args.json, ok=code != NOT_MEASURABLE, warnings=warnings,
                text=_text(data), code=code)


def _next_call(args, volume):
    """The same question for another volume, ready to run."""
    words = ["awd", NAME, "--need", args.need, "--kind", args.kind, "--volume", volume]
    if args.files:
        words += ["--files", str(args.files)]
    if args.lease:
        words += ["--lease", "--owner", args.owner]
        if args.purpose:
            words += ["--purpose", args.purpose]
        words += ["--ttl", args.ttl]
    if args.config:
        words += ["--config", os.path.abspath(os.path.expanduser(args.config))]
    return " ".join(shlex.quote(word) for word in words)


def _suggestion(advice, place, args):
    """The best measured volume other than the workplace, or None."""
    return next(({"volume": t["name"], "path": t["path"],
                  "free_after": t["free_after"],
                  "command": _next_call(args, t["name"])} for t in advice["targets"]
                 if t["measured"] and t["name"] != place), None)


def _check_reason(result):
    return "check %s says %s: %s" % (result["name"], result["answer"],
                                     result["reason"])


def _compare(result, volume, own):
    relation = checks.relation(own["decision"], result)
    return {"check": result["name"], "check_answer": result["answer"],
            "volume": volume, "own_answer": own["decision"],
            "relation": relation,
            "reasons": advice_rules.reasons(own) if relation == "stricter" else []}


def _text(data):
    head = "%s: %s for %s" % (data["answer"],
                              units.format_size(data["need_bytes"]), data["kind"])
    if data["volume"]:
        head += " on %s. This holds only for that volume" % data["volume"]
        if data["path"] != data["volume"]:
            head += ", below %s" % data["path"]
    elif data["workplace"]["volume"]:
        head += " on %s" % data["workplace"]["volume"]
    lines = [head]
    for target in data["own"]["targets"]:
        if target["measured"]:
            lines.append("  %s: fits, %s free afterwards" % (
                target["name"], units.format_size(target["free_after"])))
    for entry in data["own"]["rejected"]:
        lines.append("  %s: %s%s" % (entry["name"], entry["reason"],
                                     shared.when(entry)))
    for result in data["checks"]:
        detail = result["reason"]
        lines.append("  check %s: %s%s" % (
            result["name"], result["answer"],
            " (%s)" % detail if detail else ""))
    for row in data.get("compare", []):
        relation = row["relation"]
        lines.append("  compare %s: check says %s, own answer%s is %s: %s%s" % (
            row["check"], row["check_answer"],
            " for " + row["volume"] if row["volume"] else "", row["own_answer"],
            "LOOSER, this is a failure" if relation == "looser" else relation,
            ", because " + "; ".join(row["reasons"]) if row["reasons"] else ""))
    if data["suggestion"]:
        name, path = data["suggestion"]["volume"], data["suggestion"]["path"]
        lines.append("  would fit on %s%s: start there and ask again with: %s" % (
            name, "" if path == name else " at " + path, data["suggestion"]["command"]))
    if data["lease"]:
        lines.append("  lease %s on %s" % (data["lease"]["id"],
                                           data["lease"]["volume"]))
    return "\n".join(lines)
