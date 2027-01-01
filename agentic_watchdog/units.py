"""Sizes and durations as people type and read them. Size units are binary."""
from __future__ import annotations

import math
import re

GIB = 1024 ** 3
MIB = 1024 ** 2


def parse_size(text):
    """`5G`, `5GiB`, `1.5T`, `800M` or `42B`. A bare number could mean anything."""
    match = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(?:([KMGT])(?:i?B)?|B)\s*$",
                     str(text), re.IGNORECASE)
    if not match:
        raise ValueError("size needs a unit, such as 800M, 5G or 1.5T")
    power = " KMGT".index((match.group(2) or " ").upper())
    size = int(float(match.group(1)) * 1024 ** power)
    if size <= 0:
        raise ValueError("size must be above 0")
    return size


def parse_duration(text):
    """`90s`, `30m`, `2h` or `1d`, in seconds."""
    match = re.match(r"^\s*(\d+)\s*([smhd])\s*$", str(text), re.IGNORECASE)
    if not match or int(match.group(1)) == 0:
        raise ValueError("duration must look like 30m, 2h or 1d")
    unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2).lower()]
    return int(match.group(1)) * unit


def format_size(size):
    if size is None:
        return "unknown"
    sign, size = ("-" if size < 0 else ""), abs(float(size))
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            break
        size /= 1024
    else:
        unit = "TiB"
    return "%s%.*f %s" % (sign, 0 if unit == "B" else 1, size, unit)


def format_duration(seconds):
    if seconds is None:
        return "unknown"
    if seconds < 60:
        return "%d s" % math.ceil(seconds)
    if seconds < 5400:
        return "%d min" % round(seconds / 60)
    if seconds < 172800:
        return "%.1f h" % (seconds / 3600)
    return "%.1f days" % (seconds / 86400)
