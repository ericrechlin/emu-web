#!/usr/bin/env python3
"""A disk image that was left while the HP-71B wrote a new file on it.
GPL-2.0-or-later.

    python3 tools/test_emu71_cut_disk.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_cut_disk.py --lite FILE [--browser firefox]

The HP-71B writes the directory first and the data after it. The image here holds
40 files; its journal names a file of 300 sectors, of which 6 are there. The page
must start, say once which file on which disk is not complete, and leave the other
files as they are. An image on which two files are incomplete is refused with a
message and not changed; a whole one is opened without any message or change.
"""
import argparse
import base64
import struct
import sys
import tempfile
import zlib
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_drive_from_1_0 as disks
import test_emu71_drive_write as drives
from test_emu71_drive_write import cat, check, command, plug_hpil, ready, status, watch

IMAGE = "/persist/hpil/OLD.dat"
CUT = "BIG on disk image OLD.dat was not completely written. The missing part is blank; the other files are unchanged."
REFUSED = "Disk image OLD.dat could not be opened: more than one file on it is incomplete. The file is kept as it is."
ENTRY = ">10sHII6sHI"


def whole():
    disks.SECTORS = 64000
    return disks.lif_image()


def named(image, *files):
    """The first directory sector with room, and its contents with these files (name, first sector, sectors) added."""
    at = 512 + 32 * disks.FILES
    sector = bytearray(image[at // 256 * 256:at // 256 * 256 + 256])
    for n, (name, first, size) in enumerate(files):
        struct.pack_into(ENTRY, sector, at % 256 + 32 * n, name.ljust(10).encode(), 0xE0F0, first, size, bytes(6), 0x8001, 0)
    return at // 256, bytes(sector)


def journal(records):
    out = b""
    for n, (sector, data) in enumerate(records, 1):
        record = struct.pack(">IBBHII", 0x4C4A524E, 1, 1, 0, n, sector) + data
        out += record + struct.pack(">I", zlib.crc32(record))
    return out


def unmarked_writes(page):
    """A legacy-format test stream from the actual writes, without any recovery metadata."""
    writes = page.evaluate("writtenSectors")
    assert writes, "no sector writes observed"
    return journal([(sector, base64.b64decode(data)) for sector, data in writes])


def put(page, image, left):
    """These files are in the browser when the page is opened the next time."""
    text = [base64.b64encode(data).decode() for data in (image, left)]
    done = page.evaluate("""async ([path, whole, image, left]) => {
      const bytes = text => Uint8Array.from(atob(text), c => c.charCodeAt(0));
      Mod.FS.mkdirTree('/persist/hpil');
      cc("emuDriveDetach", null, ["number"], [0]);
      Mod.FS.writeFile(path, bytes(whole));
      attachDrive(0, path, false);
      await persistDrives();
      persistDrives = async () => true;
      Mod.FS.writeFile(path, bytes(image));
      if (left) Mod.FS.writeFile(path + '.journal', bytes(left));
      return syncPersist();
    }""", [IMAGE, base64.b64encode(whole()).decode(), *text])
    assert done is not False, "the browser did not store the image"


def open_again(page, args):
    """Loads the page anew; what it says about the drives."""
    said = []

    def look(page):
        for _ in range(8):      # one message for each drive at most, and none after them
            page.wait_for_timeout(500)
            if page.evaluate("() => $('confirmdlg').open"):
                said.append(page.locator("#confirm-text").text_content())
                if args.pictures:
                    args.pictures.mkdir(parents=True, exist_ok=True)
                    for width, height in ((360, 640), (1200, 900)):
                        page.set_viewport_size({"width": width, "height": height})
                        page.wait_for_timeout(400)
                        page.screenshot(path=args.pictures / f"message-{len(list(args.pictures.iterdir()))}-{width}.png")
                if not page.locator("#confirm-cancel").is_hidden():
                    said.append("and it asks something")
                page.locator("#confirm-ok").click()
    page.reload()
    ready(page, args, first=look)
    return said


def stored(page, path=IMAGE):
    return drives.read(page, path)


def run(page, args):
    name = f"{args.browser}, {'Lite' if args.lite else args.build}"
    image = whole()
    end = len(image) // 256
    old = disks.contents(image)
    ready(page, args)
    plug_hpil(page, args)
    command(page, "10 REM 'A PROGRAM'")
    command(page, "NAME KEEP")
    command(page, "EDIT KEEP")
    page.evaluate("async () => saveBeforeSwitch()")

    put(page, image, b"")
    said = open_again(page, args)
    check(said == [] and status(page)["files"] == 40, f"{name}: a whole disk is opened without a message {said}")
    check(stored(page) == image, f"{name}: and not one byte of it is changed")

    at, sector = named(image, ("BIG", end, 300))
    six = [(end + n, bytes([n]) * 256) for n in range(6)]
    left = journal([(at, sector), (at, sector), *six])
    if args.pair:       # what a program that stopped has really left, on the same 40 files
        assert next(args.pair.glob("*OLD.dat")).read_bytes() == image, "not the disk of this test"
        left = next(args.pair.glob("*OLD.dat.journal")).read_bytes()
        records = [left[n:n + 276] for n in range(0, len(left), 276)]
        assert len(records) == 8 and all(zlib.crc32(r[:272]) == struct.unpack(">I", r[272:])[0] for r in records), "not the journal of this test"
        written = [(struct.unpack(">I", r[12:16])[0], r[16:272]) for r in records]
        assert [n for n, _ in written] == [at, at, *range(end, end + 6)]
        sector, six = written[1][1], written[2:]
    put(page, image, left)
    said = open_again(page, args)
    check(said == [CUT], f"{name}: the incomplete file and its disk are named {said}")
    now = stored(page)
    expected = bytearray(image + b"".join(data for _, data in six))
    expected[at * 256:at * 256 + 256] = sector
    check(now == bytes(expected).ljust((end + 300) * 256, b"\xff"), f"{name}: what was written is there, the rest is blank, nothing else is changed")
    check(sum(disks.contents(now).get(n) == data for n, data in old.items()) == 40, f"{name}: the 40 other files are whole")
    files, shown = status(page)["files"], cat(page, 1)
    check(files == 41 and "OLD00" in shown, f"{name}: the calculator reads the disk: {files} files, {shown.strip()!r}")
    page.wait_for_timeout(3500)     # nothing is typed: the page stores the longer image by itself
    kept = page.evaluate(disks.STORED)[0]
    check([(key.rsplit("/", 1)[-1], len(base64.b64decode(data))) for key, data in kept.items() if "/hpil/" in key] == [("OLD.dat", (end + 300) * 256)],
          f"{name}: the longer image is in the browser's store, without the journal")
    said = open_again(page, args)
    check(said == [] and status(page)["files"] == 41, f"{name}: the next time nothing is said {said}")
    good = []
    for line, files in (('PURGE "BIG:HDRIVE1"', 40), ('COPY "KEEP" TO "AFTER:HDRIVE1"', 41), ('COPY "AFTER:HDRIVE1" TO "BACK"', 41)):
        ended, shown = command(page, line)
        good.append(ended and "ERR" not in shown.upper() and status(page)["files"] == files)
        if not good[-1]:
            print(f"  {line}: ended {ended}, display {shown!r}, {status(page)['files']} files on the disk, not {files}", flush=True)
    check(all(good), f"{name}: the file is purged, a new one is written and read back")
    page.evaluate("async () => persistDrives()")
    said = open_again(page, args)
    found = disks.contents(stored(page))
    check(said == [] and "AFTER" in found and "BIG" not in found, f"{name}: and that is stored")
    check(sum(found.get(n) == data for n, data in old.items()) == 40, f"{name}: the 40 other files are still whole")

    at, sector = named(image, ("BIG", end, 300), ("BIG2", end + 300, 4))
    two = bytearray(image)
    two[at * 256:at * 256 + 256] = sector
    put(page, bytes(two), b"")
    said = open_again(page, args)
    check(said == [REFUSED], f"{name}: a disk with two such files is refused, with its name {said}")
    check(not status(page)["attached"] and stored(page) == bytes(two), f"{name}: and it is kept as it is")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--pair", type=Path, help="a folder with an image and its journal, as version 1.0 left them")
    parser.add_argument("--pictures", type=Path, help="a folder for pictures of the messages")
    args = parser.parse_args()
    watch(drives.LIMIT)
    with sync_playwright() as playwright, tempfile.TemporaryDirectory() as profile:
        context = getattr(playwright, args.browser).launch_persistent_context(profile, viewport={"width": 1200, "height": 900})
        page = context.pages[0] if context.pages else context.new_page()
        page.on("pageerror", lambda error: print("  page error:", str(error)[:300], flush=True))
        page.on("console", lambda line: line.type == "error" and print("  console:", line.text[:300], flush=True))
        page.goto(args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b")
        run(page, args)
        context.close()
    watch(None)
    print(f"{drives.passed} passed, {drives.failed} failed")
    return 1 if drives.failed else 0


if __name__ == "__main__":
    sys.exit(main())
