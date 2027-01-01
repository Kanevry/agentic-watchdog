"""Ask the checks a machine already has before giving an own answer.

The commands come from the config, run without a shell and are read-only by
contract. This module cannot verify that contract: whoever writes the config
must not list a command that cleans up, builds or changes anything.
"""
from __future__ import annotations

import os
import signal
import stat
import subprocess

from .environment import PLACEHOLDERS, abandon

DEFAULT_TIMEOUT = 30
FIRST_LINE_LIMIT = 160
# From mildest to strictest. A refusal is final even if another check is silent.
STRICTNESS = ("yes", "wait", "unknown", "no")
# What the values in exit_map mean for the decision, if it is not the same word.
_DECISION = {"not_measurable": "unknown", "no_other": "no"}
OUTSIDE_SCOPE = "outside scope (not about space)"


def strictest(answers):
    return max(answers, key=STRICTNESS.index, default="yes")


def relation(own, result):
    """How the own answer compares to one check: same, stricter or looser.

    Without an answer from the check there is nothing to compare, and a no for
    another reason than space says nothing about the own answer.
    """
    if result["answer"] == "unknown":
        return "no answer"
    if not result["about_space"]:
        return OUTSIDE_SCOPE
    difference = STRICTNESS.index(own) - STRICTNESS.index(result["answer"])
    return "stricter" if difference > 0 else "looser" if difference else "same"


def config_file_problem(path):
    """Why commands from this file must not run, or None.

    Anybody who can change the file, or swap it inside its folder, could make
    us run their command.
    """
    real = os.path.realpath(path)
    try:
        found = os.stat(real)
        folder = os.stat(os.path.dirname(real))
    except OSError:
        return "the config file cannot be checked"
    if found.st_uid not in (0, os.getuid()):
        return "the config file belongs to another user"
    if found.st_mode & 0o022:
        return "the config file is writable by others; remove group and other write access"
    if folder.st_uid not in (0, os.getuid()):
        return "the config folder belongs to another user"
    if folder.st_mode & 0o022 and not folder.st_mode & stat.S_ISVTX:
        return "the config folder is writable by others"
    return None


def _first_line(output):
    lines = output.decode("utf-8", "replace").strip().splitlines()
    line = "".join(c if c.isprintable() else " " for c in lines[0]) if lines else ""
    if len(line) > FIRST_LINE_LIMIT:
        line = line[:FIRST_LINE_LIMIT - 3] + "..."
    return line


def _end_group(process):
    """A check may have children; they all live in the session we created."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        pass
    abandon(process)


def run_check(check, values):
    """Run one check. Returns its answer; anything unclear is `unknown`."""
    result = {"name": check["name"], "answer": "unknown", "exit_code": None,
              "required": check.get("required") is not False,
              "about_space": True, "volume": check.get("volume"),
              "first_line": "", "reason": None}
    argv = []
    for part in check["argv"]:
        if part in PLACEHOLDERS:
            value = values.get(part[1:-1])
            if value is None:
                result["reason"] = "needs %s, which was not given" % part[1:-1]
                return result
            part = str(value)
        argv.append(part)
    try:
        process = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True)
    except (OSError, ValueError):
        result["reason"] = "could not be started"
        return result
    try:
        output, errors = process.communicate(
            timeout=check.get("timeout_s") or DEFAULT_TIMEOUT)
    except subprocess.TimeoutExpired:
        _end_group(process)
        result["reason"] = "no answer in time"
        return result
    result["exit_code"] = process.returncode
    line = _first_line(output) or _first_line(errors)
    result["first_line"] = line
    answer = check["exit_map"].get(str(process.returncode))
    if answer is None:
        missing = "exit code %d is not in exit_map" % process.returncode
        result["reason"] = "%s (%s)" % (line, missing) if line else missing
    else:
        result["answer"] = _DECISION.get(answer, answer)
        result["about_space"] = answer != "no_other"
        result["reason"] = line or (
            None if answer == "yes" else
            "exit code %d, without any output" % process.returncode)
    return result


def run_checks(checks, need, kind, volume):
    values = {"need_bytes": need, "kind": kind, "volume": volume}
    return [run_check(check, values) for check in checks or []]


def combine(results):
    """Return (answer, warnings) of all checks together."""
    answers, warnings = [], []
    for result in results:
        if result["answer"] == "unknown" and not result["required"]:
            warnings.append("optional check %s gave no answer: %s"
                            % (result["name"], result["reason"]))
        else:
            answers.append(result["answer"])
    return strictest(answers), warnings
