# Security

## Report a problem

Please use the private way on GitHub: open the [Security tab](https://github.com/Kanevry/agentic-watchdog/security) and choose "Report a vulnerability". Do not open a public issue for it.

Say which version you use (`awd --version`), what you did and what happened. Leave out passwords, keys and private paths.

Only the newest version gets fixes.

## What to know

- `awd` runs with your rights and never asks for more.
- It runs the commands listed under `checks` in your config file. So whoever can change that file could run commands as you. If the file or its folder can be changed by others, `can-start` refuses to run the checks.
- A lease is an agreement, not a protection. The owner is a name, not a proof.
- Credentials do not belong in the config file. Entries that look like one are refused, but the detection can miss some.
- It opens no network connection. Asking a network drive for its free space goes through the system, as with `df`. What your own checks do is up to them.
