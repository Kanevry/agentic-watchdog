# Agentic Watchdog

**Your coding agents ask it before they start: is there room on the disk? It answers yes, wait or no. It does not free up space.**

<p><img src="assets/hero.svg" width="640" alt="The same almost full disk twice. Nobody asks: agents 1, 2 and 3 all start and all fail. Every agent asks first: agent 1 gets a yes, agents 2 and 3 wait."></p>

Several agents work on one machine. Each one sees free space and starts: a worktree, an install, a build. Nobody adds it up, the disk runs full, and they all fail together.

With Agentic Watchdog, each agent runs one command first, `awd can-start`. A yes can reserve the space, so the next agent does not count on it too.

It never deletes or moves your files and ends none of your programs. No telemetry, no account, no dependencies.

[![Tests](https://github.com/Kanevry/agentic-watchdog/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/Kanevry/agentic-watchdog/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](pyproject.toml)

## See the difference

A test disk with 100 MB, and three agents that each want to build 50 MB. This is recorded output. A small script stands in for the build, and a config file gives the disk its name and its reserve. Without one, a disk this small does not work yet.

**Nobody asks.** All three start at once, and all three run out of space:

```text
agent-3: build failed after 32 of 50 MiB: No space left on device
agent-1: build failed after 32 of 50 MiB: No space left on device
agent-2: build failed after 32 of 50 MiB: No space left on device
```

**Everybody asks first.** Agent 1 gets a yes and the space is reserved:

```text
$ awd can-start --need 50M --kind build --lease --owner agent-1
yes: 50.0 MiB for build on small-disk. This holds only for that volume, below /Volumes/small-disk
  small-disk: fits, 48.9 MiB free afterwards
  lease f4bd56d40f9f on small-disk
```

Agent 2 asks for the same and is told to wait, and so is agent 3:

```text
$ awd can-start --need 50M --kind build --lease --owner agent-2
wait: 50.0 MiB for build on small-disk
  small-disk: fits once active leases end, at the latest 2027-01-01 17:15
```

Agent 1 finishes its build, clears it away and gives the space back with `awd lease release`. Agent 2 asks again, gets a yes and finishes too.

## Try it

You need [uv](https://docs.astral.sh/uv/), and macOS or Linux. Nothing to configure:

```bash
uvx --from git+https://github.com/Kanevry/agentic-watchdog awd can-start --need 5G --kind build
```

```text
yes: 5.0 GiB for build on /. This holds only for that volume
  /: fits, 10.7 GiB free afterwards
Warning: No config file, so it uses the volumes it finds and keeps 10 GiB free on each, [...]
```

- **The warning is normal.** It only tells you which defaults it uses. You can work without a config file.
- **On a Mac, `/` also stands for your own folders.** They are on a second volume that shares its space with `/`.

`uvx` runs it once and does not keep it. To have the command `awd`, install it with one of these:

```bash
uv tool install git+https://github.com/Kanevry/agentic-watchdog
pipx install git+https://github.com/Kanevry/agentic-watchdog
```

It is not on PyPI. Install it only from this repository.

## Find your way

| I want to | Go to |
|---|---|
| just try it | [Try it](#try-it), one command |
| use it with Claude Code | [Claude Code](docs/agents.md#claude-code) |
| use it with Codex or another agent | [Codex](docs/agents.md#codex), [other agents](docs/agents.md#other-agents) |
| use it with several disks | [Several disks](docs/environment.md#several-disks) |
| know how it measures | [How it measures](docs/how-it-measures.md) |
| look up a command or an exit code | [Commands](docs/commands.md) |
| help build it | [Contributing](CONTRIBUTING.md), [architecture](docs/architecture.md), [open ideas](docs/ideas.md) |

## What the answer means

| Exit code | Answer | What the agent does |
|---|---|---|
| 0 | `yes` | Start, but only on the volume it names |
| 10 | `wait` | Do something else, ask again later |
| 11 | `no` | Do not start here. If the answer names another place, ask again for that one |
| 3 | `unknown` | Something could not be measured. Do not guess, tell a person |
| 2 | error | Fix the call or the configuration |

What cannot be measured is never a yes.

## What else there is

| Tool | What it does | What it does not do |
|---|---|---|
| `df` | Shows the free space right now | Does not know what other agents are about to use |
| Low-space alerts | Tell you when a limit is reached | The work is often already running by then |
| Clean-up tools such as [Kondo](https://github.com/tbillington/kondo) | Delete build files you no longer need | Do not answer whether the next build fits |
| **Agentic Watchdog** | Answers before the work starts and reserves the space | Does not clean up |

If you run one agent on a large, empty disk, you do not need it.

## Its limits

- **A reservation is an agreement.** It holds no disk space and stops nobody who does not ask.
- **The size is your estimate.** `awd` cannot know how much a build will really write.
- **A yes describes this moment.** Another program can fill the disk a minute later.
- **It looks at disk space only,** not at memory or processor load.
- **Not yet tested on real machines:** separate drives under Linux, USB and network drives, and ZFS.

## All commands

`can-start` and `lease` are the two that agents need. For people there are `status`, `volumes` and `advise`, for a clean-up that you do yourself `measure`, `plan` and `score`, and for the setup `init` and `check-config`. What each one does: [Commands](docs/commands.md).

## License and author

[MIT](LICENSE). By Bernhard Götzendorfer, built with coding agents. If you also want a plan and a check for their work, see [Session Orchestrator](https://github.com/Kanevry/session-orchestrator).

An independent project, not affiliated with other products that use the name Watchdog.
