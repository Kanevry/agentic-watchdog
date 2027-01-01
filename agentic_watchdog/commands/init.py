"""`init`: print a config suggestion for this machine. Writes nothing."""
from __future__ import annotations

import json

from .. import detect, environment
from ..output import add_common_arguments, emit

WARNINGS = [
    "roles are guessed from the filesystem: check every entry",
    "speeds are not measured and encryption is not known: both are null",
]


def register(subparsers):
    parser = subparsers.add_parser(
        "init", help="print a config suggestion for this machine",
        description="Reads the mount table and the free space, prints a "
        "suggestion and writes nothing.")
    add_common_arguments(parser, config=False)


def run(args) -> int:
    mounts, stored_on = detect.read()
    config = detect.suggest(mounts, environment.live_state, stored_on)
    warnings = WARNINGS + [
        "%s is a disk image and its entry is incomplete: set role, and "
        "backed_by to the volume its file is stored on" % v["name"]
        for v in config["volumes"] if v["kind"] == "image" and not v["backed_by"]]
    return emit("init", {"config": config}, as_json=args.json,
                warnings=warnings,
                text=json.dumps(config, indent=2, ensure_ascii=False))
