"""plan: what could be cleaned up, in which order, and why the rest stays. Carries nothing out."""
import time

from .. import config, plan
from ..journal import Journal
from ..output import NO, NOT_MEASURABLE, OK, add_common_arguments, emit


def register(subparsers):
    add_common_arguments(subparsers.add_parser("plan", help="what could be cleaned up, with reasons; carries nothing out"))


def run(args) -> int:
    c = config.load(args.config)
    entries, broken = Journal(c["state_dir"]).read()
    p = plan.build(c, entries, time.time())
    code = NOT_MEASURABLE if not p["measurable"] else NO if p["blocked"] else OK
    return emit("plan", p, as_json=args.json, ok=p["measurable"], text=plan.as_text(p), code=code,
                warnings=["%d journal lines are unreadable" % broken] if broken else [])
