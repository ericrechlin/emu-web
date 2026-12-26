#!/usr/bin/env python3
"""Two tabs with the same disk image of the HP-71B: neither loses the file that the other one wrote.
GPL-2.0-or-later.

    python3 tools/test_two_tabs_disk.py --base URL [--browser firefox] [--rounds 5]
    python3 tools/test_two_tabs_disk.py --lite FILE

Each tab copies a program to the disk. Afterwards the images in the browser's storage hold both files, whole.
When that takes two images, one message names both.
"""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_drive_from_1_0 as disks
import test_emu71_drive_write as drives
from test_emu71_cut_disk import put, stored, whole
from test_emu71_drive_write import check, command, plug_hpil, ready, status, watch
from test_two_tabs_card import TOLD, hold

# The images as stored. Each Lite page has a database of its own name, which its getDB knows.
IMAGES = """async () => { const db = await new Promise(done => { Mod.IDBFS.getDB("/persist", (error, db) => done(db)); });
    const files = await new Promise(done => { const out = {}, ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").openCursor();
        ask.onsuccess = () => { const at = ask.result; if (!at) return done(out);
            if (/^\\/persist\\/hpil\\/./.test(at.key)) out[at.key.split("/").pop()] = at.value.contents; at.continue(); }; });
    return Promise.all(Object.entries(files).map(([name, data]) => new Promise(done => { const read = new FileReader();
        read.onload = () => done([name, read.result.split(",")[1] || ""]); read.readAsDataURL(new Blob([data])); }))); }"""


def images(page):
    import base64
    return {name: base64.b64decode(data) for name, data in page.evaluate(IMAGES)}


def round_(context, args, order):
    first = context.new_page()
    first.goto(args.address)
    ready(first, args)
    plug_hpil(first, args)
    for line in ("10 REM 'A PROGRAM'", "NAME KEEP", "EDIT KEEP"):
        command(first, line)
    first.evaluate("async () => saveBeforeSwitch()")
    put(first, whole(), b"")
    first.reload()
    ready(first, args)
    first.wait_for_function("() => !resumeGuardTripped(currentModel.modelId)")
    hold(first)
    second = context.new_page()
    second.goto(args.address)
    ready(second, args)
    hold(second)
    if args.lite:       # its saves are other ones, and each would store the images too
        for page in (first, second):
            page.evaluate("async () => { saveSession = async () => true; await persistQueue; }")
    for page in (first, second):
        # Stop the periodic flush before either COPY. Both tabs must see
        # the same initial bytes. Only these explicit saves decide the order.
        assert page.evaluate("""async () => {
            if (!await persistDrives()) return false;
            globalThis.writeDisk = persistDrives;
            persistDrives = async () => true;
            return true;
        }""")
    good = all(status(page)["files"] == 40 for page in (first, second))
    expected = {}
    for page, name in (first, "FIRST"), (second, "SECOND"):
        ended, shown = command(page, f'COPY "KEEP" TO "{name}:HDRIVE1"')
        good = good and ended and "ERR" not in shown.upper()
        page.evaluate("cc('emuDriveFlush', null, [], [])")
        expected[name] = disks.contents(stored(page))
        good = good and bool(expected[name].get(name)) and len(expected[name]) == 41
    if not good:
        print(f"VOID {order}: the two tabs did not both write to the disk", flush=True)
        return False
    if order == "the same moment":
        for page in (first, second):
            page.evaluate("() => { globalThis.stored = writeDisk(); }")
        for page in (first, second):
            assert page.evaluate("async () => stored")
    else:
        for page in (first, second) if order == "first tab, second tab" else (second, first):
            assert page.evaluate("async () => writeDisk()")
    for page in (first, second):
        page.wait_for_timeout(2500)
        assert page.evaluate("async () => writeDisk()")
    there = {name: disks.contents(data) if not name.endswith((".journal", ".old")) and len(data) > 768 else None for name, data in images(first).items()}
    disk = {name: sorted(set(found) & {"FIRST", "SECOND"}) for name, found in there.items() if found is not None}
    said = [text for page in (first, second) for text in page.evaluate("told") if any(name in text for name in disk)]
    print(f"      stored {disk}, all files {sorted(there)}, said {said}", flush=True)
    lost = [name for name, files in expected.items() if files not in there.values()]
    check(not lost, f"{order}: both files are stored {'LOST: ' + ', '.join(lost) if lost else ''}")
    check(len(disk) == 2 and sum(all(name in text for name in disk) for text in said) == 1, f"{order}: two images only with one message that names both")
    for page in (first, second):
        page.close()
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("give --lite FILE or --base URL")
    args.address = args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b"
    void = 0
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for number in range(args.rounds):
            for order in ("first tab, second tab", "second tab, first tab", "the same moment"):
                watch(drives.LIMIT)
                with browser.new_context(viewport={"width": 1200, "height": 900}) as context:
                    context.add_init_script(TOLD)
                    void += not round_(context, args, order)
    watch(None)
    print(f"{drives.passed} passed, {drives.failed} failed, {void} void, {args.browser}{', Lite' if args.lite else ''}")
    return 1 if drives.failed or void or not drives.passed else 0


if __name__ == "__main__":
    sys.exit(main())
