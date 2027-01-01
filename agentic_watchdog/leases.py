"""Space reservations, so two agents do not both count on the last gigabytes.

A lease is a promise between cooperating processes, not an access control: the
owner is whatever name the caller gives. It holds no disk space. While the
owner is already writing, its files and its lease both count, so the answer is
on the careful side until the lease is released.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import secrets
import time

MAX_TTL = 7 * 86400
KEEP_EXPIRED = 86400
LOCK_TIMEOUT = 60.0  # a holder may wait some seconds for a silent volume
_FIELDS = {"id": str, "owner": str, "purpose": str, "volume": str,
           "size": int, "created_at": (int, float), "expires_at": (int, float)}


class LeaseError(Exception):
    """The lease state cannot be read or changed."""


class LeaseDenied(LeaseError):
    """The lease does not exist or belongs to another owner."""


def check_request(owner, purpose, size, ttl):
    """Raise ValueError if a lease with these values would make no sense."""
    for label, value in (("owner", owner), ("purpose", purpose)):
        if not value or not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("%s must be a non-empty line of text" % label)
    if size <= 0:
        raise ValueError("size must be above 0")
    if not 0 < ttl <= MAX_TTL:
        raise ValueError("ttl must be between 1s and 7d")


def _well_formed(lease):
    return isinstance(lease, dict) and all(
        isinstance(lease.get(key), kind) for key, kind in _FIELDS.items()
    ) and lease["size"] > 0 and math.isfinite(lease["expires_at"])


class LeaseStore:
    def __init__(self, directory, clock=time.time, lock_timeout=LOCK_TIMEOUT):
        self.directory = directory
        self.path = os.path.join(self.directory, "leases.json")
        self._clock = clock
        self._lock_timeout = lock_timeout

    def snapshot(self):
        """Return (active, expired). Needs no lock: the file is replaced whole."""
        return self._split(self._read())

    def reserve(self, owner, purpose, size, ttl, choose):
        """Reserve `size` bytes on the volume that `choose(active)` returns.

        `choose` runs while the lock is held, so the free space it reads and
        the leases it sees belong together. If it returns None, nothing is
        written and None is returned.
        """
        check_request(owner, purpose, size, ttl)
        with self._locked():
            active, expired = self._split(self._read())
            volume = choose(active)
            if volume is None:
                return None
            now = self._clock()
            lease = {"id": secrets.token_hex(6), "owner": owner,
                     "purpose": purpose, "volume": volume, "size": int(size),
                     "created_at": now, "expires_at": now + ttl}
            self._write(active + self._recent(expired) + [lease])
            return lease

    def release(self, lease_id, owner):
        with self._locked():
            leases = self._read()
            found = [x for x in leases if x["id"] == lease_id]
            if not found:
                raise LeaseDenied("no lease with this id")
            if found[0]["owner"] != owner:
                raise LeaseDenied("this lease belongs to another owner")
            active, expired = self._split(
                [x for x in leases if x["id"] != lease_id])
            self._write(active + self._recent(expired))
            return found[0]

    def _split(self, leases):
        now = self._clock()
        return ([x for x in leases if x["expires_at"] > now],
                [x for x in leases if x["expires_at"] <= now])

    def _recent(self, expired):
        limit = self._clock() - KEEP_EXPIRED
        return [x for x in expired if x["expires_at"] > limit]

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            raise LeaseError("cannot read the lease file") from error
        # A damaged file must not look like "no reservations".
        leases = data.get("leases") if isinstance(data, dict) else None
        if (not isinstance(leases, list) or data.get("version") != 1
                or not all(_well_formed(x) for x in leases)):
            raise LeaseError("the lease file is damaged")
        return leases

    def _write(self, leases):
        # One fixed name is enough, because only the lock holder writes.
        temporary = self.path + ".new"
        try:
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "leases": leases}, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except OSError as error:
            raise LeaseError("cannot write the lease file") from error

    @contextlib.contextmanager
    def _locked(self):
        try:
            os.makedirs(self.directory, mode=0o700, exist_ok=True)
            descriptor = os.open(os.path.join(self.directory, "leases.lock"),
                                 os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as error:
            raise LeaseError("cannot use the state folder") from error
        try:
            deadline = time.monotonic() + self._lock_timeout
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise LeaseError("another process holds the lease lock")
                    time.sleep(0.02)
            yield
        finally:
            os.close(descriptor)
