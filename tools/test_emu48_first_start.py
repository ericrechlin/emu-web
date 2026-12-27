#!/usr/bin/env python3
"""A first start of the HP 48SX, 48GX, 48gII, 49G, 49g+ and 50g leaves the
firmware's memory recovery question on the screen for the user: the page
shows a note, presses no key and keeps the stack uninitialized."""
import argparse
import os
import sys

from playwright.sync_api import sync_playwright

from browser_helpers import CHROME, open_page
from test_shared_rom_sessions import pick

MODELS = ("48SX", "48GX", "48gII", "49G", "49g+", "50g")
NOTE = "Calculator reset. Press No to start a fresh calculator."
AT_QUESTION = """() => Mod._emuIsAsleep() === 1 &&
  JSON.parse(cc("emuDbgDescribe", "string", [], [])).pc === "0497F" &&
  !rplStackInitialized(currentModel.model)"""


def check(page, label):
    page.wait_for_function(AT_QUESTION, timeout=60000)
    note = page.evaluate("document.getElementById('memory-recovery-toast').textContent")
    assert note == NOTE, (label, note)
    if label == "48GX":
        page.wait_for_timeout(350)
        bar = page.locator("header").first.bounding_box()
        hint = page.locator("#memory-recovery-toast").bounding_box()
        assert hint["y"] >= bar["y"] + bar["height"] - .5, (bar, hint)
    # Nothing answers it: the question is still there after the note is gone.
    page.wait_for_timeout(9000)
    assert page.evaluate(AT_QUESTION), label + ": the question was answered or left"
    assert not page.errors, page.errors
    print(f"ok {label}: the recovery question waits for the user", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("base")
    ap.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = ap.parse_args()
    with sync_playwright() as p:
        kind = getattr(p, args.browser)
        browser = kind.launch(executable_path=CHROME) if CHROME and args.browser == "chromium" else kind.launch()
        try:
            ctx = browser.new_context()
            page = open_page(ctx, args.base + "?emu=emu48&sessions=off")
            check(page, "default first start")
            for model in MODELS:
                ctx = browser.new_context()
                page = open_page(ctx, args.base + "?emu=emu48&sessions=off")
                if model == "48GX":
                    page.set_viewport_size(dict(width=390, height=844))
                pick(page, model)
                check(page, model)
                ctx.close()
        finally:
            browser.close()
    print("PASS first start leaves the recovery question to the user")


if __name__ == "__main__":
    sys.exit(main())
