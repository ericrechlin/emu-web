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

from test_closing_save import FILES, read_card_notice
from test_emu71_main_ram import prompt
from test_open_state import asked, give, opened
from test_two_tabs import answer, enter, SETTLED, value
from test_two_tabs_card import CARDS, SECOND, Tabs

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
            request.onsuccess = () => this.transaction.abort();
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


def check(tabs, args, model, case, refuse):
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
    for repeat in range(2):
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
        if not repeat:
            assert active == expected, "the resumed bytes changed"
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
        page.locator("#b-settings").click()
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
        else:
            assert page.evaluate("saveSession()")
        page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--control", action="store_true")
    args = parser.parse_args()
    rows = [(m, c, False) for m in ("42s", "48gx") for c in ("B", "A", "equal", "back")]
    rows.extend([("28c", "B", False), ("71b", "A", False)])
    if not args.control:
        rows.extend((m, c, True) for m in ("42s", "48gx") for c in ("B", "equal"))
        rows.extend((m, "same", False) for m in ("42s", "48gx"))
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
