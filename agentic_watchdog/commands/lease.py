"""`lease`: reserve space before work starts, list and release reservations."""
from __future__ import annotations

from .. import advise as rules
from .. import defaults, leases, units
from ..output import NOT_MEASURABLE, USAGE, add_common_arguments, emit, fail
from . import _environment as shared


def register(subparsers):
    parser = subparsers.add_parser(
        "lease", help="reserve space so others do not count on it",
        description="A lease is an agreement between programs that ask this "
        "tool. It holds no disk space and stops nobody who does not ask.")
    actions = parser.add_subparsers(dest="action", metavar="action", required=True)
    add = actions.add_parser("add", help="reserve space if it is there")
    add.add_argument("--volume", required=True)
    add.add_argument("--need", required=True, help="size, such as 5G")
    add.add_argument("--owner", required=True)
    add.add_argument("--purpose", required=True)
    add.add_argument("--ttl", default="2h", help="30m, 2h, 1d, at most 7d (default 2h)")
    add_common_arguments(add)
    add_common_arguments(actions.add_parser("list", help="active and expired leases"))
    release = actions.add_parser("release", help="give back one of your own leases")
    release.add_argument("id")
    release.add_argument("--owner", required=True)
    add_common_arguments(release)


def run(args) -> int:
    action = {"add": _add, "list": _list, "release": _release}[args.action]
    try:
        return action(args)
    except (leases.LeaseDenied, ValueError) as error:
        return fail("lease", str(error), as_json=args.json, code=USAGE)
    except leases.LeaseError as error:
        return fail("lease", str(error), as_json=args.json, code=NOT_MEASURABLE)


def _add(args):
    config, warnings = shared.load(args)
    volume = shared.find_volume(config, args.volume)
    need = units.parse_size(args.need)
    answers = []
    warnings += shared.unasked_checks(config, "lease add")

    def choose(active):
        states = shared.live(config)
        warnings.extend(rules.sharing_warnings(config["volumes"], states))
        answers.append(rules.fit(need, volume, config["volumes"], states, active))
        return args.volume if answers[0]["decision"] == rules.YES else None

    lease = leases.LeaseStore(config["state_dir"]).reserve(
        args.owner, args.purpose, need, units.parse_duration(args.ttl), choose)
    answer = answers[0]
    code = rules.EXIT_CODES[answer["decision"]]
    text = ("lease %s: %s on %s" % (lease["id"], units.format_size(need), args.volume)
            if lease else "%s: %s%s" % (answer["decision"], answer["reason"],
                                        shared.when(answer)))
    return emit("lease", {"action": "add", "lease": lease, "answer": answer},
                as_json=args.json, ok=code != NOT_MEASURABLE, warnings=warnings,
                text=text, code=code)


def _list(args):
    folder, warnings = defaults.state_dir(args.config)
    active, expired = leases.LeaseStore(folder).snapshot()
    lines = ["%s  %s  %s on %s for %s%s" % (
        x["id"], state, units.format_size(x["size"]), x["volume"], x["owner"],
        shared.when({"wait_until": x["expires_at"]}) if state == "active" else "")
        for state, found in (("active", active), ("expired", expired)) for x in found]
    return emit("lease", {"action": "list", "active": active, "expired": expired},
                as_json=args.json, warnings=warnings, text="\n".join(lines) or "no leases")


def _release(args):
    folder, warnings = defaults.state_dir(args.config)
    lease = leases.LeaseStore(folder).release(args.id, args.owner)
    return emit("lease", {"action": "release", "lease": lease},
                as_json=args.json, warnings=warnings, text="released %s" % lease["id"])
