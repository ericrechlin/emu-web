#!/usr/bin/env python3
"""This version, then version 1.0 at the same place, then this version again: the calculator is always the last one.
GPL-2.0-or-later.

    python3 tools/test_back_to_1_0.py --old OLD --new NEW [--browser firefox] [--models emu42/42S ...]
    python3 tools/test_back_to_1_0.py --lite --old OLD --new NEW [--browser firefox] [--models 42s ...]

OLD and NEW are unpacked packages, or folders with the Lite pages. Each calculator goes the way twice. "saved":
the page was closed as usual. "only the copy": the browser refuses the last save in IndexedDB, as when a page is
closed before the save is through; then only the copy in localStorage has the last digits, and 1.0 must read it.
"""
import argparse
import shutil
import sys
import tempfile
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_saved_by_1_0 import FILES, PREFS, Site, add_things, choose, displays, ready, use
from test_two_tabs import hide

WEB = "emu42/42S emu42/17BII emu28/28C emu48/48GX emu48/50g emu71/71B".split()
LITE = "42s 28c 48gx 50g 71b".split()
REFUSE = """() => { IDBObjectStore.prototype.put = () => { throw new DOMException("refused", "QuotaExceededError"); }; }"""


def digit(page, key):
    page.locator("#screen").focus()
    page.keyboard.press(key, delay=160)
    page.wait_for_timeout(900)
    return displays(page, 4)


def leave(page):
    hide(page, False)
    page.wait_for_timeout(2000)
    page.close(run_before_unload=True)


def way(kind, place, value, refused, report):
    """place.show("old" or "new", page) opens the calculator in that version."""
    what = f"{value}, {'only the copy' if refused else 'saved'}"
    profile = tempfile.mkdtemp(prefix="emu-web-back-")
    try:
        ctx = kind.launch_persistent_context(profile, viewport=dict(width=1500, height=1050))
        page = place.show("new", ctx, True)
        assert use(page), "nothing typed"
        assert page.evaluate("saveSession()"), "not saved"
        first = displays(page, 4)
        if refused:
            page.evaluate(REFUSE)
        was = digit(page, "7")
        assert not was & first, "the digit changes nothing"
        files, prefs = page.evaluate(FILES), page.evaluate(PREFS)
        leave(page)
        for version, key in (("old", "8"), ("new", "9"), ("old", "3"), ("new", "4")):
            page = place.show(version, ctx, False)
            extra = displays(page, 4) - was
            report(not extra, f"{what}: {'1.0' if version == 'old' else 'this version'} shows the last calculator", len(extra))
            now, kept = page.evaluate(FILES), page.evaluate(PREFS)
            lost = [p for p in files if "/sessions/" not in p and now.get(p) != files[p]] + [k for k in prefs if k not in kept]
            report(not lost, f"{what}: files and settings in {'1.0' if version == 'old' else 'this version'}", lost)
            before, was = was, digit(page, key)
            assert not was & before, "the digit changes nothing"
            leave(page)
        ctx.close()
    finally:
        shutil.rmtree(profile, ignore_errors=True)


class Hosted:
    def __init__(self, args, value, port):
        self.args, self.value, self.port, self.site = args, value, port, None

    def show(self, version, ctx, first):
        self.stop()
        self.site = Site(getattr(self.args, version), self.port)
        page, model = ctx.new_page(), self.value.split("/")[1]
        page.goto(f"{self.site.address}#{model.lower()}", wait_until="domcontentloaded")
        ready(page, model)
        if first:
            add_things(page, self.value.split("/")[0])
            choose(page, self.value)
        page.wait_for_timeout(2000)
        return page

    def stop(self):
        if self.site:
            self.site.stop()
        self.site = None


class Lite:
    def __init__(self, args, value, port):
        self.args, self.name, self.folder = args, f"{value}.html", Path(tempfile.mkdtemp(prefix="emu-lite-back-"))

    def show(self, version, ctx, first):
        shutil.copy(getattr(self.args, version) / self.name, self.folder / self.name)
        page = ctx.new_page()
        page.goto((self.folder / self.name).as_uri())
        ready(page)
        page.wait_for_timeout(2000)
        return page

    def stop(self):
        shutil.rmtree(self.folder, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="See the head of this file.")
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--models", nargs="+")
    parser.add_argument("--port", type=int, default=8500)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--lite", action="store_true")
    args = parser.parse_args()
    results = []

    def report(good, what, detail=None):
        results.append(good)
        print(f"{'PASS' if good else 'FAIL'} {what}{'' if good else f': {detail}'}", flush=True)

    def job(item):
        number, (value, refused) = item
        place = (Lite if args.lite else Hosted)(args, value, args.port + number)
        try:
            with sync_playwright() as playwright:
                way(getattr(playwright, args.browser), place, value, refused, report)
        except Exception as error:
            report(False, f"{value}, {'only the copy' if refused else 'saved'}",
                   f"{(str(error) or repr(error)).splitlines()[0][:250]} (line {traceback.extract_tb(error.__traceback__)[-1].lineno})")
        finally:
            place.stop()

    ways = [(value, refused) for value in args.models or (LITE if args.lite else WEB) for refused in (False, True)]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(job, enumerate(ways)))
    print(f"{sum(results)} passed, {len(results) - sum(results)} failed, {args.browser}{', Lite' if args.lite else ''}")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
