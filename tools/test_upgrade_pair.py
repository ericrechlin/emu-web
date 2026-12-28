#!/usr/bin/env python3
"""Upgrade directly from two independent public 1.0 saves at one address.

    python3 tools/test_upgrade_pair.py --old URL --new URL [--browser firefox]

Only the setup talks to the old server. A stores a calculator in IndexedDB.
B can write only to localStorage. Check the actual bytes of both saves,
the value that opens, and the download on two successive visits.
GPL-2.0-or-later.
"""
import argparse
import base64
import hashlib
from pathlib import Path
import traceback

from playwright.sync_api import sync_playwright
from topbar_controls import open_panel

from test_closing_save import FILES, read_card_notice
from test_emu71_main_ram import prompt
from test_open_state import asked, give, opened
from test_two_tabs import answer, enter, SETTLED, value
from test_two_tabs_card import CARDS, SECOND, Tabs, hold

NOTICE = "Two saved calculators were found. The other copy was set aside"
RAW = 'readPref(checkpointKey(EMU, currentModel.modelId))'
STORED = """async () => {
    const db = await new Promise(done => Mod.IDBFS.getDB(PERSIST, (e,db) => done(db)));
    const tx = db.transaction("FILE_DATA"), files = tx.objectStore("FILE_DATA");
    const session = files.get(sessionPath(currentModel.modelId));
    const all = files.getAll();
    await new Promise((done, fail) => { tx.oncomplete = done; tx.onabort = fail; });
    function encode(bytes) {
        let data = "";
        for (let i = 0; i < bytes.length; i += 8192)
            data += String.fromCharCode(...bytes.subarray(i, i + 8192));
        return btoa(data);
    }
    return [+session.result.timestamp, encode(session.result.contents),
        all.result.filter(v => v.state instanceof Uint8Array).map(v => encode(v.state))];
}"""
REFUSE_ONCE = """if (!localStorage.getItem('refused-once')) {
    localStorage.setItem('refused-once', 'yes');
    const add = IDBObjectStore.prototype.add;
    IDBObjectStore.prototype.add = function (record, key) {
        const request = add.apply(this, arguments);
        if (String(key).startsWith("emu-web:closed-state:"))
            request.addEventListener("success", () => this.transaction.abort());
        return request;
    };
}"""
DISPLAY = """() => {
    const n = Mod.UTF8ToString(Mod._emuMemRead(0x2f480, 192));
    let s = "";
    for (let i = 0; i < n.length; i += 2)
        s += String.fromCharCode(parseInt(n[i+1] + n[i], 16));
    return s.replace(/[^ -~].*/, "").trim().replace(/^>/, "");
}"""

REFUSE_CARD = """if (!localStorage.getItem('library-refused')) {
    const put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function (value, key) {
        const request = put.apply(this, arguments);
        if (key === "/persist/cards/shared-1.bin") {
            localStorage.setItem('library-refused', 'yes');
            request.addEventListener("success", () => this.transaction.abort());
        }
        return request;
    };
}"""

# Inspect the mounted card, the snapshot inside the stored calculator, and
# the independent library image. No save or flush should mask a missing one.
PORT = """async ([text, raw]) => {
    const name = cardsInfo().port2.file;
    const path = "/tmp/public-checkpoint.e48";
    Mod.FS.writeFile(path, Uint8Array.from(atob(raw), c => c.charCodeAt(0)));
    const snapshot = stateCard(path).port2.image;
    Mod.FS.unlink(path);
    const mounted = Mod.FS.readFile(name);
    const db = await new Promise(done => Mod.IDBFS.getDB(PERSIST, (e, db) => done(db)));
    const saved = await new Promise((done, fail) => {
        const read = db.transaction("FILE_DATA").objectStore("FILE_DATA").get(name);
        read.onsuccess = () => done(read.result?.contents);
        read.onerror = () => fail(read.error);
    });
    const marker = [...text].flatMap(c => [c.charCodeAt(0) & 15, c.charCodeAt(0) >> 4]);
    function includes(bytes) {
        if (!bytes) return false;
        for (let at = bytes.indexOf(marker[0]); at !== -1; at = bytes.indexOf(marker[0], at + 1))
            if (marker.every((n, i) => bytes[at + i] === n)) return true;
        return false;
    }
    const same = bytes => !!bytes && snapshot.length === bytes.length && snapshot.every((n, i) => bytes[i] === n);
    const hash = async bytes => !bytes ? null :
        Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), n => n.toString(16).padStart(2, "0")).join("");
    return [cardBase(name), includes(snapshot), includes(mounted), same(mounted), same(saved),
            await hash(snapshot), await hash(mounted), await hash(saved)];
}"""


# The HP-71B can be awake for some time after it was opened, and is then
# saved again by the regular save. That save is right, but its bytes are
# not those of the public version, so it waits until they were compared.
HOLD_REGULAR_SAVE = """(() => {
    const wait = setInterval(() => {
        try { regularSave.running = true; } catch { return; }
        clearInterval(wait);
    }, 5);
})()"""
RELEASE_REGULAR_SAVE = "() => { try { regularSave.running = false; } catch { /* a version without it */ } }"


def showing(page, model):
    return page.evaluate(DISPLAY) if model == "71b" else value(page)


def type_number(page, model, number):
    if model == "71b":
        prompt(page)
        page.locator("#screen").focus()
        for key in number:
            page.keyboard.press(key, delay=140)
            page.wait_for_timeout(250)
    else:
        enter(page, number)
    seen = showing(page, model)
    assert seen == number, (model, number, seen)


def public_pair(tabs, old, model, case):
    """Use the public server for all resources, retaining the upgrade origin."""
    def route(request):
        url = old.rstrip("/") + "/" + request.request.url.split("/", 3)[3]
        request.fulfill(response=request.fetch(url=url))

    tabs.ctx.route("**/*", route)
    a = tabs.open(model)
    assert a.evaluate("BUILD").startswith("b5c3e089")
    if model == "48gx":
        tabs.insert(a, 2, True)
    elif model != "71b":
        a.locator("#screen").focus()
        a.keyboard.press("Escape", delay=150)
        a.wait_for_timeout(1300)
    type_number(a, model, "111")
    assert a.evaluate("saveSession()")
    a.evaluate(SETTLED)
    b = tabs.open(model)
    assert b.evaluate("BUILD").startswith("b5c3e089")
    assert showing(b, model) == "111", "B did not start on the common save"
    if model == "48gx":
        tabs.store(b, 2, "B", SECOND)
    type_number(a, model, "12")
    assert a.evaluate("saveSession()")
    a.evaluate(SETTLED)
    stamp, first, copies = a.evaluate(STORED)
    assert not copies
    if case == "same":
        a.evaluate("""() => {
            const id = currentModel.modelId, path = sessionPath(id);
            writeCheckpoint(checkpointKey(EMU, id), Mod.FS.readFile(path), +Mod.FS.stat(path).mtime + 1000);
        }""")
    else:
        type_number(b, model, "37")
        b.evaluate("""([caseName, time]) => {
            const now = Date.now;
            Date.now = () => caseName === "back" ? now() - 86400000 : time;
            IDBObjectStore.prototype.put = () => { throw new DOMException("full", "QuotaExceededError"); };
        }""", [case, stamp + {"A": -1, "equal": 0, "B": 60000, "back": 0}[case]])
        assert not b.evaluate("saveSession(true)")
        b.evaluate(SETTLED)
    raw = a.evaluate(RAW)
    when, second = raw.split(":")
    when = int(when)
    assert (first == second) == (case == "same")
    if case in ("A", "back"):
        assert stamp > when, (stamp, when)
    if case == "B":
        assert when > stamp
    if case == "equal":
        assert when == stamp
    assert a.evaluate(STORED) == [stamp, first, []]
    original = a.evaluate(FILES)
    print("PUBLIC", model, case, stamp, when,
          *(hashlib.sha256(base64.b64decode(v)).hexdigest()[:12] for v in (first, second)), flush=True)
    for page in (a, b):
        page.evaluate("() => { saveSession = async () => false; }")
        page.close()
    tabs.ctx.unroute("**/*", route)
    return first, second, raw, original


def reopen(tabs, model, download, expected):
    fresh = Tabs(tabs.ctx.browser, tabs.base)
    try:
        page = fresh.open(model)
        if model in ("28c", "42s"):
            page.locator("#screen").focus()
            page.keyboard.press("Escape", delay=150)
            page.wait_for_timeout(1300)
        type_number(page, model, "888")
        name = download.suggested_filename
        give(page, Path(download.path()).read_bytes(), name)
        asked(page, model.upper())
        answer(page, True)
        opened(page, name)
        assert showing(page, model) == expected, "the download did not reopen"
        if model == "48gx":
            stored = page.evaluate(CARDS, [SECOND])
            assert ([SECOND] in stored.values()) == (expected == "37"), stored
        assert not fresh.errors, fresh.errors
    finally:
        fresh.ctx.close()


def library_refused(tabs, args):
    first, second, _, _ = public_pair(tabs, args.old, "48gx", "B")
    tabs.ctx.add_init_script(REFUSE_CARD)
    page = tabs.open("48gx")
    page.evaluate(SETTLED)
    assert page.evaluate("localStorage.getItem('library-refused')") == "yes"
    assert page.evaluate(STORED)[1:] == [second, [first]]
    files = page.evaluate(CARDS, [SECOND])
    print("After refusing the library write", args.browser, files, flush=True)
    assert files == {"shared.bin": []}, files
    assert page.evaluate(PORT, [SECOND, second])[1:5] == [True, True, True, False]
    message = page.locator("#confirm-text").inner_text()
    assert "Both are kept." not in message, "announced an uncommitted image"
    assert "could not save" in message and "RAM Cards" in message, message
    page.locator("#confirm-ok").click()
    page.evaluate("""() => {
        regularSave.running = true;
        saveSession = async () => false;
        keepClosingCards = () => {};
    }""")
    page.close()
    page = tabs.open("48gx")
    assert page.locator("#confirmdlg").is_visible()
    read_card_notice(page)
    assert page.evaluate(STORED)[1:] == [second, [first]]
    assert page.evaluate(PORT, [SECOND, second])[1:5] == [True] * 4
    assert page.evaluate(CARDS, [SECOND]) == {"shared.bin": [], "shared-1.bin": [SECOND]}


def same_card_name(tabs):
    page = tabs.open("48gx")
    hold(page)
    tabs.insert(page, 2, True)
    assert page.evaluate("saveSession()")
    tabs.store(page, 2, "B", SECOND)
    # Only the checkpoint reaches storage, including the library image's
    # previous sum. This is an update, not a conflict.
    assert page.evaluate("""async () => {
        const sync = Mod.FS.syncfs;
        Mod.FS.syncfs = (read, done) => done(new Error("refused"));
        try { if (await saveSession(true)) return false; } finally { Mod.FS.syncfs = sync; }
        saveSession = async () => false;
        keepClosingCards = () => {};
        return storedCheckpoint(checkpointKey(EMU, currentModel.modelId)).cards.includes("shared.bin=");
    }""")
    assert page.evaluate(CARDS, [SECOND]) == {"shared.bin": []}
    page.close()
    page = tabs.open("48gx")
    hold(page)
    page.evaluate(SETTLED)
    assert page.evaluate("cardBase(cardsInfo().port2.file)") == "shared.bin"
    assert not page.locator("#confirmdlg").is_visible()
    observed = tabs.open("42s")
    cards = observed.evaluate(CARDS, [SECOND])
    assert cards == {"shared.bin": [SECOND]}, f"same name, missing change in the library: {cards}"


def check(tabs, args, model, case, refuse):
    if case == "following":
        return same_card_name(tabs)
    if case == "library":
        return library_refused(tabs, args)
    first, second, raw, original = public_pair(tabs, args.old, model, case)
    if refuse:
        tabs.ctx.add_init_script(REFUSE_ONCE)
        page = tabs.open(model)
        assert page.evaluate("localStorage.getItem('refused-once')") == "yes"
        assert page.evaluate(RAW) == raw and page.evaluate(FILES) == original, "backup failure changed a save"
        assert not page.evaluate("saveSession(true)"), "wrote past a failed backup"
        assert page.evaluate(RAW) == raw and page.evaluate(FILES) == original
        link = page.locator("#set-aside-link")
        assert link.is_visible(), "other copy not offered after failure"
        with page.expect_download() as event:
            link.click()
        assert Path(event.value.path()).read_bytes() == base64.b64decode(second)
        page.close()
    expected, other, number = (second, first, "37") if case == "B" else (first, second, "12")
    watch_card = model == "48gx" and case == "B"
    missing = []
    tabs.ctx.add_init_script(HOLD_REGULAR_SAVE)
    for repeat in range(2):
        if repeat and watch_card:
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("globalThis.__emuwebReady && C.docAvail() && currentModel.modelId === '48GX'")
            page.wait_for_function("!resumeGuardTripped('48GX')")
            tabs.ready(page)
        else:
            page = tabs.open(model)
        build = page.evaluate("BUILD")
        assert not build.startswith("b5c3e089")
        if args.control:
            assert build.startswith("9c87b75"), build
        page.evaluate(SETTLED)
        if model == "28c" and page.locator("#confirmdlg").is_visible():
            assert page.locator("#confirm-title").inner_text() == "Calculator from an earlier version"
            assert "original file was kept" in page.locator("#confirm-text").inner_text()
            answer(page, True)
        else:
            read_card_notice(page)
        found = showing(page, model)
        assert found == number, f"expected {number}, showed {found}"
        _, active, copies = page.evaluate(STORED)
        if not repeat or watch_card:
            assert active == expected, "the resumed bytes changed"
        if not watch_card:
            page.evaluate(RELEASE_REGULAR_SAVE)
        assert not page.evaluate(RAW)
        if case == "same":
            assert not copies and NOTICE not in page.locator("#status").inner_text()
            assert not page.locator("#confirmdlg").is_visible()
            return
        assert copies == [other], "the other exact save is missing"
        assert NOTICE in page.locator("#status").inner_text(), "no notice"
        if not repeat:
            with page.expect_download() as download:
                page.locator("#set-aside-link").click()
            assert Path(download.value.path()).read_bytes() == base64.b64decode(other)
        if model == "48gx":
            name, marker, mounted, exact, kept, *digests = page.evaluate(PORT, [SECOND, expected])
            library = page.evaluate(CARDS, [SECOND])
            print("Port 2", args.browser, case, "refused", refuse, "visit", repeat + 1, name,
                  "checkpoint", marker, "mounted", mounted, "library", library,
                  "SHA-256 checkpoint, mounted, library", *digests, flush=True)
            assert marker == mounted == watch_card and exact, "the resumed card is missing"
            if not kept or library.get(name) != ([SECOND] if mounted else []):
                missing.append(repeat + 1)
        open_panel(page, "settings")
        section = page.locator("#closed-saves")
        assert section.is_visible()
        with page.expect_download() as event:
            section.get_by_role("button", name="Download copy from").click()
        assert Path(event.value.path()).read_bytes() == base64.b64decode(other)
        if not repeat:
            reopen(tabs, model, event.value, "12" if case == "B" else "37")
        section.get_by_role("button", name="Delete").click()
        page.locator("#confirm-" + ("ok" if repeat else "cancel")).click()
        if repeat:
            section.wait_for(state="hidden")
            assert not page.evaluate(STORED)[2]
        elif watch_card:
            # A later save, even on pagehide, would hide a library missing
            # at startup. The second visit must use the exact public bytes.
            page.evaluate("""() => {
                regularSave.running = true;
                saveSession = async () => false;
                keepClosingCards = () => {};
            }""")
            continue
        else:
            assert page.evaluate("saveSession()")
        page.close()
    assert not missing, f"the library does not match the mounted card on visits {missing}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--card-only", action="store_true")
    parser.add_argument("--library-only", action="store_true")
    args = parser.parse_args()
    rows = [(m, c, False) for m in ("42s", "48gx") for c in ("B", "A", "equal", "back")]
    rows.extend([("28c", "B", False), ("71b", "A", False)])
    if not args.control:
        rows.extend((m, c, True) for m in ("42s", "48gx") for c in ("B", "equal"))
        rows.extend((m, "same", False) for m in ("42s", "48gx"))
    if args.card_only:
        rows = [("48gx", "B", False), ("48gx", "B", True)]
    if args.library_only:
        rows = []
    if not args.control:
        rows.extend([("48gx", "library", True), ("48gx", "following", False)])
    failures = 0
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for model, case, refuse in rows:
            tabs = Tabs(browser, args.new)
            try:
                check(tabs, args, model, case, refuse)
                assert not tabs.errors, tabs.errors
                print("PASS public pair", args.browser, model, case, "refused", refuse, flush=True)
            except Exception as exc:
                traceback.print_exc()
                print("FAIL public pair", args.browser, model, case, "refused", refuse, str(exc)[:140], flush=True)
                failures += 1
            finally:
                tabs.ctx.close()
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
