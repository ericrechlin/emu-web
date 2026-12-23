#!/usr/bin/env python3
"""Check the release .htaccess on Apache 2 on Debian/Ubuntu without mod_headers."""
import http.client
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from run_checks import SKIPPED
from test_hosting import ROOT, free_port, wait_port


class ReleaseHosting(unittest.TestCase):
    def test_entry_without_mod_headers(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text("entry")
            modules = Path("/usr/lib/apache2/modules")
            config = root / "apache.conf"
            config.write_text("\n".join([
                f'ServerRoot "{root}"', f"Listen 127.0.0.1:{port}", "ServerName localhost",
                "PidFile apache.pid", "ErrorLog errors.log",
                *(f'LoadModule {mod}_module "{modules}/mod_{mod}.so"'
                  for mod in ("mpm_event", "authz_core", "mime", "dir")),
                "TypesConfig /etc/mime.types", "DirectoryIndex index.html",
                f'DocumentRoot "{root}"', f'<Directory "{root}">',
                "AllowOverride FileInfo", "Require all granted", "</Directory>", ""]))
            proc = subprocess.Popen(["apache2", "-f", str(config), "-DFOREGROUND"])
            try:
                self.assertTrue(wait_port("127.0.0.1", port), "test Apache did not start")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("GET", "/")
                    control = conn.getresponse()
                    self.assertEqual((control.status, control.read()), (200, b"entry"))
                    shutil.copy(ROOT / "release/.htaccess", root / ".htaccess")
                    conn.request("GET", "/")
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200,
                                     f"entry page returned {response.status} {response.reason}")
                finally:
                    conn.close()
            finally:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    if not (shutil.which("apache2") and Path("/usr/lib/apache2/modules").is_dir()):
        print("SKIPPED the release .htaccess on Apache: no Apache 2 of Debian/Ubuntu here")
        sys.exit(SKIPPED)
    unittest.main()
