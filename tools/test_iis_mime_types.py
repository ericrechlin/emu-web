#!/usr/bin/env python3
"""IIS serves a file only when its extension has a MIME type: every kind of file the page
fetches must be one IIS knows by itself or one the release web.config adds. GPL-2.0-or-later."""
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Of the extensions the site uses, those in the default static content list of IIS.
IIS_KNOWS = {".bin", ".bmp", ".css", ".htm", ".html", ".ico", ".js", ".png", ".ttf", ".txt"}


class WebConfig(unittest.TestCase):
    def test_every_served_extension_has_a_mime_type(self):
        config = (ROOT / "release/web.config").read_text(encoding="utf-8")
        mapped = {ext.lower() for ext in re.findall(r'<mimeMap fileExtension="([^"]+)"', config)}
        served = subprocess.run(["git", "ls-files", "web"], cwd=ROOT, capture_output=True, text=True,
                                check=True).stdout.split("\n")
        served += [rom["rom"] for rom in json.loads((ROOT / "tools/bundled-roms.json").read_text())["roms"]]
        served += ["build/emu48/emu48.js", "build/emu48/emu48.wasm", "bundled-roms/emu48/index.json"]
        extensions = {Path(name).suffix.lower() for name in served if name}
        self.assertEqual(sorted(extensions - IIS_KNOWS - mapped), [],
                         "IIS answers 404.3 for these: add a mimeMap to release/web.config")


if __name__ == "__main__":
    unittest.main()
