"""The list of commands. Each module has register(subparsers) and run(args) -> int."""
from . import advise, can_start, check_config, init, lease, measure, plan, score, status, volumes

MODULES = (can_start, advise, lease, status, volumes, measure, plan, score, check_config, init)


def register_all(subparsers) -> dict:
    """Register every command. Returns command name -> run function."""
    runs = {}
    for module in MODULES:
        before = set(subparsers.choices)
        module.register(subparsers)
        runs.update({name: module.run for name in set(subparsers.choices) - before})
    return runs
