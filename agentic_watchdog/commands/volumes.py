"""`volumes`: the declared storage targets and their live state."""
from __future__ import annotations

from .. import advise as rules
from .. import environment, leases, units
from ..output import NOT_MEASURABLE, add_common_arguments, emit, fail
from . import _environment as shared


def register(subparsers):
    add_common_arguments(subparsers.add_parser(
        "volumes", help="storage targets with role, speed and free space"))


def run(args) -> int:
    config, warnings = shared.load(args)
    states = shared.live(config)
    try:
        active, _ = leases.LeaseStore(config["state_dir"]).snapshot()
    except leases.LeaseError as error:
        return fail("volumes", str(error), as_json=args.json, code=NOT_MEASURABLE)
    volumes = []
    warnings += (rules.sharing_warnings(config["volumes"], states)
                + environment.stale_warnings(config))
    pool = rules.pools(config["volumes"], states)
    for volume in config["volumes"]:
        state = states[volume["name"]]
        left = rules.capacity(volume, config["volumes"], states, active)
        volumes.append(dict(volume, state=state["state"], reason=state["reason"],
                            free_bytes=state["free"], total_bytes=state["total"],
                            read_only=state["read_only"],
                            shares_space_with=[
                                n for n, p in pool.items()
                                if p == pool[volume["name"]] and n != volume["name"]],
                            leased_bytes=left.get("leased"),
                            available_bytes=left.get("available")))
        if state["state"] != "mounted":
            warnings.append("%s is %s: %s" % (volume["name"], state["state"],
                                              state["reason"]))
    data = {"volumes": volumes, "object_storage": config.get("object_storage") or []}
    return emit("volumes", data, as_json=args.json, warnings=warnings,
                text=_text(data))


def _rate(value):
    return "write speed not measured" if value is None else "writes %g MiB/s" % value


def _text(data):
    lines = []
    for v in data["volumes"]:
        space = v["state"]
        if v["read_only"]:
            space = "read-only, %s free but not usable" % units.format_size(v["free_bytes"])
        elif v["available_bytes"] is not None:
            space = "%s free, %s usable" % (units.format_size(v["free_bytes"]),
                                            units.format_size(max(0, v["available_bytes"])))
        shared_with = (", shares its space with " + ", ".join(v["shares_space_with"])
                       if v["shares_space_with"] else "")
        lines.append("%s (%s, %s): %s, %s%s" % (
            v["name"], v["role"], v["kind"], space, _rate(v.get("write_mib_s")),
            shared_with))
    for o in data["object_storage"]:
        lines.append("%s (%s, object storage): not checked, %s" % (
            o["name"], o["role"], _rate(o.get("write_mib_s"))))
    return "\n".join(lines)
