#!/usr/bin/env python3
"""A release ZIP may contain only the named files of the bundled images.
GPL-2.0-or-later.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def check(folder, stamped):
    data = bytes(range(256)) * 20
    sha = hashlib.sha256(data).hexdigest()
    entry = {"bytes": len(data), "sha256": sha}
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps({"roms": [dict(entry, family="test", rom="sample.rom")]}))
    index = json.dumps({"roms": {"sample.rom": entry}}).encode()
    root = "emu-web-trial/"
    prefix = "bundled-roms/test/"
    path = prefix + (sha[:16] + "-" if stamped else "") + "sample.rom"
    catalog = prefix + (hashlib.sha256(index).hexdigest()[:16] + "-" if stamped else "") + "index.json"
    archive = folder / "test.zip"
    with zipfile.ZipFile(archive, "w") as package:
        for name, payload in [(path, data), (catalog, index), ("ROMS-NOTICE.txt", "Example"),
                              ("BUNDLED-ROMS.txt", f"{sha}  {path}\n"), ("index.html", "")]:
            package.writestr(root + name, payload)
        if stamped:
            package.writestr(root + "SHA256SUMS", "")

    def scan():
        run = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("scan-roms.py")),
                              str(archive), "--expect-bundled", str(manifest)], stdout=subprocess.PIPE)
        return run.returncode, json.loads(run.stdout)

    code, result = scan()
    assert code == 0 and result["clean"], result
    with zipfile.ZipFile(archive, "a") as package:
        package.writestr(root + prefix + "extra.txt", "surprise")
        package.writestr(root + "extra.txt", data)
    code, result = scan()
    assert code and not result["clean"]
    assert result["bundled_errors"] == ["unexpected file in bundled-roms/: " + prefix + "extra.txt"], result
    assert [hit["file"] for hit in result["content_hits"]] == [root + "extra.txt"], result
    print("PASS scanner accepts the listed ROM, rejects an extra file and a disguised copy, stamped", stamped)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        for stamped in (True, False):
            check(Path(folder), stamped)
