#!/usr/bin/env python3
"""Close the second tab before the periodic drive flush. GPL-2.0-or-later."""
import argparse
import traceback

from playwright.sync_api import sync_playwright

from browser_helpers import open_page
from test_emu48_sd_card import Calculator
from test_emu71_cut_disk import put, stored, whole
from test_emu71_drive_from_1_0 import contents
from test_emu71_drive_write import command, plug_hpil, ready, status
from test_two_tabs_card import hold
from test_two_tabs_disk import images
from test_two_tabs_sd import mount, put as put_sd

HASH = """async name => {
    const data = Mod.FS.readFile(SD_DIR + '/' + name);
    const hash = await crypto.subtle.digest("SHA-256", data);
    return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
}"""


def close(page):
    with page.expect_event("close"):
        page.close(run_before_unload=True)


def reopen(context, args):
    page = open_page(context, args.base + "/#42s")
    page.wait_for_function("storageReady")
    page.wait_for_timeout(500)
    return page


def disk(context, args):
    def start():
        page = context.new_page()
        page.goto(args.base + "/?build=threads#71b")
        ready(page, args)
        page.wait_for_function("!resumeGuardTripped(currentModel.modelId)")
        hold(page)
        return page

    a = start()
    plug_hpil(a, args)
    for line in ("10 REM 'A PROGRAM'", "NAME KEEP", "EDIT KEEP"):
        assert command(a, line)[0]
    assert a.evaluate("saveBeforeSwitch()")
    put(a, whole(), b"")
    a.evaluate("() => { saveSession = async () => false; }")
    a.close()
    a, b = start(), start()
    for page in (a, b):
        assert status(page)["files"] == 40
        assert page.evaluate("persistDrives()")
    # A stores a file. B has loaded the old disk and changes the same sectors.
    assert command(a, 'COPY "KEEP" TO "FIRST:HDRIVE1"')[0]
    assert a.evaluate("persistDrives()")
    first = contents(stored(a))
    assert len(first) == 41 and first["FIRST"]
    b.evaluate("""() => {
        globalThis.flushDisk = persistDrives;
        persistDrives = async () => true;
    }""")
    assert command(b, 'COPY "KEEP" TO "SECOND:HDRIVE1"')[0]
    b.evaluate("cc('emuDriveFlush', null, [], [])")
    second = contents(stored(b))
    assert len(second) == 41 and second["SECOND"]
    b.wait_for_timeout(300)
    b.evaluate("() => { persistDrives = flushDisk; }")
    close(b)
    a.wait_for_timeout(700)
    fresh = reopen(context, args)
    disks = {k: contents(data) for k, data in images(fresh).items() if ".journal" not in k}
    found = {k: sorted({"FIRST", "SECOND"}.intersection(v)) for k, v in disks.items()}
    print("HP-IL after close", args.browser, fresh.evaluate("BUILD") or "dev", found, flush=True)
    assert first in disks.values(), ("A gone", found)
    assert second in disks.values(), ("B gone", found)
    assert len(disks) == 2, found
    assert sorted(fresh.evaluate("hpilLibrary()")) == sorted(disks)
    print("PASS disk close", args.browser, found, flush=True)


def sd(context, args):
    def start():
        return Calculator(context, args.base, "50g", "threads&sessions=off")

    a = start()
    mount(a, "shared.img", 16)
    put_sd(a, "BASESD", 123)
    b = start()
    mount(b, "shared.img")
    assert b.rpl("CLEAR :3:BASESD RCL") == "123"
    assert b.page.evaluate("persistSdWrites()")
    put_sd(a, "WEBSD", 111)
    first = a.page.evaluate(HASH, "shared.img")
    b.page.evaluate("""() => {
        globalThis.flushSd = persistSdWrites;
        persistSdWrites = async () => true;
    }""")
    assert b.rpl("CLEAR 222 :3:WEBSD STO :3:WEBSD RCL") == "222"
    second = b.page.evaluate(HASH, "shared.img")
    assert first != second
    b.page.wait_for_timeout(300)
    assert b.page.evaluate("""() => {
        persistSdWrites = flushSd;
        return (Mod._emuSdCardWrites() >>> 0) !== sdPersistedWrites;
    }""")
    close(b.page)
    a.page.wait_for_timeout(700)
    fresh = reopen(context, args)
    names = sorted(fresh.evaluate("sdLibrary()"))
    found = {name: fresh.evaluate(HASH, name) for name in names}
    print("SD after close", args.browser, fresh.evaluate("BUILD") or "dev", "111", first, "222", second, found, flush=True)
    assert names == ["shared-1.img", "shared.img"], ("missing SD image", names)
    assert found == {"shared.img": first, "shared-1.img": second}
    for name, wanted in zip(names, ("222", "111")):
        calc = start()
        mount(calc, name)
        assert calc.rpl("CLEAR :3:BASESD RCL") == "123"
        got = calc.rpl("CLEAR :3:WEBSD RCL")
        assert got == wanted, (name, wanted, got)
        calc.page.close()
    print("PASS SD close", args.browser, names, "111 and 222", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    args = parser.parse_args()
    args.base, args.lite, args.build = args.base.rstrip("/"), None, "threads"
    failures = 0
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for test in (sd, disk):
            with browser.new_context(viewport={"width": 1320, "height": 950}) as context:
                try:
                    test(context, args)
                except Exception as exc:
                    failures += 1
                    traceback.print_exc()
                    print("FAIL", test.__name__, "close", args.browser, str(exc)[:190], flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
