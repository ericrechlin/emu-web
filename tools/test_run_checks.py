#!/usr/bin/env python3
"""Selection and cleanup in the check runner. GPL-2.0-or-later."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import run_checks


class Runner(unittest.TestCase):
    def invoke(self, *args):
        with patch.object(sys, "argv", ["run_checks.py", *args]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return run_checks.main()

    def test_only_rejects_unknown_and_wrong_tier_even_with_a_valid_check(self):
        for name in ("bogus-check", "sidepane"):
            with self.subTest(name=name):
                self.assertEqual(self.invoke("--dry-run", "--only", "node-unit", name), 2)
        self.assertEqual(self.invoke("--tier", "browser", "--dry-run", "--only", "sidepane"), 0)

    def test_both_servers_reaped_if_second_fails_to_start(self):
        release, browser = Mock(), Mock()
        with tempfile.TemporaryDirectory() as tmp, patch.object(run_checks, "ROOT", Path(tmp)), \
                patch.object(run_checks.urllib.request, "urlopen", side_effect=OSError), \
                patch.object(run_checks.subprocess, "Popen", side_effect=[release, browser]), \
                patch.object(run_checks, "wait_for", side_effect=[True, False]):
            (Path(tmp) / "web/bundled-roms").mkdir(parents=True)
            for name in ("serve.py", "index.html"):
                (Path(tmp) / name).touch()
            self.assertEqual(self.invoke("--tier", "all", "--package", tmp,
                                         "--only", "ports", "sidepane"), 2)
        for server in (browser, release):
            server.terminate.assert_called_once_with()
            server.wait.assert_called_once_with()

    def test_a_failed_check_shows_its_output_and_a_hung_one_is_killed(self):
        code, output = run_checks.run_limited(
            [sys.executable, "-u", "-c", "import time; print('started'); time.sleep(60)"], 2)
        self.assertEqual(code, 124)
        self.assertIn("started", output)
        self.assertIn("TIMEOUT", output)
        out = io.StringIO()
        with patch.object(sys, "argv", ["run_checks.py", "--only", "node-unit"]), \
                patch.object(run_checks, "run_limited", return_value=(1, "first line\nlast line")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(run_checks.main(), 1)
        self.assertIn("node-unit| first line", out.getvalue())

    def outcome(self, results, *args):
        """(exit status, output) of a run whose checks end as `results` says: name -> (code, output)."""
        def ended(argv, limit, **options):
            return next(result for name, result in results.items() if argv == commands[name])
        commands = {name: argv for name, _, argv in run_checks.CHECKS}
        out = io.StringIO()
        with patch.object(sys, "argv", ["run_checks.py", "--only", *results, *args]), \
                patch.object(run_checks, "run_limited", side_effect=ended), contextlib.redirect_stdout(out):
            return run_checks.main(), out.getvalue()

    def test_a_skipped_check_does_not_pass(self):
        skipped = (run_checks.SKIPPED, "PASS one\nSKIPPED two: no Apache here\nSKIPPED three: no file\nthe end")
        code, out = self.outcome({"apache-headers": skipped, "node-unit": (0, "ok")})
        self.assertEqual(code, run_checks.SKIPPED)
        self.assertIn("1 passed, 0 failed, 1 skipped", out)
        self.assertIn("not tested: apache-headers: two: no Apache here", out)
        self.assertIn("not tested: apache-headers: three: no file", out)
        self.assertTrue(out.endswith("NOT COMPLETE: apache-headers\n"), out)

    def test_a_failure_counts_more_than_a_skip(self):
        code, out = self.outcome({"apache-headers": (run_checks.SKIPPED, ""), "node-unit": (1, "SKIPPED x: y\nbroken")})
        self.assertEqual(code, 1)
        self.assertIn("0 passed, 1 failed, 1 skipped", out)
        self.assertIn("apache-headers: no reason given", out)
        self.assertIn("NOT COMPLETE: apache-headers\n", out)

    def test_a_skip_can_be_allowed_by_name_and_stays_in_the_list(self):
        skip = (run_checks.SKIPPED, "SKIPPED all: why")
        code, out = self.outcome({"apache-headers": skip}, "--allow-skip", "apache-headers")
        self.assertEqual(code, 0)
        self.assertIn("not tested (allowed): apache-headers: all: why", out)
        self.assertTrue(out.endswith("PASSED, allowed to skip: apache-headers (all: why)\n"), out)
        self.assertEqual(self.outcome({"apache-headers": skip, "node-unit": skip}, "--allow-skip", "node-unit")[0],
                         run_checks.SKIPPED)
        self.assertEqual(self.outcome({"apache-headers": (1, "")}, "--allow-skip", "apache-headers")[0], 1)
        self.assertEqual(self.invoke("--dry-run", "--allow-skip", "apache"), 2)

    def test_a_framework_that_skips_on_its_own_is_noticed(self):
        for line in ("OK (skipped=1)", "# skipped 2", "\u2139 skipped 1"):
            self.assertEqual(self.outcome({"node-unit": (0, line)})[0], run_checks.SKIPPED, line)
        for line in ("OK", "# skipped 0", "\u2139 skipped 0", "PASS a session skipped 1 save", "OK (failures=0)"):
            self.assertEqual(self.outcome({"node-unit": (0, line)})[0], 0, line)

    def test_a_skip_is_noticed_although_the_check_ends_with_0(self):
        code, out = self.outcome({"node-unit": (0, "PASS one\nSKIPPED two: no file\nOK (skipped=1)")})
        self.assertEqual(code, run_checks.SKIPPED)
        self.assertIn("not tested: node-unit: two: no file", out)
        self.assertIn("not tested: node-unit: OK (skipped=1)", out)

    def test_all_is_not_complete_without_the_packages(self):
        out = io.StringIO()
        checks = [check for check in run_checks.CHECKS if check[0] == "node-unit"]
        with patch.object(sys, "argv", ["run_checks.py", "--tier", "all"]), patch.object(run_checks, "CHECKS", checks), \
                patch.object(run_checks, "run_limited", return_value=(0, "ok")), contextlib.redirect_stdout(out):
            self.assertEqual(run_checks.main(), run_checks.SKIPPED)
        self.assertTrue(out.getvalue().endswith("NOT COMPLETE: release tier, lite tier\n"), out.getvalue())

    def test_the_game_files_reach_their_checks(self):
        out = io.StringIO()
        with patch.object(sys, "argv", ["run_checks.py", "--tier", "browser", "--dry-run", "--life-dir", "/games/life",
                                        "--reversi", "/games/reversi.b71"]), contextlib.redirect_stdout(out):
            self.assertEqual(run_checks.main(), 0)
        lines = {line.split()[1]: line for line in out.getvalue().splitlines()}
        self.assertIn("--life-dir /games/life --reversi /games/reversi.b71", lines["tools/test_emu71_bigscreen.py"])
        self.assertIn("--life-dir /games/life", lines["tools/test_emu71_main_ram.py"])

    def test_every_test_file_is_started_or_listed(self):
        started = {Path(arg).name for _, _, argv in run_checks.CHECKS for arg in argv}
        known = started | {name for names in run_checks.MANUAL for name in names.split(" / ")}
        files = {path.name for folder in ("tools", "lite") for path in (run_checks.ROOT / folder).glob("test_*")
                 if path.suffix in (".py", ".cjs", ".mjs", ".js", ".c", ".sh")}
        missing = {name for name in files if run_checks.HELPERS.get(name, name) not in known}
        self.assertEqual(missing, set(), "in no tier and not under \"Run by hand\" of run_checks.py")
        self.assertEqual({name for name in known if name.startswith("test_")} - files, set(), "listed, but not there")


if __name__ == "__main__":
    unittest.main()
