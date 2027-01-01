# How it measures

## Is there room?

For every volume:

```text
usable = free space now - reserve - active leases
```

If the work fits into that, the answer is yes. If it fits once leases end, or after the clean-up that `plan` proposes, it is wait. Otherwise it is no.

- **Free space** is asked from the file system at the moment of the call, not taken from a stored value.
- **The reserve** is what always stays free. Without a config file it is 10 GiB, or a tenth of the volume if that is less.
- **Not measurable is never a yes.** A volume that is not mounted or does not answer in time counts neither as full nor as free.
- **Shared space counts once.** Two APFS volumes in one container have one budget. A disk image also uses the space of the volume it is stored on.

Where a fact is missing, the careful answer wins. The exact rules are in [environment.md](environment.md).

## Which volume is the answer about?

The one that holds the current folder, or the folder you name with `--at`. Without a config file its name is its mount point.

On a Mac the answer often says `/`, although your folders are on another volume, `/System/Volumes/Data`. Both show the same files and share their space, so one answer covers both.

## Forecast

`status` compares the free space of the newest measurement with the one about 8 and about 24 hours before it, and takes the worse of the two. It needs regular `awd measure` runs, for example from cron or launchd. Without them it says that the forecast is not measurable.

## Folders

`measure`, `plan` and `score` are about folders you list in the config file as classes. They are for a clean-up that you do yourself.

- Sizes are real blocks on disk. Symlinks are not followed, other volumes not entered, hard links counted once.
- If a measurement runs out of time, it counts as not measurable. There is never a partial sum.
- A class with mode `off` is never entered. `watch` only shows it. `propose` lets `plan` name it.
- Whatever matches `never_enter` is never entered, in any class.
- `keep_lists` name text files with one path per line that must stay. If a list is missing, empty or unreadable, `plan` proposes nothing, `score` lets nothing go, and both say why.
- `score` looks at locks before points: not pushed, not committed, in use, on a keep list, changed within two hours. A missing fact counts as a lock.
- Cloned files and snapshots share blocks, so a clean-up can free less than the size of a folder.

An example with two classes is in [macos-laptop.json](../examples/macos-laptop.json).

## What it writes

Only its own state in `~/.local/state/agentic-watchdog`: the leases, and a journal with one line per measurement. The journal holds class names and sums, no paths.
