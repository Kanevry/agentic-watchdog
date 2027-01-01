"""status: free space right now, stage and forecast. Enters no folder."""
from .. import defaults, space
from ..journal import Journal
from ..output import add_common_arguments, emit


def register(subparsers):
    add_common_arguments(subparsers.add_parser("status", help="free space now, stage and forecast"))


def run(args) -> int:
    c, warnings = defaults.load(args.config)
    free = space.free(c["volume"])
    stage = space.stage(free, c["stage_gib"])
    entries, broken = Journal(c["state_dir"]).read()
    forecast = space.forecast(entries, c["forecast_target_gib"])
    warnings += ["%d journal lines are unreadable" % broken] if broken else []
    data = {"machine": c["machine"], "volume": c["volume"], "free_bytes": free, "stage": stage, "stage_text": space.STAGES[stage],
            "stage_gib": {n: c["stage_gib"][n] for n in ("cheapest", "budget", "brake")}, "forecast": forecast}
    text = "%s: %s free on %s, %s\nForecast: %s" % (c["machine"], space.gib(free), c["volume"], space.STAGES[stage],
                                                    space.forecast_text(forecast))
    return emit("status", data, as_json=args.json, warnings=warnings, text=text)
