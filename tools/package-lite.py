#!/usr/bin/env python3
"""Package the packed Lite pages as OUTDIR/emu-web-lite-VERSION-all.zip. GPL-2.0-or-later.

    python3 tools/package-lite.py VERSION OUTDIR PAGES

PAGES holds what lite/pack.py wrote: all pages and index.html. Each page has the newest
time among its sources (the emulator, the faceplates, the ROMs, the notices and the page's
own code), so two packages of one commit are the same bytes."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "lite")]
from pack import MODELS, page_sources  # noqa: E402
from release_times import ReleaseTimes, write_zip  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("version")
    parser.add_argument("output", type=Path)
    parser.add_argument("pages", type=Path)
    args = parser.parse_args()
    if Path.cwd() != ROOT:
        sys.exit(f"run this in {ROOT}")
    if subprocess.check_output(["git", "status", "--porcelain"]):
        sys.exit("working tree is dirty; commit first so the package maps to a commit")
    wanted, found = {f"{name}.html" for name in (*MODELS, "index")}, {p.name for p in args.pages.iterdir()}
    if wanted != found:
        sys.exit(f"{args.pages}: missing {sorted(wanted - found)}, unexpected {sorted(found - wanted)}")
    times = ReleaseTimes()
    members = []
    for name in (*MODELS, "index"):
        engine = [] if name == "index" else times.engine(MODELS[name][0])
        members.append((f"{name}.html", args.pages / f"{name}.html", times.newest([*page_sources(name), *engine]), False))
    args.output.mkdir(parents=True, exist_ok=True)
    archive = args.output / f"emu-web-lite-{args.version}-all.zip"
    write_zip(archive, members)
    print(archive)


if __name__ == "__main__":
    main()
