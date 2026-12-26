#!/usr/bin/env python3
"""A saved HP-71B ends a byte short of a complete Large Screen.
Keep the original and the next key through a reload. GPL-2.0-or-later.
"""
import argparse
from pathlib import Path
import struct

from playwright.sync_api import sync_playwright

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


def exercise(page, args):
    path, cut = put_cut_save(page, args)
    page.reload()
    page.wait_for_function("globalThis.__emuwebReady && C.docAvail()", timeout=90000)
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
    page.wait_for_function("shown71().startsWith('>7')")
    page.wait_for_function("t => storedTime(sessionPath('71B')) > t", arg=before, timeout=20000)
    name = page.evaluate(FILENAME)
    assert name and name.endswith(".e71"), name
    assert read(page, path) != cut
    # No second save on reload can mask a missing automatic save.
    page.wait_for_function("!resumeGuardTripped('71B')")
    page.evaluate("() => { saveSession = async () => false; }")
    page.reload()
    page.wait_for_function("globalThis.__emuwebReady && C.docAvail()", timeout=90000)
    page.wait_for_function("shown71().startsWith('>7')", timeout=10000)
    assert not page.locator("#confirmdlg").is_visible()
    page.locator("#b-settings").click()
    with page.expect_download() as again:
        page.get_by_role("button", name="Download 71B-original-").click()
    assert Path(again.value.path()).read_bytes() == cut
    print("PASS cut Large Screen", args.browser, args.build, "one key, automatic Save As", name,
          "reload shows >7 and offers all", len(cut), "original bytes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    args = parser.parse_args()
    args.lite = None
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        page = browser.new_page(accept_downloads=True)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        exercise(page, args)
        assert not errors, errors


if __name__ == "__main__":
    main()
