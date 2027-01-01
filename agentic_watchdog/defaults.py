"""A configuration for the first answer, made from what this machine shows. Kept in memory, never written."""
from __future__ import annotations

import os

from . import config, detect, environment
from .paths import canonical, is_under

WARNING = ("No config file, so it uses the volumes it finds and keeps 10 GiB free on each, or a tenth of the volume if "
           "that is less. To change them, save the output of `awd init` as %s and edit it" % config.DEFAULT_CONFIG)


def _no_config(path):
    """True only if nobody named a config and the usual place is empty. Anything unclear counts as a config."""
    if path or os.environ.get(config.ENV_CONFIG):
        return False
    try:
        os.lstat(os.path.expanduser(config.DEFAULT_CONFIG))
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        pass
    return False


def load(path, folders=()):
    """(configuration, warnings). `folders` are places the answer is about; their volumes are always included."""
    if not _no_config(path):
        return config.load(path), []
    return _detected(folders), [WARNING]


def state_dir(path):
    """(folder of leases and journal, warnings), for commands that need nothing else."""
    if not _no_config(path):
        return config.load(path)["state_dir"], []
    return os.path.expanduser(config.DEFAULTS["state_dir"]), [WARNING]


def _mount_of(folder, mounts):
    """The mount point that holds this folder, or None."""
    found = environment.resolve(folder)
    if found is None:  # without it, a neighbour on the same device could answer
        raise OSError("it cannot be told which volume holds %s" % folder)
    around = [m["path"] for m in mounts if is_under(canonical(found["real"]), canonical(m["path"]))]
    return max(around, key=lambda p: canonical(p).count("/"), default=None)


def _detected(folders):
    mounts, stored_on = detect.read()
    places = [_mount_of(folder, mounts) for folder in [os.getcwd(), *folders]]
    found = detect.suggest(mounts, environment.live_state, stored_on, places)
    # Paths are the names here: they are the same for every caller, wherever it stands.
    # A place that is an image itself, or is not there, is no place.
    paths = {v["name"]: v["path"] for v in found["volumes"] if v["kind"] != "image"}
    for volume in found["volumes"]:
        volume["name"] = volume["path"]
        if volume.get("backed_by"):
            volume["backed_by"] = paths.get(volume["backed_by"])
    # An image nobody can place stays in the list, so that the answer can say why it is no good place.
    unplaced = [dict(v, role="work") for v in found["volumes"] if v["kind"] == "image" and not v["backed_by"]]
    found["volumes"] = [v for v in found["volumes"] if v["kind"] != "image" or v["backed_by"]]
    for volume in found["volumes"]:
        if volume["path"] == places[0]:  # `status` is about the current folder
            found.update(volume=places[0], stage_gib=detect.marks(volume["reserve_gib"]))
    complete = config.validate(dict(found, machine="this machine"))
    complete["volumes"] += unplaced
    return complete
