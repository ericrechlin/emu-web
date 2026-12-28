#!/usr/bin/env python3
"""A disk image is changed while the HP-71B writes to its drive: neither disk is damaged.
GPL-2.0-or-later.

    python3 tools/test_emu71_drive_swap.py --base URL [--build coop] [--browser firefox]
    python3 tools/test_emu71_drive_swap.py --lite FILE [--browser firefox]

The HP-71B does not notice that a disk was changed. In the middle of a command its next block could land on the first
sector of the new one. One COPY writes to drive 1. After some of its sectors the buttons of the page's drives are used:
Attach another image, Detach, Create, Upload over the image in the drive, Delete. The page has to wait for the end of
the command. Then the old disk has the whole new file, and the other disk is as it was, byte for byte.
Then a program writes without end: each button must refuse with a message, and nothing changes. After the program was
stopped the button works.
"""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_drive_write as drive
from test_emu71_drive_close import contents
from test_emu71_drive_write import check, command, plug_hpil, read, ready

ONE, TWO, NEW = "/persist/hpil/ONE.dat", "/persist/hpil/TWO.dat", "/persist/hpil/NEW.dat"
BUSY = "The calculator is busy. Try again when it has finished or stop the program first."
SECTORS = (0, 1, 2, 3, 5, 9)
WAYS = ("attach", "detach", "create", "upload", "delete")
# Everything up to the last click, so that this one comes at the moment the test wants.
PREPARE = """async ([way, one, two]) => {
  renderDrives();
  const until = async what => { for (let i = 0; i < 400; i++) { if (what()) return; await new Promise(r => setTimeout(r, 25)); } throw new Error("VOID: the page did not ask: " + what); };
  const click = id => $(id).click();
  // After the click the choice is changed again, while the page still waits: the click counts.
  if (way === "attach") { $("drive-image-0").value = two; $("drive-ro-0").checked = true; $("drive-image-0").onchange();
    globalThis.last = () => { click("drive-attach-0"); $("drive-ro-0").checked = false; $("drive-image-0").value = one; }; }
  if (way === "detach") globalThis.last = () => click("drive-detach-0");
  if (way === "delete") { $("drive-image-0").value = one; click("drive-delete-0"); }
  if (way === "create") { click("drive-create-0"); }
  if (way === "upload") {
    const open = HTMLInputElement.prototype.click;
    HTMLInputElement.prototype.click = function () { if (this.id !== "f-drive") open.call(this); };
    click("drive-upload-0");
    HTMLInputElement.prototype.click = open;
    await until(() => !driveBusy);
    const files = new DataTransfer();
    files.items.add(new File([new Uint8Array(Mod.FS.readFile(two))], "ONE.dat"));
    $("f-drive").files = files.files;
    $("f-drive").dispatchEvent(new Event("change"));
  }
  if (["delete", "create", "upload"].includes(way)) {
    await until(() => $("confirmdlg").open);
    if (way === "create") { const name = $("confirmdlg").querySelector("input"); name.value = "NEW.dat"; name.dispatchEvent(new Event("input", { bubbles: true })); }
    globalThis.last = () => $("confirm-ok").click();
  }
}"""
# ENTER is pressed; the last click comes after that many sectors, or at once.
CLICK = """([text, sectors, one]) => new Promise(done => {
  const size = () => { const path = one + ".journal"; return Mod.FS.analyzePath(path).exists ? Mod.FS.stat(path).size : 0; };
  const say = () => ({ busy: driveBusy, message: $("drive-message").textContent });
  let before = size(), wrote = 0, then = 0, enter = 0, clicked = 0;
  setTimeout(async () => { if (text) await pressKeys([13]); enter = performance.now(); }, 0);
  const timer = setInterval(() => {
    const now = size(), t = performance.now();
    if (now > before) wrote += Math.round((now - before) / 276);
    before = now;
    if (!clicked && enter && (wrote >= sectors || t - enter > 8000)) { clicked = t; then = wrote; globalThis.last(); globalThis.asleepThen = Mod._emuIsAsleep(); return; }
    if (clicked && !driveBusy && t - clicked > 50) { clearInterval(timer); done({ then, wrote, after: Math.round(clicked - enter), took: Math.round(t - clicked), message: $("drive-message").textContent }); }
    else if (clicked && t - clicked > 20000) { clearInterval(timer); done({ then, wrote, stuck: true, message: $("drive-message").textContent }); }
  }, 2); })"""
TYPED = """async text => { cc("emuSetPasteText", null, ["string"], [text]); cc("emuStackPaste", null, [], []); await new Promise(r => setTimeout(r, 700)); }"""
STATE = """() => { cc("emuDriveFlush", null, [], []); const s = driveStatus(0); return [s.attached ? s.path : "", s.result, s.files, s.readOnly]; }"""


def sectors(image):
    """The sectors without the dates of the directory."""
    image = bytearray(image)
    first, count = int.from_bytes(image[8:12], "big"), int.from_bytes(image[16:20], "big")
    for at in range(first * 256, min((first + count) * 256, len(image)), 32):
        image[at + 20:at + 26] = bytes(6)
    while len(image) > 256 and image[-256:] == b"\xff" * 256:
        del image[-256:]
    return [bytes(image[at:at + 256]) for at in range(0, len(image), 256)]


def differ(one, two):
    if one is None or two is None:
        return "there is no image"
    one, two = sectors(one), sectors(two)
    return [n for n in range(max(len(one), len(two))) if one[n:n + 1] != two[n:n + 1]]


def put(page, one, two):
    """Both disks as they were, the first one in the drive."""
    page.evaluate("""async ([one, two, first, second, other]) => {
      cc("emuDriveDetach", null, ["number"], [0]);
      for (const path of [one, two, other]) removeImageFiles(path);
      Mod.FS.writeFile(one, new Uint8Array(first)); Mod.FS.writeFile(two, new Uint8Array(second));
      await attachDrive(0, one, false); }""", [ONE, TWO, list(one), list(two), NEW])
    command(page, "", 20000)


def swap(page, way, one, two, whole, count, where):
    put(page, one, two)
    page.evaluate(PREPARE, [way, ONE, TWO])
    page.evaluate(TYPED, "COPY BIG TO NEW:HDRIVE1")
    seen = page.evaluate(CLICK, [True, count, ONE])
    page.wait_for_timeout(2500)
    command(page, "", 20000)
    path, result, files, protected = page.evaluate(STATE)
    first, second, third = (read(page, name) for name in (ONE, TWO, NEW))
    wanted = {"attach": (TWO, whole, two), "detach": ("", whole, two), "create": (NEW, whole, two), "upload": (ONE, two, two), "delete": ("", None, two)}[way]
    if seen["message"] == BUSY:          # a slow machine: refused, and the command goes on with its disk
        wanted = (ONE, whole, two)
    good = path == wanted[0] and not seen.get("stuck") and (not path or result == 0) and differ(second, wanted[2]) == []
    good &= first is None if wanted[1] is None else differ(first, wanted[1]) == []
    good &= bool(protected) == (way == "attach" and path == TWO)
    if path == NEW:                      # new, and nothing of the command on it
        good &= files == 0 and contents(third) == {}
    check(good, f"{where}: {way} after {seen['then']} of {seen['wrote']} sectors, {seen['after']} ms after ENTER, took {seen.get('took')} ms, {seen['message']!r}: drive {[path, result, files, protected]}, "
                f"old disk differs in {None if first is None and wanted[1] is None else differ(first, wanted[1])}, other disk in {differ(second, wanted[2])}")
    return seen


def refused(page, way, one, two, where):
    put(page, one, two)
    for line in ("EDIT LOOP", "10 COPY BIG TO X:HDRIVE1", "20 PURGE X:HDRIVE1", "30 GOTO 10"):
        command(page, line)
    page.evaluate(PREPARE, [way, ONE, TWO])
    page.evaluate(TYPED, "RUN")
    seen = page.evaluate(CLICK, [True, 40, ONE])
    path = page.evaluate("driveStatus(0).path")
    check(seen["message"] == BUSY and path == ONE and seen["took"] < 6000 and read(page, NEW) is None,
          f"{where}: {way} while a program writes: {seen}, the drive has {path!r}")
    # The ON key stops the program, at the end of its statement.
    for _ in range(4):
        page.evaluate("pressKeys([27])")
        page.wait_for_timeout(1500)
    command(page, "", 20000)
    page.evaluate(STATE)
    first, second = read(page, ONE), read(page, TWO)
    files = contents(first) if first else {}
    check(files.get("OLD") == contents(one)["OLD"] and set(files) <= {"OLD", "X"} and differ(second, two) == [],
          f"{where}: {way} was refused: the disk in the drive has {sorted(files)}, the other differs in {differ(second, two)}")
    page.evaluate(PREPARE, [way, ONE, TWO])
    seen = page.evaluate(CLICK, [False, 0, ONE])
    path, protected = page.evaluate("(({ path, readOnly }) => [path, Boolean(readOnly)])(driveStatus(0))")
    check(not seen["message"] and protected == (way == "attach") and path == {"attach": TWO, "create": NEW, "upload": ONE}.get(way, ""), f"{where}: {way} after the program was stopped: {seen}, the drive has {path!r}")


def run(browser, args):
    where = f"{args.browser}, {'Lite' if args.lite else args.build}"
    context = browser.new_context()
    page = context.new_page()
    page.on("pageerror", lambda error: check(False, f"{where}: page error {str(error)[:200]}"))
    drive.watch(420)
    page.goto(args.lite.resolve().as_uri() if args.lite else f"{args.base.rstrip('/')}/?build={args.build}#71b")
    ready(page, args)
    plug_hpil(page, args)
    images = []
    # Numbers in the whole file: an empty one would look like the empty sectors of a disk.
    for line in ("CREATE DATA BIG,24,256", "ASSIGN #1 TO BIG", "FOR I=1 TO 700 @ PRINT #1;I @ NEXT I", "ASSIGN #1 TO *"):
        assert command(page, line, 150000)[0], f"VOID: {line} did not end"
    for path, name in ((TWO, "TWO"), (ONE, "OLD")):
        page.evaluate("""path => { Mod.FS.mkdirTree('/persist/hpil');
            if (!cc("emuDriveCreate", "number", ["number", "string", "number"], [0, path, 2560])) throw new Error(driveError());
            return rememberDrive(path); }""", path)
        command(page, f"INITIALIZE {name}:HDRIVE1", 150000)
        command(page, 'EDIT NOTE')
        command(page, f'10 DISP "{name}"')
        command(page, f"COPY NOTE TO {name}:HDRIVE1")
        page.evaluate(STATE)
        images.append(read(page, path))
    two, one = images
    assert sorted(contents(one)) == ["OLD"] and sorted(contents(two)) == ["TWO"], "VOID: the disks were not made"
    command(page, "COPY BIG TO NEW:HDRIVE1")
    page.wait_for_timeout(1500)
    page.evaluate(STATE)
    whole = read(page, ONE)
    assert sorted(contents(whole)) == ["NEW", "OLD"], "VOID: the file was not copied"
    assert len(differ(whole, one)) > 20, f"VOID: the file has only {len(differ(whole, one))} sectors with something in them"
    seen = []
    for way in WAYS:
        for count in SECTORS:
            drive.watch(180)
            seen.append(swap(page, way, one, two, whole, count, where))
    amid = sum(0 < one["then"] < 24 for one in seen)
    check(amid >= len(seen) // 2, f"{where}: {amid} of {len(seen)} clicks came when a part of the file was written")
    for way in WAYS:
        drive.watch(180)
        refused(page, way, one, two, where)
    drive.watch(None)
    context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("give --lite FILE or --base URL")
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        try:
            run(browser, args)
        except Exception as error:
            check(False, f"{type(error).__name__}: {str(error).splitlines()[0][:300]}")
    print(f"{drive.passed} passed, {drive.failed} failed, {args.browser}, {'Lite' if args.lite else args.build}")
    return 1 if drive.failed else 0


if __name__ == "__main__":
    sys.exit(main())
