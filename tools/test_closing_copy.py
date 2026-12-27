#!/usr/bin/env python3
"""A closing calculator can conflict with the one another tab just saved.
Reopen the copy via Open state in a separate profile. GPL-2.0-or-later.
"""
import argparse
from pathlib import Path
import traceback

from playwright.sync_api import sync_playwright
from topbar_controls import open_panel

from browser_helpers import button_point, click_key
from test_closing_save import read_card_notice
from test_open_state import asked, give, opened
from test_two_tabs import answer, enter, value
from test_two_tabs_card import CARD, CARDS, FIRST, SECOND, Tabs, asleep, hold


def reopen(browser, base, download, card, expected="333"):
    tabs = Tabs(browser, base)
    try:
        page = tabs.open("48gx")
        name = download.suggested_filename
        assert name.endswith(".e48"), name
        enter(page, "888")
        assert value(page) == "888"
        give(page, Path(download.path()).read_bytes(), name)
        asked(page, "48GX")
        answer(page, True)
        opened(page, name)
        got = value(page)
        if expected is None:
            return got
        assert got == expected, "the file did not contain B's stack"
        if card:
            files = page.evaluate(CARDS, [SECOND])
            assert [SECOND] in files.values(), files
        assert not tabs.errors, tabs.errors
    finally:
        tabs.ctx.close()


def close_after_store(page, observe):
    """Use the normal save timer. Close just after a confirmed STO."""
    page.evaluate("""text => {
        cc("emuSetPasteText", null, ["string"], [text]);
        cc("emuStackPaste", null, [], []);
    }""", f'"{SECOND}" :2:B STO')
    asleep(page)
    kml = page.evaluate("currentModel.kml")
    for key in (22, 13):
        click_key(page, kml, key)
        asleep(page)
    page.evaluate("""() => {
        addEventListener("pointerup", () => { globalThis.released = performance.now(); }, {capture:true, once:true});
    }""")
    page.mouse.move(*button_point(page, kml, 11))
    page.mouse.down()
    page.wait_for_timeout(120)
    page.mouse.up()
    if not observe:
        # No explicit flush or inspection of calculator memory. The
        # reopened file and the separate card must both prove the STO.
        page.wait_for_timeout(420)
        with page.expect_event("close"):
            page.close(run_before_unload=True)
        return
    page.wait_for_timeout(235)
    page.wait_for_function("""text => {
        cc("emuCardsFlush", "number", [], []);
        const data = Mod.FS.readFile(cardsInfo().port2.file);
        const code = [...text].flatMap(c => [c.charCodeAt(0) & 15, c.charCodeAt(0) >> 4]);
        for (let i = data.indexOf(code[0]); i !== -1; i = data.indexOf(code[0], i + 1))
            if (code.every((v, j) => data[i + j] === v)) return true;
        return false;
    }""", arg=SECOND, polling=15, timeout=2000)
    page.wait_for_function("performance.now() - released >= 300", polling=5)
    age = page.evaluate("performance.now() - released")
    with page.expect_event("close"):
        page.close(run_before_unload=True)
    assert age >= 300, age
    print("Closed after STO", round(age), "ms from key release", flush=True)


def competing(tabs, card, warned, delayed=False, immediate=False, observe=True):
    first = tabs.open("48gx")
    if card:
        tabs.insert(first, 2, True)
    enter(first, "111")
    assert first.evaluate("saveSession()")
    first.close()
    a, b = tabs.open("48gx"), tabs.open("48gx")
    for page in (a, b):
        assert value(page) == "111"
        if not immediate or page is a:
            hold(page)
    if warned:
        enter(a, "2001")
        assert a.evaluate("saveSession()")
        b.bring_to_front()
        b.evaluate("() => { void checkOtherTabs(); }")
        b.locator("#confirm-cancel").wait_for(state="visible", timeout=8000)
        assert b.locator("#confirm-title").inner_text().startswith("Another tab has saved")
        b.locator("#confirm-cancel").click()
        assert b.evaluate("keptElsewhere()")
    if immediate:
        enter(b, "333")
        assert value(b) == "333"
        close_after_store(b, observe)
    elif card:
        tabs.store(b, 2, "B", SECOND)
    if not immediate:
        enter(b, "333")
        assert value(b) == "333"
    if not warned:
        enter(a, "2001")
        if delayed:
            a.evaluate("""() => {
                persistQueue = new Promise(done => { globalThis.releaseA = done; });
                globalThis.savingA = saveSession();
            }""")
        else:
            assert a.evaluate("saveSession()")
    assert value(a) == "2001"
    if not immediate:
        # No outstanding save can complete before this page goes away.
        b.evaluate("() => { persistQueue = new Promise(() => {}); }")
        with b.expect_event("close"):
            b.close(run_before_unload=True)
    if delayed:
        # Only B has written a quick copy. Another family starts before
        # A's outstanding save reaches storage and supersedes it.
        other = tabs.open("42s")
        assert other.evaluate("""() => !!storedCheckpoint(checkpointKey("emu48", "48GX"))""")
        assert a.evaluate("() => { releaseA(); return savingA; }")
        other.close()
    a.close()
    page = tabs.open("48gx")
    read_card_notice(page)
    assert value(page) == "2001", "A lost its stack"
    if card:
        assert [SECOND] in page.evaluate(CARDS, [SECOND]).values(), "B lost its card"
    open_panel(page, "settings")
    copies = page.locator("#closed-saves")
    assert copies.is_visible(), "no copy of B's calculator offered"
    assert "48GX" in copies.inner_text()
    if copies.get_by_role("button", name="Download").count() != 1:
        details = []
        for button in copies.get_by_role("button", name="Download").all():
            with page.expect_download() as event:
                button.click()
            details.append(reopen(tabs.ctx.browser, tabs.base, event.value, False, None))
        raise AssertionError(f"expected one copy of 333, found {details}")
    with page.expect_download() as event:
        copies.get_by_role("button", name="Download").click()
    reopen(tabs.ctx.browser, tabs.base, event.value, card)
    page.close()
    # Downloading or cancelling deletion must not silently erase the copy.
    page = tabs.open("48gx")
    assert value(page) == "2001"
    open_panel(page, "settings")
    copies = page.locator("#closed-saves")
    for answer in ("cancel", "ok"):
        copies.get_by_role("button", name="Delete").click()
        page.locator("#confirm-" + answer).click()
    copies.wait_for(state="hidden")
    page.close()
    page = tabs.open("48gx")
    assert value(page) == "2001"
    open_panel(page, "settings")
    assert not page.locator("#closed-saves").is_visible()


def single_exit(tabs):
    """pagehide can be followed by visibilitychange, even without beforeunload."""
    page = tabs.open("48gx")
    saves = page.evaluate("""() => {
        const calls = [];
        saveSession = async (leaving, snapshot) => { calls.push([leaving, !!snapshot]); return true; };
        dispatchEvent(new Event('pagehide'));
        Object.defineProperty(document, 'visibilityState', { get: () => 'hidden' });
        document.dispatchEvent(new Event('visibilitychange'));
        return calls;
    }""")
    assert saves == [[True, True]], f"duplicate exit save: {saves}"


def independent(tabs):
    """Two tabs answer Stay here. Deleting one saved copy must keep the other."""
    a = tabs.open("48gx")
    hold(a)
    enter(a, "111")
    assert a.evaluate("saveSession()")
    others = [tabs.open("48gx") for _ in range(2)]
    for page in others:
        hold(page)
        assert value(page) == "111"
    enter(a, "2001")
    assert a.evaluate("saveSession()")
    when = a.evaluate("Date.now()")
    for page, number in zip(others, ("333", "444")):
        page.bring_to_front()
        page.evaluate("() => { void checkOtherTabs(); }")
        page.locator("#confirm-cancel").wait_for(state="visible")
        assert page.locator("#confirm-title").inner_text().startswith("Another tab has saved")
        page.locator("#confirm-cancel").click()
        enter(page, number)
        assert value(page) == number
        page.evaluate("time => { Date.now = () => time; }", when)
        with page.expect_event("close"):
            page.close(run_before_unload=True)
    a.evaluate("() => { saveSession = async () => false; }")
    a.close()
    previous = {}
    for expected in (["333", "444"], ["444"]):
        page = tabs.open("48gx")
        assert value(page) == "2001"
        open_panel(page, "settings")
        rows = page.locator("#closed-list p")
        assert rows.count() == len(expected), rows.count()
        seen, labels, filenames, questions = [], [], [], []
        for row in rows.all():
            labels.append(row.inner_text())
            with page.expect_download() as event:
                row.get_by_role("button", name="Download").click()
            filenames.append(event.value.suggested_filename)
            seen.append(reopen(tabs.ctx.browser, tabs.base, event.value, False, None))
            row.get_by_role("button", name="Delete").click()
            questions.append(page.locator("#confirm-text").inner_text())
            page.locator("#confirm-cancel").click()
        assert sorted(seen) == expected, seen
        for texts in (labels, filenames, questions):
            assert len(set(texts)) == len(seen), f"identical copies on screen or disk: {texts}"
        for number, label, filename, question in zip(seen, labels, filenames, questions):
            identity = label, filename, question
            assert previous.setdefault(number, identity) == identity, "copy changed name"
        print("Independent copies", seen, filenames, labels, questions, flush=True)
        rows.nth(seen.index(expected[0])).get_by_role("button", name="Delete").click()
        page.locator("#confirm-ok").click()
        page.wait_for_function("n => $('closed-list').childElementCount === n", arg=len(expected) - 1)
        page.evaluate("() => { saveSession = async () => false; }")
        page.close()


def earlier(tabs):
    """An earlier quick save has the right name and timestamp, but lacks the last STO."""
    page = tabs.open("48gx")
    hold(page)
    tabs.insert(page, 2, True)
    tabs.store(page, 2, "A", FIRST)
    assert page.evaluate("saveSession()")
    enter(page, "555")
    assert page.evaluate("""async () => {
        const sync = Mod.FS.syncfs;
        Mod.FS.syncfs = (read, done) => done(new Error("refused"));
        try { await saveSession(true); } finally { Mod.FS.syncfs = sync; }
        return !!storedCheckpoint(checkpointKey(EMU, currentModel.modelId));
    }""")
    tabs.store(page, 2, "B", SECOND)
    page.evaluate("() => { C.fileSaveAs = () => 0; }")
    with page.expect_event("close"):
        page.close(run_before_unload=True)
    page = tabs.open("48gx")
    read_card_notice(page)
    assert value(page) == "555"
    found = page.evaluate(CARDS, [FIRST, SECOND])
    assert found.get(CARD) == [FIRST] and [FIRST, SECOND] in found.values(), f"older copy lost STO: {found}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--delayed-only", action="store_true")
    parser.add_argument("--names-only", action="store_true")
    parser.add_argument("--no-flush-only", action="store_true")
    args = parser.parse_args()
    failures = 0
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for name, case in (("single exit", single_exit), ("older copy", earlier), ("independent", independent),
                           ("unanswered without a card", lambda t: competing(t, False, False)),
                           ("unanswered with a card", lambda t: competing(t, True, False)),
                           ("Stay here with a card", lambda t: competing(t, True, True)),
                           ("just after STO", lambda t: competing(t, True, True, immediate=True)),
                           ("STO without a flush", lambda t: competing(t, True, True, immediate=True, observe=False)),
                           ("delayed save after another family", lambda t: competing(t, True, False, delayed=True))):
            if args.delayed_only and not name.startswith(("delayed", "single exit")):
                continue
            if args.names_only and name != "independent":
                continue
            if args.no_flush_only and name != "STO without a flush":
                continue
            tabs = Tabs(browser, args.base)
            try:
                case(tabs)
                assert not tabs.errors, tabs.errors
                print("PASS closing", name, flush=True)
            except Exception as exc:
                traceback.print_exc()
                print("FAIL closing", name, str(exc)[:250], flush=True)
                failures += 1
            finally:
                tabs.ctx.close()
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
