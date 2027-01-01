"""Turn the mount table into a config suggestion. Measures no speed."""
from __future__ import annotations

import os
import re
import sys

from . import environment
from .advise import FAT_FILESYSTEMS
from .units import GIB

_NETWORK = {"smbfs", "nfs", "nfs4", "cifs", "smb3", "afpfs", "webdav",
            "fuse.sshfs", "9p"}
_LOCAL = {"apfs", "hfs", "ext2", "ext3", "ext4", "xfs", "btrfs", "zfs",
          "f2fs", "ntfs", "ntfs3", "fuseblk", "ufs"}
_SYSTEM_PATHS = ("/boot", "/snap/", "/System/", "/var/lib/", "/etc/", "/usr/")
# Only these mount points themselves. What people mount below /var can be a good place.
_SYSTEM_MOUNTS = ("/etc", "/usr", "/var", "/var/lib", "/var/log")


def parse_mounts(text, platform):
    """Parse the mount table into [{path, filesystem, options}].

    The device column is not kept: for network shares it contains account and
    host names. Only "it is a loop device" is, because that is a disk image.
    """
    mounts = []
    for line in text.splitlines():
        if platform == "darwin":
            match = re.match(r"^.*? on (/.*) \(([^()]*)\)$", line)
            if not match:
                continue
            path = match.group(1)
            filesystem, *options = [p.strip() for p in match.group(2).split(",")]
        else:
            parts = line.split()
            if len(parts) < 4:
                continue
            path = re.sub(r"\\([0-7]{3})",
                          lambda m: chr(int(m.group(1), 8)), parts[1])
            filesystem, options = parts[2], parts[3].split(",")
        mounts.append({"path": path, "filesystem": filesystem.lower(),
                       "options": options,
                       "image": line.startswith("/dev/loop")})
    return mounts


def _wanted(mount):
    if mount["path"] == "/":
        return True
    return (mount["filesystem"] in _NETWORK | _LOCAL | set(FAT_FILESYSTEMS)
            and not {"nobrowse", "read-only", "ro"} & set(mount["options"])
            and mount["path"] not in _SYSTEM_MOUNTS
            and not mount["path"].startswith(_SYSTEM_PATHS))


def _classify(mount):
    """Guess (base name, role, kind) from the filesystem and the path."""
    if mount["path"] == "/":
        return "internal", "hot", "internal"
    name = re.sub(r"[^a-z0-9]+", "-",
                  os.path.basename(mount["path"]).lower()).strip("-")
    if mount["filesystem"] in _NETWORK:
        return name or "volume", "cold", "network"
    if mount["filesystem"] in FAT_FILESYSTEMS:
        return name or "volume", "bulk", "external"
    return name or "volume", "work", "external"


def read():
    """(mounts, function that names the volume holding a disk image, or None). OSError without a usable table."""
    mounts = parse_mounts(environment.mount_table() or "", sys.platform)
    if not any(m["path"] == "/" for m in mounts):
        raise OSError("the mount table cannot be read")
    images = environment.disk_images()
    for mount in mounts:
        mount["image"] = mount["image"] or mount["path"] in images

    def stored_on(path, volumes, states):
        file = images.get(path)
        return environment.locate(file, volumes, states)[0] if file else None
    return mounts, stored_on


def marks(reserve_gib):
    """Stages for `status`. The last one is the reserve, so that `status` and `can-start` agree."""
    return {"cheapest": round(reserve_gib * 2, 1), "budget": round(reserve_gib * 1.5, 1), "brake": reserve_gib}


def suggest(mounts, live_state, stored_on=lambda path, volumes, states: None, always=()):
    """Build a config. Rates stay null until somebody measures them.

    `stored_on` names the volume that holds the file of a disk image, or None.
    An image without an answer stays incomplete, and `check-config` refuses it.
    Mount points in `always` are included, whatever their file system is.
    """
    volumes, loops = {}, set()
    for mount in {m["path"]: m for m in mounts
                  if _wanted(m) or m["path"] in always}.values():
        base, role, kind = _classify(mount)
        name, number = base, 2
        while name in volumes:
            name, number = "%s-%d" % (base, number), number + 1
        volumes[name] = {
            "name": name, "path": mount["path"], "role": role, "kind": kind,
            "filesystem": mount["filesystem"], "encrypted": None,
            "write_mib_s": None, "read_mib_s": None, "small_files_s": None,
            "measured_on": None, "reserve_gib": 10,
            "accepts": [], "rejects": [], "cost_per_gib_month": None}
        if mount["image"]:
            loops.add(name)
    states = live_state(list(volumes.values()))
    brake = 10
    found = []
    for name, volume in volumes.items():
        if states[name]["state"] == "unmounted":
            continue  # for example a single file mounted into a container
        if states[name].get("image") or name in loops:
            volume["kind"] = "image"
            volume["backed_by"] = stored_on(
                volume["path"], list(volumes.values()), states)
            if volume["backed_by"] in (None, name):
                volume.update(backed_by=None, role=None)
        total = states[name]["total"]
        if total:
            # 10 GiB, or a tenth of the volume if that is less.
            volume["reserve_gib"] = round(min(10, total / GIB / 10), 1)
        if volume["path"] == "/":
            brake = volume["reserve_gib"]
        found.append(volume)
    return {
        "machine": "this-machine", "volume": "/",
        "stage_gib": marks(brake),
        "volumes": found, "object_storage": [], "checks": []}
