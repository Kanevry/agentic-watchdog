---
name: agentic-watchdog
description: Ask whether this machine has room before starting heavy work. Use before creating a worktree, installing packages, building, running a large test suite, downloading a dataset or writing a backup; when a disk is nearly full; or when several agents share one machine and need to reserve space.
---

# Ask before you start

Run `awd can-start` before any work that writes more than about 1 GiB or many files. Add `--json` if you parse the answer.

```
awd can-start --need 5G --kind build --json
```

Run it in the folder you will work in, or name that folder with `--at PATH`. The answer is about the volume that holds it.

`--need` is your estimate and needs a unit. If unsure, look at the size of a similar result, and round up. Kinds: `worktree`, `build`, `deps`, `cache`, `archive`, `backup`, `media`, `dataset`, `temp`.

Without a config file the answer uses the volumes it finds, keeps 10 GiB free on each, or a tenth of the volume if that is less, and says so in `warnings`. That is fine to work with. Do not write a config without being asked.

## React to the exit code

| Code | Meaning | Do this |
|---|---|---|
| 0 | yes | Start, but only on the volume `data.volume`, below `data.path`. The yes does not hold on any other volume |
| 10 | wait | Do not start. Do other work, ask again in some minutes. After three times, tell the person |
| 11 | no | Do not start here. If `data.suggestion` names a volume, run the call in `data.suggestion.command`, and work there only after a yes. If not, tell the person, with the reasons |
| 3 | not measurable | Do not start and do not assume there is room. Tell the person what could not be measured |
| 2 | usage or configuration error | Read `data.error`, fix your call. Do not change the configuration without being asked |

Never treat 3, 10 or 11 as a yes, and never lower `--need` to get a yes.

## Which command when

- **Where should it go?** `awd advise --need 5G --files 40000 --kind worktree` ranks the places and says why others are out. It does not run the configured checks: ask `awd can-start --volume NAME` before you start there.
- **Several agents on this machine?** Reserve the space together with the question, and release it when you are done, also after a failure:
  `awd can-start --need 5G --kind build --lease --owner my-session --purpose "release build" --ttl 2h`
  The answer holds the lease in `data.lease`. Give it back with `awd lease release <id> --owner my-session`.
- **How is the machine doing?** `awd status`. At stage 3, start no heavy work.
- **Space is tight?** `awd plan` lists what could be cleaned up and why the rest stays. Show it to the person. It is a proposal and no permission to delete.
- **Is one worktree or process done?** Gather the facts yourself, then `awd score facts.json`. 0 may go now, 10 may go after `data.wait_h` hours, 11 stays, 3 a fact is missing. Never fill in a fact you have not checked. Facts go stale, so check again right before anybody acts on a verdict.

`plan`, `score` and `measure` need a config file. Without one they end with code 2. Without a readable, non-empty file in `keep_lists`, `plan` proposes nothing and `score` lets nothing go. Tell the person, do not write the config yourself.

Facts for a worktree:

```json
{"name": "feature-x", "kind": "worktree", "facts": {
  "on_keep_list": false, "all_pushed": true, "all_committed": true, "irreplaceable_ignored_files": false,
  "in_use": false, "hours_since_change": 30, "change": "merged"}}
```

`change` is `merged`, `closed`, `open` or `none`. For a process, `kind` is `test`, `build`, `test-browser` or `helper`, and the facts are `on_keep_list`, `in_use`, `owner_gone`, `running_min`, `idle_min` and `open_connection`. `owner_gone` is true only if you know who started it and have seen that this session or lease has ended. A missing parent process is no proof: services and helpers are started that way on purpose.

## What the answer does not cover

- It describes this moment. Other programs can write right after it.
- A lease is an agreement between agents that ask. It holds no space.
- The tool deletes nothing. Cleaning up stays a decision of the person or of the tool that owns the files.

## If `awd` is missing

Ask the person before you install anything. It needs Python 3.9 or later, on macOS or Linux:

```
pipx install git+https://github.com/Kanevry/agentic-watchdog
```

`uvx` alone does not keep the command.

To let an agent find this skill, copy the folder `skills/agentic-watchdog` to:

| Agent | Folder |
|---|---|
| Claude Code | `~/.claude/skills/`, or `.claude/skills/` in a project |
| Codex | `~/.agents/skills/`, or `.agents/skills/` in a repository |
| Others that read `AGENTS.md` | no copy needed, add the line below to that file |

```
Before a worktree, an install, a build or a large download, run `awd can-start --need SIZE --kind KIND --lease --owner NAME` in that folder. Start only on exit code 0, and run `awd lease release ID --owner NAME` when you are done.
```
