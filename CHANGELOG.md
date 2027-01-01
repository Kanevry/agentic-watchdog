# Changelog

## 0.1.0 - 2027-01-01

First public release. It reads, answers and plans. It deletes, moves and ends nothing of yours.

- `can-start`: may work of this size start in this folder? Works without a config. Runs your own checks first, and the strictest answer wins.
- `advise`: ranks the places for a piece of work, with a reason for every place left out.
- `lease`: reserves space, so that two agents do not count on the same gigabytes.
- `volumes`, `status`: storage with its live state; free space, stage and forecast.
- `measure`, `plan`, `score`: folder sizes, clean-up proposals, and a verdict from facts you bring.
- `init`, `check-config`: a config suggestion that is only printed, and a check of your file.
- Volumes that share their space count once. What cannot be measured is never a yes.
- Stable exit codes and one JSON format for every command.
- A skill for coding agents in `skills/agentic-watchdog`.
- Guides in `docs`: for agents, all commands, how it measures, volumes, architecture, open ideas.
