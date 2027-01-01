<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg">
  <img src="assets/hero-light.svg" width="100%" alt="A disk drawn as a bar, almost full. Agent 1 gets the last gap and a yes. Agent 2 needs the same space and waits.">
</picture>

# Agentic Watchdog

**It does not free up space. It measures, and tells your coding agent yes, wait or no before the work starts.**

[![Tests](https://github.com/Kanevry/agentic-watchdog/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/Kanevry/agentic-watchdog/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](pyproject.toml)

You run several coding agents on one machine. Each one sees 30 GB free, creates a worktree, installs packages and starts a build. Nobody adds it up. The disk runs full, and they all fail together.

Agentic Watchdog gives you one small command, `awd`, that an agent asks first. It answers yes, wait or no, names the volume the answer is for, and can reserve the space so that the next agent does not count on it too.

It never deletes or moves your files, and it ends none of your programs. It has no telemetry and needs no account.

## Try it

You need [uv](https://docs.astral.sh/uv/), and macOS or Linux. No configuration.

```bash
uvx --from git+https://github.com/Kanevry/agentic-watchdog awd can-start --need 5G --kind build
```

```text
yes: 5.0 GiB for build on /. This holds only for that volume
  /: fits, 15.7 GiB free afterwards
```

Your numbers will differ. Without a config file, `awd` looks at the volumes it finds, keeps 10 GiB free on each, or a tenth of the volume if that is less, and says so in a warning line.

To keep the command, install it with one of these:

```bash
uv tool install git+https://github.com/Kanevry/agentic-watchdog
pipx install git+https://github.com/Kanevry/agentic-watchdog
pip install git+https://github.com/Kanevry/agentic-watchdog
```

It is not on PyPI. Install it only from this repository.

## Why it makes sense

```mermaid
flowchart TD
    S["Room for one build, two agents want to start"]
    S -->|nobody asks| A1["Both start"]
    A1 --> A2["The disk is full"]
    A2 --> A3["Both builds fail"]
    S -->|"both ask awd with --lease"| B1["Agent 1: yes, space reserved"]
    B1 --> B2["Agent 2: wait"]
    B2 --> B3["Agent 2 asks again later"]
```

Looking at free space is easy. Knowing what the other agents are about to use is the hard part, and that is what the reservation is for.

## What the answer means for an agent

| Exit code | Answer | What the agent does |
|---|---|---|
| 0 | `yes` | Start, but only on the volume it names |
| 10 | `wait` | Do something else, ask again later |
| 11 | `no` | Do not start here. If the answer names another place, go there and ask again |
| 3 | `unknown` | Something could not be measured. Do not guess, tell a person |
| 2 | error | Fix the call or the configuration |

If the free space cannot be measured, the answer is never yes. Add `--json` for output that is easier to parse.

### Tell your agents

Copy this into your `CLAUDE.md` or `AGENTS.md`:

```markdown
## Disk space

Before you create a worktree, install packages, build or download something large, run
`awd can-start --need <size> --kind <worktree|deps|build|dataset> --lease --owner <your session name>`
in the folder you will work in.
Estimate the size and round up, for example `--need 5G`.

- Exit 0: start, only on the volume it names. The space is reserved for you. When you are done, also after
  a failure, run `awd lease release <id> --owner <your session name>` with the id from the answer.
- Exit 10: do not start. Do other work and ask again in a few minutes.
- Exit 11: do not start here. If it names another volume, run the call it shows,
  and work there only after a yes.
- Exit 3 or 2: do not start. Tell me what it said.

Never lower `--need` to get a yes.
```

There is also a [skill](skills/agentic-watchdog/SKILL.md) with more detail, such as when to reserve space. For Claude Code:

```bash
git clone https://github.com/Kanevry/agentic-watchdog
mkdir -p ~/.claude/skills
cp -R agentic-watchdog/skills/agentic-watchdog ~/.claude/skills/
```

For Codex, copy it to `~/.agents/skills/` instead.

## Two agents, one last gap

With `--lease`, a yes also reserves the space. Question and reservation are one step, so two agents that ask at the same moment do not both get the last gap.

<img src="assets/terminal.svg" width="680" alt="Terminal: agent-1 asks for 8 GiB with a lease and gets yes, exit code 0. agent-2 asks for the same and gets wait, because the space is free again once active leases end, exit code 10.">

Here a config file names the disk `internal`. When agent-1 is done, it gives the space back:

```bash
awd lease release b4078223fddc --owner agent-1
```

If it forgets, the lease ends by itself, after two hours unless you set `--ttl`.

## What it does not do

- **It does not clean up.** It has no command that deletes or moves your files or ends your programs. It writes only its own leases and journal. For that half of the job there are tools such as [Kondo](https://github.com/tbillington/kondo) or [Poo](https://github.com/morajabi/poo) (app for macOS, CLI also for Linux).
- **A lease is an agreement.** It holds no disk space and stops nobody who does not ask.
- **`--need` is your estimate.** `awd` cannot know how much a build will really write.
- **A yes describes this moment.** Any other program can fill the disk a minute later.
- **It looks at disk space only,** not at memory or processor load.

## Configuration

You need a config file when you want your own reserves, names for your volumes, or your existing checks asked first. `awd init` prints a suggestion and writes nothing. Read it, adjust it and save it as `~/.config/agentic-watchdog/config.json`. Then run `awd check-config`.

Several disks? `awd advise --need 5G --kind worktree` ranks the places for the work and says why the others are out.

All fields and rules: [docs/environment.md](docs/environment.md). Two complete files: [examples](examples).

<details>
<summary>All commands</summary>

| Command | Answers |
|---|---|
| `can-start` | May work of this size start now? |
| `advise` | Which volume or storage fits, and why not the others? |
| `lease` | `add`, `list` and `release`: reserve space |
| `status` | Free space now, stage and forecast |
| `volumes` | Which volumes and storage targets are there? |
| `measure` | How large are the configured folders? Writes one line to the journal |
| `plan` | What could be cleaned up, in which order, and why does the rest stay? |
| `score` | May this worktree or process go? You bring the facts as JSON, it applies the rules |
| `check-config`, `init` | Is the configuration valid? What could one look like? |

Every command has `--help` and `--json`. Exit codes and the JSON shape are the same for all of them.

</details>

<details>
<summary>How it measures, and the rules for folders</summary>

- Free space is asked from the file system at the moment of the call. A volume that is not mounted or does not answer in time counts as not measurable.
- Volumes that share their space, such as two APFS volumes in one container, count once.
- The forecast compares free space now with 8 and 24 hours ago and takes the worse of the two. It needs regular `measure` runs, for example from cron or launchd.
- Folder sizes are real blocks on disk. Symlinks are not followed, other volumes not entered.
- A folder class with mode `off` is never entered. `watch` only shows it. `propose` lets `plan` name it.
- Whatever matches `never_enter` is never entered, in any class.
- `keep_lists` name text files with one path per line that must stay. If a list is missing, empty or unreadable, `plan` proposes nothing and says why.
- `score` looks at locks before points: not pushed, not committed, in use, on a keep list, changed within two hours. A missing fact counts as a lock.
- Cloned files and snapshots share blocks, so a clean-up can free less than a folder's size.

Leases and the journal are in `~/.local/state/agentic-watchdog`. The journal holds class names and sums, no paths.

</details>

## Development

Python standard library only, no dependencies. Run the tests from the repository folder:

```bash
python3 -m unittest discover -s tests -t .
```

One of them reads the source and fails on calls that could delete, move or end something. Its few exceptions are listed at the top of [`tests/test_source.py`](tests/test_source.py).

## License and author

[MIT](LICENSE). By Bernhard Götzendorfer, built with coding agents. If you also want a plan and a check for their work, see [Session Orchestrator](https://github.com/Kanevry/session-orchestrator).

An independent project, not affiliated with other products that use the name Watchdog.
