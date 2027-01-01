"""check-config: validate the configuration without touching any folder it names."""
from .. import config
from ..output import add_common_arguments, emit


def register(subparsers):
    add_common_arguments(subparsers.add_parser("check-config", help="validate the configuration file"))


def run(args) -> int:
    c = config.load(args.config)
    warnings = [] if c["keep_lists"] else ["No keep list is configured, so plan will propose nothing"]
    return emit("check-config", {"machine": c["machine"], "classes": len(c["classes"])}, as_json=args.json, warnings=warnings,
                text="Valid: %s, %d classes" % (c["machine"], len(c["classes"])))
