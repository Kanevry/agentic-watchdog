"""Decide where work belongs. Pure functions: no clock, no disk, no output.

Policy comes first (does this kind of work belong on this target at all), then
state (is it there, does it fit). A target whose state is not known is never
recommended and never counted as full or empty.
"""
from __future__ import annotations

from .environment import WORK_KINDS
from .units import GIB, MIB, format_size

YES, WAIT, NO, UNKNOWN = "yes", "wait", "no", "unknown"
EXIT_CODES = {YES: 0, UNKNOWN: 3, WAIT: 10, NO: 11}

ACTIVE_KINDS = ("worktree", "build", "deps", "cache", "temp")
# These consist of many small files even if the caller gives no count.
SMALL_FILE_KINDS = ("worktree", "build", "deps")
PRIVATE_KINDS = ("backup",)

MANY_FILES = 1000
SMALL_FILE_BYTES = MIB
SLOW_SMALL_FILES = 100
FAT_FILESYSTEMS = ("exfat", "msdos", "vfat", "fat", "fat16", "fat32")
# Volumes of these can take their space from a common pool.
SHARING_FILESYSTEMS = ("", "apfs", "btrfs", "zfs")
FAT32_FILE_LIMIT = 4 * GIB - 1

# Roles from best to worst. The last one is a last resort.
_PREFERENCE = {
    "worktree": ("work", "hot", "bulk"),
    "build": ("work", "hot", "bulk"),
    "deps": ("work", "hot", "bulk"),
    "cache": ("work", "hot", "bulk"),
    "temp": ("work", "hot", "bulk"),
    "archive": ("cold", "bulk", "work", "hot"),
    "backup": ("cold", "bulk", "work", "hot"),
    "media": ("bulk", "cold", "work", "hot"),
    "dataset": ("bulk", "work", "cold", "hot"),
}


def _alike(a, b):
    """Could these two be parts of one device or pool?"""
    one, two = ((v.get("filesystem") or "").lower() for v in (a, b))
    return (a["kind"] == "network") == (b["kind"] == "network") and (one == two or not one or not two)


def _share(a, b, states):
    """Do two volumes take their space from the same place? None: they may, and nobody knows."""
    one, two = states.get(a["name"]) or {}, states.get(b["name"]) or {}
    for fact in ("pool", "dev"):
        if one.get(fact) and one[fact] == two.get(fact):
            return True
    if a.get("pool") and b.get("pool"):
        return a["pool"] == b["pool"]
    if one.get("pool") and two.get("pool"):
        return False
    # Not known. Volumes of one pool report the same size and nearly the same
    # free space, so the same numbers count as the same space.
    if not one.get("state") == two.get("state") == "mounted":
        return False
    if (None not in (one.get("total"), one.get("free"), two.get("free"))
            and one["total"] == two.get("total") and abs(one["free"] - two["free"]) <= GIB):
        return True
    may = (_alike(a, b) and all((v.get("filesystem") or "").lower() in SHARING_FILESYSTEMS for v in (a, b))
           and a.get("backed_by") != b["name"] and b.get("backed_by") != a["name"])
    return None if may else False


def pools(volumes, states):
    """{volume name: pool}. Volumes with the same value share their space."""
    pool = {v["name"]: v["name"] for v in volumes}
    for index, one in enumerate(volumes):
        for other in volumes[:index]:
            if _share(one, other, states):
                old, new = pool[one["name"]], pool[other["name"]]
                pool = {name: new if p == old else p for name, p in pool.items()}
    return pool


def _may_share(volume):
    return not volume.get("pool") and (
        (volume.get("filesystem") or "").lower() in SHARING_FILESYSTEMS)


def sharing_warnings(volumes, states):
    """Say where the answer is more careful than it may have to be, because a fact is missing."""
    pool = pools(volumes, states)
    names = [a["name"] for a in volumes if any(
        pool[a["name"]] != pool[b["name"]] and _share(a, b, states) is None for b in volumes)]
    names = list({pool[name]: name for name in reversed(names)}.values())[::-1]  # one per shared space
    warnings = ["the system gave no facts about %s: it is taken for no disk image, and all leases count there" % v["name"]
                for v in volumes if _hazy(v, states.get(v["name"]) or {}) and states[v["name"]].get("image") is False]
    if names:
        warnings.append("cannot tell whether these volumes share their space: %s; their leases count on each other, "
                        "until you set `pool` for each" % ", ".join(names))
    return warnings


def _chain(volume, volumes, pool):
    """The volume and every volume below it that an image in its pool is stored on."""
    by_name = {v["name"]: v for v in volumes}
    found = [volume]
    for item in found:  # grows while it runs
        for v in volumes:
            if v.get("backed_by") and pool[v["name"]] == pool[item["name"]] and (
                    by_name[v["backed_by"]] not in found):
                found.append(by_name[v["backed_by"]])
    return found


def _hazy(volume, state):
    """The system did not say where this volume takes its space, and the config does not settle it."""
    return bool(state.get("unsure")) and not volume.get("pool") and volume["kind"] != "network" and (
        "virtiofs" not in (volume.get("filesystem") or "").lower())


def _doubt(volume, volumes, states, pool):
    """Why nobody can be sure where this volume takes its space from, or None.

    THE rule for every missing fact. With a doubt there is no yes for the
    volume, and `capacity` counts its leases everywhere.
    """
    for item in _chain(volume, volumes, pool):
        state = states.get(item["name"]) or {"state": "unknown"}
        placed = any(v.get("backed_by") for v in volumes if pool[v["name"]] == pool[item["name"]])
        known, reason = state["state"], state.get("reason")
        if known == "mounted" and state.get("free") is None:
            known = "unknown"
        elif known == "mounted" and not placed:
            if state.get("image") or item.get("kind") == "image":
                known, reason = "unknown", ("it is a disk image, and `backed_by` does not say "
                                            "where its file is stored")
            elif _hazy(item, state) and state.get("image") is None:
                known, reason = "unknown", ("the system did not say whether it is a disk image; "
                                            "if it is none, set `pool` for it in a config")
        if known != "mounted":
            return {"state": known, "volume": item["name"], "reason": reason}
    return None


def capacity(volume, volumes, states, leases, extra=None):
    """What is left for a volume after reserves and active leases.

    Volumes that share a pool have one budget: all their leases count, the
    smallest free space and the highest reserve. A disk image also uses the
    budget of the volume it is stored on. Leases and reserves of volumes that
    may share the space count too. The tightest place decides. `extra` adds
    bytes per volume name.
    """
    pool = pools(volumes, states)
    doubt = _doubt(volume, volumes, states, pool)
    if doubt:
        return doubt
    chain = _chain(volume, volumes, pool)
    reach = {v["name"]: {pool[c["name"]] for c in _chain(v, volumes, pool)} for v in volumes}
    state = {v["name"]: (states.get(v["name"]) or {}).get("state") for v in volumes}
    # Places that may be the same one, such as two parts of a ZFS pool.
    near = {p: {pool[b["name"]] for a in volumes if pool[a["name"]] == p for b in volumes
                if a is not b and _share(a, b, states) is None} for p in pool.values()}
    hazy = {pool[v["name"]] for v in volumes if state[v["name"]] not in ("mounted", "unmounted")
            or _hazy(v, states[v["name"]])}
    # Leases on a volume that is surely not there can only matter if it shares its space.
    adrift = {v["name"] for v in volumes if reach[v["name"]] & hazy or _doubt(v, volumes, states, pool)
              and (state[v["name"]] != "unmounted" or _may_share(v))}
    parts, strays = [], set()
    for place in reach[volume["name"]]:
        sure = [x for x in leases if place in reach.get(x["volume"], ())]
        stray = [x for x in leases if x not in sure and (
            x["volume"] not in reach or x["volume"] in adrift or place in hazy
            or reach[x["volume"]] & near[place])]
        strays |= {x["volume"] for x in stray}
        members = [v for v in volumes if pool[v["name"]] == place]
        perhaps = [v for v in volumes if pool[v["name"]] in near[place] or (
            {pool[v["name"]], place} & hazy and any(_alike(v, m) for m in members))]
        tightest = min((c for c in chain if pool[c["name"]] == place),
                       key=lambda v: states[v["name"]]["free"])
        free = min(states[v["name"]]["free"] for v in members
                   if (states.get(v["name"]) or {}).get("free") is not None)
        leased = sum(x["size"] for x in sure + stray)
        reserve = int(max(v.get("reserve_gib") or 0 for v in members + perhaps) * GIB)
        gain = sum((extra or {}).get(v["name"], 0) for v in members)
        parts.append({"volume": tightest["name"], "free": free,
                      "leased": leased, "reserve": reserve,
                      "available": free - reserve - leased + gain})
    result = dict(min(parts, key=lambda part: part["available"]))
    result.update(state="mounted", strays=sorted(strays),
                  read_only=bool(states[volume["name"]].get("read_only")))
    return result


def fit(need, volume, volumes, states, leases, reclaimable=None):
    """Does `need` fit? Returns {decision, code, reason, ...}."""
    now = capacity(volume, volumes, states, leases)
    if now["state"] != "mounted":
        text = ("is not mounted" if now["state"] == "unmounted"
                else "could not be measured")
        reason = text
        if now["volume"] != volume["name"]:
            reason = "%s, which it is stored on, %s" % (now["volume"], text)
        if now.get("reason"):
            reason += ": " + now["reason"]
        return {"decision": UNKNOWN, "code": now["state"], "reason": reason}
    if now["read_only"]:
        return {"decision": NO, "code": "read_only",
                "reason": "the volume is read-only"}
    if need <= now["available"]:
        return {"decision": YES, "code": "fits", "reason": "fits",
                "free_after": now["free"] - now["leased"] - need}
    for moment in sorted({x["expires_at"] for x in leases}):
        later = capacity(volume, volumes, states,
                         [x for x in leases if x["expires_at"] > moment])
        if need <= later["available"]:
            return {"decision": WAIT, "code": "leased",
                    "wait_until": moment,
                    "reason": "fits once active leases end" + (
                        "; leases on %s count here too, because it is not clear where they take their space"
                        % ", ".join(now["strays"]) if now["strays"] else "")}
    cleaned = capacity(volume, volumes, states, [], reclaimable)
    if reclaimable and need <= cleaned["available"]:
        return {"decision": WAIT, "code": "after_cleanup",
                "reason": "would fit after the clean-up `plan` proposes (%s on paper)"
                          % format_size(sum(reclaimable.values()))}
    return {"decision": NO, "code": "no_space",
            "reason": "needs %s, but only %s is left above the reserve of %s%s"
                      % (format_size(need),
                         format_size(max(0, now["available"])),
                         format_size(now["reserve"]),
                         "" if now["volume"] == volume["name"]
                         else " on %s, where it is stored" % now["volume"])}


def _reject(target, code, reason, suggestion=None, **extra):
    entry = {"name": target["name"], "role": target["role"],
             "code": code, "reason": reason, "suggestion": suggestion}
    entry.update(extra)
    return entry


def _policy(target, is_object, need, files, kind):
    """Return (rejection or None, pack_first)."""
    if kind in (target.get("rejects") or []):
        return _reject(target, "rejects_kind",
                       "the config rejects %s here" % kind), False
    accepts = target.get("accepts") or []
    if accepts and kind not in accepts:
        return _reject(target, "not_accepted",
                       "the config accepts only %s here"
                       % ", ".join(accepts)), False
    if kind in ACTIVE_KINDS and (is_object or target["role"] == "cold"):
        return _reject(target, "active_on_cold",
                       "active work does not belong on %s storage"
                       % ("object" if is_object else "cold")), False

    if files is None:
        small = kind in SMALL_FILE_KINDS
    else:
        small = files >= MANY_FILES and need / files < SMALL_FILE_BYTES
    filesystem = "" if is_object else (target.get("filesystem") or "").lower()
    fat = filesystem in FAT_FILESYSTEMS
    rate = target.get("small_files_s")
    slow = (not is_object and target["kind"] == "network"
            and (rate is None or rate < SLOW_SMALL_FILES))
    pack = small and (fat or slow or is_object)
    if pack and kind in ACTIVE_KINDS:
        where = "FAT or exFAT" if fat else "a slow network volume"
        return _reject(target, "small_files",
                       "many small files do not belong directly on " + where,
                       "use a disk image with a native filesystem there"), False
    if (fat and filesystem != "exfat" and (pack or files == 1)
            and need > FAT32_FILE_LIMIT):
        return _reject(target, "file_too_large",
                       "FAT cannot hold a single file of 4 GiB or more",
                       "split it into smaller parts"), False
    return None, pack


def estimate_seconds(target, need, files):
    """Copy time, or None if a rate that matters was never measured."""
    if not target.get("write_mib_s"):
        return None
    seconds = need / MIB / target["write_mib_s"]
    if files and files > 1:
        if target.get("small_files_s"):
            seconds += files / target["small_files_s"]
        elif files >= MANY_FILES:
            return None
    return round(seconds, 1)


def _cost(target, need):
    rate = target.get("cost_per_gib_month")
    if rate is None:
        return None
    month = need / GIB * rate
    cost = {"per_month": round(month, 4), "minimum": None, "read_back": None}
    if target.get("min_days"):
        cost["minimum"] = round(month * target["min_days"] / 30, 4)
    if target.get("egress_cost_per_gib") is not None:
        cost["read_back"] = round(need / GIB * target["egress_cost_per_gib"], 4)
    return cost


def _recommend(target, is_object, need, files, kind, pack, free_after):
    notes = []
    last_resort = target["role"] == _PREFERENCE[kind][-1]
    if last_resort:
        notes.append("last resort: %s volumes are meant for other work"
                     % target["role"])
    if pack:
        notes.append("pack into one file first, or stream the packed file "
                     "straight to the target")
    if not target.get("write_mib_s"):
        notes.append("no duration: the write speed was not measured")
    elif files is None and not pack and kind in SMALL_FILE_KINDS:
        notes.append("no file count given: the real duration is longer")
    if target["role"] == "cold":
        notes.append("never keep the only copy here")
    if kind in PRIVATE_KINDS and target.get("encrypted") is not True:
        notes.append("the target is not known to be encrypted: "
                     "encrypt before copying")
    if is_object:
        notes.append("declared facts only: reachability was not checked")
    elif not target.get("filesystem"):
        notes.append("the filesystem is not declared")
    return {
        "name": target["name"], "role": target["role"],
        "type": "object_storage" if is_object else "volume",
        "path": None if is_object else target["path"],
        "measured": not is_object,
        "last_resort": last_resort,
        "encrypted": target.get("encrypted"),
        "duration_s": estimate_seconds(target, need, 1 if pack else files),
        "free_after": free_after,
        "cost": _cost(target, need),
        "pack_first": pack,
        "notes": notes,
    }


def _rank(entry, kind):
    cost = entry["cost"]
    return (
        entry["last_resort"],
        kind in PRIVATE_KINDS and entry["encrypted"] is not True,
        _PREFERENCE[kind].index(entry["role"]),
        not entry["measured"],
        entry["duration_s"] is None, entry["duration_s"] or 0,
        cost["per_month"] if cost else 0,
        entry["name"],
    )


def reasons(advice):
    """Why the decision is not a yes, one text per volume that decided it."""
    decisive = {WAIT: ("leased", "after_cleanup"),
                UNKNOWN: ("unmounted", "unknown", "workplace")}.get(advice["decision"])
    if advice["decision"] == YES:
        return []
    found = ["%s: %s" % (r["name"], r["reason"]) for r in advice["rejected"]
             if decisive is None or r["code"] in decisive]
    return found or ["no volume that was measured takes this work"]


def _require_second_copy(targets, rejected, reach):
    """The only copy may go to a cold target only together with another one."""
    kept = []
    for entry in targets:
        others = [t["name"] for t in targets if t is not entry
                  and not reach.get(t["name"], set()) & reach.get(entry["name"], set())]
        if entry["role"] != "cold":
            kept.append(entry)
        elif others:
            entry["notes"].append("only copy: also keep one on %s" % others[0])
            kept.append(entry)
        else:
            rejected.append(_reject(
                entry, "only_copy",
                "this would be the only copy, on a single cold target",
                "keep a second copy somewhere else"))
    return kept


def advise(need, kind, environment, states, leases, files=None,
           only_copy=False, reclaimable=None, only=None):
    """Rank all targets for this work.

    `decision` is about volumes that were really measured. Object storage can
    be listed as a target, but it cannot turn the decision into a yes.
    """
    if kind not in WORK_KINDS:
        raise ValueError("unknown kind of work")
    volumes = environment.get("volumes") or []
    targets, rejected, decisions = [], [], set()
    candidates = [(v, False) for v in volumes]
    candidates += [(o, True) for o in environment.get("object_storage") or []]
    for target, is_object in candidates:
        if only is not None and target["name"] != only:
            continue
        rejection, pack = _policy(target, is_object, need, files, kind)
        if rejection:
            rejected.append(rejection)
            continue
        free_after = None
        if not is_object:
            result = fit(need, target, volumes, states, leases, reclaimable)
            if result["decision"] != YES:
                decisions.add(result["decision"])
                extra = ({"wait_until": result["wait_until"]}
                         if "wait_until" in result else {})
                rejected.append(_reject(target, result["code"],
                                        result["reason"], **extra))
                continue
            free_after = result["free_after"]
        targets.append(_recommend(target, is_object, need, files, kind, pack,
                                  free_after))
    targets.sort(key=lambda entry: _rank(entry, kind))
    if only_copy:
        pool = pools(volumes, states)
        targets = _require_second_copy(
            targets, rejected,
            {v["name"]: {pool[c["name"]] for c in _chain(v, volumes, pool)} for v in volumes})
    if any(t["measured"] for t in targets):
        decision = YES
    elif WAIT in decisions:
        decision = WAIT
    elif UNKNOWN in decisions or targets:
        decision = UNKNOWN
    else:
        decision = NO
    return {"decision": decision, "targets": targets, "rejected": rejected}


def no_workplace(reason):
    """The answer if nobody knows which volume the work would fill."""
    return {"decision": UNKNOWN, "targets": [], "rejected": [_reject(
        {"name": "workplace", "role": None}, "workplace", reason,
        "declare that volume, or name one with --volume")]}
