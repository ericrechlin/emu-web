#!/usr/bin/env python3
"""A second tab opens while the first one stores its SD card: neither card is lost. GPL-2.0-or-later.

python3 tools/test_image_moment.py [BASE | --lite FOLDER] [--browser firefox] [--rounds 12]
"""
import argparse
import sys
import tempfile
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

READY = "() => globalThis.__emuwebReady && storageReady && C.docAvail()"
CARD, SIZE = "/persist/sd/card.img", 16 << 20
WRITE = """([fill, wait]) => { Mod.FS.mkdirTree('/persist/sd'); Mod.FS.writeFile('/persist/sd/card.img', new Uint8Array(%d).fill(fill));
    const saved = syncPersist(); return wait ? saved : true; }""" % SIZE
FILES = """() => Object.fromEntries(Mod.FS.readdir('/persist/sd').filter(name => name[0] !== '.').map(name => {
    const data = Mod.FS.readFile('/persist/sd/' + name); return [name, data.every(x => x === data[0]) ? data[0] : 'mixed']; }))"""


def start(page, address):
    page.goto(address)
    page.wait_for_function(READY, timeout=90000)
    return page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    parser.add_argument("--rounds", type=int, default=12)
    args = parser.parse_args()
    address = (args.lite / "42s.html").resolve().as_uri() if args.lite else args.base.rstrip("/") + "/?build=threads#42s"
    kind = f"{args.browser}, {'Lite' if args.lite else 'site'}"
    failed, met = 0, {1: 0, 2: 0}
    with sync_playwright() as playwright:
        for number in range(args.rounds):
            with tempfile.TemporaryDirectory() as profile:
                context = getattr(playwright, args.browser).launch_persistent_context(profile)
                try:
                    a, b = start(context.new_page(), address), context.new_page()
                    assert a.evaluate(WRITE, [1, True])
                    # The write starts when tab B is about to read, a little earlier or later each time.
                    b.add_init_script("""(() => { const get = IDBObjectStore.prototype.openCursor, index = IDBIndex.prototype.openKeyCursor; let told = false;
                        const tell = () => { if (!told) { told = true; try { new BroadcastChannel('moment').postMessage(0); } catch {} } };
                        IDBIndex.prototype.openKeyCursor = function (...x) { tell(); return index.apply(this, x); };
                        IDBObjectStore.prototype.openCursor = function (...x) { tell(); return get.apply(this, x); }; })()""")
                    a.evaluate(f"() => {{ globalThis.writeCard = {WRITE}; }}")     # Lite forbids eval
                    a.evaluate("""delay => { globalThis.went = new Promise(done => {
                        const go = () => setTimeout(() => done(writeCard([2, true])), delay);
                        try { new BroadcastChannel('moment').onmessage = go; } catch {} setTimeout(go, 15000); }); }""", 4 * number)
                    start(b, address)
                    if number % 2:
                        a.evaluate("went")
                    seen = b.evaluate(FILES)["card.img"]
                    met[seen] += 1
                    assert b.evaluate(WRITE, [3, True])
                    assert a.evaluate("went")
                    a.evaluate("persistQueue")
                    fresh = start(context.new_page(), address)
                    found = sorted(fresh.evaluate(FILES).values())
                    assert found == ([3] if seen == 2 else [2, 3]), (seen, found)
                    print(f"PASS {kind}, round {number + 1}: the second tab read {seen}, stored are {found}", flush=True)
                except Exception as error:
                    failed += 1
                    traceback.print_exc()
                    print(f"FAIL {kind}, round {number + 1}: {str(error)[:200]}", flush=True)
                context.close()
    print(f"{kind}: read before the write {met[1]}, after it {met[2]}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
