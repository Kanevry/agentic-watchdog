"""Comparing paths, and the patterns for folders that must never be entered."""
import fnmatch
import os
import re
import unicodedata

MAC_DATA_VOLUME = "/system/volumes/data"  # macOS shows the same files here and under /


def canonical(path):
    """One spelling per place. Ignores case and accent form, as many file systems do; elsewhere that only protects more."""
    if not path.isascii():
        path = unicodedata.normalize("NFC", path)
    path = path.casefold().rstrip("/")
    return path[len(MAC_DATA_VOLUME):] if is_under(path, MAC_DATA_VOLUME) else path


def is_under(path, parent):
    """True if path is parent or lies below it. Both canonical."""
    return (path + "/").startswith(parent + "/")


class NeverEnter:
    """Matches the never_enter patterns against a path.

    "private*"        any file or folder with such a name
    "work/secret"     a "secret" directly inside a folder "work", anywhere
    "~/Documents/*"   a full path; "*" never crosses a "/"
    """

    def __init__(self, patterns):
        names, self._longer = [], []
        for pattern in patterns:
            full = pattern.startswith(("/", "~/"))
            variants = {os.path.expanduser(pattern)}
            if full:  # /tmp/x is really /private/tmp/x on macOS
                variants |= {_resolve_fixed_part(v) for v in variants}
            for v in variants:
                parts = canonical(v).split("/")
                if full or len(parts) > 1:
                    self._longer.append((full, [re.compile(fnmatch.translate(p)) for p in parts]))
                else:
                    names.append(re.compile(fnmatch.translate(parts[0])))
        self._names = names

    def __call__(self, path):
        """True if exactly this file or folder must not be entered."""
        parts = canonical(path).split("/")
        if any(n.match(parts[-1]) for n in self._names):
            return True
        return any((len(parts) == len(want) if full else len(parts) > len(want))
                   and all(w.match(p) for w, p in zip(reversed(want), reversed(parts))) for full, want in self._longer)

    def covers(self, path):
        """True if this path or any folder above it must not be entered."""
        return any(self(path[:i]) for i in range(2, len(path) + 1) if i == len(path) or path[i] == "/")


def _resolve_fixed_part(pattern):
    """Resolve symlinks in the folders in front of the last or first variable part."""
    parts = pattern.split("/")
    fixed = next((i for i, p in enumerate(parts) if re.search(r"[*?\[]", p)), len(parts) - 1)
    return os.path.join(os.path.realpath("/".join(parts[:fixed]) or "/"), *parts[fixed:])
