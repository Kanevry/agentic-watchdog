"""The storage targets of one machine: declared facts plus live state.

Declared facts (role, rates, cost) come from the config. Live state (mounted,
free, total) is read in child processes, because a dead network mount can block
any system call that touches it.

Nothing here talks to the network, reads credentials or writes to a volume.
"""
from __future__ import annotations

import datetime
import json
import math
import os
import plistlib
import re
import subprocess
import sys
import time

from .paths import canonical, is_under

ROLES = ("hot", "work", "bulk", "cold")
VOLUME_KINDS = ("internal", "external", "image", "network")
WORK_KINDS = (
    "worktree", "build", "deps", "cache", "archive",
    "backup", "media", "dataset", "temp",
)
STALE_DAYS = 90
PROBE_TIMEOUT = 5.0

_TEXT, _BOOL, _RATE, _AMOUNT, _DATE, _KINDS = range(6)

_VOLUME_FIELDS = {
    "name": _TEXT, "path": _TEXT, "role": _TEXT, "kind": _TEXT,
    "filesystem": _TEXT, "encrypted": _BOOL,
    "write_mib_s": _RATE, "read_mib_s": _RATE, "small_files_s": _RATE,
    "measured_on": _DATE, "reserve_gib": _AMOUNT,
    "accepts": _KINDS, "rejects": _KINDS,
    "cost_per_gib_month": _AMOUNT, "note": _TEXT, "backed_by": _TEXT,
    "pool": _TEXT,
}
_OBJECT_FIELDS = {
    "name": _TEXT, "provider": _TEXT, "role": _TEXT, "bucket_hint": _TEXT,
    "write_mib_s": _RATE, "read_mib_s": _RATE, "measured_on": _DATE,
    "cost_per_gib_month": _AMOUNT, "egress_cost_per_gib": _AMOUNT,
    "min_days": _AMOUNT, "encrypted": _BOOL,
    "accepts": _KINDS, "rejects": _KINDS, "note": _TEXT,
}
# argv and exit_map have their own rules, see _validate_checks.
_CHECK_FIELDS = {"name": _TEXT, "argv": None, "timeout_s": _RATE,
                 "exit_map": None, "required": _BOOL, "volume": _TEXT}
CHECK_ANSWERS = ("yes", "wait", "no", "no_other", "not_measurable")
PLACEHOLDERS = ("{need_bytes}", "{kind}", "{volume}")
MAX_CHECK_TIMEOUT = 300
_VOLUME_REQUIRED = ("name", "path", "role", "kind", "reserve_gib")
_OBJECT_REQUIRED = ("name", "provider", "role")

_SECRET_WORDS = {
    "password", "passwd", "pwd", "passphrase", "secret", "secrets", "token",
    "tokens", "credential", "credentials", "key", "keys", "apikey",
    "accesskey", "secretkey", "privatekey", "auth", "authorization", "sas",
}
_SECRET_VALUE = re.compile(
    r"://[^/\s@]*:[^/\s@]*@"            # URL with a password
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"   # cloud access key id
    r"|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|[?&](?:X-Amz-Signature|sig|token)=",
    re.IGNORECASE,
)


def _looks_secret(key):
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(key))
    words = re.split(r"[^a-z0-9]+", spaced.lower())
    return any(word in _SECRET_WORDS for word in words)


def _find_secrets(value, where):
    """Places that look like credentials. Values are never part of the text."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            place = "%s.%s" % (where, key)
            if _looks_secret(key):
                found.append(
                    "%s: looks like a credential; remove it (value not shown)"
                    % place)
            else:
                found.extend(_find_secrets(item, place))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_find_secrets(item, "%s[%d]" % (where, index)))
    elif isinstance(value, str) and _SECRET_VALUE.search(value):
        found.append(
            "%s: the value looks like a credential; remove it (value not shown)"
            % where)
    return found


def _is_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _parse_date(value):
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d\d-\d\d$", value):
        return None
    try:
        return datetime.date(*(int(part) for part in value.split("-")))
    except ValueError:
        return None


def _field_problem(kind, value):
    if kind == _TEXT:
        if not isinstance(value, str) or not value.strip():
            return "must be a non-empty string"
        if any(ord(char) < 32 for char in value):
            return "must not contain control characters"
    elif kind == _BOOL:
        if not isinstance(value, bool):
            return "must be true, false or null"
    elif kind == _RATE:
        if not _is_number(value) or value <= 0:
            return "must be a number above 0, or null if not measured"
    elif kind == _AMOUNT:
        if not _is_number(value) or value < 0:
            return "must be a number, 0 or more"
    elif kind == _DATE:
        if _parse_date(value) is None:
            return "must be a date like 2030-01-31"
    elif kind == _KINDS:
        if not isinstance(value, list) or any(
                not isinstance(v, str) or v not in WORK_KINDS for v in value):
            return "must be a list of: " + ", ".join(WORK_KINDS)
    return None


def _validate_entry(entry, where, fields, required, roles):
    if not isinstance(entry, dict):
        return ["%s: must be an object" % where]
    problems = []
    for key in required:
        if entry.get(key) is None:
            problems.append("%s.%s: is required" % (where, key))
    for key, value in entry.items():
        if key not in fields:
            if not _looks_secret(key):
                problems.append("%s.%s: unknown key" % (where, key))
            continue
        problem = None if value is None else _field_problem(fields[key], value)
        if problem:
            problems.append("%s.%s: %s" % (where, key, problem))
    role = entry.get("role")
    if isinstance(role, str) and role not in roles:
        problems.append("%s.role: must be one of %s" % (where, ", ".join(roles)))
    return problems


def _validate_place(volume, where, paths):
    """Check kind and path of one volume."""
    problems = []
    kind, path = volume.get("kind"), volume.get("path")
    if isinstance(kind, str) and kind not in VOLUME_KINDS:
        problems.append("%s.kind: must be one of %s"
                        % (where, ", ".join(VOLUME_KINDS)))
    if isinstance(path, str) and path.strip():
        full = normal_path(path)
        if not os.path.isabs(full):
            problems.append("%s.path: must be absolute" % where)
        elif full in paths:
            problems.append("%s.path: already used by %s" % (where, paths[full]))
        paths.setdefault(full, where)
    return problems


def _validate_backing(volumes):
    if not isinstance(volumes, list):
        return []
    by_name = {v["name"]: v for v in volumes
               if isinstance(v, dict) and isinstance(v.get("name"), str)}
    problems = []
    for index, volume in enumerate(volumes):
        backing = volume.get("backed_by") if isinstance(volume, dict) else None
        if backing is None and isinstance(volume, dict) and volume.get("kind") == "image":
            problems.append("volumes[%d].backed_by: is required for a disk image: "
                            "name the volume its file is stored on" % index)
        if not isinstance(backing, str):
            continue
        where = "volumes[%d].backed_by" % index
        if backing not in by_name or by_name[backing] is volume:
            problems.append("%s: must name another volume" % where)
        elif by_name[backing].get("backed_by") is not None:
            problems.append("%s: that volume is itself backed by another; "
                            "only one level is supported" % where)
    return problems


def _validate_watched(config):
    """`volume` must be a declared one, or its brake would silently not count."""
    watched, volumes = config.get("volume"), config.get("volumes")
    if not isinstance(watched, str) or not isinstance(volumes, list) or not volumes:
        return []
    paths = [v["path"] for v in volumes
             if isinstance(v, dict) and isinstance(v.get("path"), str)]
    if canonical(normal_path(watched)) in [canonical(normal_path(p)) for p in paths]:
        return []
    return ["volume: must be the path of one of the declared volumes"]


def _validate_argv(argv, where):
    if (not isinstance(argv, list) or not argv
            or any(not isinstance(part, str) or "\0" in part for part in argv)):
        return ["%s: must be a non-empty list of strings" % where]
    problems = []
    if not os.path.isabs(argv[0]):
        problems.append("%s[0]: must be an absolute path" % where)
    for index, part in enumerate(argv):
        place = "%s[%d]" % (where, index)
        if part not in PLACEHOLDERS and re.search(r"\{\w*\}", part):
            problems.append("%s: placeholders are %s, each as a whole argument"
                            % (place, ", ".join(PLACEHOLDERS)))
        if part.startswith("-") and _looks_secret(part.split("=")[0]):
            problems.append("%s: looks like a credential option "
                            "(value not shown)" % place)
    return problems


def _validate_exit_map(exit_map, where):
    if not isinstance(exit_map, dict) or not exit_map:
        return ["%s: must map exit codes to answers" % where]
    problems = []
    for code, answer in exit_map.items():
        if not re.match(r"^(0|[1-9]\d{0,2})$", str(code)) or int(code) > 255:
            problems.append("%s: exit codes are \"0\" to \"255\"" % where)
        if answer not in CHECK_ANSWERS:
            problems.append("%s: answers are yes, wait, no, no_other "
                            "or not_measurable" % where)
    return sorted(set(problems))


def _validate_checks(checks, volumes):
    if checks is None:
        return []
    if not isinstance(checks, list):
        return ["checks: must be a list"]
    problems = _find_secrets(checks, "checks")
    known = [v.get("name") for v in volumes if isinstance(v, dict)] if (
        isinstance(volumes, list)) else []
    names = set()
    for index, check in enumerate(checks):
        where = "checks[%d]" % index
        if isinstance(check, dict):
            problems.extend(_validate_argv(check.get("argv"), where + ".argv"))
            problems.extend(
                _validate_exit_map(check.get("exit_map"), where + ".exit_map"))
            name = check.get("name")
            if isinstance(name, str) and name in names:
                problems.append("%s.name: already used" % where)
            if isinstance(name, str):
                names.add(name)
            volume = check.get("volume")
            if isinstance(volume, str) and volume not in known:
                problems.append("%s.volume: must name one of the volumes" % where)
            timeout = check.get("timeout_s")
            if _is_number(timeout) and timeout > MAX_CHECK_TIMEOUT:
                problems.append("%s.timeout_s: must be %d or less"
                                % (where, MAX_CHECK_TIMEOUT))
        problems.extend(_validate_entry(
            check, where, _CHECK_FIELDS, ("name",), ()))
    return problems


def validate(config):
    """Return every problem in `volumes`, `object_storage` and `checks`."""
    problems = []
    names = {}
    paths = {}
    for section, fields, required, roles in (
            ("volumes", _VOLUME_FIELDS, _VOLUME_REQUIRED, ROLES),
            ("object_storage", _OBJECT_FIELDS, _OBJECT_REQUIRED, ("cold",))):
        entries = config.get(section)
        if entries is None:
            continue
        if not isinstance(entries, list):
            problems.append("%s: must be a list" % section)
            continue
        problems.extend(_find_secrets(entries, section))
        for index, entry in enumerate(entries):
            where = "%s[%d]" % (section, index)
            problems.extend(
                _validate_entry(entry, where, fields, required, roles))
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if isinstance(name, str):
                if name in names:
                    problems.append("%s.name: already used by %s"
                                    % (where, names[name]))
                names.setdefault(name, where)
            if section == "volumes":
                problems.extend(_validate_place(entry, where, paths))
    problems.extend(_validate_backing(config.get("volumes")))
    problems.extend(_validate_watched(config))
    problems.extend(_validate_checks(config.get("checks"),
                                     config.get("volumes")))
    return problems


def stale_warnings(config, today=None):
    """Warn about rates that are old or carry no date."""
    today = today or datetime.date.today()
    warnings = []
    for section in ("volumes", "object_storage"):
        for entry in config.get(section) or []:
            if all(entry.get(rate) is None for rate in
                   ("write_mib_s", "read_mib_s", "small_files_s")):
                continue
            measured = _parse_date(entry.get("measured_on"))
            if measured is None:
                warnings.append("%s: rates have no measured_on date"
                                % entry["name"])
                continue
            age = (today - measured).days
            if age > STALE_DAYS:
                warnings.append("%s: rates are %d days old, measure again"
                                % (entry["name"], age))
            elif age < 0:
                warnings.append("%s: measured_on is in the future"
                                % entry["name"])
    return warnings


def normal_path(path):
    full = os.path.normpath(os.path.expanduser(path))
    # POSIX keeps a leading "//"; for us it is the same folder.
    return "/" + full.lstrip("/") if full.startswith("//") else full


# Runs in its own process. It decides "mounted" by comparing device numbers
# with the parent folder, so an empty mount folder left behind by a missing
# volume is never mistaken for the volume.
_PROBE = r"""
import json, os, plistlib, re, stat, subprocess, sys
path = sys.argv[1]
def done(**data):
    print(json.dumps(data)); sys.exit(0)
def listed(path):
    # Linux can mount a part of a device again below itself, with the same number.
    if sys.platform != "linux":
        return False
    with open("/proc/self/mounts", encoding="utf-8", errors="surrogateescape") as table:
        places = [line.split()[1] for line in table if len(line.split()) > 1]
    if "/" not in places:
        raise OSError(0, "the mount table is not usable")
    return path in [re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), p) for p in places]
try:
    here = os.lstat(path)
except (FileNotFoundError, NotADirectoryError):
    done(state="unmounted", reason="the path does not exist")
except OSError as error:
    done(state="unknown", reason=error.strerror or "cannot read the path")
if not stat.S_ISDIR(here.st_mode):
    done(state="unmounted", reason="the path is not a mount point")
try:
    up = os.lstat(os.path.dirname(path))
    if here.st_dev == up.st_dev and here.st_ino != up.st_ino and not listed(path):
        done(state="unmounted", reason="the folder exists, but nothing is mounted there")
    fs = os.statvfs(path)
except OSError as error:
    done(state="unknown", reason=error.strerror or "cannot read the volume")
size = fs.f_frsize or fs.f_bsize
if not size or not 0 <= fs.f_bavail <= fs.f_blocks or not fs.f_blocks:
    done(state="unknown", reason="the volume reports no usable size")
# The macOS system volume is read-only but shares its free space with user data.
mac = sys.platform == "darwin"
pool = image = None
if mac:
    try:
        facts = plistlib.loads(subprocess.run(
            ["/usr/sbin/diskutil", "info", "-plist", path], timeout=3,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL).stdout)
        pool = facts.get("APFSContainerReference") or facts.get("DeviceIdentifier")
        image = facts["BusProtocol"] == "Disk Image" if pool else None
    except Exception:
        pass  # stays unknown, and unknown is reported
if path == "/" and image is None:
    image = False  # the startup disk is taken for no image, or a sandbox would block all work
done(state="mounted", free=fs.f_bavail * size, total=fs.f_blocks * size,
     read_only=bool(fs.f_flag & os.ST_RDONLY) and not (mac and path == "/"),
     reason=None, dev=here.st_dev, pool=pool, image=image, unsure=mac and (not pool or image is None))
"""


# dev: device number, to recognise the volume of a folder. pool: volumes with the
# same value take their space from the same place. image: it is a disk image.
# unsure: the system should know pool and image, but gave no usable answer.
_STATE_KEYS = ("state", "free", "total", "read_only", "reason", "dev", "pool", "image", "unsure")


def _unknown(reason):
    return dict(dict.fromkeys(_STATE_KEYS), state="unknown", reason=reason)


def _probe_command(path):
    return [sys.executable, "-I", "-S", "-c", _PROBE, path]


def abandon(process):
    """End our own child, but never wait for one the kernel holds on to."""
    try:
        process.kill()
    except OSError:
        pass
    try:
        process.wait(timeout=0.2)
    except subprocess.TimeoutExpired:
        pass
    for stream in (process.stdout, process.stderr):
        if stream is not None:
            stream.close()


def _collect(process, timeout):
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        abandon(process)
        return _unknown("no answer in time")
    try:
        answer = json.loads(output)
        if answer["state"] not in ("mounted", "unmounted", "unknown"):
            raise ValueError("state")
    except (ValueError, KeyError, TypeError):
        return _unknown("the check failed")
    return {key: answer.get(key) for key in _STATE_KEYS}


def live_state(volumes, timeout=PROBE_TIMEOUT, command=_probe_command):
    """Read all volumes at once. Returns {name: state}; never hangs."""
    running = []
    states = {}
    deadline = time.monotonic() + timeout
    for volume in volumes:
        path = normal_path(volume["path"])
        if sys.platform == "darwin" and canonical(path) == "":
            path = "/"  # the data volume has the same device number and space
        try:
            running.append((volume["name"], subprocess.Popen(
                command(path),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL)))
        except (OSError, ValueError):
            states[volume["name"]] = _unknown("the check could not start")
    for name, process in running:
        states[name] = _collect(
            process, max(0.05, deadline - time.monotonic()))
    return states


# Follows links and finds the device of a folder. A folder that does not exist
# yet belongs to the nearest one above it that does. A link to something missing
# is no such folder: what it means cannot be seen.
_DEVICE = r"""
import json, os, sys
path = sys.argv[1]
real = os.path.realpath(path)
while not os.path.lexists(path):
    path = os.path.dirname(path)
if os.path.exists(path):
    print(json.dumps({"real": real, "dev": os.stat(path).st_dev}))
else:
    print(json.dumps({"real": real, "dev": None}))
"""


def output_of(argv, timeout=PROBE_TIMEOUT):
    """Output of a command that only reads, or None."""
    try:
        process = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        return None
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        abandon(process)
        return None
    return output if process.returncode == 0 else None


def resolve(path):
    """{"real": path without links, "dev": device number or None}, or None without an answer in time."""
    # The path goes there unchanged: link/.. means the folder above the target.
    full = os.path.join(os.getcwd(), os.path.expanduser(path))
    output = output_of([sys.executable, "-I", "-S", "-c", _DEVICE, full])
    return None if output is None else json.loads(output)


def _depth(volume):
    return canonical(normal_path(volume["path"])).count("/")


def _absent(path, volumes, states):
    """The declared volume this path lies on, if that volume is not there. Else None."""
    around = [v for v in volumes
              if is_under(canonical(path), canonical(normal_path(v["path"])))]
    nearest = max(around, key=_depth, default=None)
    if nearest and _depth(nearest) and states[nearest["name"]]["state"] != "mounted":
        return nearest["name"]
    return None


def locate(path, volumes, states):
    """Return (name of the declared volume that holds path, None) or (None, why not)."""
    full = normal_path(os.path.abspath(os.path.expanduser(path)))
    # Below the mount point of an absent volume: that volume is meant, not the
    # one that happens to hold the empty folder. The same goes for a link there.
    absent = _absent(full, volumes, states)
    if absent:
        return absent, None
    found = resolve(path)
    if found is None:
        return None, "it cannot be told which volume holds this folder"
    absent = _absent(found["real"], volumes, states)
    if absent:
        return absent, None
    if found["dev"] is None:
        return None, "this folder is behind a link to a place that is missing"
    same = [v for v in volumes if states[v["name"]].get("dev") == found["dev"]]
    if not same:
        return None, "this folder is on a volume that the config does not declare"
    # One device can be mounted in several places: name the one around the folder.
    around = [v for v in same
              if is_under(canonical(found["real"]), canonical(normal_path(v["path"])))]
    return max(around, key=_depth, default=same[0])["name"], None


def mount_table(timeout=PROBE_TIMEOUT):
    """The mount table of this machine as text, or None. Touches no volume."""
    if sys.platform != "darwin":
        try:
            with open("/proc/self/mounts", encoding="utf-8",
                      errors="replace") as handle:
                return handle.read()
        except OSError:
            return None
    output = output_of(["/sbin/mount"], timeout)
    return None if output is None else output.decode("utf-8", "replace")


def disk_images():
    """{mount point: image file} of attached disk images, on macOS only."""
    if sys.platform != "darwin":
        return {}
    output = output_of(["/usr/bin/hdiutil", "info", "-plist"])
    try:
        return {entity["mount-point"]: image["image-path"]
                for image in plistlib.loads(output or b"").get("images", [])
                for entity in image.get("system-entities", [])
                if "mount-point" in entity and "image-path" in image}
    except Exception:  # unreadable output is the same as no answer
        return {}
