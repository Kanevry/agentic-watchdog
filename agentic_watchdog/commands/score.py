"""score: a verdict on one worktree or process from facts the caller has gathered. Looks at nothing itself."""
import json
import sys

from .. import config, plan, score, space
from ..config import ConfigError
from ..journal import Journal
from ..output import NO, NOT_MEASURABLE, OK, WAIT, add_common_arguments, emit


def register(subparsers):
    p = subparsers.add_parser("score", help="may this worktree or process go? facts in, verdict out; carries nothing out")
    add_common_arguments(p)
    p.add_argument("facts", nargs="?", default="-", help='JSON file, or - for stdin: {"name": ..., "kind": ..., "facts": {...}}')


def _read(source):
    try:
        if source == "-":
            thing = json.load(sys.stdin)
        else:
            with open(source, encoding="utf-8") as f:
                thing = json.load(f)
    except (OSError, ValueError, RecursionError) as e:
        raise ConfigError("The facts are not readable: %s" % e)
    errors = []
    if not config.check_fields(thing, {"name", "kind", "facts"}, set(), "facts", errors):
        raise ConfigError("\n".join(errors))
    if not config.is_text(thing["name"]) or not config.is_text(thing["kind"]):
        raise ConfigError("facts: 'name' and 'kind' must be texts")
    return thing


def run(args) -> int:
    c = config.load(args.config)
    thing = _read(args.facts)
    entries, broken = Journal(c["state_dir"]).read()
    warnings = ["%d journal lines are unreadable" % broken] if broken else []
    try:
        free_gib = space.free(c["volume"]) / space.GIB
    except OSError:
        free_gib = None  # then the longer waiting time counts
        warnings.append("Free space is not measurable")
    v = score.score(thing["kind"], thing["facts"], c["scoring"], free_gib, score.penalty(entries, thing["kind"], c["scoring"]))
    problems = plan.read_keep_lists(c["keep_lists"])[1]
    if problems:  # without a usable keep list nobody can say that something is not on it
        v.update(verdict=score.STAYS, wait_h=None, locks=v["locks"] + problems)
    code = NOT_MEASURABLE if not v["measurable"] else {score.NOW: OK, score.LATER: WAIT, score.STAYS: NO}[v["verdict"]]
    return emit("score", dict(v, name=thing["name"], kind=thing["kind"]), as_json=args.json, ok=v["measurable"], warnings=warnings,
                text=score.as_text(thing["name"], v), code=code)
