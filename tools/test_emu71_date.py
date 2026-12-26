#!/usr/bin/env python3
"""DATE$ on a new HP-71B before and after a save. GPL-2.0-or-later."""
import argparse

from playwright.sync_api import sync_playwright

from browser_helpers import open_page
from test_emu71_drive_write import command

TODAY = """() => {
    const d = new Date();
    return [d.getFullYear() % 100, d.getMonth() + 1, d.getDate()]
        .map(n => String(n).padStart(2, '0')).join('/');
}"""


def check(browser, base, option):
    with browser.new_context() as context:
        page = open_page(context, f"{base.rstrip('/')}/{option}#71b")
        assert page.evaluate("EMU === 'emu71' && C.docAvail()")
        page.evaluate("""() => {
            const save = C.fileSaveAs;
            globalThis.saveCount = 0;
            C.fileSaveAs = path => { saveCount++; return save(path); };
        }""")
        for stage in ("start", "running", "saved"):
            if stage == "running":
                page.wait_for_timeout(20000)
            if stage == "saved":
                assert page.evaluate("C.fileSaveAs('/tmp/date.e71')") == 1
                page.wait_for_timeout(2500)
            # Midnight can fall between the key presses and the result.
            before = page.evaluate(TODAY)
            ended, shown = command(page, "DISP DATE$")
            after = page.evaluate(TODAY)
            assert ended and any(day in shown for day in (before, after)), (stage, shown, before, after)
            count = page.evaluate("saveCount")
            if option and stage != "saved":
                assert not count, (stage, count)
            print("PASS DATE$", option or "sessions on", stage, shown.strip(), "saves", count, flush=True)
        assert not page.errors, page.errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    args = parser.parse_args()
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for option in ("?sessions=off", ""):
            check(browser, args.base, option)


if __name__ == "__main__":
    main()
