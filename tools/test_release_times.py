#!/usr/bin/env python3
"""Each packaged file has the date and time of its own last change. GPL-2.0-or-later.

    python3 tools/test_release_times.py [ZIP...]

Checks the time of some files against their history, the time each generated file
gets and what the ZIP stores, and then the given packages: the site, its
source and the Lite pages, each as the packagers wrote it."""
import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
from time import gmtime
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "lite")]
from artifact_notices import notices  # noqa: E402
from pack import MODELS, page_sources  # noqa: E402
from release_times import ReleaseTimes, git, write_zip  # noqa: E402

spec = importlib.util.spec_from_file_location("archive_release", ROOT / "tools/archive-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def stored(entry):
    """The exact time of a ZIP entry; its DOS time must be the same one in UTC."""
    kind, size, flags, when = struct.unpack("<HHBi", entry.extra)
    assert (kind, size, flags) == (0x5455, 5, 1), entry.filename
    assert entry.date_time == (*gmtime(when)[:5], gmtime(when)[5] // 2 * 2), entry.filename
    return when


def check_tables(times):
    # The commit a file was last changed by has it, and its parents have another content or none.
    for path in ("web/app.js", "web/coi-sw.js", "third_party/emu28plus/core/resource.h", "COPYING.GPL-2-PLUS.TXT"):
        commit, when, *parents = git("log", "-1", "--format=%H %ct %P", "HEAD", "--", path).decode().split()
        blob = git("ls-tree", "HEAD", path)
        assert times.date(path) == int(when) and git("ls-tree", commit, path) == blob, path
        assert all(git("ls-tree", parent, path) != blob for parent in parents), path
    print("PASS the time of a file is that of the commit that gave it its content")

    for entry in notices():
        when = release.site_time(times, Path("LICENSES") / entry.name)
        sources = [entry.source] + (["tools/artifact_notices.py"] if entry.excerpt else [])
        assert when == times.newest(sources), entry.name
    for name in (*MODELS, "index"):
        for source in page_sources(name):
            assert str(source) in times.dates or (source.startswith("web/bundled-roms/") and not times.roms), (name, source)
    print(f"PASS every source of the license texts and of {len(MODELS)} Lite pages has a time")


def check_zip(folder):
    source = folder / "a.txt"
    source.write_text("text")
    members = [("b", source, 1796256021, True), ("a", source, 1796256020, False)]
    for name in ("one.zip", "two.zip"):
        write_zip(folder / name, members)
    assert (folder / "one.zip").read_bytes() == (folder / "two.zip").read_bytes()
    with ZipFile(folder / "one.zip") as archive:
        assert [(e.filename, stored(e), e.external_attr >> 16) for e in archive.infolist()] == \
            [("a", 1796256020, 0o100644), ("b", 1796256021, 0o100755)]
    print("PASS a ZIP keeps the exact time in UTC, and two are the same bytes")


def check_package(times, path):
    with ZipFile(path) as archive:
        entries = {e.filename: stored(e) for e in archive.infolist()}
    if path.name.startswith("emu-web-lite-"):
        assert set(entries) == {f"{name}.html" for name in (*MODELS, "index")}, path
        for name in (*MODELS, "index"):
            engine = [] if name == "index" else times.engine(MODELS[name][0])
            assert entries[f"{name}.html"] == times.newest([*page_sources(name), *engine]), name
    else:
        source = path.stem.endswith("-source")
        for name, when in entries.items():
            rel = Path(name).relative_to(path.stem)
            if source and rel.parts[0] != "LICENSES":
                assert when == times.date(rel), name
            else:
                assert when == release.site_time(times, rel), name
    print(f"PASS {path.name}: {len(entries)} files, {len(set(entries.values()))} different times")


def main():
    times = ReleaseTimes()
    check_tables(times)
    with tempfile.TemporaryDirectory() as folder:
        check_zip(Path(folder))
    for path in sys.argv[1:]:
        check_package(times, Path(path))


if __name__ == "__main__":
    main()
