# Volumes, checks and leases

This is the full reference. For a start, read [Several disks](#several-disks). The rest is for your own config file.

## Several disks

You need no config file for this. See what there is, then ask where the work fits:

```bash
awd volumes
awd advise --need 5G --kind worktree
awd can-start --need 5G --kind worktree --volume /Volumes/Work
```

`advise` ranks the places and says why the others are out. `can-start --volume` gives the yes for the place you chose. Without a config file the name of a volume is its mount point, here `/Volumes/Work`.

If you want short names, your own reserves, or the speed of each disk to count, write a config file: [how to get one](commands.md#the-config-file), [an example with several volumes](../examples/workstation-with-nas-and-s3.json).

## Without a config file

The commands `can-start`, `advise`, `volumes`, `status` and `lease` detect the mounted volumes and the one of the current folder.

- Each volume keeps a reserve of 10 GiB, or a tenth of the volume if that is less. A warning says that these defaults are in use. That is normal.
- `/etc`, `/usr`, `/var`, `/var/lib` and `/var/log` are left out, unless you work there. Your own mount points below `/var` are not.
- Roles are guesses and speeds are unknown.
- Nothing is written except leases.
- A config that exists but is broken, or one you name that is missing, is an error and never replaced by defaults.

`init` prints a first config with the volumes it finds. It writes nothing. Roles are guesses and speeds are `null` until you measure them. The short names it prints work only after you have saved its output as your config.

## Volumes

| Field | Meaning |
|---|---|
| `name`, `path` | the path must be the mount point itself |
| `role` | `hot` runs now, `work` holds checkouts and builds, `bulk` holds large files, `cold` holds things read rarely |
| `kind` | `internal`, `external`, `image`, `network` |
| `reserve_gib` | space the answers leave free; required. For the top-level `volume`, which must be one of the declared ones, `stage_gib.brake` counts if it is higher |
| `filesystem`, `encrypted` | `null` if you do not know |
| `write_mib_s`, `read_mib_s`, `small_files_s`, `measured_on` | what you measured, and when; older than 90 days gives a warning |
| `accepts`, `rejects` | kinds of work: `worktree build deps cache archive backup media dataset temp` |
| `backed_by` | required for a disk image: the volume its file is stored on. The smaller free space counts |
| `pool` | says where a volume takes its space: the same text for volumes that share their space, different texts for volumes that do not. Only needed if `volumes` warns or is wrong, or if macOS does not say whether an external disk is a disk image. Not needed for an image and the volume it is stored on, `backed_by` says that |
| `cost_per_gib_month`, `note` | optional |

**Shared space counts once.** Several mount points of one device are one space. The answer names the one around your folder, and only that one decides whether you can write. Volumes of one pool, such as two APFS volumes in one container, have one budget: all their leases and the highest reserve. On macOS the pool is read from `diskutil info`. Elsewhere, two volumes that report the same size and nearly the same free space count as shared. Two APFS, Btrfs or ZFS volumes with other numbers may still share their space. Until `pool` is set for both, the leases on each count on the other, the higher reserve applies to both, and a warning names them. A yes stays possible.

**Example: a growing disk image on an external disk.** The image may grow up to its own size, but every new block comes from the disk below it, and that disk needs room for other things too. So both get a reserve, and `backed_by` ties them together:

```json
"volumes": [
  {"name": "big-disk", "path": "/Volumes/BigDisk", "role": "bulk", "kind": "external",
   "filesystem": "exfat", "reserve_gib": 50},
  {"name": "projects", "path": "/Volumes/Projects", "role": "work", "kind": "image",
   "filesystem": "apfs", "backed_by": "big-disk", "reserve_gib": 10}
]
```

If `projects` shows 300 GiB free and `big-disk` 80 GiB, there is room for 30 GiB of work in `projects`, not for 290: the 50 GiB on `big-disk` stay free.

`object_storage` entries have `name`, `provider`, `role: cold`, `bucket_hint`, speeds, `cost_per_gib_month`, `egress_cost_per_gib`, `min_days`, `encrypted`, `accepts`, `rejects`. They are declared facts only: nothing is contacted, so they never turn `can-start` into a yes.

Credentials do not belong in this file. Keys and values that look like one are refused, without showing the value. The detection works on patterns and can miss some.

## Can this work start?

```
awd can-start --need 5G --kind build
awd can-start --need 5G --kind build --at ~/projects/app
awd can-start --need 5G --kind build --volume work-image
awd can-start --need 5G --kind build --lease --owner agent-7 --ttl 2h
```

| Exit code | Meaning |
|---|---|
| 0 | yes |
| 2 | usage or config error |
| 3 | not measurable: a volume is missing or silent, or a required check gave no clear answer |
| 10 | wait: it fits once active leases end, or on paper after the clean-up that `plan` proposes, or a check says wait |
| 11 | no |

The answer is about one volume: the one that holds the current folder, or the folder given with `--at`, or the volume named with `--volume`. **A yes holds only there**, on `data.volume`, below `data.path`. If there is no room but another volume has some, `data.suggestion` names it. That is no yes: start there and ask again. `data.suggestion.command` is the complete call. A folder on a volume that is not declared gives 3.

Sizes need a unit and are binary: `5G` is 5 GiB.

### Your own checks come first

If a machine already has a space or start check, list it under `checks`. `can-start` runs all of them, then its own reasoning. The strictest answer wins, in this order: no, not measurable, wait, yes.

```json
{"name": "existing space check",
 "argv": ["/usr/local/bin/example-space-check", "--bytes", "{need_bytes}"],
 "timeout_s": 10,
 "exit_map": {"0": "yes", "10": "wait", "11": "no"},
 "required": true}
```

- **A check must only read.** The tool cannot verify that. Never list a command that cleans up, builds or changes anything.
- `argv` is a list with an absolute path first. No shell is involved.
- `{need_bytes}`, `{kind}` and `{volume}` (the name given with `--volume`) are replaced only as whole arguments. A check that needs `{volume}` gives no answer without `--volume`.
- The values in `exit_map` are `yes`, `wait`, `no`, `no_other` and `not_measurable`. `no_other` is a no that is not about disk space, such as a busy processor. It counts like any no, but `--compare` leaves it out. With `not_measurable` a check says on purpose that it could not measure.
- `"volume": "<name>"` says which declared volume the check talks about. `--compare` then uses the own answer for that volume. The overall answer does not change.
- A required check that is missing, too slow or returns a code outside `exit_map` counts as not measurable. An optional one (`"required": false`) gives a warning instead, so **an optional check that fails cannot block**: the answer can still be yes. Keep a check required if its silence must stop the work. The default time limit is 30 seconds, the maximum 300.
- A check that runs out of time is ended together with the processes it started.
- The first output line is passed on as the reason, cut to 160 characters. If the check prints nothing, the first line of its error output counts. Let a check that says wait or no print one line that says why, and no secrets.
- If the config file or its folder can be changed by others, no check runs and the exit code is 2.

`data.reasons` says why the answer is not a yes, also when a check caused it.

`--compare` shows how the own answer relates to each check:

| Relation | Meaning |
|---|---|
| `same` | both say the same |
| `stricter` | the own answer is stricter, with the reasons |
| `looser` | the check is stricter. A failure: `data.compare_failed` is true. The check counts, so the exit code is never 0 |
| `outside scope (not about space)` | the check said `no_other`, nothing was compared |
| `no answer` | the check gave no clear answer, nothing was compared |

Before you retire an existing check, run both on the same cases. This tool looks at space only, not at processors, memory or the number of running jobs.

## Where does it belong?

```
awd advise --need 5G --files 40000 --kind worktree
```

`advise` ranks the targets with estimated duration, free space afterwards and cost, and names the reason for every target it leaves out. The main rules:

- `advise` does not run your checks. Before you start at the place it names, ask `can-start --volume NAME`.
- Object storage is listed but not checked. If nothing else is left, the exit code is not 0.
- Active work does not go to cold or object storage.
- Many small files do not go directly to FAT, exFAT or a slow network volume. Archives are packed first.
- Backups prefer encrypted targets.
- With `--only-copy`, one cold target alone is not enough. Targets that are known to share their space count as one. It does not check whether two targets are on the same physical disk, such as two partitions, and it does not notice a pool that neither the system nor the config names, such as one of ZFS. Set the same `pool` for those, or choose the second place yourself.
- A volume that is missing or does not answer is named as such. It counts neither as full nor as free.
- If a volume or the one below a disk image gives no answer, if nobody knows where a disk image is stored, or if macOS gives no usable facts about a disk, there is no yes for it, and its leases count on every volume. The startup disk of a Mac still gets an answer: it is taken for no image, all leases count there, and a warning says so.
- Two volumes that may share their space, such as two ZFS datasets, can get a yes. It counts the leases and the higher reserve of both.

The duration is `size / write speed + files / small files per second`. It is an estimate from your numbers.

## Leases

```
awd lease add --volume fast-ssd --need 20G --owner agent-7 --purpose "build" --ttl 2h
awd lease list
awd lease release <id> --owner agent-7
```

A lease tells other callers that space is spoken for. Check and reservation happen under one lock, so two callers do not both get the last space. Release it when the work has written its files: until then, files and lease both count. A lease cannot be extended. If it ends before the work has written everything, others can get the rest. A lease on a volume that was renamed counts on every volume until it ends, and so does one on a volume that gives no answer, or on an absent one that may share its space.

## What it cannot know

- What programs write that never ask this tool.
- That an absent volume is meant, if its `path` leads through a link and you work under the real path. Declare the real mount point.
- Whether your measured speeds still hold.
- Who is asking: the owner of a lease is a name, not a proof.
- Space shared in ways that neither the system nor the config tells, such as quotas or thin volumes.
- Whether you may write to the volume, and how many more files it can hold.
- Quotas of a network share, if the share does not report them.

Not yet tested on real machines: separate drives under Linux, USB and network drives, and ZFS.
