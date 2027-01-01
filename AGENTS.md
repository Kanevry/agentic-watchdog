# Working on this repository

- Python 3.9 or later, standard library only. No dependencies, no copied third-party code.
- English everywhere. Plain, short sentences. Promise nothing the code does not check.
- Reads and plans only. No code that deletes, moves or ends things of the user. `tests/test_source.py` enforces this. A new exception needs a line with its reason at the top of that file.
- "Not measurable" is never 0 and never "yes". If a fact is missing, the careful answer wins.
- Exit codes and the JSON shape in `agentic_watchdog/output.py` are a stable interface. New fields are fine. Removing or renaming one needs a new `schema_version`.
- Tests use temporary folders and made-up data only. No real names, hosts or paths in code, tests, examples or commit messages.
- Write the failing test first.

## Where things are

[docs/architecture.md](docs/architecture.md) has the modules, the way of one question through them, and a table "where to change what". Read it before you change code, and keep it up to date.

- People come first to `README.md`. Keep it short, details belong in `docs/`.
- What agents of other people read is in `skills/agentic-watchdog/SKILL.md` and `docs/agents.md`. Change both if exit codes or the basic call change.
- What is open or known not to work is in `docs/ideas.md`. What is not accepted is in `CONTRIBUTING.md`.
- The product name is in `NAME` in `agentic_watchdog/__init__.py`, apart from the package name, `pyproject.toml` and the documents.

## Before you say it is done

```bash
python3 -m unittest discover -s tests -t .
python3 -m agentic_watchdog can-start --need 1M --kind build
```

Then run the commands you changed in the documents, and add a line to `CHANGELOG.md`.
