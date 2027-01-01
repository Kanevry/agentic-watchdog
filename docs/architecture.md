# Architecture

A command line tool in plain Python. No service, no database, no dependencies. Every call starts, reads the machine, answers and ends.

## One question, step by step

What happens in `awd can-start --need 5G --kind build --lease --owner agent-1`:

1. `cli.py` reads the arguments and calls `commands/can_start.py`.
2. `defaults.py` loads the config file. If there is none, it builds one in memory from what `detect.py` finds in the mount table.
3. `checks.py` runs the checks named in the config, if there are any.
4. `leases.py` takes the lock and reads the active leases.
5. `environment.py` asks every volume for its live state, each in its own child process with a time limit, because a dead network mount can block any call that touches it. Then it finds the volume of the current folder.
6. `advise.py` decides: free space, minus reserve, minus leases, compared with the need.
7. Only on a yes, `leases.py` writes the new lease. Then the lock is released. Steps 4 to 7 happen under one lock, so two callers do not both get the last space.
8. The strictest answer of step 3 and step 6 wins. `output.py` prints it and sets the exit code.

Without `--lease`, or if the checks together do not say yes, no lock is taken and nothing is written.

## Modules

All in [`agentic_watchdog/`](../agentic_watchdog).

| Module | Job | Touches the machine |
|---|---|---|
| `cli.py` | Arguments, errors, exit code | no |
| `commands/` | One module per command: gathers the facts, calls the rules, writes the text | through the modules below |
| `output.py` | One output format, one set of exit codes | prints |
| `config.py` | Loads and validates the config | reads the config file |
| `defaults.py` | The config in memory if there is no file | through `detect.py` |
| `detect.py` | Turns the mount table into a config suggestion | through `environment.py` |
| `environment.py` | Validates volumes, reads their live state, finds the volume of a folder | child processes, `mount`, `diskutil`, `hdiutil` |
| `checks.py` | Runs the configured checks, compares and combines answers | starts the configured commands |
| `leases.py` | Reservations with a lock | writes the lease file |
| `advise.py` | The rules: what shares space, what fits, where work belongs | no, pure functions |
| `space.py` | Free space, stage, forecast | one call, `free()` |
| `measure.py` | Sizes of the configured folders | reads folders |
| `journal.py` | One line per measurement, only ever appended | writes the journal |
| `plan.py` | Clean-up proposals | reads the keep lists |
| `score.py` | Locks and points for one worktree or process | no, pure functions |
| `paths.py`, `units.py` | Comparing paths, patterns; sizes and durations | resolves links in patterns |

## Where to change what

| You want to | Look at |
|---|---|
| change when the answer is yes, wait or no | `capacity` and `fit` in `advise.py` |
| change where a kind of work may go | `_PREFERENCE` and `_policy` in `advise.py` |
| support another file system | `_NETWORK` and `_LOCAL` in `detect.py`, `FAT_FILESYSTEMS` and `SHARING_FILESYSTEMS` in `advise.py` |
| recognise a volume or a disk image better | `_PROBE` and `disk_images` in `environment.py` |
| add a field to a volume | `_VOLUME_FIELDS` in `environment.py`, and the table in [environment.md](environment.md#volumes) |
| add a kind of work | `WORK_KINDS` in `environment.py`, `_PREFERENCE` in `advise.py` |
| add a command | a new module in `commands/` with `register(subparsers)` and `run(args) -> int`, the list `MODULES` in `commands/__init__.py`, and its name in the README, a test checks that |
| change the clean-up proposals | `build` and `_why_not` in `plan.py` |
| change the verdict on a worktree | `_worktree` and `_verdict` in `score.py`, the points in `DEFAULTS` in `config.py` |

## Rules that hold everywhere

- **Not measurable is never 0 and never yes.** The one place for missing facts about volumes is `_doubt` in `advise.py`.
- **Rules are pure functions.** `advise.py` and `score.py` get facts and return answers. So the tests need no real disks.
- **Nothing of the user is deleted, moved or ended.** [`tests/test_source.py`](../tests/test_source.py) reads the source and fails on calls that could. Its exceptions are listed at the top: our own lease file, and child processes we started ourselves.
- **Exit codes and the JSON shape are stable.** New fields are fine. Removing or renaming one needs a new `schema_version`.

## Tests

| File | About |
|---|---|
| `test_can_start.py`, `test_advise.py`, `test_leases.py` | the answer, the rules, the reservations |
| `test_outages.py` | a source of facts fails, and no answer may become a yes |
| `test_defaults.py` | the first answer without a config file |
| `test_existing_checks.py` | next to a check the machine already has |
| `test_environment.py`, `test_environment_commands.py` | volumes, live state, the commands about them |
| `test_measure.py`, `test_space.py`, `test_plan.py`, `test_score.py` | folder sizes, forecast, proposals, verdicts |
| `test_cli.py`, `test_config.py` | command line and validation |
| `test_source.py` | nothing deletes, moves or ends |

`helpers.py` and `environment_helpers.py` hold made-up volumes, leases and measurements.
