#!/usr/bin/env python3
"""HP-71B: Paste goes into a line with the cursor, and never into a running command.

While COPY writes a file to a drive, ON and then Paste broke the COPY off: the disk listed the
file, and most of it was what had been on the disk before. Paste now waits for the command line or
an INPUT, and says that the calculator is busy when that does not come. It still switches a
calculator on, and still ends a text that is shown until a key is pressed.

    python3 tools/test_emu71_paste.py --base http://127.0.0.1:8123 [--build coop]
    python3 tools/test_emu71_paste.py --lite emuweb-lite-hp71b.html
    python3 tools/test_emu71_paste.py --base http://127.0.0.1:8123 --large-screen

Needs the ROM of the HP-71B, without it the test is skipped. GPL-2.0-or-later.
"""
import argparse
import base64
import struct
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

import topbar_controls
from test_emu71_drive_write import command, plug_hpil, ready

SECTORS = 40        # of the file that is copied: about four seconds
FREE = b"\xa5" * 256
PATH = "/persist/hpil/PASTE.dat"
NEXT = 'DISP "NEXT"'
failures = []


def check(ok, text):
    print(("PASS " if ok else "FAIL ") + text, flush=True)
    if not ok:
        failures.append(text)


def disk():
    """An empty LIF disk. Its free sectors hold a pattern, so that a sector nobody wrote is seen."""
    image = bytearray(b"\xff" * 18 * 256 + FREE * 400)
    image[:512] = bytes(512)
    image[:36] = struct.pack(">H6sIHHIHHIII", 0x8000, b"PASTE ", 2, 0x1000, 0, 16, 1, 0, 1, 1, 418)
    return bytes(image)


def file_on(image, name):
    """The sectors of a file, None when the directory does not list it."""
    for at in range(512, 18 * 256, 32):
        entry, kind, first, size = struct.unpack(">10sHII", image[at:at + 20])
        if kind == 0xFFFF:
            return None
        if kind and entry.decode("latin1").strip() == name:
            return [image[(first + n) * 256:(first + n + 1) * 256] for n in range(size)]
    return None


def fresh_disk(page):
    command(page, "")
    page.evaluate("""([path, text]) => {
      Mod.FS.mkdirTree("/persist/hpil");
      cc("emuDriveDetach", null, ["number"], [0]);
      Mod.FS.writeFile(path, Uint8Array.from(atob(text), c => c.charCodeAt(0)));
      return attachDrive(0, path, false);
    }""", [PATH, base64.b64encode(disk()).decode()])
    page.wait_for_timeout(400)


def disk_now(page):
    page.evaluate("async () => persistDrives()")
    return base64.b64decode(page.evaluate("""path => { const b = Mod.FS.readFile(path); let s = "";
      for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192));
      return btoa(s); }""", PATH))


# A line is typed and ENTER pressed, and after `wait` ms come ON (if wanted) and the page's own Paste.
# The answer: how long Paste held the page, what the page says and what the display shows after it.
PASTE = """async ([line, wait, on, text]) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  if (line) {
    cc("emuSetPasteText", null, ["string"], [line]); cc("emuStackPaste", null, [], []);
    await pressKeys([13]);
  }
  await sleep(wait);
  if (on) await pressKeys([27]);
  Object.defineProperty(navigator, "clipboard", {value: {readText: async () => text}, configurable: true});
  window.prompt = () => text;
  status(""); const before = performance.now();
  const done = $("b-paste").onclick();
  if ($("pastedlg")?.open) { $("paste-text").value = text; $("paste-ok").click(); }   // no clipboard here
  await done;
  const held = Math.round(performance.now() - before);
  await sleep(300);
  lastCopied = ""; const said = $("status").textContent; cc("emuStackCopy", null, [], []);
  return {held, said, shown: lastCopied};
}"""


def rest(page):
    """The calculator is at rest. The cursor wakes it for a moment at each blink, so not for long at a time."""
    return page.evaluate("""async () => { let n = 0;
      return Boolean(await waitUntil(() => (n = Mod._emuIsAsleep() ? n + 1 : 0) > 12, 30000)); }""")


def paste(page, line="", wait=0, on=False, text=NEXT):
    got = page.evaluate(PASTE, [line, wait, on, text])
    got["busy"] = "busy" in got["said"]
    return got


def during_copy(page, want):
    for name, wait, on in (("ON and Paste after 1 s", 1000, True), ("ON and Paste after 2 s", 2000, True), ("Paste after 1 s", 1000, False)):
        fresh_disk(page)
        got = paste(page, 'COPY "BIGF" TO "AFTER:HDRIVE1"', wait, on)
        rested = rest(page)
        page.wait_for_timeout(1000)
        now = file_on(disk_now(page), "AFTER")
        right = sum(a == b for a, b in zip(now or [], want))
        check(rested, f"{name}: the calculator comes to rest")
        check(right == len(want), f"{name} of a COPY to the disk: {right} of {len(want)} sectors of the file are right")
        check(got["busy"] or NEXT in got["shown"], f"{name}: the page says that the calculator is busy, or the text is in the line: {got}")
        check(got["held"] < 5000, f"{name}: the page answers again after {got['held']} ms")


def other_states(page):
    command(page, "")
    got = paste(page, "WAIT 4", 700)
    check(got["busy"] and NEXT not in got["shown"], f"a command runs: busy, and nothing is written into it: {got}")
    rest(page)
    command(page, "")
    got = paste(page, 'DISP "HELLO" @ WAIT 4', 1500)
    check(got["busy"] and NEXT not in got["shown"], f"a command runs behind a DISP: busy, and nothing is written into it: {got}")
    rest(page)
    page.wait_for_timeout(2500)
    command(page, "")
    got = paste(page, "RUN LOOP", 1000)
    check(got["busy"] and got["held"] < 5000, f"a program runs without an end: busy, and the page goes on: {got}")
    page.evaluate("() => pressKeys([27])")
    rest(page)

    command(page, "DELAY 8,.1")
    for name, line in (("DISP with a long DELAY", 'DISP "HELLO"'), ("LIST with a long DELAY", "LIST ASKS")):
        command(page, "")
        got = paste(page, line, 1200)
        check(got["held"] < 5000 and (NEXT not in got["shown"] if got["busy"] else got["shown"].endswith(NEXT)), f"{name}: busy and nothing written, or the text is in the line: {got}")
        page.evaluate("() => pressKeys([27])")
        rest(page)
    command(page, "DELAY .5,.1")
    command(page, "RUN HALT")
    got = paste(page)
    check(not got["busy"] and got["shown"].endswith(NEXT), f"a program stands at PAUSE: the text is in the line: {got}")
    command(page, "END")

    command(page, "")
    got = paste(page)
    check(not got["busy"] and got["shown"].endswith(NEXT), f"the empty command line: the text is there: {got}")
    command(page, "")
    page.evaluate("() => { cc('emuSetPasteText', null, ['string'], ['DISP 1;']); cc('emuStackPaste', null, [], []); }")
    got = paste(page, text="2")
    check(not got["busy"] and got["shown"].endswith("DISP 1;2"), f"a line that was begun: the text comes behind it: {got}")
    for name, line in (("a result is shown", "VER$"), ("a text is shown", 'DISP "HELLO"'), ("an error was shown, the cursor stands at it", "FOO BAR")):
        command(page, "")
        got = paste(page, line, 2500)
        check(not got["busy"] and got["shown"].endswith(NEXT), f"{name}: the text is in the line: {got}")
    command(page, "")
    got = paste(page, "RUN ASKS", 1500, text="77")
    check(not got["busy"] and got["shown"].endswith("77"), f"a program waits at INPUT: the text is there: {got}")
    page.evaluate("() => pressKeys([13])")
    rest(page)
    shown = command(page, "DISP A+1")[1]
    check("78" in shown, f"the program took it: {shown!r}")
    command(page, "")
    page.evaluate("""async () => { cc("emuSetPasteText", null, ["string"], ["BYE"]); cc("emuStackPaste", null, [], []); await pressKeys([13]); }""")
    page.wait_for_timeout(1500)
    check(not page.evaluate("() => C.displayOn()"), "the calculator is off")
    got = paste(page)
    check(not got["busy"] and page.evaluate("() => C.displayOn()") and got["shown"].endswith(NEXT), f"it is switched on, and the text is in the line: {got}")
    command(page, "")


def large_screen(page):
    """A new calculator on the Large Screen face, whose display is a video interface on the loop."""
    face = "real71b-terminal.kml"
    topbar_controls.select(page, "#skin", face)
    page.wait_for_function("face => currentModel?.kml === face && Mod.UTF8ToString(Mod._getCurrentKml()).endsWith(face)", arg=face, timeout=60000)
    topbar_controls.click(page, "#b-new")
    page.locator("#confirm-ok").click()
    page.wait_for_timeout(3000)
    rest(page)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--large-screen", action="store_true", help="with the Large Screen face, for --base")
    args = parser.parse_args()
    if bool(args.base) == bool(args.lite):
        parser.error("give --base URL or --lite FILE")
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        page = browser.new_context(viewport={"width": 1200, "height": 900}).new_page()
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(f"{args.base}/?build={args.build}&sessions=off#71b" if args.base else args.lite.resolve().as_uri() + "?sessions=off")
        ready(page, args)
        if args.large_screen:
            large_screen(page)
        plug_hpil(page, args)
        for line in ("10 GOTO 10", "NAME LOOP", "EDIT ASKS", "10 INPUT A", "20 END", "EDIT HALT", "10 PAUSE", "20 END", "EDIT KEEP", f"CREATE DATA BIGF,{SECTORS},256",
                     "ASSIGN #1 TO BIGF", f"FOR I=0 TO {SECTORS - 1} @ PRINT #1,I;I,I+1000 @ NEXT I", "ASSIGN #1 TO *"):
            command(page, line)
        if args.large_screen:
            command(page, 'DISP "ON THE GLASS"')
            page.wait_for_timeout(1000)
            glass = page.evaluate("() => Mod.UTF8ToString(Mod._emuTerminalText())")
            lines = [line.strip() for line in glass.split("\n") if line.strip()]
            check("ON THE GLASS" in lines, f"the Large Screen shows what the HP-71B displays: {lines[-4:]}")
        fresh_disk(page)
        command(page, 'COPY "BIGF" TO "AFTER:HDRIVE1"')
        page.wait_for_timeout(1500)
        rest(page)
        want = file_on(disk_now(page), "AFTER") or []
        check(len(want) == SECTORS and FREE not in want, f"an undisturbed COPY writes the whole file: {len(want)} sectors, {want.count(FREE)} of them not written")
        during_copy(page, want)
        other_states(page)
    print(f"{len(failures)} failure(s)", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
