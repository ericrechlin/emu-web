#!/usr/bin/env python3
"""The browser's storage does not answer when the calculator starts: the page says so and nothing saved is replaced.
GPL-2.0-or-later.

    python3 tools/test_storage_silent.py http://127.0.0.1:8000/ [--browser firefox]
    python3 tools/test_storage_silent.py --lite FOLDER [--browser firefox]

A number is saved. On the next visit the browser never opens the database, as can happen after it was killed. The page
must show a message with Try again instead of a ring without end, start no calculator and store nothing. Then

never   Try again is clicked, and the storage answers this time
late    the storage answers after all: the message goes by itself
switch  the storage falls silent at a change to a calculator of another family (site only), another model is chosen in
        the address, and Try again is clicked
switch-late  the same, and the storage answers after all: the chosen calculator runs

and each time the number is back.
"""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition
from test_two_tabs import SETTLED, start, value

HOOK = """(() => {
  const open = IDBFactory.prototype.open, held = [];
  globalThis.heldOpens = held;
  globalThis.realOpen = name => open.call(indexedDB, name);
  globalThis.silent ??= false;
  globalThis.answer = () => { globalThis.silent = false; held.splice(0).forEach(go => go()); };
  IDBFactory.prototype.open = function (...args) {
    if (!globalThis.silent || !String(args[0]).endsWith("/persist")) return open.apply(this, args);
    const request = {};
    held.push(() => {
      const real = open.apply(indexedDB, args);
      for (const kind of ["onupgradeneeded", "onsuccess", "onerror", "onblocked"]) real[kind] = event => {
        request.transaction = real.transaction;
        try { request.result = real.result; } catch { request.error = real.error; }
        request[kind]?.({ type: event.type, target: request, preventDefault: () => event.preventDefault() });
      };
    });
    return request;
  };
})();"""
READY = "() => { try { return Boolean((LITE || globalThis.__emuwebReady) && C.docAvail() && currentModel); } catch { return false; } }"
TOLD = """() => { const box = document.getElementById("face-failed");
    return !box.hidden && box.querySelector("p").textContent.includes("storage does not answer"); }"""
RINGS = '() => !document.getElementById("face-loading").hidden'
# What the page is doing, for a failure.
STATE = """() => { const say = f => { try { return String(f()); } catch (error) { return "error " + error.message; } }, by = id => document.getElementById(id);
    return JSON.stringify({ now: Math.round(performance.now()), loaded: document.readyState, visible: document.visibilityState, silent: say(() => globalThis.silent), held: say(() => heldOpens.length),
        ring: say(() => !by("face-loading").hidden), message: say(() => by("face-failed").hidden ? "" : by("face-failed").textContent.trim().replace(/\\s+/g, " ")),
        runs: say(() => C.docAvail()), storage: say(() => storageReady), status: say(() => by("status").textContent), dialogs: [...document.querySelectorAll("dialog[open]")].map(d => d.id) }); }"""
# Every file in the storage with its time, read past the silence.
FILES = """async () => { const out = {};
    for (const { name } of await indexedDB.databases()) if (name.endsWith("/persist")) {
        const db = await new Promise((done, fail) => { const r = realOpen(name); r.onsuccess = () => done(r.result); r.onerror = () => fail(r.error); });
        await new Promise((done, fail) => { const r = db.transaction("FILE_DATA").objectStore("FILE_DATA").openCursor(); r.onerror = () => fail(r.error);
            r.onsuccess = () => { const c = r.result; if (!c) return done(); out[c.key] = [+c.value.timestamp, c.value.contents?.length ?? null]; c.continue(); }; });
        db.close();
    }
    return out; }"""


def next_visits(page, silent):
    """From the next visit on the storage is silent, or answers. Not by a setting of the page: a file that Chromium
    loads in another process may not see one yet. The scripts may run in any order, the last one written counts."""
    page.turns = getattr(page, "turns", 0) + 1
    page.add_init_script("if (!(globalThis.silentTurn > %d)) { globalThis.silentTurn = %d; globalThis.silent = %s; }" % (page.turns, page.turns, "true" if silent else "false"))


def silent_start(page):
    """The message comes, no calculator runs, and what is stored stays as it is."""
    next_visits(page, True)
    page.reload(wait_until="domcontentloaded")
    assert page.evaluate("globalThis.silent"), "VOID: the storage is not silent"
    wait_condition(page, RINGS, timeout=10000)
    before = page.evaluate(FILES)
    assert before, "VOID: nothing is stored"
    assert not page.evaluate(TOLD), "the message came at once"
    said(page, before)


def said(page, before):
    wait_condition(page, TOLD, timeout=60000)
    assert not page.evaluate(RINGS), "the ring still turns"
    assert not page.evaluate("Boolean(C.docAvail())"), "a calculator runs without its saved memory"
    page.wait_for_timeout(6000)
    after = page.evaluate(FILES)
    assert after == before, f"the storage was changed: {before} -> {after}"
    assert page.evaluate(TOLD), "the message is gone"


def again(page):
    next_visits(page, False)
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.locator("#face-failed button", has_text="Try again").click(timeout=5000)


def back(page, number):
    wait_condition(page, READY, timeout=120000)
    page.wait_for_timeout(2500)
    assert not page.evaluate(TOLD) and not page.evaluate(RINGS), "the message or the ring still stands"
    assert page.evaluate("Boolean(storageReady)"), "the calculator runs without the storage"
    assert not page.evaluate("document.querySelector('main').inert"), "the keypad is locked"
    got = value(page)
    assert got == number, f"{got!r}, not {number}"


def run(browser, address, case):
    ctx = browser.new_context(viewport=dict(width=1200, height=900))
    ctx.add_init_script(HOOK)
    page, errors = ctx.new_page(), []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    page.goto(address, wait_until="domcontentloaded")
    wait_condition(page, READY, timeout=120000)
    page.wait_for_timeout(1500)
    start(page, "123")
    assert value(page) == "123", "VOID: the number is not in the calculator"
    assert page.evaluate("async () => { const saved = await saveSession(); await persistQueue; return Boolean(saved); }"), "VOID: not saved"
    page.evaluate(SETTLED)
    if case.startswith("switch"):
        page.evaluate("window.__emuwebPane.show('settings')")
        page.evaluate("() => { globalThis.silent = true; void replacingCalculator(() => switchEmulator('emu48', '48GX')); }")
        wait_condition(page, "() => !C.docAvail()", timeout=30000)
        said(page, page.evaluate(FILES))
        # Another address chosen meanwhile must not lock the button.
        page.evaluate("location.hash = '71b'")
        page.wait_for_timeout(1500)
        assert page.evaluate(TOLD), "the message is gone after another address"
        # Open state in the panel would start a calculator without the storage.
        assert page.evaluate("document.querySelector('main').inert"), "the calculator's tools can be used"
        if case == "switch":
            again(page)
        else:
            page.evaluate("answer()")
        wait_condition(page, READY, timeout=120000)
        page.wait_for_timeout(1500)
        if case == "switch-late":
            assert not page.evaluate("document.querySelector('main').inert"), "the calculator stays locked"
            assert page.evaluate("currentModel.modelId") == "48GX", "the chosen calculator did not start"
        page.wait_for_timeout(1500)
        page.evaluate("location.hash = '42s'")
        wait_condition(page, "() => C.docAvail() && currentModel?.modelId === '42S'", timeout=60000)
    else:
        silent_start(page)
        if case == "never":
            again(page)
        else:
            page.evaluate("answer()")
    back(page, "123")
    assert not errors, f"page errors: {errors}"
    ctx.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = parser.parse_args()
    if bool(args.base) == bool(args.lite):
        parser.error("give an address or --lite FOLDER")
    address = (args.lite.resolve() / "42s.html").as_uri() if args.lite else args.base.rstrip("/") + "/#42s"
    cases = ["never", "late"] if args.lite else ["never", "late", "switch", "switch-late"]
    failed = 0
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for case in cases:
            try:
                run(browser, address, case)
                print(f"PASS {case}", flush=True)
            except Exception as error:
                failed += 1
                print(f"FAIL {case}: {(str(error).splitlines() or [repr(error)])[0][:400]}", flush=True)
                for page in (page for ctx in browser.contexts for page in ctx.pages):
                    print("  page:", page.evaluate(STATE), flush=True)
                for ctx in browser.contexts:
                    ctx.close()
    print(f"{len(cases) - failed} passed, {failed} failed, {args.browser}{', Lite' if args.lite else ''}", flush=True)
    return failed


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
