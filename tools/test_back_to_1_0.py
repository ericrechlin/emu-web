#!/usr/bin/env python3
"""This version, then version 1.0 with the same storage, then this version again: the calculator is always the last one.
GPL-2.0-or-later.

    python3 tools/test_back_to_1_0.py --old OLD --new NEW [--browser firefox] [--models emu42/42S ...]
    python3 tools/test_back_to_1_0.py --lite --old OLD --new NEW [--browser firefox] [--models 42s ...]

OLD and NEW are unpacked packages, or folders with the Lite pages. Each calculator goes the way twice. In the first way
every page is closed as usual. In the second the browser refuses the last save in IndexedDB, as when a page is
closed before the save is through; then only the copy in localStorage has the last digits, and 1.0 must read it.

Now and then Chromium gives a page opened from a file an empty localStorage, before any program of the page has run,
with 1.0 alone too. The settings are not compared at such a visit, which is told; the calculator and its files always are.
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
REFUSE = """() => { IDBObjectStore.prototype.add = IDBObjectStore.prototype.put =
    () => { throw new DOMException("refused", "QuotaExceededError"); }; }"""

# Before the page's own programs: the copies that it finds, without the calculators in them.
COPIES = """globalThis.settingsAtStart = localStorage.length; globalThis.copiesFound = Object.keys(localStorage).filter(key => /:checkpoint(:|$)/.test(key))
    .map(key => [key, localStorage.getItem(key).split(":").slice(0, -1).join(":")]);"""
STORED = """async () => { await persistQueue; const path = sessionPath(currentModel.modelId);
    const db = await new Promise(done => Mod.IDBFS.getDB("/persist", (error, db) => done(db)));
    return new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").get(path);
        ask.onsuccess = () => done(+ask.result?.timestamp || 0); }); }"""


# Which version runs: the site names its commit, a Lite page is told by the length of its programs.
BUILD = "BUILD || String([...document.scripts].reduce((sum, script) => sum + script.textContent.length, 0))"


class Void(Exception):
    """The case that was to be tested did not come about: neither good nor bad."""


def meant(so, what):
    if not so:
        raise Void(what)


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
    profile = tempfile.mkdtemp(prefix="emu-web-back-")
    try:
        ctx = kind.launch_persistent_context(profile, viewport=dict(width=1500, height=1050))
        ctx.add_init_script(COPIES)
        page = place.show("new", ctx, True)
        builds = dict(new=page.evaluate(BUILD))
        assert use(page), "nothing typed"
        assert page.evaluate("saveSession()"), "not saved"
        first = displays(page, 4)
        if refused:
            page.evaluate(REFUSE)
        was = digit(page, "7")
        assert not was & first, "the digit changes nothing"
        files, prefs = page.evaluate(FILES), page.evaluate(PREFS)
        stored = page.evaluate(STORED)
        if refused:
            hide(page, False)
            page.wait_for_timeout(1500)
            meant(page.evaluate(STORED) == stored, "the save was not refused")
        leave(page)
        # Only the first of the four visits follows a refused save; the page before each other one was closed as usual.
        for visit, (version, key) in enumerate((("old", "8"), ("new", "9"), ("old", "3"), ("new", "4")), 1):
            what = f"{value}, visit {visit} of 4, after {'a refused save: only the copy' if refused and visit == 1 else 'a usual close'}"
            page = place.show(version, ctx, False)
            build = page.evaluate(BUILD)
            print(f"  {what}: runs {build[:8]} as {'1.0' if version == 'old' else 'this version'}", flush=True)
            meant(builds.setdefault(version, build) == build and len(set(builds.values())) == len(builds), f"not the version meant: {builds}")
            copies = page.evaluate("copiesFound")
            if refused and len(builds) == 2 and key == "8":
                meant(copies, "1.0 found no copy")
                print(f"{what}: stored {stored}, 1.0 found {copies}, warned {place.warned}", flush=True)
            extra = displays(page, 4) - was
            report(not extra, f"{what}: {'1.0' if version == 'old' else 'this version'} shows the last calculator", len(extra))
            now, kept = page.evaluate(FILES), page.evaluate(PREFS)
            lost = [p for p in files if "/sessions/" not in p and now.get(p) != files[p]] + [k for k in prefs if k not in kept]
            if not page.evaluate("settingsAtStart"):
                print(f"EMPTY {what}: the browser gave the page an empty localStorage", flush=True)
                lost = [p for p in lost if p in files]
            prefs = kept
            report(not lost, f"{what}: files and settings in {'1.0' if version == 'old' else 'this version'}", lost)
            before, was = was, digit(page, key)
            assert not was & before, "the digit changes nothing"
            leave(page)
        ctx.close()
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def watched(place, ctx):
    page, place.warned = ctx.new_page(), []
    page.on("console", lambda message: message.type == "warning" and "copy" in message.text + "checkpoint" and place.warned.append(message.text[:160]))
    return page


class Hosted:
    """Both versions in two folders of one site, where they share what the browser keeps. Not one after the
    other at the same address: the files of 1.0 are older, so the browser would go on with the new ones."""
    def __init__(self, args, value, port):
        self.value, self.folder = value, Path(tempfile.mkdtemp(prefix="emu-web-site-"))
        shutil.copy(args.new / "serve.py", self.folder)
        for version in ("old", "new"):
            (self.folder / version).symlink_to(getattr(args, version).resolve(), target_is_directory=True)
        self.site = Site(self.folder, port)

    def show(self, version, ctx, first):
        page, model = watched(self, ctx), self.value.split("/")[1]
        page.goto(f"{self.site.address}{version}/#{model.lower()}", wait_until="domcontentloaded")
        ready(page, model)
        if first:
            add_things(page, self.value.split("/")[0])
            choose(page, self.value)
        page.wait_for_timeout(2000)
        return page

    def stop(self):
        self.site.stop()
        shutil.rmtree(self.folder, ignore_errors=True)


class Lite:
    def __init__(self, args, value, port):
        self.args, self.name, self.folder = args, f"{value}.html", Path(tempfile.mkdtemp(prefix="emu-lite-back-"))

    def show(self, version, ctx, first):
        shutil.copy(getattr(self.args, version) / self.name, self.folder / self.name)
        page = watched(self, ctx)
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
    results, void = [], []

    def report(good, what, detail=None):
        results.append(good)
        print(f"{'PASS' if good else 'FAIL'} {what}{'' if good else f': {detail}'}", flush=True)

    def job(item):
        number, (value, refused) = item
        place = (Lite if args.lite else Hosted)(args, value, args.port + number)
        try:
            for left in (2, 1, 0):
                try:
                    with sync_playwright() as playwright:
                        way(getattr(playwright, args.browser), place, value, refused, report)
                    break
                except Void as error:
                    print(f"VOID {value}, {'only the copy' if refused else 'saved'}: {error}{', tried again' if left else ''}", flush=True)
                    if not left:
                        void.append(value)
        except Exception as error:
            report(False, f"{value}, {'only the copy' if refused else 'saved'}",
                   f"{(str(error) or repr(error)).splitlines()[0][:250]} (line {traceback.extract_tb(error.__traceback__)[-1].lineno})")
        finally:
            place.stop()

    args.old, args.new = args.old.resolve(), args.new.resolve()
    ways = [(value, refused) for value in args.models or (LITE if args.lite else WEB) for refused in (False, True)]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(job, enumerate(ways)))
    print(f"{sum(results)} passed, {len(results) - sum(results)} failed, {len(void)} void, {args.browser}{', Lite' if args.lite else ''}")
    return 0 if results and all(results) and not void else 1


if __name__ == "__main__":
    sys.exit(main())
