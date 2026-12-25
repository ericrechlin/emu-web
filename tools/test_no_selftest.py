#!/usr/bin/env python3
"""On a released page a link with ?selftest=1 leaves the saved calculators alone.
GPL-2.0-or-later.

    python3 tools/test_no_selftest.py http://127.0.0.1:8000/ [--browser firefox]

The address must be that of an unpacked package: a page from the source tree
has no build stamp, and there the self test runs.
"""
import argparse
import sys

from playwright.sync_api import sync_playwright

from test_two_tabs import Tabs, enter, expect, leave, start, value

SLOT = """() => { const path = "/persist/states/state.e48";
    return Mod.FS.analyzePath(path).exists ? [Mod.FS.stat(path).mtime.getTime(), Mod.FS.stat(path).size] : null; }"""


def main():
    parser = argparse.ArgumentParser(description="See the head of this file.")
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = parser.parse_args()
    base = args.base.rstrip("/") + "/"
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        tabs = Tabs(browser, base)
        page = tabs.open("48gx")
        assert page.evaluate("!!BUILD"), "this page has no build stamp: it is not a released one"
        start(page, "111", "48gx")
        with page.expect_download():
            page.evaluate("$('b-save').click()")
        page.wait_for_timeout(1000)
        slot = page.evaluate(SLOT)
        assert slot, "Save state filled no slot for Resume state"
        enter(page, "222")
        leave(page)
        page = tabs.ctx.new_page()
        page.goto(f"{base}?selftest=1&model=48GX&kml=real48gx-adaptive.kml", wait_until="domcontentloaded")
        tabs.wait(page)
        for _ in range(60):     # the whole test takes less, if it runs
            page.wait_for_timeout(1000)
            if page.evaluate("!!window.__selftestDone"):
                break
        ran = page.evaluate("!!window.__selftestResults")
        page.close(run_before_unload=True)
        page = tabs.open("48gx")
        got = [value(page), page.evaluate(SLOT)]
        print(f"self test ran: {ran}; the next visit shows {got[0]!r}; the slot {'is unchanged' if got[1] == slot else 'has changed'}")
        expect(got, ["222", slot], "the saved calculator and the slot")
        assert not ran, "the self test ran"
    print(f"PASS no self test on a released page, {args.browser}")


if __name__ == "__main__":
    sys.exit(main())
