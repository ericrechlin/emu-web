"""The date and time of each packaged file's own last change, and ZIPs that carry them.

A tracked file has the time of the commit that last changed it, a generated file the
newest time among its sources; imported faceplate files keep the time of their change
at the source (ASSET-NOTES.txt). GPL-2.0-or-later."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from time import gmtime
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROMS = "tools/bundled-roms.json"


def git(*args):
    return subprocess.check_output(["git", *args])


def last_change(path):
    return int(git("--literal-pathspecs", "log", "-1", "--format=%ct", "HEAD", "--", str(path)))


class ReleaseTimes:
    """Run in the repository's top folder."""

    def __init__(self):
        if git("rev-parse", "--is-shallow-repository").strip() == b"true":
            raise ValueError("File times need the full Git history")
        self.paths = [Path(p.decode()) for p in git("ls-files", "-z").split(b"\0") if p]
        self.executables = {row.split(b"\t", 1)[1].decode() for row in git("ls-files", "-sz").split(b"\0")
                            if row.startswith(b"100755 ")}
        self.head = int(git("show", "-s", "--format=%ct", "HEAD"))
        # Asked for file by file: a list of all commits also names changes on a side
        # branch that its merge did not keep.
        with ThreadPoolExecutor(4) as pool:
            self.dates = dict(zip(map(str, self.paths), pool.map(last_change, self.paths)))
        for notes in Path("web/calculators").glob("*/ASSET-NOTES.txt"):
            for line in notes.read_text().splitlines()[4:]:
                digest, timestamp, filename = line.split("  ", 2)
                path = notes.parent / filename
                if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                    self.dates[str(path)] = int(datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp())
        self._roms()

    def _roms(self):
        """Not in the repository: the manifest says since when each has its content, and each
        index has the time of its newest ROM."""
        self.roms = sorted(p for p in Path("web/bundled-roms").rglob("*") if p.is_file())
        since = {(rom["family"], rom["rom"]): int(datetime.fromisoformat(rom["since"].replace("Z", "+00:00")).timestamp())
                 for rom in json.loads(Path(ROMS).read_text(encoding="utf-8"))["roms"]}
        for family in sorted({p.parent for p in self.roms}):
            index = family / "index.json"
            entries = json.loads(index.read_text())["roms"]
            for name in entries:
                self.dates[str(family / name)] = since[family.name, name]
            self.dates[str(index)] = self.newest(family / name for name in entries)

    def date(self, path):
        return self.dates[str(path)]

    def newest(self, paths):
        return max(self.date(path) for path in paths)

    def engine(self, family):
        """What build/FAMILY is compiled from."""
        return [p for p in self.paths if p.parts[0] == "shim" or p == Path("Makefile")
                or p.parts[:2] in [("targets", family), ("third_party", family + "plus")]
                or (p.parts[:2] == ("third_party", family + "android") and "cpp" in p.parts)]


def write_zip(output, members):
    """members: (name, path, time, executable). DOS times have no zone and count in twos,
    so each entry also has the exact time in UTC, which unzip programs convert."""
    with ZipFile(output, "w") as archive:
        for name, path, timestamp, executable in sorted(members):
            info = ZipInfo(name, gmtime(timestamp)[:6])
            info.create_system = 3
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            info.extra = struct.pack("<HHBi", 0x5455, 5, 1, timestamp)
            archive.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
