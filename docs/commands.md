# Commands

Every command has `--help` and `--json`. None of them deletes or moves your files.

| Command | Answers | Needs a config file |
|---|---|---|
| `can-start` | May work of this size start now? | no |
| `lease` | `add`, `list` and `release`: reserve space | no |
| `advise` | Which volume or storage fits, and why not the others? | no |
| `status` | How much is free now, and where is it heading? | no |
| `volumes` | Which volumes and storage targets are there? | no |
| `measure` | How large are the configured folders? Writes one line to the journal | yes |
| `plan` | What could be cleaned up, in which order, and why does the rest stay? | yes, and a keep list |
| `score` | May this worktree or process go? You bring the facts as JSON, it applies the rules | yes, and a keep list |
| `init` | What could a config for this machine look like? Only prints it | no |
| `check-config` | Is the config valid? | yes |

The ones you will use most:

```bash
awd can-start --need 5G --kind build
awd can-start --need 5G --kind build --lease --owner agent-1
awd lease list
awd lease release <id> --owner agent-1
awd volumes
```

`--need` takes a size with its unit, such as `800M`, `5G` or `1.5T`. `--kind` is one of `worktree`, `build`, `deps`, `cache`, `archive`, `backup`, `media`, `dataset`, `temp`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | yes, or the command did its job |
| 2 | wrong call or configuration error |
| 3 | not measurable, or the result could not be stored |
| 10 | wait |
| 11 | no |

They are a stable interface. Scripts can rely on them.

## JSON

With `--json` every command prints one object with the same five fields:

| Field | Content |
|---|---|
| `schema_version` | `1` |
| `command` | the command that answered |
| `ok` | `false` only for the codes 2 and 3. A clear wait or no is a valid answer |
| `data` | the answer. For `can-start`: `data.answer`, `data.volume`, `data.reasons`, `data.suggestion`, `data.lease` |
| `warnings` | a list of texts |

Without `--json`, warnings go to the error output and do not change the exit code.

## The config file

You need one for `measure`, `plan` and `score`, and when you want your own reserves, short names for your volumes, or your existing checks asked first.

1. `awd init` prints a suggestion and writes nothing.
2. Read it, adjust it and save it as `~/.config/agentic-watchdog/config.json`.
3. `awd check-config` tells you whether it is valid.

Another place: `--config FILE`, or the variable `AGENTIC_WATCHDOG_CONFIG`.

`init` leaves out folder classes (`classes`) and keep lists (`keep_lists`). Without classes, `measure` shows no folders and `plan` proposes nothing. Without a keep list, `plan` proposes nothing and `score` lets nothing go.

- Volumes, checks and leases: [environment.md](environment.md)
- Folder classes, stages and keep lists: [how-it-measures.md](how-it-measures.md#folders)
- Two complete files: [a laptop](../examples/macos-laptop.json), [a workstation with several volumes](../examples/workstation-with-nas-and-s3.json)
