#!/usr/bin/env python3
"""After make all, check header invalidation without modifying the sources."""
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class IncrementalBuild(unittest.TestCase):
    def plan(self, *args):
        return subprocess.check_output(
            ["make", "-j" + os.environ.get("HPSLOT_J", "1"), "-n", *args, "emu71", "emu71-coop"],
            cwd=ROOT, text=True)

    def test_emu71_headers(self):
        self.assertNotIn("-o build/emu71/", self.plan(), "run make all first")
        for header in ("targets/emu71/emu-web-loadprog.h", "targets/emu71/emu-web-hpildisk.h",
                       "third_party/emu71plus/core/ilper/Ildrive.h"):
            with self.subTest(header=header):
                plan = self.plan("-W", header)
                for suffix in ("", "-coop"):
                    self.assertIn("-o build/emu71/emu71" + suffix + ".js", plan)
                if header.endswith("Ildrive.h"):
                    for variant in ("mt", "coop"):
                        self.assertIn(f"-o build/emu71/{variant}/third_party/emu71plus/core/ilper/Ildrive.o", plan)


if __name__ == "__main__":
    unittest.main()
