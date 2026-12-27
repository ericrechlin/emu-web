#!/usr/bin/env python3
"""HP-71B, HP-IL drives: a drive whose image does not exist is on the loop without a medium, and INITIALIZE makes one.
GPL-2.0-or-later.

    python3 tools/test_emu71_missing_image.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_missing_image.py --lite FILE [--browser firefox]

new user  a Large Screen face, which turns both drives on, their images were never made (not in Lite)
gone      drive 1's image is removed from the browser's storage, drive 2 has a disk with files, which must stay as it is
start     an image that cannot be opened when the page starts: one message, and it stays as it is
refused   an image that is there but is no disk, is cut off or may not be read: refused, and not a byte of it changes
journal   the image is gone, but a journal of that earlier disk lies there: INITIALIZE makes a new disk without any of
          its files. A journal without a mark, as version 1.0 wrote it, is used up; one with a mark is kept as .journal.old
unread    the browser cannot read the stored disks when the page starts: nothing is stored over them
"""
import argparse
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_drive_write as drives
from test_emu71_cut_disk import unmarked_writes
from test_emu71_drive_write import cat, check, command, names, plug_hpil, read, ready, watch

STATUS = "n => driveStatus(n)"
FILES = "() => Mod.FS.analyzePath('/persist/hpil').exists ? Mod.FS.readdir('/persist/hpil').filter(n => n[0] !== '.').sort() : []"


def makes_a_disk(page, args, where, path):
    """INITIALIZE on the empty drive 1, one file, and both are there after a reload."""
    now = page.evaluate(STATUS, 0)
    print(f"  {where}: drive 1 {now}, error {page.evaluate('driveError()')!r}, box {page.evaluate('() => $(`confirmdlg`).open && $(`confirm-text`).textContent')}", flush=True)
    check(now["attached"] and not now["medium"], f"{where}: drive 1 is on the loop without a medium")
    ended, shown = command(page, "INITIALIZE NEWONE:HDRIVE1", 150000)
    now = page.evaluate(STATUS, 0)
    check(ended and "ERR" not in shown.upper() and now["medium"] and now["label"].strip() == "NEWONE", f"{where}: INITIALIZE makes the disk ({shown.strip()!r}, {now})")
    for line in ('10 DISP "DISC OK"', "20 END", 'COPY TO "P1:HDRIVE1"'):
        ended, shown = command(page, line)
    check(ended and "ERR" not in shown.upper(), f"{where}: a file is written ({shown.strip()!r})")
    check(page.evaluate("async () => persistDrives()"), f"{where}: the browser stores the disk")
    check(names(read(page, path) or bytes(20)) == ["P1"], f"{where}: the image holds the file, {page.evaluate(FILES)}")
    page.evaluate("async () => { await saveSession(); saveCoreSettings(); }")
    page.reload()
    ready(page, args)
    shown = cat(page, 1)
    check("P1" in shown and "ERR" not in shown.upper(), f"{where}: after a reload CAT shows the file ({shown.strip()!r})")


def new_user(page, args, where):
    assert page.evaluate("kml => selectKml(kml, { fresh: true })", "real71b-terminal.kml"), "the Large Screen does not start"
    ready(page, args)
    check(page.evaluate(FILES) == [], f"{where}: no image is there")
    makes_a_disk(page, args, where, "/persist/hpil/HDRIVE1.DAT")


def gone(page, args, where):
    plug_hpil(page, args)
    for drive, name in enumerate(("GONE.dat", "STAYS.dat")):
        assert page.evaluate("""([drive, path]) => { Mod.FS.mkdirTree('/persist/hpil');
            const ok = cc("emuDriveCreate", "number", ["number", "string", "number"], [drive, path, 512]);
            if (ok) rememberDrive(path); return ok; }""", [drive, f"/persist/hpil/{name}"]), f"{name} was not made"
    for line in ("INITIALIZE OTHER:HDRIVE2", "10 DISP 7", 'COPY TO "KEEP:HDRIVE2"'):
        command(page, line, 150000)
    page.evaluate("async () => { await persistDrives(); await saveSession(); saveCoreSettings(); }")
    before = read(page, "/persist/hpil/STAYS.dat")
    check(names(before) == ["KEEP"], f"{where}: drive 2 has its file")
    page.evaluate("""async () => { cc("emuDriveDetach", null, ["number"], [0]); removeImageFiles("/persist/hpil/GONE.dat");
        persistDrives = async () => true; saveCoreSettings = () => {}; await syncPersist(); }""")
    page.reload()
    ready(page, args)
    check(page.evaluate(FILES) == ["STAYS.dat"], f"{where}: the image of drive 1 is gone {page.evaluate(FILES)}")
    makes_a_disk(page, args, where, "/persist/hpil/GONE.dat")
    check(read(page, "/persist/hpil/STAYS.dat") == before, f"{where}: drive 2 is byte for byte as it was")


def disk(page, drive, name, files):
    """A disk made by the calculator itself, with these files."""
    assert page.evaluate("""([drive, path]) => { Mod.FS.mkdirTree('/persist/hpil');
        const ok = cc("emuDriveCreate", "number", ["number", "string", "number"], [drive, path, 512]);
        if (ok) rememberDrive(path); return ok; }""", [drive, f"/persist/hpil/{name}"]), f"{name} was not made"
    command(page, f"INITIALIZE OTHER:HDRIVE{drive + 1}", 150000)
    command(page, "10 DISP 7")
    for file in files:
        command(page, f'COPY TO "{file}:HDRIVE{drive + 1}"', 150000)


def refused(page, args, where):
    plug_hpil(page, args)
    disk(page, 0, "MINE.dat", ["KEEP"])
    page.evaluate("async () => persistDrives()")
    path, good = "/persist/hpil/MINE.dat", read(page, "/persist/hpil/MINE.dat")
    for what, bad, mode in (("no disk", b"no disk " * 512, 0o666), ("a damaged directory", good[:512] + b"\x55" * 512 + good[1024:], 0o666),
                            ("may not be read", good, 0)):
        page.evaluate("""([path, bytes, mode]) => { cc("emuDriveDetach", null, ["number"], [0]); removeImageFiles(path);
            Mod.FS.writeFile(path, Uint8Array.from(bytes)); Mod.FS.chmod(path, mode); }""", [path, list(bad), mode])
        said = page.evaluate("path => { try { attachDrive(0, path, false); return 'attached'; } catch (error) { return error.message; } }", path)
        now = page.evaluate(STATUS, 0)
        print(f"  {where}, {what}: {said!r}, {now}", flush=True)
        ended, shown = command(page, "INITIALIZE NEWONE:HDRIVE1", 150000)
        page.evaluate("async path => { await persistDrives(); Mod.FS.chmod(path, 0o666); }", path)
        check(said != "attached" and not now["medium"], f"{where}, {what}: the image is refused")
        check(read(page, path) == bad, f"{where}, {what}: it is byte for byte as it was, also after INITIALIZE ({shown.strip()!r})")


def start(page, args, where):
    """An image that cannot be opened when the page starts: said once, and kept."""
    plug_hpil(page, args)
    disk(page, 0, "MINE.dat", ["KEEP"])
    path, bad = "/persist/hpil/MINE.dat", b"no disk " * 512
    page.evaluate("""async ([path, bytes]) => { await saveSession(); saveCoreSettings(); await persistDrives();
        Mod.FS.writeFile(path, Uint8Array.from(bytes)); await persistDrives(); }""", [path, list(bad)])
    page.reload()
    ready(page, args)
    page.wait_for_timeout(5000)          # the page asks for messages every 1.5 s
    said = page.evaluate("() => $('confirmdlg').open ? $('confirm-text').textContent : ''")
    check(said == "Disk image MINE.dat could not be opened. The file is kept. Pending writes may have been applied.", f"{where}: the page says {said!r}")
    if said:
        page.locator("#confirm-ok").click()
        page.wait_for_timeout(4000)
        check(not page.evaluate("() => $('confirmdlg').open"), f"{where}: only once")
    check(read(page, path) == bad, f"{where}: the file is as it was")


def journal(page, args, where):
    plug_hpil(page, args)
    path = "/persist/hpil/MINE.dat"
    disk(page, 0, "MINE.dat", ["OLDONE"])
    page.evaluate("async () => { await persistDrives(); globalThis.keepPersistDrives = persistDrives; persistDrives = async () => true; }")
    page.evaluate(drives.watch_sectors([path]))
    command(page, 'COPY TO "LATE:HDRIVE1"')
    left = read(page, path + ".journal") or b""
    check(bool(left), f"{where}: a journal is there ({len(left)} bytes)")
    old = unmarked_writes(page)
    for what, data in (("without a mark", old), ("with a mark", left)):
        if what == "with a mark" and data == old:
            print(f"  NOT TESTED {where}, {what}: this core writes none", flush=True)
            continue
        page.evaluate("""([path, data]) => { cc("emuDriveDetach", null, ["number"], [0]); removeImageFiles(path);
            Mod.FS.writeFile(path + ".journal", Uint8Array.from(data));
            globalThis.refusal = ""; try { attachDrive(0, path, false); } catch (error) { refusal = error.message; } }""", [path, list(data)])
        now, refusal = page.evaluate(STATUS, 0), page.evaluate("refusal")
        check(now["attached"] and not now["medium"], f"{where}, {what}: the drive is empty, not refused because the image does not exist {refusal!r}")
        if refusal:
            return
        command(page, "INITIALIZE NEWONE:HDRIVE1", 150000)
        page.wait_for_timeout(4000)          # the page asks for messages every 1.5 s
        said = page.evaluate("() => $('confirmdlg').open ? $('confirm-text').textContent : ''")
        if said:
            page.locator("#confirm-ok").click()
        expected = ("" if data == old else "The .journal file beside disk image MINE.dat belongs to another disk or to an older or newer copy. "
                    "It was not used and is kept as MINE.dat.journal.old.")
        check(said == expected, f"{where}, {what}: after INITIALIZE the page says {said!r}")
        ended, shown = command(page, 'COPY TO "P1:HDRIVE1"')
        check(ended and "ERR" not in shown.upper(), f"{where}, {what}: a file is written ({shown.strip()!r})")
        page.evaluate("async () => { await keepPersistDrives(); await saveSession(); saveCoreSettings(); }")
        there, image = page.evaluate(FILES), read(page, path)
        check(names(image or bytes(20)) == ["P1"], f"{where}, {what}: the new disk has its own file only, {names(image or bytes(20))} in {there}")
        if what == "with a mark":
            kept = page.evaluate("path => Mod.FS.analyzePath(path).exists ? [...Mod.FS.readFile(path)] : null", path + ".journal.old")
            check(kept is not None and bytes(kept) == data, f"{where}, {what}: the old journal is kept as .journal.old {there}")
        page.reload()
        ready(page, args)
        shown = cat(page, 1)
        check("P1" in shown and names(read(page, path)) == ["P1"], f"{where}, {what}: the same after a reload ({shown.strip()!r})")
        back = "BACKA" if data == old else "BACKB"
        command(page, f'COPY "P1:HDRIVE1" TO "{back}"')
        command(page, f"EDIT {back}")
        ended, shown = command(page, "RUN")
        check(ended and shown.strip().split()[-1:] == ["7"], f"{where}, {what}: the new file runs ({shown.strip()!r})")
        page.evaluate("() => { globalThis.keepPersistDrives = persistDrives; persistDrives = async () => true; }")


# As in a browser, a read fails later and not inside the call: the page still asks for the other files.
FAIL_READS = """() => { const get = IDBObjectStore.prototype.get;
    IDBObjectStore.prototype.get = function (key) { const asked = get.apply(this, arguments);
        if (/hpil/.test(key)) { globalThis.readsRefused = (globalThis.readsRefused || 0) + 1; const reading = this.transaction; Promise.resolve().then(() => { try { reading.abort(); } catch { /* it has ended */ } }); } return asked; }; }"""


def unread(page, args, where):
    plug_hpil(page, args)
    disk(page, 0, "MINE.dat", ["KEEP"])
    page.evaluate("async () => { await persistDrives(); await saveSession(); saveCoreSettings(); }")
    before = read(page, "/persist/hpil/MINE.dat")
    address, context = page.url, page.context
    bad = context.new_page()
    bad.add_init_script(f"({FAIL_READS})()")
    page.close()
    bad.goto(address)
    ready(bad, args)
    refused_reads, there = bad.evaluate("globalThis.readsRefused || 0"), bad.evaluate("storageReady")
    now = bad.evaluate(STATUS, 0)
    print(f"  {where}: {refused_reads} reads failed, storage ready {there}, drive 1 {now}, status {bad.evaluate('$(`status`).textContent')!r}", flush=True)
    check(refused_reads > 0, f"{where}: the reading fails")
    # The user makes a new disk in the drive that seems empty, and the page saves in every way it has.
    try:
        plug_hpil(bad, args)
    except AssertionError:
        pass
    bad.evaluate("""() => { try { Mod.FS.mkdirTree('/persist/hpil'); attachDrive(0, '/persist/hpil/MINE.dat', false); } catch (error) { console.log(error.message); } }""")
    command(bad, "INITIALIZE NEWONE:HDRIVE1", 150000)
    made = read(bad, "/persist/hpil/MINE.dat")
    bad.evaluate("async () => { await persistDrives(); await saveSession(); await syncPersist(); saveCoreSettings(); }")
    print(f"  {where}: in that page the image is {'not there' if made is None else 'the old one' if made == before else 'a new one'}", flush=True)
    page = context.new_page()       # first: Firefox opens none when its last one is closed
    bad.close(run_before_unload=True)
    page.wait_for_timeout(1000)
    page.goto(address)
    ready(page, args)
    check(read(page, "/persist/hpil/MINE.dat") == before, f"{where}: the stored disk is byte for byte as it was")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = parser.parse_args()
    address = args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b"
    with sync_playwright() as playwright:
        for case in ([] if args.lite else [new_user]) + [gone, refused, start, journal, unread]:
            where = f"{args.browser}, {'Lite' if args.lite else args.build}, {case.__name__.replace('_', ' ')}"
            watch(drives.LIMIT)
            with tempfile.TemporaryDirectory() as profile:
                context = getattr(playwright, args.browser).launch_persistent_context(profile, viewport={"width": 1400, "height": 1000})
                page = context.pages[0] if context.pages else context.new_page()
                page.on("pageerror", lambda error: check(False, f"{where}: page error {str(error)[:300]}"))
                try:
                    page.goto(address)
                    ready(page, args)
                    case(page, args, where)
                except Exception as error:
                    check(False, f"{where}: {type(error).__name__}: {str(error).splitlines()[0][:300]}")
                context.close()
            watch(None)
    print(f"{drives.passed} passed, {drives.failed} failed, {args.browser}, {'Lite' if args.lite else args.build}")
    return 1 if drives.failed else 0


if __name__ == "__main__":
    sys.exit(main())
