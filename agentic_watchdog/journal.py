"""Our own journal: one JSON line per entry, only ever appended. Holds class names and sums, never paths."""
import fcntl
import json
import os


def _complete(e):
    """True if the entry has what the readers need. An incomplete one counts as unreadable."""
    if not isinstance(e, dict) or not isinstance(e.get("t"), (int, float)):
        return False
    if e.get("type") == "measurement":
        return ({"run", "partial", "free", "swap"} <= set(e) and isinstance(e.get("classes"), dict)
                and all(isinstance(m, dict) and "bytes" in m and (m["bytes"] is None or {"unreadable", "fingerprint"} <= set(m))
                        for m in e["classes"].values()))
    if e.get("type") == "action":
        return "class" in e and isinstance(e.get("gain"), (int, float))
    return "type" in e


class Journal:
    def __init__(self, folder):
        self.folder = os.path.abspath(os.path.expanduser(folder))
        self.path = os.path.join(self.folder, "journal.jsonl")

    def append(self, entry):
        line = (json.dumps(entry, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        with open(self.path, "ab+", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            fcntl.flock(f, fcntl.LOCK_EX)  # falls with the file
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":  # a line cut off by a crash
                    line = b"\n" + line
            f.write(line)

    def read(self):
        """(entries sorted by time, number of unreadable lines)"""
        good, broken = [], 0
        try:
            f = open(self.path, "rb")
        except FileNotFoundError:
            return [], 0
        with f:
            for line in f:
                try:
                    e = json.loads(line.decode("utf-8"))
                    if not _complete(e):
                        raise ValueError
                    good.append(e)
                except ValueError:
                    broken += 1
        return sorted(good, key=lambda e: e["t"]), broken
