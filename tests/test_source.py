"""This version deletes, moves and ends nothing. This test reads the source and fails on every call that could."""
import ast
import glob
import os
import re
import unittest

PACKAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agentic_watchdog")

# The explicit exceptions. Keys are paths inside the package.
REPLACE_OWN_STATE = {"leases.py"}                   # atomic replace of our own lease file
SUBPROCESS = {"environment.py", "checks.py"}        # mount probe, and the runner for the configured check commands
WRITES = {"journal.py", "leases.py"}                # open files for writing, all in our own state folder
# Ends only the child this process has just started: a hanging probe, or the session of a check that ran out of time.
END_OWN_CHILD = {"environment.py": {"kill"}, "checks.py": {"killpg"}}
OPEN_DESCRIPTOR = {"journal.py", "leases.py"}       # the same state files, with private access rights
COMMANDS = (["/sbin/mount"], ["/usr/sbin/diskutil", "info", "-plist"], ["/usr/bin/hdiutil", "info", "-plist"])  # all only read

FORBIDDEN = {"O_TRUNC", "unlink", "remove", "removedirs", "rmdir", "rmtree", "truncate", "ftruncate", "rename", "renames", "move",
             "system", "popen", "fork", "forkpty", "kill", "killpg", "terminate", "send_signal", "pathlib", "ctypes", "eval", "exec",
             "__import__", "getattr", "setattr", "delattr"}
FORBIDDEN_START = ("spawn", "posix_spawn", "execv", "execl")
WORDS = re.compile(r"\b(unlink|rmtree|rmdir|rm|mv|dd|pkill|killall|trash)\b|-delete\b")
SHUTIL_ALLOWED = {"disk_usage", "which"}


def findings(source, name="x.py"):
    """Everything in this source that is not allowed in the file called name."""
    out = []
    for node in ast.walk(ast.parse(source)):
        names = []
        if isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
            base = node.value.id if isinstance(node.value, ast.Name) else None
            if base == "os" and node.attr == "replace" and name not in REPLACE_OWN_STATE:
                out.append("os.replace")
            if base == "os" and node.attr == "open" and name not in OPEN_DESCRIPTOR:
                out.append("os.open")
            if base == "shutil" and node.attr not in SHUTIL_ALLOWED:
                out.append("shutil." + node.attr)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            module = (node.module or "") if isinstance(node, ast.ImportFrom) else ""
            names = module.split(".") + [part for a in node.names for part in a.name.split(".")]
            if module in ("os", "shutil", "subprocess") or any(a.asname and a.name in ("os", "shutil", "subprocess") for a in node.names):
                out.append("import that hides where a call comes from")
            if "subprocess" in names and name not in SUBPROCESS:
                out.append("subprocess")
            if "importlib" in names:
                out.append("importlib")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            out += WORDS.findall(node.value)
            if "\n" in node.value and "import " in node.value:
                try:
                    out += findings(node.value, name)  # a program for a child process
                except SyntaxError:
                    pass  # plain text
        elif isinstance(node, ast.List) and node.elts and isinstance(node.elts[0], ast.Constant):
            words = [x.value for x in node.elts if isinstance(x, ast.Constant)]
            if str(words[0]).startswith("/") and words not in COMMANDS:
                out.append("unknown command " + words[0])
        elif isinstance(node, (ast.Assign, ast.keyword)) and isinstance(node.value, ast.Name) and node.value.id == "open":
            out.append("open under another name")
        elif isinstance(node, ast.Call):
            out += _call(node, name)
        names = [n for n in names if n not in END_OWN_CHILD.get(name, ())]
        out += [n for n in names if n in FORBIDDEN or n.startswith(FORBIDDEN_START)]
    return out


def _call(node, name):
    if any(k.arg == "shell" and not (isinstance(k.value, ast.Constant) and k.value.value is False) for k in node.keywords):
        return ["a shell"]
    if isinstance(node.func, ast.Name) and node.func.id == "open" and name not in WRITES:
        mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
        if mode is not None and not (isinstance(mode, ast.Constant) and mode.value in ("r", "rb")):
            return ["open for writing"]
    return []


class Source(unittest.TestCase):
    def test_nothing_deletes_moves_or_ends(self):
        files = glob.glob(os.path.join(PACKAGE, "**", "*.py"), recursive=True)
        self.assertGreater(len(files), 8)
        for path in files:
            name = os.path.relpath(path, PACKAGE)
            with self.subTest(name=name), open(path, encoding="utf-8") as f:
                self.assertEqual(findings(f.read(), name), [])

    def test_the_check_really_fires(self):
        for bad in ("import os\nos.unlink('x')", "from os import remove as r", "from os import replace", "import os as o", "import shutil\nshutil.move(a, b)",
                    "x = ['rm', '-rf', 'y']", "p.rmdir()", "import subprocess", "import os\nos.execv('a', [])", "import os\nos.kill(1, 9)",
                    "import os\nos.replace(a, b)", "f(shell=True)", "open('x', 'w')", "open('x', mode=m)", "getattr(os, 'x')",
                    "import importlib", "f(['/usr/bin/find', 'x', '-delete'])", "f(['/bin/mv', a, b])", "f(['/usr/bin/other'])",
                    "f(['/usr/sbin/diskutil', 'eraseDisk', x])", "P = 'import os\\nos.remove(1)'", "import os\nos.open(a, os.O_TRUNC)",
                    "import os\nos.open(a, 1)", "o = open\no('x', 'w')"):
            with self.subTest(bad=bad):
                self.assertTrue(findings(bad))

    def test_reading_is_allowed(self):
        for good in ("import shutil\nshutil.disk_usage('x')", "open('x', 'rb')", "'a'.replace('a', 'b')", "import os\nos.statvfs('x')"):
            with self.subTest(good=good):
                self.assertEqual(findings(good), [])


if __name__ == "__main__":
    unittest.main()
