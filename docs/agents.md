# Use it with your agents

Three steps: install the command, give your agent the rule, check that it asks.

## 1. Install the command

```bash
uv tool install git+https://github.com/Kanevry/agentic-watchdog
```

`pipx install` with the same address works too. `uvx` alone is not enough, it does not keep the command `awd`.

## 2. Give your agent the rule

Every agent needs the same short text. Only the file differs, see [Claude Code](#claude-code), [Codex](#codex) and [other agents](#other-agents).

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

### Claude Code

Put the text into `CLAUDE.md` in your project, or into `~/.claude/CLAUDE.md` for all projects.

If you prefer a skill, there is [one with more detail](../skills/agentic-watchdog/SKILL.md):

```bash
git clone https://github.com/Kanevry/agentic-watchdog
mkdir -p ~/.claude/skills
cp -R agentic-watchdog/skills/agentic-watchdog ~/.claude/skills/
```

### Codex

Put the text into `AGENTS.md` in your repository. Or copy the skill:

```bash
git clone https://github.com/Kanevry/agentic-watchdog
mkdir -p ~/.agents/skills
cp -R agentic-watchdog/skills/agentic-watchdog ~/.agents/skills/
```

### Other agents

Put the text into the file your agent reads at the start, often `AGENTS.md`. The agent only has to be able to run a command and read its exit code. In a script, add `--json` and read `data.answer`, see [Commands](commands.md#json).

## 3. Check that it asks

Tell the agent to create a worktree, and watch whether it runs `awd can-start` first. Then look at what is reserved:

```bash
awd lease list
```

An instruction is not a lock. An agent can forget it, and `awd` does not notice work that nobody asked about.

## Good to know

- **Question and reservation are one step.** Two agents that ask with `--lease` at the same moment do not both get the last space.
- **A forgotten lease ends by itself,** after two hours unless you set `--ttl`.
- **While the work is writing, its files and its lease both count.** So the answer for others is on the careful side until the lease is released.
- **All agents have to run as the same user.** The leases are in `~/.local/state/agentic-watchdog`. An agent in a container or under another user has its own list. An agent whose sandbox forbids writing there gets exit code 3 with `--lease`.
