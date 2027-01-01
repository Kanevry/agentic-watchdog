# Contributing

Bug reports, test results from other machines and small changes are all useful. For anything larger, open an issue first, so that you do not build something that does not fit.

## Set up

You need git and Python 3.9 or later. There is nothing to install.

```bash
git clone https://github.com/Kanevry/agentic-watchdog
cd agentic-watchdog
python3 -m agentic_watchdog can-start --need 1G --kind build
```

Here `python3 -m agentic_watchdog` is the same as `awd`. It works from the repository folder.

## Run the tests

```bash
python3 -m unittest discover -s tests -t .
```

They use temporary folders and made-up volumes, not your data. On GitHub they run on Linux and macOS, with Python 3.9, 3.11 and 3.14.

## Make a change

1. Find the place: [docs/architecture.md](docs/architecture.md) says which module does what.
2. Write the test first and see it fail.
3. Change the code until all tests pass.
4. Update the page in `docs/` that describes it, and add a line to [CHANGELOG.md](CHANGELOG.md).
5. Open a pull request. Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/), such as `fix: count shared space once`.

Looking for something to do? [docs/ideas.md](docs/ideas.md) lists open ideas and known gaps.

## Rules

- **Standard library only.** No dependencies, no copied third-party code.
- **Read and plan only.** `tests/test_source.py` fails on calls that could delete, move or end something. An exception needs a reason at the top of that file.
- **Not measurable is never a yes.** If a fact is missing, the careful answer wins.
- **Exit codes and JSON fields are stable.** Adding a field is fine, removing or renaming one is not.
- **No real data.** No real names, hosts or paths in code, tests, examples or commit messages.
- **Plain English.** Short sentences. Claim nothing the code does not check.

Coding agents are welcome. Their short version of these rules is [AGENTS.md](AGENTS.md). You are responsible for what you submit, so read it before you open the pull request.

## What does not fit

We do not accept:

- anything that deletes, moves or ends things of the user, also not behind an option
- a dependency, also not an optional one
- telemetry, accounts or calls to a server
- a service that runs all the time
- an answer that guesses yes when something could not be measured

## Security

Please do not report a security problem in a public issue. See [SECURITY.md](SECURITY.md).
