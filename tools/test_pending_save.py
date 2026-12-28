#!/usr/bin/env python3
"""A save that the browser takes long to store, and many later ones that only the quick copy has.
GPL-2.0-or-later.

    python3 tools/test_pending_save.py BASE [--browser firefox] [--only NAME...]
    python3 tools/test_pending_save.py --lite FOLDER [--browser firefox]

One save has reached IndexedDB and is not finished. The calculator is used and the page hidden several more times.
Then the first save is stored, or the browser gives it up, and the page is gone before it hears of either. The next
visit must open the last calculator.

stored   the save under way is stored after all
given-up it is not; the session before it stays
card     as "stored", with an HP 48GX whose RAM card changed too
foreign  a copy that does not know the stored session is still not used
"""
import argparse
import sys
import tempfile
import traceback
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from browser_helpers import wait_condition
from test_two_tabs import enter, hide, show, value
from test_two_tabs_card import CARDS, FIRST, SECOND, Tabs, hold

THIRD = "TEXTAFTERTHESLOWSAVE"
MORE = 9       # hides while the first save is under way
# The next transaction that writes stays open until end() is called. The page is not told of its end.
SLOW = """() => { const begin = IDBDatabase.prototype.transaction; let end = null;
    globalThis.slow = { begun: false, ended: "", end: how => { end = how; } };
    IDBDatabase.prototype.transaction = function (names, mode, ...rest) {
        const tx = begin.call(this, names, mode, ...rest);
        if (mode !== "readwrite" || slow.begun) return tx;
        slow.begun = true;
        for (const type of ["complete", "abort", "error"]) tx.addEventListener(type, event => {
            event.stopImmediatePropagation(); if (type !== "error") slow.ended = type; });
        const files = tx.objectStore("FILE_DATA");
        const wait = () => { if (end === "abort") return tx.abort(); if (!end) files.getKey("no such file").onsuccess = wait; };
        wait();
        return tx; }; }"""
# A page that the browser discards does not run its last words. Chromium's is killed; elsewhere it is kept from them.
SILENT = """() => { for (const type of ["beforeunload", "pagehide", "visibilitychange"])
    addEventListener(type, event => event.stopImmediatePropagation(), true); }"""
FOUND = """async path => { const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
    const db = await new Promise(done => { const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const time = await new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").get(path);
        ask.onsuccess = () => done(+ask.result?.timestamp || 0); });
    const files = await new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").getAllKeys(); ask.onsuccess = () => done(ask.result); });
    db.close();
    const copies = Object.keys(localStorage).filter(key => /:checkpoint(-follows)?(:|$)/.test(key));
    const head = key => localStorage.getItem(key).split(":").slice(0, key.includes("follows") ? 2 : 1).join(":");
    return { time, files: files.filter(key => !/[/](cards|roms|modules)([/]|$)/.test(key)), copies: Object.fromEntries(copies.map(key => [key, head(key)])) }; }"""


def number(page, wanted):
    enter(page, wanted)
    assert value(page) == wanted, f"typed {wanted}, the calculator shows {value(page)!r}"


def stored(page):
    return page.evaluate(FOUND, page.evaluate("sessionPath(currentModel.modelId)"))["time"]


def discard(page):
    try:
        page.goto("chrome://crash", timeout=10000)
    except PlaywrightError:
        pass
    try:
        page.evaluate(SILENT)
        how = "closed without its last words"
    except PlaywrightError as error:
        if "crash" not in str(error):
            raise
        how = "killed"
    page.close()
    print(f"      the page was {how}", flush=True)


def case(tabs, model, end, card=False):
    page = tabs.open(model)
    if card:
        tabs.insert(page, 1, True)
        tabs.store(page, 1, "A", FIRST)
    number(page, "111")
    hide(page)
    show(page)
    page.wait_for_timeout(1500)
    page.evaluate("persistQueue")
    hold(page)
    before = stored(page)
    assert before, "the first calculator was not stored"
    page.evaluate(SLOW)
    if card:
        tabs.store(page, 1, "B", SECOND)
    number(page, "222")
    hide(page, False)
    wait_condition(page, "() => slow.begun")
    first = page.evaluate("Mod.FS.stat(sessionPath(currentModel.modelId)).mtime.getTime()")
    show(page)
    if card:
        tabs.store(page, 1, "C", THIRD)
    for i in range(MORE):
        number(page, str(500 + i))
        hide(page, False)
        page.wait_for_timeout(100)
        show(page)
    last = str(500 + MORE - 1)
    assert not page.evaluate("slow.ended"), "the save ended too early"
    page.evaluate("how => slow.end(how)", end)
    wait_condition(page, "() => slow.ended")
    assert page.evaluate("slow.ended") == end, page.evaluate("slow.ended")
    found = page.evaluate(FOUND, page.evaluate("sessionPath(currentModel.modelId)"))
    names = [text.split(":")[1].split(",") for key, text in found["copies"].items() if "follows" in key]
    print(f"      stored before {before}, under way {first}, now {found}", flush=True)
    if end == "complete":
        assert found["time"] != before, "the slow save was not stored"
    else:
        assert found["time"] == before, "the save that was given up is stored"
    print(f"      the copy names the stored session: {[str(found['time']) in times for times in names]}", flush=True)
    discard(page)
    page = tabs.open(model)
    got = value(page)
    page.evaluate("async () => { await saveSession(); await persistQueue; }")
    cards = page.evaluate(CARDS, [FIRST, SECOND, THIRD]) if card else "none"
    print(f"      the next visit shows {got}, cards {cards}, said {page.evaluate('told')}, files {page.evaluate(FOUND, page.evaluate('sessionPath(currentModel.modelId)'))['files']}", flush=True)
    assert got == last, f"LOST: the next visit shows {got}, the last calculator had {last}"
    if card:
        port = page.evaluate("cardsInfo().port1.file.split('/').pop()")
        assert sorted(cards.get(port, [])) == sorted((FIRST, SECOND, THIRD)), f"LOST: Port 1 has {port}, the library {cards}"


def foreign(tabs, model):
    """Seven own times, and the stored session is none of them."""
    page = tabs.open(model)
    number(page, "111")
    assert page.evaluate("saveSession()")
    hold(page)
    old = page.evaluate("[...Mod.FS.readFile(sessionPath(currentModel.modelId))]")
    number(page, "222")
    assert page.evaluate("saveSession()")
    page.evaluate("""old => { const path = sessionPath(currentModel.modelId), at = Mod.FS.stat(path).mtime.getTime();
        const times = [at - 5000, 1, 2, 3, 4, 5, 6].map((n, i) => i ? at + n * 10 : n);
        saveQuickCopy(LITE ? `${PREF}:checkpoint` : `${PREF}:${checkpointKey(EMU, currentModel.modelId)}`, new Uint8Array(old), at + 100, times.join(",")); }""", old)
    discard(page)
    got = value(tabs.open(model))
    assert got == "222", f"the next visit shows {got}: a copy that does not follow the stored session was used"


CASES = {"stored": lambda tabs: case(tabs, "42s", "complete"), "given-up": lambda tabs: case(tabs, "42s", "abort"),
         "card": lambda tabs: case(tabs, "48gx", "complete", True), "foreign": lambda tabs: foreign(tabs, "42s")}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--only", nargs="+", choices=CASES)
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("give BASE or --lite FOLDER")
    base, failed = args.lite.resolve().as_uri() if args.lite else args.base, 0
    names = args.only or list(CASES)
    with sync_playwright() as playwright:
        for name in names:
            with tempfile.TemporaryDirectory() as profile:
                ctx = getattr(playwright, args.browser).launch_persistent_context(profile, viewport=dict(width=1200, height=900))
                tabs = Tabs(ctx, base)
                try:
                    CASES[name](tabs)
                    assert not tabs.errors, f"page errors: {tabs.errors}"
                    print(f"PASS {name}", flush=True)
                except Exception as error:
                    failed += 1
                    where = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__) if Path(f.filename).parent == Path(__file__).parent]
                    print(f"FAIL {name}: {(str(error) or repr(error)).splitlines()[0][:400]} ({' > '.join(where)})", flush=True)
                ctx.close()
    print(f"{len(names) - failed} passed, {failed} failed, {args.browser}, {'Lite' if args.lite else 'page'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
