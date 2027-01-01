# Working on this repository

- Python 3.9 or later, standard library only. No dependencies, no copied third-party code.
- English everywhere. Plain, short sentences. Promise nothing the code does not check.
- Reads and plans only. No code that deletes, moves or ends things of the user. `tests/test_source.py` enforces this. A new exception needs a line with its reason at the top of that file.
- "Not measurable" is never 0 and never "yes". If a fact is missing, the careful answer wins.
- Exit codes and the JSON shape in `agentic_watchdog/output.py` are a stable interface. New fields are fine. Removing or renaming one needs a new `schema_version`.
- Tests use temporary folders and made-up data only. No real names, hosts or paths in code, tests, examples or commit messages.
- Write the failing test first.

## Layout

| File | Job |
|---|---|
| `output.py`, `config.py`, `paths.py` | output and exit codes, configuration, path patterns |
| `space.py`, `journal.py`, `measure.py` | free space, stage, forecast; journal; folder sizes |
| `environment.py`, `checks.py`, `leases.py` | declared volumes and their live state; the configured checks; reservations |
| `advise.py` | where work belongs and whether it fits, pure functions |
| `detect.py`, `defaults.py`, `units.py` | config suggestion for `init`; the config in memory if there is no file; sizes and durations |
| `plan.py`, `score.py` | clean-up proposals; locks and points |
| `commands/` | one module per command with `register(subparsers)` and `run(args) -> int`, listed in `commands/__init__.py` |

The product name is in `NAME` in `agentic_watchdog/__init__.py`, apart from the package name, `pyproject.toml` and the documents.

Tests: `python3 -m unittest discover -s tests -t .`
