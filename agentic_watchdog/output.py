"""One output format and one set of exit codes for every command.

Exit codes are a stable interface:
  0   yes, or the command did its job
  2   usage or configuration error
  3   not measurable (or the measurement could not be stored)
  10  wait
  11  no

"ok" in the JSON says whether the command could do its job. It is false for the codes 2 and 3 only:
a clear "wait" or "no" is a valid answer.
"""
import json
import sys

from . import NAME

SCHEMA_VERSION = 1
OK, USAGE, NOT_MEASURABLE, WAIT, NO = 0, 2, 3, 10, 11


def emit(command, data, *, as_json, ok=True, warnings=(), text="", code=0) -> int:
    """Print one result and return the exit code. Human mode: text on stdout, warnings on stderr."""
    if as_json:
        print(json.dumps({"schema_version": SCHEMA_VERSION, "command": command, "ok": ok, "data": data,
                          "warnings": list(warnings)}, ensure_ascii=False, allow_nan=False))
        return code
    if text:
        print(text, file=sys.stdout if ok else sys.stderr)
    for w in warnings:
        print("Warning: %s" % w, file=sys.stderr)
    return code


def fail(command, message, *, as_json, code=USAGE) -> int:
    """Report an error. In JSON the message is data.error."""
    return emit(command, {"error": message}, as_json=as_json, ok=False, text="Error: %s" % message, code=code)


def add_common_arguments(parser, config=True):
    """--json and --config, the same for every command. They end up in args.json and args.config."""
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    if config:
        parser.add_argument("--config", metavar="FILE", help="configuration file (default: ~/.config/%s/config.json)" % NAME)
