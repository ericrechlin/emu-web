#!/usr/bin/env python3
"""A journal that belongs to another disk image than the one it lies beside.
GPL-2.0-or-later.

    python3 tools/test_emu71_foreign_journal.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_foreign_journal.py --lite FILE [--browser firefox]

The HP-71B writes a file on disk A, and its journal is taken as a crash leaves it.
Then disk B lies there under the same name. The journal must not be played into B:
B opens as it is and can be written to, the journal is kept under a name of its own,
and one message says so. The journal of A still completes A, and a journal without
marks, as version 1.0 wrote it, is still taken in.
"""
import argparse
import base64
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_drive_from_1_0 as disks
import test_emu71_drive_write as drives
from test_emu71_cut_disk import IMAGE, named, open_again, put, stored, unmarked_writes, whole
from test_emu71_drive_write import check, command, plug_hpil, ready, status, watch

FILES = """() => Mod.FS.readdir('/persist/hpil').filter(n => n.startsWith('OLD.dat')).sort()
    .map(n => [n, [...Mod.FS.readFile('/persist/hpil/' + n)]])"""


def files(page):
    return {name: bytes(data) for name, data in page.evaluate(FILES)}


def write_late(page, args, name):
    ready(page, args)
    plug_hpil(page, args)
    for line in ("10 REM 'A PROGRAM'", "NAME KEEP", "EDIT KEEP"):
        command(page, line)
    page.evaluate("async () => saveBeforeSwitch()")
    a = whole()
    put(page, a, b"")
    check(open_again(page, args) == [], f"{name}: disk A opens without a message")
    page.evaluate("async () => { await persistDrives(); persistDrives = async () => true; }")
    page.evaluate(drives.watch_sectors([IMAGE]))
    ended, shown = command(page, 'COPY "KEEP" TO "LATE:HDRIVE1"')
    image, journal = stored(page), stored(page, IMAGE + ".journal") or b""
    assert ended and image == a and journal and len(journal) % 276 == 0, f"no journal to test with: {shown!r}, {len(journal)} bytes"
    return image, journal, unmarked_writes(page)


def run(page, args, previous=None):
    name = f"{args.browser}, {'Lite' if args.lite else args.build}"
    a, journal, legacy = write_late(page, args, name)
    check(all(journal[at + 6:at + 8] != bytes(2) for at in range(0, len(journal), 276)), f"{name}: each of its {len(journal) // 276} records has a mark")

    # Mount a crash copy read-only before any writable attach can commit
    # the journal. Download must see the same catalog as the calculator.
    page.evaluate("""async ([path, image, left]) => {
        const bytes = data => Uint8Array.from(atob(data), c => c.charCodeAt(0));
        cc('emuDriveDetach', null, ['number'], [0]);
        Mod.FS.writeFile(path, bytes(image));
        Mod.FS.writeFile(path + '.journal', bytes(left));
        await attachDrive(0, path, true);
        renderDrives();
    }""", [IMAGE, base64.b64encode(image).decode(), base64.b64encode(journal).decode()])
    assert status(page)["readOnly"] and status(page)["files"] == 41, "read-only replay did not mount"
    with page.expect_download() as saved:
        page.evaluate("$('drive-download-0').onclick()")
    backup = disks.contents(saved.value.path().read_bytes())
    check(bool(backup.get("LATE")) and all(backup.get(k) == v for k, v in disks.contents(a).items()),
          f"{name}: Download includes LATE and the original files on the read-only disk")
    check(stored(page) == image and stored(page, IMAGE + ".journal") == journal,
          f"{name}: Download leaves the source image and journal unchanged")

    end = len(a) // 256
    at, sector = named(a, ("OTHER", end, 2))
    b = bytearray(a + bytes([0x5A]) * 512)
    b[at * 256:at * 256 + 256] = sector
    b = bytes(b)
    known = set()
    for turn in ("first", "second"):
        put(page, b, journal)
        said = open_again(page, args)
        there = files(page)
        new = set(there) - known - {"OLD.dat"}
        check(there["OLD.dat"] == b, f"{name}, {turn} time: disk B is not changed by the journal of A")
        kept = "OLD.dat.journal.old" + ("" if turn == "first" else "2")
        check(new == {kept} and there[kept] == journal, f"{name}, {turn} time: the journal is kept as {sorted(new)}")
        check(all(there.get(n) == journal for n in known), f"{name}, {turn} time: and it replaces no other one {sorted(known)}")
        check(said == [f"The .journal file beside disk image OLD.dat belongs to another disk or to an older or newer copy. It was not used and is kept as {kept}."], f"{name}, {turn} time: one message names both files {said}")
        check(page.evaluate("hpilLibrary()") == ["OLD.dat"], f"{name}, {turn} time: only the disk is in the list of images")
        known |= new
    ended, shown = command(page, 'COPY "KEEP" TO "MORE:HDRIVE1"')
    page.evaluate("async () => persistDrives()")
    said = open_again(page, args)
    found = disks.contents(stored(page))
    check(ended and "MORE" in found and "OTHER" in found and "LATE" not in found, f"{name}: disk B can be written to, and has its own files {shown.strip()!r}")
    check(said == [] and known <= set(files(page)), f"{name}: the next time nothing is said, and the kept journals are stored {said}")

    pairs = [("the journal of A completes A", a, journal), ("a journal without marks is taken in as before", a, legacy)]
    if previous:
        pairs.append(("the original 1.0 journal completes its disk", *previous))
    for what, disk, left in pairs:
        put(page, disk, left)
        said = open_again(page, args)
        opened = disks.contents(stored(page))
        check(said == [] and opened.get("LATE") and status(page)["files"] == 41 and
              all(opened.get(k) == v for k, v in disks.contents(disk).items()), f"{name}: {what} {said}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--old", help="public 1.0 site on a different origin")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--pictures", type=Path, help="a folder for pictures of the messages")
    args = parser.parse_args()
    watch(drives.LIMIT)
    with sync_playwright() as playwright, tempfile.TemporaryDirectory() as profile:
        context = getattr(playwright, args.browser).launch_persistent_context(profile, viewport={"width": 1200, "height": 900})
        page = context.pages[0] if context.pages else context.new_page()
        page.on("pageerror", lambda error: print("  page error:", str(error)[:300], flush=True))
        previous = None
        if args.old:
            old = argparse.Namespace(**{**vars(args), "lite": None, "build": "threads"})
            page.goto(f"{args.old.rstrip('/')}/#71b")
            image, journal, observed = write_late(page, old, "1.0")
            assert page.evaluate("BUILD").startswith("b5c3e089"), "not public 1.0"
            assert journal == observed, "writes do not reproduce the journal of 1.0"
            previous = image, journal
            watch(drives.LIMIT)
        page.goto(args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b")
        run(page, args, previous)
        context.close()
    watch(None)
    print(f"{drives.passed} passed, {drives.failed} failed")
    return 1 if drives.failed else 0


if __name__ == "__main__":
    sys.exit(main())
