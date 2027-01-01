"""The command line."""
import argparse
import sys

from . import NAME, __version__, commands
from .config import ConfigError
from .output import NOT_MEASURABLE, USAGE, fail


class UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError("%s\n%s" % (message, self.format_usage().strip()))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _Parser(prog=NAME, description="Ask before you start: is there room on this machine for the work? "
                                                          "Reads and plans only, never deletes, moves or ends anything.")
    parser.add_argument("--version", action="version", version="%s %s" % (NAME, __version__))
    runs = commands.register_all(parser.add_subparsers(dest="command", metavar="command", required=True))
    command, as_json = None, "--json" in argv
    try:
        args = parser.parse_args(argv)
        command = args.command
        return runs[command](args)
    except (UsageError, ConfigError) as e:
        return fail(command, str(e), as_json=as_json, code=USAGE)
    except OSError as e:
        return fail(command, "not measurable: %s" % e, as_json=as_json, code=NOT_MEASURABLE)
