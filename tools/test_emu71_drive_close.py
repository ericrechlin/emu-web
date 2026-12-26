#!/usr/bin/env python3
"""The tab is closed while or shortly after the HP-71B writes to its two drives.
GPL-2.0-or-later.

    python3 tools/test_emu71_drive_close.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_drive_close.py --lite FILE [--browser firefox]

Opened again, each disk must be exactly what the calculator had written up to
some moment, sector by sector in its order, never a mix; and every finished file
is complete. The file the calculator was writing at that moment can be listed
with a part of its data missing, as on a drive whose power fails: it is named.
A file written just before the tab was closed may be missing; how often is printed.
Then the same for a tab closed in the middle of a commit: the image and its
journal are kept as they are after single writes of the commit, and attached.
"""
import argparse
import base64
import struct
import sys
import time
import zlib
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_drive_write as drive
from test_emu71_drive_from_1_0 import STORED
from test_emu71_drive_write import cat, check, command, plug_hpil, read, ready

PATHS = ["/persist/hpil/ONE.dat", "/persist/hpil/TWO.dat"]
KINDS = {"during a program that writes": None, "directly after COPY": 0, "2 s after COPY": 2000}


def contents(image):
    """Name -> the bytes of the file, for each file of a LIF image."""
    start, count = struct.unpack(">I", image[8:12])[0], struct.unpack(">I", image[16:20])[0]
    files = {}
    for at in range(start * 256, min((start + count) * 256, len(image)), 32):
        kind = image[at + 10:at + 12]
        if kind == b"\xff\xff":
            break
        if kind == b"\0\0":
            continue
        first, sectors = struct.unpack(">II", image[at + 12:at + 20])
        used = (int.from_bytes(image[at + 28:at + 31], "little") + 1) // 2      # the length in nibbles
        if not 0 < used <= sectors * 256:
            used = sectors * 256
        files[image[at:at + 10].decode("latin1").strip()] = image[first * 256:first * 256 + used]
    return files


def stored_disks(page, address):
    """Both disks as the closed page left them in the browser: the image and, on top, its journal. Read
    without a calculator, because an interrupted program goes on when the page is opened again."""
    page.goto(address)
    found = {key.split(" ", 1)[1]: base64.b64decode(data) for key, data in page.evaluate(STORED)[0].items()}
    images = []
    for path in PATHS:
        image, journal = bytearray(found[path]), found.get(path + ".journal", b"")
        for count in range(len(journal) // 276):
            record = journal[count * 276:count * 276 + 276]
            magic, _, kind, _, number, sector = struct.unpack(">IBBHII", record[:16])
            if magic != 0x4C4A524E or number != count + 1 or kind != 1 or struct.unpack(">I", record[272:])[0] != zlib.crc32(record[:272]):
                break
            image.extend(b"\xff" * ((sector + 1) * 256 - len(image)))
            image[sector * 256:sector * 256 + 256] = record[16:272]
        images.append((bytes(image), len(journal) // 276))
    return images


def disks(page):
    """Both images as the drives hold them, once what is in a journal has been taken in."""
    page.evaluate("async () => persistDrives()")
    return [read(page, path) for path in PATHS]


def program(page, name, mark):
    command(page, f"EDIT {name}")
    for line in range(1, 13):
        command(page, f'{line * 10} DISP "{(mark + str(line)) * 12}"'[:88].rstrip('"') + '"')


WATCH = drive.watch_sectors(PATHS)


def check_watcher(browser):
    """Count one sector per append, even with a preamble, and no commit marker."""
    with browser.new_context() as context:
        page = context.new_page()
        page.evaluate("""() => {
            globalThis.seen = [];
            globalThis.wrote = (drive, sector, data) => seen.push([drive, sector, atob(data).charCodeAt(0)]);
            globalThis.Mod = { FS: { write: (stream, buf, offset, length) => length } };
        }""")
        page.evaluate(WATCH)
        got = page.evaluate("""paths => {
            for (const [records, drive, mark] of [[1,0,0], [4,1,1], [5,0,1], [2,1,1], [1,0,65535]]) {
                const data = new Int8Array(7 + records * 276);
                const at = new DataView(data.buffer, data.length - 276);
                at.setUint32(0, 0x4c4a524e);
                at.setUint8(5, 1);
                at.setUint16(6, mark);
                at.setUint32(12, records);
                at.setUint8(16, 255 - records);
                Mod.FS.write({path:paths[drive] + '.journal'}, data, 7, records * 276, 0);
            }
            return seen;
        }""", PATHS)
        assert got == [[0, 1, 254], [1, 4, 251], [0, 5, 250], [1, 2, 253]], got


class Written:
    """What the calculator has written to a disk since the image was read."""

    def __init__(self):
        self.sectors = []

    def begin(self, image):
        self.image, self.sectors = image, []

    def moments(self, image):
        """After how many of the sectors the disk was like this image; empty when it never was."""
        size = max(len(self.image), len(image), *((sector + 1) * 256 for sector, _ in self.sectors), 0)
        now, want = bytearray(self.image.ljust(size, b"\xff")), image.ljust(size, b"\xff")
        differ = {n for n in range(size // 256) if now[n * 256:n * 256 + 256] != want[n * 256:n * 256 + 256]}
        found = [] if differ else [0]
        for count, (sector, data) in enumerate(self.sectors, 1):
            (differ.discard if data == want[sector * 256:sector * 256 + 256] else differ.add)(sector)
            if not differ:
                found.append(count)
        return found

    def order(self, count, last=14):
        """The last sectors written up to that moment; D: the directory."""
        start = struct.unpack(">I", self.image[8:12])[0]
        end = start + struct.unpack(">I", self.image[16:20])[0]
        return " ".join(("D" if start <= sector < end else "") + str(sector) for sector, _ in self.sectors[max(0, count - last):count])


def self_check():
    """The rule itself must see a disk that never was: one sector too old, or one from later on."""
    one = Written()
    one.begin(bytes(256) * 8)
    one.sectors = [(sector, bytes([value]) * 256) for sector, value in ((1, 1), (2, 2), (3, 3), (1, 4), (5, 5))]
    now, states = bytearray(one.image), []
    for sector, data in one.sectors:
        now[sector * 256:sector * 256 + 256] = data
        states.append(bytes(now))
    right = all(one.moments(state) == [count] for count, state in enumerate(states, 1)) and one.moments(one.image) == [0]
    older, later = bytearray(states[3]), bytearray(states[2])
    older[512:768] = bytes(256)
    later[5 * 256:6 * 256] = bytes([5]) * 256
    check(right and not one.moments(bytes(older)) and not one.moments(bytes(later)),
          "the rule finds each state, and none for a sector too old or from later on")


def torn_files(images, good):
    """What is not whole on the two disks."""
    torn = []
    for number, files in enumerate(images):
        for name, data in files.items():
            want = good["O" if name.startswith("OLD") or name == "A" or (name[0] == "L" and number == 0) else "N"]
            if data != want:
                torn.append(f"{name} on disk {number + 1}")
        torn += [f"{name}{number + 1} is gone" for name in ("OLD", "NEW") if f"{name}{number + 1}" not in files]
    return torn


def start_loop(page):
    page.evaluate("""async () => { await pressKeys([27]); cc("emuSetPasteText", null, ["string"], ["RUN LOOP"]);
        cc("emuStackPaste", null, [], []); await pressKeys([13]); }""")


def look(page):
    """What the calculator does after the page was opened again, before any key."""
    print("  opened again:", page.evaluate("""async () => { let rest = 0;
        for (let i = 0; i < 20; ++i) { rest += Mod._emuIsAsleep() ? 1 : 0; await new Promise(r => setTimeout(r, 50)); }
        lastCopied = ""; cc("emuStackCopy", null, [], []);
        return `at rest in ${rest} of 20 looks, display '${lastCopied.trim()}'`; }"""), flush=True)


def in_a_commit(page, args, good, where, written):
    """Closed in the middle of a commit: only the calculator commits here, every 256 sectors."""
    drive.watch(args.limit)
    page.evaluate("""path => { persistDrives = async () => true; globalThis.moments = []; let writes = 0;
        const write = Mod.FS.write;
        Mod.FS.write = function (stream, ...rest) {
          const done = write.call(this, stream, ...rest);
          const journal = path + '.journal';
          if (stream.path === path && Mod.FS.analyzePath(journal).exists && Mod.FS.stat(journal).size && moments.length < 12)
            moments.push([++writes, sectorWrites[0], Mod.FS.readFile(path).slice(), Mod.FS.readFile(journal).slice()]);
          return done;
        }; }""", PATHS[0])
    start_loop(page)
    page.wait_for_function("() => moments.length >= 4", timeout=200000)
    page.wait_for_timeout(1000)
    count = page.evaluate("() => { globalThis.kept = moments; return kept.length; }")
    for index in range(count):
        writes, sectors, journal = page.evaluate("""([index, path]) => { const [writes, sectors, image, journal] = kept[index];
            cc("emuDriveDetach", null, ["number"], [0]);
            Mod.FS.writeFile(path, image); Mod.FS.writeFile(path + '.journal', journal);
            attachDrive(0, path, false); return [writes, sectors, journal.length]; }""", [index, PATHS[0]])
        image = read(page, PATHS[0])
        files, moments = contents(image), written[0].moments(image)
        torn = torn_files([files, {"OLD2": good["O"], "NEW2": good["N"]}], good)
        check(page.evaluate("() => driveStatus(0)")["result"] == 0 and sectors in moments,
              f"{where}: closed after write {writes} of a commit, journal of {journal} bytes: the disk is as the calculator had written it ({sectors} sectors, like after {moments})")
        finished(torn, where, written[0].order(sectors))


def finished(torn, where, order, unsure=()):
    """Only the file in work may be incomplete, and one written in the moment before the tab was closed."""
    check(not [name for name in torn if name.split()[0] not in {"A", "B", *unsure}], f"{where}: every finished file is complete {torn}")
    if torn:
        print(f"  in work: {', '.join(torn)}; the last sectors written: {order}", flush=True)


def run(browser, args):
    where = f"{args.browser}, {'Lite' if args.lite else args.build}"
    context = browser.new_context()
    written = [Written(), Written()]
    context.expose_binding("wrote", lambda _, number, sector, data: written[number].sectors.append((sector, base64.b64decode(data))))
    address = args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b"
    drive.watch(args.limit)
    page = context.new_page()
    page.goto(address)
    ready(page, args)
    plug_hpil(page, args)
    for number, path in enumerate(PATHS):
        page.evaluate("""([drive, path]) => { Mod.FS.mkdirTree('/persist/hpil');
            if (!cc("emuDriveCreate", "number", ["number", "string", "number"], [drive, path, 2560])) throw new Error(driveError());
            rememberDrive(path); }""", [number, path])
        command(page, f"INITIALIZE DISK{number + 1}:HDRIVE{number + 1}", 150000)
    program(page, "OLD", "O")
    program(page, "NEW", "N")
    for number in (1, 2):
        for name in ("OLD", "NEW"):
            command(page, f'COPY "{name}" TO "{name}{number}:HDRIVE{number}"')
    command(page, "EDIT LOOP")
    for line in ("10 FOR I=1 TO 500", '20 COPY "OLD" TO "A:HDRIVE1"', '30 COPY "NEW" TO "B:HDRIVE2"', '40 PURGE "A:HDRIVE1"',
                 '50 PURGE "B:HDRIVE2"', '60 COPY "NEW" TO "B:HDRIVE1"', '70 COPY "OLD" TO "A:HDRIVE2"', '80 PURGE "B:HDRIVE1"',
                 '90 PURGE "A:HDRIVE2"', "100 NEXT I"):
        command(page, line)
    now = disks(page)
    images = [contents(image) for image in now]
    good = {"O": images[0].get("OLD1"), "N": images[0].get("NEW1")}
    check(all(good.values()) and good["O"] != good["N"] and images[1].get("OLD2") == good["O"] and images[1].get("NEW2") == good["N"],
          f"{where}: two files on each of the two disks, {len(good['O'] or b'')} and {len(good['N'] or b'')} bytes")
    check(page.evaluate("async () => Boolean(await saveSession())"), f"{where}: the calculator is saved")
    def begin(images):
        for one, image in zip(written, images):
            one.begin(image)
        page.evaluate(WATCH)

    begin(now)
    missing, unsure = {}, set()
    kinds = list(KINDS)[:1] if args.writing_only else list(KINDS)
    for turn in range(args.rounds * len(kinds)):
        kind = kinds[turn % len(kinds)]
        drive.watch(args.limit)
        last = f"L{turn}"
        if KINDS[kind] is None:
            start_loop(page)
            page.wait_for_timeout(1500 + 370 * turn)
        else:
            for number, name in ((1, "OLD"), (2, "NEW")):
                shown = command(page, f'COPY "{name}" TO "{last}:HDRIVE{number}"')[1]
                count, begun = page.evaluate("drive => sectorWrites[drive]", number - 1), time.monotonic()
                while shown.strip() != ">" and time.monotonic() - begun < 20:      # the prompt says that it is done
                    page.wait_for_timeout(100)
                    shown = page.evaluate("""() => { lastCopied = ""; cc("emuStackCopy", null, [], []); return lastCopied; }""")
                print(f"  {last} on disk {number}: at rest after {count} sectors, {shown.strip()!r} {time.monotonic() - begun:.1f} s later after "
                      f"{page.evaluate('drive => sectorWrites[drive]', number - 1)}", flush=True)
            prompted = time.monotonic()
            page.wait_for_timeout(KINDS[kind])
        page.close()
        gone = time.monotonic()
        page = context.new_page()
        left = stored_disks(page, address.rsplit("/", 1)[0] + ("/index.html" if args.lite else "/app.js"))
        page.goto("about:blank")
        page.goto(address)
        ready(page, args, look)
        state = [page.evaluate("drive => driveStatus(drive)", number) for number in (0, 1)]
        now = disks(page)
        images = [contents(image) for image in now]
        torn = torn_files(images, good)
        moments = [one.moments(image) for one, image in zip(written, [image for image, _ in left])]
        torn_left = torn_files([contents(image) for image, _ in left], good)
        check(all(s["attached"] and s["result"] == 0 for s in state) and all(moments),
              f"{where}: closed {kind}, round {turn // len(kinds) + 1}: both disks as the calculator had written them "
              f"(after {[m[-1] if m else None for m in moments]} of {[len(one.sectors) for one in written]} sectors, {[count for _, count in left]} of them in the journal; {[sorted(contents(image)) for image, _ in left]})")
        if KINDS[kind]:
            check(all(m and m[-1] == len(one.sectors) for one, m in zip(written, moments)), f"{where}: 2 s later everything written is there, on both disks")
        if KINDS[kind] is not None:
            print(f"  {last}: the tab closed {1000 * (gone - prompted):.0f} ms after the prompt, incomplete: {[name for name in torn_left if name.startswith(last + ' ')]}", flush=True)
            if not KINDS[kind]:     # the page may not have stored the end of it: the state above decides, not this file
                unsure.add(last)
        finished(torn, f"{where}, opened again", "see above", unsure)
        # A program that goes on must not put an old directory over newer files.
        for number, ((image, _), files) in enumerate(zip(left, images), 1):
            was = contents(image)
            if list(was) != list(files):
                print(f"  disk {number} in the browser {list(was)}, after opening {list(files)}", flush=True)
            check(all(name in files for name in was if name not in ("A", "B")), f"{where}: no finished file of disk {number} is gone after opening")
        finished(torn_left, where, " / ".join(one.order(m[-1] if m else len(one.sectors)) for one, m in zip(written, moments)), unsure)
        if turn == 0:
            print(f"  first sectors the program wrote (D: directory): {written[0].order(16, 16)} / {written[1].order(16, 16)}", flush=True)
        begin(now)
        if KINDS[kind] is not None:
            missing.setdefault(kind, []).append(sum(last not in contents(image) for image, _ in left))
        # The calculator reads them too.
        ended, shown = command(page, "DISP 300+33")
        check(ended and "333" in shown, f"{where}: the first command after it is carried out ({shown.strip()!r})")
        for number in (1, 2):
            shown = cat(page, number)
            check("ERR" not in shown.upper() and any(name in shown for files in images for name in files),
                  f"{where}: CAT of drive {number} after it ({shown.strip()!r})")
    if not args.writing_only:
        in_a_commit(page, args, good, where, written)
    for kind, counts in missing.items():
        print(f"  {where}: closed {kind}, last file missing on {sum(counts)} of {2 * len(counts)} disks", flush=True)
    drive.watch(None)
    context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--writing-only", action="store_true", help="only the tab closed during a program that writes")
    parser.add_argument("--limit", type=int, default=420, help="seconds for the beginning and for each round")
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("give --lite FILE or --base URL")
    self_check()
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        try:
            check_watcher(browser)
            run(browser, args)
        except Exception as error:
            check(False, f"{type(error).__name__}: {str(error).splitlines()[0][:300]}")
    print(f"{drive.passed} passed, {drive.failed} failed, {args.browser}, {'Lite' if args.lite else args.build}")
    return 1 if drive.failed else 0


if __name__ == "__main__":
    sys.exit(main())
