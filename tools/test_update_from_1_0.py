#!/usr/bin/env python3
"""A user of version 1.0 comes back after the site has changed to this version. GPL-2.0-or-later.

    python3 tools/test_update_from_1_0.py --old OLD --new NEW [--browser firefox] [--only WORDS]

OLD and NEW are the unpacked packages with the file dates of their ZIP files: a browser asks for
a file again by its date. The server answers like the hpcalc.org portal (test_update_cache.py):
scripts may be kept for a week, the entry page has no rule, so a browser may use its copy for a
tenth of the page's age. Installing the new files over 1.0 must leave that cached page intact.

reload    the page is loaded again: this version runs, and the calculator is there
visit     the browser is started again and the address opened. The old page or the new one runs, whole,
          with the calculator; another calculator that was never opened before starts too; after one
          reload this version runs, with both calculators
tab left open    the first page stays open through the update and starts the other calculator
Each with and without the isolation headers (without them the service worker controls the page).
"""
import argparse
import filecmp
import hashlib
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from playwright.sync_api import sync_playwright

from browser_helpers import finish_memory_recovery
from test_saved_by_1_0 import READY
from test_two_tabs import enter, value
from test_update_cache import Site

MARKS = ("index.html", "app.js", "build/emu42/emu42.wasm", "build/emu28/emu28.wasm", "build/emu48/emu48.wasm")


def build_of(folder):
    return re.search(r'emu-web-build" content="(\w+)"', (folder / "index.html").read_text(encoding="utf-8"))[1]


def check_requests(site, expected):
    """Every response with new bytes, including requests by the engine's workers."""
    for url, code in site.log:
        if code == 304:
            continue
        assert code == 200, f"HTTP {code} for {url}"
        name = unquote(urlsplit(url).path).lstrip("/") or "index.html"
        path = expected / name
        assert path.is_file() and filecmp.cmp(path, site.root / name, shallow=False), (
            f"page {build_of(expected)[:8]} received another version of {url}")


class Visit:
    def __init__(self, ctx, site, model):
        self.page, self.site, self.console = ctx.new_page(), site, []
        self.page.on("console", lambda m: self.console.append(f"{m.type}: {m.text[:300]}"))
        self.page.on("pageerror", lambda e: self.console.append(f"PAGE ERROR {str(e)[:300]}"))
        site.log = []
        self.page.goto(f"http://127.0.0.1:{site.port}/#{model}", wait_until="domcontentloaded")

    def started(self, what, limit=60, model=None):
        """The build that runs; an error with all that is known if the calculator does not start."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            try:
                if self.page.evaluate(READY) and (not model or self.page.evaluate("currentModel.modelId") == model):
                    self.page.wait_for_timeout(1500)
                    return self.page.evaluate("BUILD")
            except Exception:      # the page is just loading again
                pass
            self.page.wait_for_timeout(200)
        said = self.page.evaluate("document.getElementById('status')?.textContent")
        page_build = self.page.evaluate("document.querySelector('meta[name=\"emu-web-build\"]').content.slice(0, 8)")
        fetched = [f"{path.split('/')[-1][:60]} {code}" for path, code in self.site.log if re.search(r"/$|\.(html|js|wasm)", path.split("?")[0])]
        raise AssertionError(f"{what}: does not start in {limit} s, page of {page_build}, it says {said!r}; asked the server for {fetched}; console {self.console[-8:]}")


def put(page, number):
    if page.evaluate("currentModel.modelId") == "48GX":
        finish_memory_recovery(page, rpn=True)
    else:                  # past the first screen
        page.locator("#screen").focus()
        page.keyboard.press("Escape", delay=200)
        page.wait_for_timeout(1500)
    enter(page, number)
    assert value(page) == number, f"VOID: the calculator does not show {number}"
    page.evaluate("async () => { await saveSession(); await persistQueue; }")


def run(kind, args, builds, model, isolated, how):
    site = Site(isolated, False)
    site.root = args.old
    profile = tempfile.mkdtemp(prefix="emu-web-update-")
    ctx = kind.launch_persistent_context(profile, viewport=dict(width=1100, height=900))
    try:
        visit = Visit(ctx, site, model)
        build = visit.started("1.0")
        assert build == builds["old"], f"VOID: 1.0 is build {build[:8]}"
        put(visit.page, "123")
        site.root, site.log = args.overlay, []
        if how == "reload":
            visit.page.reload(wait_until="domcontentloaded")
        elif how == "visit":
            visit.page.close(run_before_unload=True)
            ctx.close()
            ctx = kind.launch_persistent_context(profile, viewport=dict(width=1100, height=900))
            visit = Visit(ctx, site, model)
        build = visit.started("after the update")
        entry = [code for path, code in site.log if path.split("?")[0] in ("/", "/index.html")]
        text = f"{'the new' if build == builds['new'] else 'the old'} page runs, entry page {entry or 'from the browser'}"
        assert build in builds.values(), f"an unknown build runs: {build!r}"
        assert value(visit.page) == "123", f"{text}, but the calculator shows {value(visit.page)!r}"
        if how != "reload":
            visit.page.locator("#calc").select_option("emu48/48GX")
            visit.started(f"{text}; then a 48GX, never opened before", model="48GX")
            put(visit.page, "456")
            check_requests(site, args.old if build == builds["old"] else args.new)
            site.log = []
            visit.page.reload(wait_until="domcontentloaded")
            build = visit.started("the reload after the visit")
            assert value(visit.page) == "456", f"after the reload the 48GX shows {value(visit.page)!r}"
            visit.page.locator("#calc").select_option("emu42/42S" if model == "42s" else "emu28/28C")
            visit.started("the first calculator again", model=model.upper())
            assert value(visit.page) == "123", f"after the reload the {model} shows {value(visit.page)!r}"
        assert build == builds["new"], f"{text}: a reload does not bring this version, {build[:8]} runs"
        check_requests(site, args.new)
        return text
    finally:
        ctx.close()
        site.close()
        shutil.rmtree(profile, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--old", required=True, type=Path)
    parser.add_argument("--new", required=True, type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    args.old, args.new = args.old.resolve(), args.new.resolve()
    builds = {name: build_of(folder) for name, folder in (("old", args.old), ("new", args.new))}
    failed = passed = 0
    for name in MARKS:
        if not (args.new / name).exists() and name != "index.html":
            path = args.new / name
            stamped, = path.parent.glob("?" * 16 + "-" + path.name)
            assert stamped.name.startswith(hashlib.sha256(stamped.read_bytes()).hexdigest()[:16])
            continue  # A new name cannot get a 304 for the old file.
        dates = [(folder / name).stat().st_mtime for folder in (args.old, args.new)]
        print(f"  {name}: {' and '.join(time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(date)) for date in dates)}", flush=True)
        if int(dates[1]) <= int(dates[0]):
            print(f"VOID {name}: the new one is not newer, a browser would keep the old one", flush=True)
            return 1
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
        args.overlay = Path(folder)
        for release in (args.old, args.new):
            shutil.copytree(release, args.overlay, dirs_exist_ok=True)
        kind = getattr(playwright, args.browser)
        for model in ("42s", "28c"):
            for isolated in (True, False):
                for how in ("reload", "visit", "tab left open"):
                    what = f"{args.browser}, {model}, {'isolation headers' if isolated else 'coi-sw.js'}, {how}"
                    if args.only not in what:
                        continue
                    try:
                        print(f"PASS {what}: {run(kind, args, builds, model, isolated, how)}", flush=True)
                        passed += 1
                    except Exception as error:
                        print(f"FAIL {what}: {(str(error) or repr(error)).split('Call log')[0].strip()[:1900]}", flush=True)
                        failed += 1
    print(f"{passed} passed, {failed} failed, {args.browser}", flush=True)
    return 1 if failed or not passed else 0


if __name__ == "__main__":
    sys.exit(main())
