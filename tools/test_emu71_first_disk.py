#!/usr/bin/env python3
"""A new HP-71B says nothing of disk images that do not exist.
GPL-2.0-or-later.

    python3 tools/test_emu71_first_disk.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_first_disk.py --lite FILE [--browser firefox]

Every face the page offers, each for a new user with nothing saved: the first start
and the second one show no question or message, and the first keys arrive. A Large
Screen face turns the drives on, with the default images HDRIVE1.DAT and HDRIVE2.DAT,
which do not exist. Control on such a face: a foreign file and a disk with a file cut
off under these names do bring the message, and that disk stays as it was. The Lite page has no Large Screen.
"""
import argparse
import base64
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_cut_disk as cut
import test_emu71_drive_write as drives
from test_emu71_drive_write import check, watch
from test_keys_after_pause import VALUE

READY = "() => { try { return EMU === 'emu71' && Boolean(LITE || globalThis.__emuwebReady) && Boolean(C.docAvail()); } catch (e) { return false; } }"
FOREIGN = "Disk image HDRIVE%d.DAT could not be opened. The file is kept. Pending writes may have been applied."


def boxes(page, seconds, close=False):
    """What stands in a box of the page in this time."""
    said = []
    for _ in range(int(seconds * 5)):
        if page.evaluate("() => $('confirmdlg').open"):
            text = page.locator("#confirm-text").text_content()
            if not said or close:
                said.append(text)
            if close:
                page.locator("#confirm-ok").click()
        page.wait_for_timeout(200)
    return said


def typed(page, keys):
    """ON and these keys from the keyboard; the line of the calculator."""
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=80)
    page.wait_for_timeout(300)
    for key in keys:
        page.keyboard.press(f"Digit{key}", delay=60)
        page.wait_for_timeout(60)
    page.wait_for_timeout(1500)
    return page.evaluate(VALUE).strip()


def load(page, address):
    page.goto("about:blank")
    page.goto(address)
    page.wait_for_function(READY, timeout=90000)


def put(page, files):
    """Files the browser holds when the page is opened the next time."""
    assert page.evaluate("""async files => { Mod.FS.mkdirTree('/persist/hpil');
      for (const [name, text] of files) Mod.FS.writeFile('/persist/hpil/' + name, Uint8Array.from(atob(text), c => c.charCodeAt(0)));
      return syncPersist(); }""", [[name, base64.b64encode(data).decode()] for name, data in files]) is not False


def one_face(page, address, face, name):
    """Whether this face turned the drives on."""
    load(page, address)
    if face:
        assert page.evaluate("kml => selectKml(kml, { fresh: true })", face), f"{face} does not start"
    line = typed(page, "123456")
    said = boxes(page, 5)
    check(said == [], f"{name}: first start, no box {said}")
    check(line.endswith("123456"), f"{name}: first start, the first keys arrive {line!r}")
    images = page.evaluate("() => Mod.UTF8ToString(Mod._emuSettingsDump())")
    on = "HDRIVE1.DAT" in images and "HDRIVE2.DAT" in images
    there = page.evaluate("() => Mod.FS.analyzePath('/persist/hpil').exists ? Mod.FS.readdir('/persist/hpil').filter(n => n[0] !== '.') : []")
    check(there == [], f"{name}: and no image was made {there}")
    page.evaluate("async () => { await saveBeforeSwitch(); saveCoreSettings(); }")
    load(page, address)
    line = typed(page, "7531")
    said = boxes(page, 5)
    now = page.evaluate("() => currentModel.kml")
    check(said == [] and (not face or now == face), f"{name}: second start, no box {said}, {now}")
    check(line.endswith("7531"), f"{name}: second start, the first keys arrive {line!r}")
    if on:
        load(page, address)
        put(page, [["HDRIVE1.DAT", b"no disk " * 512], ["HDRIVE2.DAT", b"no disk " * 512]])
        load(page, address)
        said = boxes(page, 6, close=True)
        check(said == [FOREIGN % 1, FOREIGN % 2], f"{name}: control, foreign files are told of {said}")
        image = cut.whole()
        end = len(image) // 256
        at, sector = cut.named(image, ("BIG", end, 300))
        left = cut.journal([(at, sector), (end, bytes(256))])
        put(page, [["HDRIVE1.DAT", image], ["HDRIVE1.DAT.journal", left]])
        load(page, address)
        said = boxes(page, 6, close=True)
        check(said == [FOREIGN % 1, FOREIGN % 2], f"{name}: control, a disk with a file cut off is refused and told of {said}")
        # The core completes what its journal still holds, in 1.0 too; nothing else of the file changes.
        done = bytearray(image)
        for place, data in ((at, sector), (end, bytes(256))):
            done[place * 256:place * 256 + 256] = data
        now = cut.stored(page, "/persist/hpil/HDRIVE1.DAT")
        check(now in (bytes(image), bytes(done)), f"{name}: control, and that disk is kept: {'untouched' if now == bytes(image) else 'with the journal applied' if now == bytes(done) else 'CHANGED'}")
    return on


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = parser.parse_args()
    address = args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b"
    kind = f"{args.browser}, {'Lite' if args.lite else args.build}"
    with sync_playwright() as playwright:
        faces, on, at = [None], [], 0
        while at < len(faces):
            watch(drives.LIMIT)
            with tempfile.TemporaryDirectory() as profile:      # a new user each time
                context = getattr(playwright, args.browser).launch_persistent_context(profile, viewport={"width": 1400, "height": 1000})
                page = context.pages[0] if context.pages else context.new_page()
                page.on("pageerror", lambda error: check(False, f"{kind}: page error {str(error)[:300]}"))
                if one_face(page, address, faces[at], f"{kind}, {faces[at] or 'the face of the start'}"):
                    on.append(faces[at])
                if not at and not args.lite:
                    faces += page.evaluate("() => [...$('skin').options].map(o => o.value).filter(v => v.endsWith('.kml'))")
                context.close()
            at += 1
    watch(None)
    check(args.lite or "real71b-terminal.kml" in on, f"{kind}: {len(faces)} starts, the drives were turned on by {on}")
    print(f"{drives.passed} passed, {drives.failed} failed")
    return 1 if drives.failed else 0


if __name__ == "__main__":
    sys.exit(main())
