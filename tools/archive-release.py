#!/usr/bin/env python3
"""Archive the static site and corresponding source, each file with the time of its last change."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_notices import notices  # noqa: E402
from release_times import ROMS, ReleaseTimes, write_zip  # noqa: E402

NOTICES = "tools/artifact_notices.py"


def site_time(times, rel):
    """The time of a file of the site, by its path there."""
    rel = rel.with_name(re.sub(r"^[0-9a-f]{16}-", "", rel.name))
    if rel.parts[0] == "build":
        return times.newest(times.engine(rel.parts[1]))
    if rel.parts[0] == "bundled-roms":
        return times.date(Path("web") / rel)
    if rel.parts[0] == "LICENSES":
        return license_time(times, rel.name)
    if rel.name in {"index.html", "BUILD-INFO.txt", "SHA256SUMS"}:
        return times.head   # all three depend on the commit
    if rel.name == "BUNDLED-ROMS.txt":
        return times.newest([ROMS, "tools/package-release.sh", "tools/stamp-release.py"])
    if rel.name == "app.webmanifest":
        return times.newest(["tools/stamp-release.py", "web/app.webmanifest",
                             "web/icon-192.png", "web/icon-512.png", "web/icon-maskable.png"])
    if rel.name == "ROM-MANIFEST.txt":
        patches = [p for p in times.paths if p.parts[:2] == ("web", "calculators") and
                   (p.suffix.lower() in {".gpatch", ".pat"} or p.name.lower().startswith("patch."))]
        return times.newest([ROMS, "tools/package-release.sh", "tools/stamp-release.py", *patches])
    return times.date(next(p for p in [Path("web") / rel, Path("release") / rel,
                           Path("docs/RELEASE-README.md") if rel.name == "README.md" else rel]
                           if str(p) in times.dates and p.is_file()))


def license_time(times, name):
    if name == "index.html":
        return times.date(NOTICES)
    entry = next(entry for entry in notices() if entry.name == name)
    # An excerpt is cut from its file by the generator; the others are copies.
    return times.newest([entry.source, NOTICES] if entry.excerpt else [entry.source])


def main(stage):
    times = ReleaseTimes()

    def archive(name, members):
        write_zip(stage.parent / (name + ".zip"),
                  [(f"{name}/{rel}", path, when, str(path) in times.executables) for rel, path, when in members])
    source = [(str(p), p, times.date(p)) for p in times.paths]
    source.extend((str(p), p, times.date(p)) for p in times.roms)
    source.extend((str(p.relative_to(stage)), p, license_time(times, p.name)) for p in (stage / "LICENSES").iterdir())
    archive(stage.name + "-source", source)
    archive(stage.name, [(str(path.relative_to(stage)), path, site_time(times, path.relative_to(stage)))
                         for path in stage.rglob("*") if path.is_file()])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
