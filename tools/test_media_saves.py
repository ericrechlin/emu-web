#!/usr/bin/env python3
"""Interrupt a save between the calculator and its drive. GPL-2.0-or-later.

The checkpoint test closes after COPY or STO, leaving just the quick copy.
The move test stops after the drive stores PURGE but before the next idle save.
"""
import argparse
import base64
from pathlib import Path

from playwright.sync_api import sync_playwright

import test_emu71_drive_from_1_0 as lif
import test_emu71_drive_write as drives
from browser_helpers import finish_memory_recovery, open_page, wait_condition
from test_emu48_sd_card import Calculator


# A kill does not run the exit handlers. Leave the drive timers running.
HOLD_IDLE = """(() => {
    const timer = window.setTimeout;
    window.setTimeout = function(f, ...args) {
      if (typeof f === 'function' && ['saveWhenIdle', 'saveWhenDue'].includes(f.name))
        return timer.call(window, (...x) => { if (!window.moving) f(...x); }, ...args);
      return timer.call(window, f, ...args);
    };
    for (const event of ['pagehide', 'beforeunload', 'visibilitychange'])
      window.addEventListener(event, e => { if (window.moving) e.stopImmediatePropagation(); }, true);
})()"""


def start_cut(page, move):
    assert page.evaluate("saveSession()")
    if move:
        page.evaluate("window.moving = true")
        return
    # The regular save waits in the queue. Also abort the site's independent closing record.
    page.evaluate("""async () => {
        await persistQueue;
        persistQueue = new Promise(() => {});
        const start = IDBDatabase.prototype.transaction;
        IDBDatabase.prototype.transaction = function(...args) {
            const tx = start.apply(this, args);
            if (args[1] === 'readwrite' && String(args[0]) === 'FILE_DATA') {
                tx.commit = () => {};
                queueMicrotask(() => tx.abort());
            }
            return tx;
        };
    }""")


def reopen(page, move):
    if move:
        assert page.evaluate("persistQueue")
    else:
        assert page.evaluate("""() => {
            if (!LITE) dispatchEvent(new Event('beforeunload'));
            dispatchEvent(new Event('pagehide'));
            return Object.keys(localStorage).some(k => /:checkpoint(:|$)/.test(k));
        }""")
    context, url = page.context, page.url
    page.close()
    return open_page(context, url)


def command(page, line):
    ended, answer = drives.command(page, line)
    assert ended and "ERR" not in answer.upper(), (line, answer)
    return answer.strip()


def disk(context, args, url):
    page = context.new_page()
    page.goto(url)
    drives.ready(page, args)
    drives.plug_hpil(page, args)
    lif.SECTORS, lif.FILES = 512, 3
    original = lif.lif_image()
    page.evaluate("""async ([path, bytes]) => {
        Mod.FS.mkdirTree(HPIL_DIR);
        Mod.FS.writeFile(path, Uint8Array.from(atob(bytes), c => c.charCodeAt(0)));
        await attachDrive(0, path, false);
        await persistDrives();
    }""", [lif.IMAGE, base64.b64encode(original).decode()])
    for line in ("10 REM 'A PROGRAM'", "NAME KEEP", "EDIT KEEP", "X=123"):
        command(page, line)
    if not args.move:
        start_cut(page, False)
    command(page, 'COPY "KEEP" TO "NEXT:HDRIVE1"')
    assert drives.status(page)["files"] == 4
    if args.move:
        command(page, 'PURGE "KEEP"')
        assert page.evaluate("persistDrives()")
        start_cut(page, True)
        command(page, 'COPY "NEXT:HDRIVE1" TO "BACK"')
        assert "BACK" in str(page.evaluate("lifSnapshot()"))
        command(page, 'PURGE "NEXT:HDRIVE1"')
        wait_condition(page, """path => {
            const s = Mod.FS.stat(path);
            return !Mod.FS.analyzePath(path + '.journal').exists &&
                imageStamp.get(path) === s.size + ':' + Number(s.mtime);
        }""", lif.IMAGE)
    else:
        page.evaluate("cc('emuDriveFlush', null, [], [])")
        command(page, "X=789")
    after = drives.read(page, lif.IMAGE)
    expected = lif.contents(original)
    assert drives.names(after) == list(expected) + ([] if args.move else ["NEXT"])
    files = lif.contents(after)
    assert all(files[name] == data for name, data in expected.items())
    page = reopen(page, args.move)
    assert drives.read(page, lif.IMAGE) == after
    if args.move:
        assert "BACK" in str(page.evaluate("lifSnapshot()")), "BACK missing from MAIN"
    else:
        assert command(page, "DISP X") == "789"
    print("PASS HP-71B", drives.names(after))


class Card(Calculator):
    def __init__(self, page, lite):
        self.page = page
        if lite and page.locator("#stack").is_hidden():
            page.locator("#stack-link").click()
        finish_memory_recovery(page, rpn=True)
        self.points = page.evaluate("async () => (await skinButtonMap(currentModel.kml)).byId")


def sd(context, args, url):
    page = open_page(context, url)
    calc = Card(page, args.lite)
    assert page.evaluate("""async () => {
        Mod.FS.mkdirTree(SD_DIR);
        const path = SD_DIR + '/test.img';
        if (!cc('emuSdCardCreate', 'number', ['string', 'number'], [path, 16]) || !await syncPersist()) return false;
        return cc('emuSdCardSelect', 'number', ['string', 'number'], [path, 1]);
    }""")
    calc.key(101, button="right")
    calc.key(13)
    page.wait_for_timeout(1700)
    assert calc.rpl("PINIT 17") == "17"
    first = "789 :3:WEBSD STO 123" if args.move else "123 :3:BASESD STO :3:BASESD RCL"
    assert calc.rpl("CLEAR " + first) == "123"
    assert page.evaluate("persistSdWrites()")
    image = "async () => [...new Uint8Array(await crypto.subtle.digest('SHA-256', Mod.FS.readFile(sdImage())))]"
    before = page.evaluate(image)
    start_cut(page, args.move)
    second = ":3:WEBSD RCL :3:WEBSD PURGE" if args.move else "789 :3:WEBSD STO :3:WEBSD RCL"
    assert calc.rpl("CLEAR " + second) == "789"
    after = page.evaluate(image)
    assert after != before
    if args.move:
        wait_condition(page, "(Mod._emuSdCardWrites() >>> 0) === sdPersistedWrites")
    page = calc.page = reopen(page, args.move)
    wait_condition(page, "Mod._emuIsAsleep() === 1")
    assert page.evaluate("sdImage().endsWith('/test.img')")
    assert page.evaluate(image) == after
    assert page.evaluate("lastCopied=null; cc('emuStackCopy',null,[],[]); lastCopied?.trim()") == "789"
    if not args.move:
        assert calc.rpl("CLEAR :3:BASESD RCL") == "123"
        assert calc.rpl("CLEAR :3:WEBSD RCL") == "789"
    print("PASS SD, stack 789")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cut", choices=("checkpoint", "move"))
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--base")
    source.add_argument("--lite", type=Path)
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    args = parser.parse_args()
    args.move = args.cut == "move"
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for case, model in [(disk, "71b"), (sd, "49gplus" if args.lite else "50g")]:
            url = ((args.lite / (model + ".html")).resolve().as_uri() if args.lite
                   else f"{args.base.rstrip('/')}/?build=threads#{model}")
            with browser.new_context(viewport={"width": 1320, "height": 950}) as context:
                if args.move:
                    context.add_init_script(HOLD_IDLE)
                case(context, args, url)
    print(f"PASS {args.browser} {args.cut} HP-IL and SD")


if __name__ == "__main__":
    main()
