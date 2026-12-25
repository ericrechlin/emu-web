#!/usr/bin/env python3
"""The HP-71B writes to an HP-IL drive image, and everything is there afterwards.
GPL-2.0-or-later.

    python3 tools/test_emu71_drive_write.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_drive_write.py --lite FILE [--browser firefox]

A small and a large image are created as the Create button does it. The
calculator initializes each one and copies files to it, more than one commit of
the image writes. The image is detached and attached, the page is loaded again,
and a file is copied back into the calculator. A last case opens an image whose
journal was left beside it, as after a crash.
"""
import argparse
import os
import struct
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_emu71_main_ram import prompt

LIMIT = 420     # seconds for one case: a stopped calculator can also stop the page
passed, failed = 0, 0


def check(ok, text):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(("PASS " if ok else "FAIL ") + text, flush=True)


def stop():
    print("FAIL the page or the calculator stopped: no answer in time", flush=True)
    os._exit(1)


# Types a line, as Paste does it, and waits until the calculator rests again.
COMMAND = """async ([text, limit]) => {
  await pressKeys([27]);
  cc("emuSetPasteText", null, ["string"], [text]);
  cc("emuStackPaste", null, [], []);
  await pressKeys([13]);
  let rest = 0;
  const ended = await waitUntil(() => (rest = Mod._emuIsAsleep() ? rest + 1 : 0) > 12, limit);
  lastCopied = "";
  cc("emuStackCopy", null, [], []);
  return [Boolean(ended), lastCopied];
}"""


def command(page, text, limit=60000):
    ended, shown = page.evaluate(COMMAND, [text, limit])
    if not ended or "ERR" in shown.upper():
        print(f"  {text}: {'ended' if ended else 'NOT ENDED'}, display {shown!r}", flush=True)
    return ended, shown


def names(image):
    """The files in the directory of a LIF image."""
    start, count = struct.unpack(">I", image[8:12])[0], struct.unpack(">I", image[16:20])[0]
    found = []
    for at in range(start * 256, min((start + count) * 256, len(image)), 32):
        kind = image[at + 10:at + 12]
        if kind == b"\xff\xff":
            break
        if kind != b"\0\0":
            found.append(image[at:at + 10].decode("latin1").strip())
    return found


def status(page):
    return page.evaluate("() => driveStatus(0)")


def read(page, path):
    data = page.evaluate("path => Mod.FS.analyzePath(path).exists ? [...Mod.FS.readFile(path)] : null", path)
    return None if data is None else bytes(data)


def ready(page, args):
    if args.lite:
        page.locator("#stack-link").wait_for(timeout=60000)
        page.wait_for_function("() => { try { return EMU === 'emu71' && Boolean(C.docAvail()); } catch (e) { return false; } }", timeout=60000)
        page.wait_for_timeout(1000)
    else:
        page.wait_for_function("globalThis.__emuwebReady && EMU === 'emu71'", timeout=90000)
    prompt(page)


def write_files(page, count):
    for line in ('10 DISP "DISC OK"', "20 END"):
        command(page, line)
    return all(command(page, f'COPY TO "P{n}:HDRIVE1"')[0] for n in range(count))


def case(browser, args, sectors, where):
    watch = threading.Timer(LIMIT, stop)
    watch.daemon = True
    watch.start()
    context = browser.new_context()
    page, errors = context.new_page(), []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    address = args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b"
    page.goto(address)
    ready(page, args)
    path = f"/persist/hpil/W{sectors}.dat"
    made = page.evaluate("""([path, sectors]) => { Mod.FS.mkdirTree('/persist/hpil');
        const ok = cc("emuDriveCreate", "number", ["number", "string", "number"], [0, path, sectors]);
        if (ok) rememberDrive(path); return ok; }""", [path, sectors])
    check(made, f"{where}: the image is created")
    wanted = [f"P{n}" for n in range(8)]
    ended, _ = command(page, "INITIALIZE :HDRIVE1" + (",2000" if sectors > 10000 else ""), 150000)
    check(ended and status(page)["result"] == 0 and status(page)["files"] == 0, f"{where}: INITIALIZE ends and leaves an empty disk")
    check(write_files(page, len(wanted)) and status(page)["files"] == len(wanted), f"{where}: COPY writes {len(wanted)} files ({status(page)['files']})")
    stored = page.evaluate("async () => persistDrives()")
    check(stored and names(read(page, path)) == wanted, f"{where}: the image holds them after saving")

    # A journal beside an image, as a crash leaves it.
    page.evaluate("() => { globalThis.keepPersistDrives = persistDrives; persistDrives = async () => true; }")
    command(page, 'COPY TO "LATE:HDRIVE1"')
    image, journal = read(page, path), read(page, path + ".journal")
    page.evaluate("() => { persistDrives = keepPersistDrives; }")
    check(journal and "LATE" not in names(image), f"{where}: the last file is still in the journal only ({len(journal or b'')} bytes)")
    if journal:
        page.evaluate("""([path, image, journal]) => { cc("emuDriveDetach", null, ["number"], [0]);
            Mod.FS.writeFile(path, new Uint8Array(image)); Mod.FS.writeFile(path + '.journal', new Uint8Array(journal));
            attachDrive(0, path, false); }""", [path, list(image), list(journal)])
        check(status(page)["files"] == len(wanted) + 1 and names(read(page, path)) == [*wanted, "LATE"],
              f"{where}: attaching the image takes the journal in")

    page.evaluate("""path => { cc("emuDriveDetach", null, ["number"], [0]); attachDrive(0, path, false); }""", path)
    check(status(page)["files"] == len(wanted) + 1, f"{where}: detached and attached, all files are there")
    check(page.evaluate("async () => persistDrives()"), f"{where}: the browser stores the image")
    page.reload()
    ready(page, args)
    now = status(page)
    check(now["attached"] and now["files"] == len(wanted) + 1, f"{where}: the page loaded again, all files are there")
    command(page, 'COPY "P3:HDRIVE1" TO "BACK"')
    command(page, 'EDIT BACK')
    ended, shown = command(page, "RUN")
    check(ended and "DISC OK" in shown, f"{where}: a file copied back runs ({shown.strip()!r})")
    check(not errors, f"{where}: no error in the page {errors[:2]}")
    context.close()
    watch.cancel()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--sectors", type=int, nargs="+", default=[512, 64000])
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("give --lite FILE or --base URL")
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for sectors in args.sectors:
            where = f"{args.browser}, {'Lite' if args.lite else args.build}, {sectors * 256 // 1024} KB"
            try:
                case(browser, args, sectors, where)
            except Exception as error:     # the next image is still tried
                check(False, f"{where}: {type(error).__name__}: {str(error).splitlines()[0][:300]}")
    print(f"{passed} passed, {failed} failed, {args.browser}, {'Lite' if args.lite else args.build}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
