#!/usr/bin/env python3
"""A saved HP-71B ends a byte short of a complete Large Screen.
Keep the original and the next key through a reload. GPL-2.0-or-later.
"""
import argparse
from pathlib import Path
import struct

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition
from test_emu71_drive_write import read, ready

TAG = b"Emu71+ Screen\x01\x00"
FILENAME = "Mod.UTF8ToString(Mod._getCurrentFilename())"


def put_cut_save(page, args):
    page.goto(args.base.rstrip("/") + "/?emu=emu71&build=" + args.build)
    ready(page, args)
    assert page.evaluate("selectKml('real71b-terminal.kml', { fresh: true })")
    ready(page, args)
    page.wait_for_function("!resumeGuardTripped('71B') && !regularSave.running", timeout=30000)
    page.evaluate("regularSave.running = true")
    assert page.evaluate("saveSession()")
    path = page.evaluate("sessionPath(currentModel.modelId)")
    data = read(page, path)
    start = data.rindex(TAG) + len(TAG)
    size, = struct.unpack_from("<I", data, start)
    end = start + 4 + size
    assert size > 0 and end <= len(data), (size, end, len(data))
    cut = data[:end - 1]
    assert page.evaluate("""async ([path, length]) => {
        const fs = Mod.FS, time = storedTime(path) + 1;
        fs.writeFile(path, fs.readFile(path).slice(0, length));
        fs.utime(path, time, time);
        saveSession = async () => false;
        return syncPersist();
    }""", [path, len(cut)])
    assert read(page, path) == cut
    print("Prepared a normal HP-71B save with a Large Screen", size, "bytes, cut at", len(cut), flush=True)
    return path, cut


def exercise(page, args, path, cut, lite=None):
    if lite:
        # Lite has no debugger. It must still get past a desktop breakpoint
        # list to read the Large Screen. Use a full table of disabled entries.
        start = cut.rindex(TAG)
        assert cut[start-4:start] == struct.pack("<HH", 0, 0xffff)
        cut = cut[:start-4] + struct.pack("<HH", 256, 12) + bytes(256 * 12) + cut[start:]
        page.goto(lite.resolve().as_uri())
        wait_condition(page, "globalThis.__emuwebReady && C.docAvail() && storageReady", timeout=90000)
        assert page.evaluate("""async data => {
            if (!await saveSession()) return false;
            const path = sessionPath("71B"), time = storedTime(path) + 1;
            saveSession = async () => false;
            LITE.clearCheckpoint();
            return persistBytes(path.slice(PERSIST.length + 1), new Uint8Array(data), time);
        }""", list(cut))
        assert read(page, path) == cut
    page.reload()
    wait_condition(page, "globalThis.__emuwebReady && C.docAvail()", timeout=90000)
    if not lite:
        assert page.evaluate("currentModel.kml") == "real71b-terminal.kml"
    assert not page.evaluate(FILENAME), "the core did not open the cut screen as an untitled calculator"
    page.wait_for_timeout(1000)
    assert page.locator("#confirmdlg").is_visible(), "no notice offering the original"
    text = page.locator("#confirm-text").inner_text()
    assert "Large Screen" in text and "Settings" in text, text
    with page.expect_download() as first:
        page.locator("#confirm-save").click()
    assert Path(first.value.path()).read_bytes() == cut
    assert page.evaluate("atPrompt71()"), page.evaluate("shown71()")
    before = page.evaluate("storedTime(sessionPath('71B'))")
    page.locator("#screen").focus()
    page.keyboard.press("7", delay=120)
    wait_condition(page, "shown71().startsWith('>7')")
    wait_condition(page, "t => storedTime(sessionPath('71B')) > t", arg=before, timeout=20000)
    name = page.evaluate(FILENAME)
    assert name and name.endswith(".e71"), name
    assert read(page, path) != cut
    # No second save on reload can mask a missing automatic save.
    wait_condition(page, "!resumeGuardTripped('71B')")
    page.evaluate("() => { saveSession = async () => false; }")
    page.reload()
    wait_condition(page, "globalThis.__emuwebReady && C.docAvail()", timeout=90000)
    wait_condition(page, "shown71().startsWith('>7')", timeout=10000)
    assert not page.locator("#confirmdlg").is_visible()
    page.locator("#settings-link" if lite else "#b-settings").click()
    with page.expect_download() as again:
        page.get_by_role("button", name="Download 71B-original-").click()
    assert Path(again.value.path()).read_bytes() == cut
    print("PASS cut Large Screen", args.browser, "lite" if lite else args.build, "one key, automatic Save As", name,
          "reload shows >7 and offers all", len(cut), "original bytes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--lite", type=Path, dest="also_lite", help="also reopen the cut screen with 256 breakpoints in 71b.html")
    args = parser.parse_args()
    args.lite = None      # prepare the Large Screen on the full site
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        page = browser.new_page(accept_downloads=True)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        path, cut = put_cut_save(page, args)
        exercise(page, args, path, cut)
        if args.also_lite:
            exercise(page, args, path, cut, lite=args.also_lite)
        assert not errors, errors


if __name__ == "__main__":
    main()
