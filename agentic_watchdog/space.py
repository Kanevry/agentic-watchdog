"""Free space, stage and forecast. Everything except free() is plain arithmetic on journal entries sorted by time."""
import os

GIB = 2 ** 30
HOUR = 3600.0
STAGES = {0: "enough room", 1: "stage 1, getting tight: cheapest clean-up first", 2: "stage 2, tight: every class back to its budget",
          3: "stage 3, brake: start no heavy work"}


def free(volume):
    """Bytes an ordinary user can still write. Raises OSError if the volume cannot be asked."""
    s = os.statvfs(volume)
    return s.f_bavail * s.f_frsize


def stage(free_bytes, limits):
    """0 enough room, 1 cheapest first, 2 everything back to budget, 3 brake. limits is stage_gib from the configuration."""
    return sum(free_bytes < limits[name] * GIB for name in ("cheapest", "budget", "brake"))


def gib(b, sign=False):
    return "not measurable" if b is None else ("%+.1f GiB" if sign else "%.1f GiB") % (b / GIB)


def measurements(entries):
    return [e for e in entries if e["type"] == "measurement" and isinstance(e.get("free"), int)]


def nearest(entries, target, span):
    """The entry closest to the time target, at most span seconds away, or None."""
    near = [e for e in entries if abs(e["t"] - target) <= span]
    return min(near, key=lambda e: abs(e["t"] - target)) if near else None


def forecast(entries, target_gib):
    """Net loss of free space in bytes per hour over 8 and 24 hours. The worse one counts.

    trend: "not measurable", "already below", "shrinking" or "not shrinking". hours: time until free space is below target."""
    found = measurements(entries)
    out = {"target_gib": target_gib, "trend": "not measurable", "hours": None, "loss_per_hour": {"8h": None, "24h": None}}
    if not found:
        return out
    new = found[-1]
    for hours, span in ((8, 2), (24, 6)):
        old = nearest(found, new["t"] - hours * HOUR, span * HOUR)
        if old:
            out["loss_per_hour"]["%dh" % hours] = (old["free"] - new["free"]) / ((new["t"] - old["t"]) / HOUR)
    loss = max((x for x in out["loss_per_hour"].values() if x is not None), default=None)
    left = new["free"] - target_gib * GIB
    if left <= 0:
        out.update(trend="already below", hours=0)
    elif loss is not None:
        out.update(trend="shrinking", hours=left / loss) if loss > 0 else out.update(trend="not shrinking")
    return out


def forecast_text(f):
    target = "%g GiB" % f["target_gib"]
    return {"shrinking": "below %s in about %.0f hours" % (target, f["hours"] or 0), "already below": "already below %s" % target,
            "not measurable": "not measurable, needs measurements about 8 or 24 hours apart"}.get(f["trend"], f["trend"])
