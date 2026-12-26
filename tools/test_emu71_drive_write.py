#!/usr/bin/env python3
"""The HP-71B writes to an HP-IL drive image, and everything is there afterwards.
GPL-2.0-or-later.

    python3 tools/test_emu71_drive_write.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_drive_write.py --lite FILE [--browser firefox]

A small and a large image are created as the Create button does it. The
calculator initializes each one, copies files to it and then writes in a program
until the image is committed in the middle of it, which happens every 256 sectors.
The page saves the drives all the time while the calculator initializes and copies.
An image is opened whose journal was left beside it, as after a crash. The image
is detached and attached, the page is loaded again, and a file is copied back.
"""
import argparse
import os
import struct
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_emu71_main_ram import prompt


def watch_sectors(paths):
    # One pwrite per sector. The append can start with three records for
    # identifying the image and the former bytes of this sector. Just the
    # last record is the write. A commit marker repeats it without a write.
    return """() => {
      const write = Mod.FS.write, paths = %s;
      globalThis.sectorWrites = paths.map(() => 0);
      globalThis.writtenSectors = [];
      Mod.FS.write = function (stream, buffer, offset, length, ...rest) {
        const done = write.call(this, stream, buffer, offset, length, ...rest);
        const drive = paths.indexOf(stream.path || Mod.FS.getPath(stream.node));
        if (drive >= 0 && done === length && length > 0 && length %% 276 === 0) {
          const at = offset + length - 276;
          const bytes = new DataView(buffer.buffer, buffer.byteOffset + at, 276);
          if (bytes.getUint32(0) === 0x4c4a524e && bytes.getUint8(5) === 1 && bytes.getUint16(6) !== 0xffff) {
            const sector = bytes.getUint32(12);
            const data = btoa(String.fromCharCode(...new Uint8Array(buffer.buffer, buffer.byteOffset + at + 16, 256)));
            ++sectorWrites[drive];
            if (globalThis.wrote) wrote(drive, sector, data);
            else writtenSectors.push([sector, data]);
          }
        }
        return done;
      };
    }""" % [path + ".journal" for path in paths]


LIMIT = 420     # seconds for one case: a stopped calculator can also stop the page
passed, failed = 0, 0


def check(ok, text):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(("PASS " if ok else "FAIL ") + text, flush=True)


def stop():
    print("FAIL the page or the calculator stopped: no answer in time", flush=True)
    os._exit(1)


watching = None


def watch(seconds):
    """Ends the test when the calculator or the page has stopped for good; None: no longer."""
    global watching
    if watching:
        watching.cancel()
    watching = threading.Timer(seconds, stop) if seconds else None
    if watching:
        watching.daemon = True
        watching.start()


# Types a line, as Paste does it, and waits until the calculator has carried it out and rests again.
# Paste writes into the display's memory. While the calculator is still busy with the ON key or the
# line before, the text can be cleared again, and ENTER finds an empty line. So: the empty prompt first,
# then the text must stand in the display, and after ENTER it must be gone. A CPU at rest is not the end
# either, it also rests within a command: the end is the cursor in a line, or a text that waits for a key.
COMMAND = """async ([text, limit]) => {
  const display = () => { const n = Mod.UTF8ToString(Mod._emuMemRead(0x2f480, 192)); let s = "";
    for (let i = 0; i < n.length; i += 2) s += String.fromCharCode(parseInt(n[i + 1] + n[i], 16)); return s; };
  const empty = () => C.displayOn() && Mod._emuIsAsleep() && Mod.UTF8ToString(Mod._emuMemRead(0x2f47e, 4)) === "10E3";
  const waits = () => { const [cursor, text] = Mod.UTF8ToString(Mod._emuMemRead(0x2f479, 2)); return !(parseInt(cursor, 16) & 4) || Boolean(parseInt(text, 16) & 4); };
  const still = async (what, looks, ms) => { let n = 0; return waitUntil(() => (n = what() ? n + 1 : 0) >= looks, ms); };
  const typed = (">" + text).slice(0, 94), stands = () => display().startsWith(typed), notes = [];
  let there = false;
  for (let tries = 0; tries < 8 && !there; tries++) {
    await pressKeys([27]);
    if (!await still(empty, 3, 3000)) { notes.push("no empty prompt"); continue; }
    cc("emuSetPasteText", null, ["string"], [text]);
    cc("emuStackPaste", null, [], []);
    there = !text || await still(stands, 3, 2000);
    if (!there) notes.push("the text did not stay in the display");
  }
  if (!there) return [false, display().replace(/\\0.*/, ""), notes];
  await pressKeys([13]);
  const ended = await still(() => Mod._emuIsAsleep() && waits() && (!text || !stands()), 13, limit);
  lastCopied = "";
  cc("emuStackCopy", null, [], []);
  return [Boolean(ended), lastCopied, notes];
}"""


def command(page, text, limit=60000):
    ended, shown, notes = page.evaluate(COMMAND, [text, limit])
    if notes:
        print(f"  {text}: typed again: {', '.join(notes)}", flush=True)
    if not ended or "ERR" in shown.upper():
        print(f"  {text}: {'ended' if ended else 'NOT ENDED'}, display {shown!r}", flush=True)
    return ended, shown


# What the calculator and the drives do while a command does not end. The drives answer
# only when no other thread holds them.
STANDS = """async () => {
  const drives = [0, 1].map(n => driveStatus(n)).map(s => `${s.attached}/${s.medium}/${s.result}/${s.files}`).join(' ');
  let asleep = 0;
  const seen = new Set();
  for (let i = 0; i < 40; i++) { asleep += Mod._emuIsAsleep() ? 1 : 0; seen.add($("screen").toDataURL()); await new Promise(r => setTimeout(r, 50)); }
  return `drives ${drives}, asleep in ${asleep} of 40 looks, ${seen.size} different displays, state ${Mod._getState()}, ` +
    `page ${document.visibilityState}, dialogs ${document.querySelectorAll('dialog[open]').length}, status '${$("status").textContent}'`;
}"""


def cat(page, number, limit=20):
    """The first file CAT shows; its heading stands in the display until the drive has answered."""
    begun = time.monotonic()
    shown = command(page, f"CAT :HDRIVE{number}", 20000)[1]
    read = time.monotonic()
    heading = told = False
    # Nothing can be copied while the calculator works or the display is clear: no answer, look again.
    while (not shown.strip() or shown.split()[:2] == ["NAME", "S"]) and time.monotonic() - read < limit:
        if not shown.strip():
            print(f"  CAT of drive {number}: the copy of the display is empty after {time.monotonic() - begun:.1f} s", flush=True)
        else:
            heading = True
        if heading and not told and time.monotonic() - read > 5:
            told = True
            print(f"  CAT of drive {number} stands at its heading:", page.evaluate(STANDS), flush=True)
        page.wait_for_timeout(200)
        shown = page.evaluate("""() => { lastCopied = ""; cc("emuStackCopy", null, [], []); return lastCopied; }""")
    if heading:
        print(f"  CAT of drive {number}: the heading was read after {read - begun:.1f} s, {shown.strip()!r} {time.monotonic() - read:.1f} s later", flush=True)
    return shown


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


def ready(page, args, first=None):
    if args.lite:
        page.locator("#stack-link").wait_for(timeout=60000)
        page.wait_for_function("() => { try { return EMU === 'emu71' && Boolean(C.docAvail()); } catch (e) { return false; } }", timeout=60000)
        page.wait_for_timeout(1000)
    else:
        page.wait_for_function("globalThis.__emuwebReady && EMU === 'emu71'", timeout=90000)
    if first:       # a look at the calculator before any key
        first(page)
    prompt(page)


def plug_hpil(page, args):
    """The HP-IL module in port 0, as the Ports dialog plugs it. Without it no command reaches a drive."""
    if args.lite:
        if not page.locator("select[data-port='0']").is_visible():      # the side pane can be open from the last visit
            page.locator("#stack-link").click()
    else:
        page.evaluate("() => { renderPorts(); $('portdlg').showModal(); }")
    page.locator("select[data-port='0']").select_option("hpil")
    page.locator("#port-apply").click()
    page.wait_for_function("() => !$('port-apply').disabled", timeout=30000)
    if not args.lite:
        page.evaluate("() => $('portdlg').close()")
    for _ in range(6):
        page.wait_for_timeout(500)
        prompt(page)
        shown = command(page, "VER$")[1]
        if "HPIL" in shown.upper():
            return
    raise AssertionError(f"the HP-IL module is not there: {shown!r}")


def write_files(page, count):
    for line in ('10 DISP "DISC OK"', "20 END"):
        command(page, line)
    return all(command(page, f'COPY TO "P{n}:HDRIVE1"')[0] for n in range(count))


def case(browser, args, sectors, where):
    watch(LIMIT)
    context = browser.new_context()
    page, errors = context.new_page(), []
    def failed_page(text):
        errors.append(text[:200])
        if len(errors) < 6:
            print(f"  page: {text[:300]}", flush=True)
    page.on("pageerror", lambda error: failed_page(str(error)))
    page.on("console", lambda message: message.type == "error" and failed_page(message.text))
    address = args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b"
    page.goto(address)
    ready(page, args)
    plug_hpil(page, args)
    path = f"/persist/hpil/W{sectors}.dat"
    made = page.evaluate("""([path, sectors]) => { Mod.FS.mkdirTree('/persist/hpil');
        const ok = cc("emuDriveCreate", "number", ["number", "string", "number"], [0, path, sectors]);
        if (ok) rememberDrive(path); return ok; }""", [path, sectors])
    check(made, f"{where}: the image is created")
    wanted = [f"P{n}" for n in range(8)]
    # The page saves the drives all the time, not only every 1.5 seconds, while the calculator writes.
    page.evaluate("""() => { globalThis.saves = 0;
        globalThis.saving = setInterval(() => { cc("emuDriveFlush", null, [], []); ++saves; }, 1); }""")
    ended, _ = command(page, "INITIALIZE NEWONE:HDRIVE1" + (",2000" if sectors > 10000 else ""), 150000)
    check(ended and status(page)["result"] == 0 and status(page)["files"] == 0 and status(page)["label"].strip() == "NEWONE", f"{where}: INITIALIZE ends and leaves an empty disk")
    check(write_files(page, len(wanted)) and status(page)["files"] == len(wanted), f"{where}: COPY writes {len(wanted)} files ({status(page)['files']})")
    if sectors > 10000:     # one command that writes more sectors than one commit takes
        ended, _ = command(page, 'CREATE DATA "BIG:HDRIVE1",300', 120000)
        check(ended and status(page)["result"] == 0 and status(page)["files"] == len(wanted) + 1, f"{where}: CREATE DATA writes 300 sectors")
        command(page, 'PURGE "BIG:HDRIVE1"')
    saves = page.evaluate("() => { clearInterval(saving); return saves; }")
    check(saves > 100, f"{where}: the page saved {saves} times meanwhile")
    stored = page.evaluate("async () => persistDrives()")
    check(stored and names(read(page, path)) == wanted, f"{where}: the image holds them after saving")

    # Only the calculator commits now, not the page: the journal gets shorter while the program writes.
    page.evaluate("""path => {
      globalThis.keepPersistDrives = persistDrives; persistDrives = async () => true;
      const size = () => Mod.FS.analyzePath(path).exists ? Mod.FS.stat(path).size : 0;
      let before = size(); globalThis.commits = 0; globalThis.largest = 0;
      globalThis.watching = setInterval(() => {
        const now = size(); if (now < before) ++commits; before = now; largest = Math.max(largest, now);
      }, 5);
    }""", path + ".journal")
    for line in ("EDIT LOOP", "10 FOR I=1 TO 100", '20 COPY "P1" TO "TMP:HDRIVE1"', '30 PURGE "TMP:HDRIVE1"', "40 NEXT I", "50 DISP 700+77"):
        command(page, line)
    command(page, 'COPY "P1:HDRIVE1" TO "P1"')
    ended, shown = command(page, "RUN LOOP", 240000)
    commits, largest = page.evaluate("() => { clearInterval(watching); return [commits, largest]; }")
    check(ended and "777" in shown and commits > 0, f"{where}: a program writes past a commit ({commits} commits, journal up to {largest} bytes, {shown.strip()!r})")

    # A journal beside an image, as a crash leaves it.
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
    shown = cat(page, 1)
    check("P0" in shown and "ERR" not in shown.upper(), f"{where}: CAT shows the first file ({shown.strip()!r})")
    command(page, 'COPY "P3:HDRIVE1" TO "BACK"')
    command(page, 'EDIT BACK')
    ended, shown = command(page, "RUN")
    check(ended and "DISC OK" in shown, f"{where}: a file copied back runs ({shown.strip()!r})")
    check(not errors, f"{where}: no error in the page {errors[:2]}")
    context.close()
    watch(None)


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
