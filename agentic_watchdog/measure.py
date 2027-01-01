"""Measures free space, swap and classes. Opens no file, follows no symlink, stays on one volume."""
import hashlib
import os
import stat
import time

from . import space
from .paths import NeverEnter

LOOK_EVERY = 256  # entries between two looks at the clock inside a large folder


def _not(reason):
    return {"bytes": None, "files": None, "reason": reason}


class _Stop(Exception):
    pass


def _root_problem(path, device):
    """Why this path cannot be measured, or None. Something missing is never "empty"."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return "folder or volume is missing"
    except OSError:
        return "folder is not readable"
    if stat.S_ISLNK(st.st_mode) or os.path.realpath(path) != path:
        return "path leads through a symlink"
    if not stat.S_ISDIR(st.st_mode):
        return "not a folder"
    if st.st_dev != device:
        return "on another volume"
    return None


def measure_class(paths, device, time_limit, max_load, never=NeverEnter([]), clock=time.monotonic, load=os.getloadavg):
    """Real blocks and number of files, hard links once. Any stop means "not measurable", never a partial sum."""
    next_look = clock()
    end = next_look + time_limit

    def check():
        nonlocal next_look
        now = clock()
        if now >= end:
            raise _Stop("time limit")
        if now >= next_look:
            next_look = now + 2
            if load()[0] > max_load:
                raise _Stop("load too high")

    for p in paths:
        problem = _root_problem(p, device)
        if problem:
            return _not(problem)
    roots, stack, links = set(paths), list(paths), set()
    total = files = unreadable = skipped = 0
    while stack:
        folder = stack.pop()
        try:
            check()
            with os.scandir(folder) as content:
                for number, x in enumerate(content, 1):
                    if number % LOOK_EVERY == 0:
                        check()
                    if never(x.path):
                        skipped += 1
                        continue
                    try:
                        st = x.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except PermissionError:
                        unreadable += 1
                        continue
                    if stat.S_ISLNK(st.st_mode) or st.st_dev != device:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(x.path)
                        continue
                    if st.st_nlink > 1:
                        if st.st_ino in links:
                            continue
                        links.add(st.st_ino)
                    total += st.st_blocks * 512
                    files += 1
        except _Stop as e:
            return _not(str(e))
        except (FileNotFoundError, NotADirectoryError):
            if folder in roots:
                return _not("folder or volume is missing")
        except PermissionError:
            if folder in roots:
                return _not("folder is not readable")
            unreadable += 1
        except OSError:
            return _not("read error")
    return {"bytes": total, "files": files, "unreadable": unreadable, "skipped": skipped}


def swap_used(folder):
    """Bytes of the swap files in this folder. None means not configured or not measurable."""
    try:
        return None if folder is None else sum(os.lstat(os.path.join(folder, n)).st_blocks * 512 for n in os.listdir(folder))
    except OSError:
        return None


def _fingerprint(c, never_enter):
    """Values are only comparable while paths and exceptions stay the same. The journal holds only this short value."""
    return hashlib.sha256("\n".join(sorted(c["paths"]) + ["--"] + sorted(never_enter)).encode("utf-8")).hexdigest()[:10]


def run(config, kind, only=None):
    """One measuring run as a journal entry. quick: only quick classes. full: all. only: a single class."""
    t = time.time()
    e = {"type": "measurement", "t": t, "run": kind, "partial": only is not None, "free": space.free(config["volume"]),
         "swap": swap_used(config["swap"]), "load": round(os.getloadavg()[0], 1), "classes": {}}
    device = os.stat(config["volume"]).st_dev
    never = NeverEnter(config["never_enter"])
    end = time.monotonic() + config["total_limit_s"][kind]
    for c in config["classes"]:
        if c["mode"] == "off":  # never entered, not even with only
            continue
        if c["name"] != only if only is not None else kind == "quick" and c["run"] != "quick":
            continue
        left = end - time.monotonic()
        m = _not("total time used up") if left <= 0 else \
            measure_class(c["paths"], device, min(config["time_limit_s"][kind], left), config["max_load"], never)
        e["classes"][c["name"]] = dict(m, fingerprint=_fingerprint(c, config["never_enter"]))
    e["duration_s"] = round(time.time() - t, 1)
    return e
