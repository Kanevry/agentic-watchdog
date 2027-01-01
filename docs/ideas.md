# Open ideas and known gaps

**Nothing here is promised.** There is no date and no order. It is a list for people who want to continue the work. If you want to take something on, open an issue first and say how you would do it.

## Known gaps

- **Very small volumes without a config file.** If you work on a volume of about 1.5 GiB or less, `can-start`, `advise`, `volumes`, `status` and `lease add` end with code 2 and a message about `stage_gib`. The marks made in `marks()` in `detect.py` become equal when they are rounded. Until this is fixed, a config file with your own `stage_gib` helps.
- **Not tested on real machines:** separate drives under Linux, USB drives, network drives, ZFS. The rules for them are only tested with made-up volumes. Reports are welcome, also if everything works.
- **A lease cannot be extended.** If work takes longer than its lease, others can get the rest of the space.
- **Files and lease both count while the work is writing.** The answer for others is then more careful than it has to be.
- **Leases are per user.** Agents under another user or in a container do not see them, unless they share the folder.
- **Sandboxed agents.** If an agent may not write to `~/.local/state/agentic-watchdog`, `--lease` ends with code 3. How each agent's sandbox behaves is not tested.
- **Quotas and file counts.** `awd` does not check whether a volume can hold that many files, and sees a quota only if the file system reports it in its free space.

## Ideas

- Extend a lease, for example with `awd lease extend`.
- Wait for the answer, for example `can-start --wait 10m`, instead of asking again by hand.
- Suggest a `--need` from the size of a similar folder, such as the last worktree.
- Ready-made hooks for coding agents, so that the question does not depend on an instruction.
- A notice on `lease list` when a lease is much larger than what was written.
- A package on PyPI.

## Not planned

These do not fit the idea of the tool, see [CONTRIBUTING.md](../CONTRIBUTING.md#what-does-not-fit):

- deleting, moving or ending anything
- a service that runs all the time
- telemetry or accounts
