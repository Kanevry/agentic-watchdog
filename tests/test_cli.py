import contextlib
import io
import json
import os
import unittest
from unittest import mock

from agentic_watchdog import cli, commands, output, space
from agentic_watchdog.journal import Journal
from tests.helpers import GIB, HOUR, NOW, TempCase, measurement


class Cli(TempCase):
    def json(self, *args, **more):
        code, out, err = self.cli(*args, "--json", **more)
        answer = json.loads(out)
        self.assertEqual(set(answer), {"schema_version", "command", "ok", "data", "warnings"})
        self.assertEqual(answer["schema_version"], 1)
        return code, answer

    def status(self, free_gib, *args):
        with mock.patch.object(space, "free", lambda volume: int(free_gib * GIB)):
            return self.cli("status", "--config", self.config_file(self.raw()), *args)

    def test_exit_codes_are_fixed(self):
        self.assertEqual((output.OK, output.USAGE, output.NOT_MEASURABLE, output.WAIT, output.NO), (0, 2, 3, 10, 11))

    def test_usage_errors_are_code_2_also_as_json(self):
        for args in ((), ("nonsense",), ("status", "--nonsense")):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args)[0], 2)
                code, answer = self.json(*args)
                self.assertEqual((code, answer["ok"]), (2, False))
                self.assertIn("usage", answer["data"]["error"])

    def test_readme_names_every_command(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md"), encoding="utf-8") as f:
            readme = f.read()
        for module in commands.MODULES:
            name = module.__name__.rpartition(".")[2].replace("_", "-")
            with self.subTest(name=name):
                self.assertIn("`%s`" % name, readme)
                with self.assertRaises(SystemExit) as done, mock.patch("sys.stdout"):
                    cli.main([name, "--help"])
                self.assertEqual(done.exception.code, 0)

    def test_version(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit) as done, contextlib.redirect_stdout(out):
            cli.main(["--version"])
        self.assertEqual((done.exception.code, out.getvalue()), (0, "agentic-watchdog 0.1.0\n"))

    def test_config_error_is_code_2(self):
        code, answer = self.json("status", "--config", self.path("nope.json"))
        self.assertEqual((code, answer["command"]), (2, "status"))
        self.assertIn("No configuration", answer["data"]["error"])

    def test_check_config(self):
        code, answer = self.json("check-config", "--config", self.config_file(self.raw()))
        self.assertEqual((code, answer["data"]), (0, {"machine": "test", "classes": 1}))
        code, out, err = self.cli("check-config", "--config", self.config_file(self.raw(keep_lists=[])))
        self.assertEqual(code, 0)
        self.assertIn("No keep list", err)

    def test_status_on_the_real_volume_of_the_temp_folder(self):
        code, answer = self.json("status", "--config", self.config_file(self.raw()))
        self.assertEqual(code, 0)
        self.assertIsInstance(answer["data"]["free_bytes"], int)
        self.assertEqual(answer["data"]["forecast"]["trend"], "not measurable")

    def test_status_text_names_stage_and_forecast(self):
        journal = Journal(self.path("state"))
        journal.append(measurement(NOW - 8 * HOUR, 38))
        journal.append(measurement(NOW, 30))
        code, out, _ = self.status(14)
        self.assertEqual(code, 0)
        self.assertIn("14.0 GiB free", out)
        self.assertIn("start no heavy work", out)
        self.assertIn("below 20 GiB in about 10 hours", out)

    def test_volume_that_cannot_be_asked_is_code_3(self):
        code, answer = self.json("status", "--config", self.config_file(self.raw(volume=self.path("gone"))))
        self.assertEqual((code, answer["ok"]), (3, False))


class Output(TempCase):
    def test_human_warnings_go_to_stderr(self):
        with mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            self.assertEqual(output.emit("x", {}, as_json=False, warnings=("careful",), text="hello", code=10), 10)
        self.assertIn("hello", str(out.mock_calls))
        self.assertNotIn("careful", str(out.mock_calls))
        self.assertIn("careful", str(err.mock_calls))


if __name__ == "__main__":
    unittest.main()
