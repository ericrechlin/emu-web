#!/usr/bin/env python3
"""Two tabs with the same calculator: neither loses the other one's.
GPL-2.0-or-later.

    python3 tools/test_two_tabs.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...]
    python3 tools/test_two_tabs.py --lite PACKAGE

A tab that was loaded before another tab saved must not write its calculator
over that one. It keeps its own, says so, and offers to reload.
"""
import argparse
import os
import signal
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import finish_memory_recovery, stack_x, wait_condition
from lite_pages import lite_pages

LIMIT = 300     # seconds for one case; a page that hangs has no limit of its own
SETTLED = """async () => {
    for (let i = 0; i < 4; i++) { await new Promise(done => setTimeout(done, 150)); await persistQueue; }
}"""


class Tabs:
    """Pages of one browser profile."""

    def __init__(self, browser, base, lite=False, *, downloads=True):
        self.ctx = browser.new_context(viewport=dict(width=1100, height=800), accept_downloads=downloads)
        self.base, self.lite, self.errors = base, lite, []

    def open(self, model="42s", query=""):
        page = self.ctx.new_page()
        page.on("pageerror", lambda error: self.errors.append(str(error)[:200]))
        page.goto(f"{self.base}/{model}.html" if self.lite else f"{self.base}{query}#{model}", wait_until="domcontentloaded")
        self.wait(page)
        return page

    def wait(self, page):
        wait_condition(page, "() => globalThis.__emuwebReady && C.docAvail()", timeout=120000)
        page.wait_for_timeout(1000)


def start(page, value, model="42s"):
    """A new calculator, past its first screen, with a value."""
    page.locator("#screen").focus()
    if model == "42s":
        page.keyboard.press("Escape", delay=120)
        page.wait_for_timeout(800)
    else:
        finish_memory_recovery(page, rpn=True)
    enter(page, value)


def enter(page, value):
    page.locator("#screen").focus()
    for key in value:
        page.keyboard.press(key, delay=90)
        page.wait_for_timeout(120)
    page.keyboard.press("Enter", delay=90)
    page.wait_for_timeout(600)


def value(page):
    last = (stack_x(page) or "").replace("\r", "").split("\n")[-1].strip().rstrip(".")
    return last.split(":")[-1].strip()


def hide(page, settle=True):
    page.evaluate("""() => {
        Object.defineProperty(document, "visibilityState", { get: () => "hidden", configurable: true });
        document.dispatchEvent(new Event("visibilitychange"));
    }""")
    if settle:
        page.evaluate(SETTLED)


def show(page):
    page.evaluate("""() => {
        Object.defineProperty(document, "visibilityState", { get: () => "visible", configurable: true });
        document.dispatchEvent(new Event("visibilitychange"));
    }""")


def leave(page):
    """Close the tab as a user does."""
    hide(page)
    with page.expect_event("close"):
        page.close(run_before_unload=True)


def question(page, words, seconds=6):
    """Wait for the page's question; its text, or None."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        text = page.evaluate("""() => $("confirmdlg").open
            ? $("confirm-title").textContent + " | " + $("confirm-text").textContent : null""")
        if text and words in text:
            return text
        page.wait_for_timeout(100)
    return None


def answer(page, ok):
    title = page.locator("#confirm-title").text_content()
    page.locator("#confirm-ok" if ok else "#confirm-cancel").click()
    # Another question can follow at once.
    wait_condition(page, "title => !$('confirmdlg').open || $('confirm-title').textContent !== title", arg=title)


def expect(got, wanted, what):
    if got != wanted:
        raise AssertionError(f"{what}: {got!r}, not {wanted!r}")


def told(page):
    assert question(page, "Another tab has saved"), "the tab does not say that another tab has saved"


def overtaken(tabs):
    """Tab A has 111; tab B, opened later, has saved 222."""
    a = tabs.open()
    start(a, "111")
    hide(a)
    b = tabs.open()
    expect(value(b), "111", "the second tab starts with the saved calculator")
    enter(b, "222")
    leave(b)
    return a


def case_stay(tabs):
    a = overtaken(tabs)
    show(a)
    told(a)
    if not tabs.lite:
        text = a.locator("#confirm-text").text_content()
        assert "Settings" in text and "Save state as" in text, "missing instructions for the closing copy"
    answer(a, False)
    expect(value(a), "111", "the tab keeps its own calculator")
    assert "not saved" in a.locator("#status").text_content(), "the tab does not say that it is not saved"
    with a.expect_download() as download:
        a.evaluate("$('b-save').click()")
    assert Path(download.value.path()).stat().st_size > 1000, "Save state gave no file"
    enter(a, "333")
    leave(a)
    expect(value(tabs.open()), "222", "the next visit")


def case_reload(tabs):
    a = overtaken(tabs)
    show(a)
    told(a)
    with a.expect_navigation():
        a.locator("#confirm-ok").click()
    tabs.wait(a)
    expect(value(a), "222", "after Reload")
    enter(a, "444")
    leave(a)
    expect(value(tabs.open()), "444", "the reloaded tab saves again")


def case_untold(tabs):
    """The tab is left before it was looked at again."""
    a = overtaken(tabs)
    enter(a, "333")
    leave(a)
    expect(value(tabs.open()), "222", "the next visit")


def case_killed(tabs):
    """Tab B is gone before IndexedDB answers: only its copy in localStorage is there."""
    a = tabs.open()
    start(a, "111")
    hide(a)
    b = tabs.open()
    b.evaluate("persistQueue.then(() => { Mod.FS.syncfs = () => {}; })")
    enter(b, "222")
    hide(b, settle=False)
    b.wait_for_timeout(500)
    b.close()
    leave(a)
    expect(value(tabs.open()), "222", "the next visit")


def start_after_other_save(page, number):
    """ON clears the initial message and can itself trigger the first save.

    Read the conflict before sending digits or Enter to a modal dialog.
    """
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=120)
    told(page)
    expect(page.locator("#confirm-cancel").inner_text(), "Stay here", "the safe answer")
    print("    before typing", number, ":", page.locator("#confirm-title").text_content(),
          "focus", page.evaluate("document.activeElement.id"), flush=True)
    answer(page, False)
    wait_condition(page, "() => $('status').textContent.includes('not saved')", timeout=5000)
    print("    after Stay here:", page.locator("#status").text_content(), flush=True)
    enter(page, number)
    got = value(page)
    print("    X after typing", got, flush=True)
    expect(got, number, "the second tab took the digits")
    hide(page)
    show(page)
    page.evaluate(SETTLED)
    assert not page.evaluate("$('confirmdlg').open"), "the same save was announced twice"


def case_resuming(tabs):
    """One calculator is still starting when a second tab resumes the same save."""
    a = tabs.open()
    start(a, "123")
    leave(a)
    first = tabs.open()
    assert first.evaluate("resumeGuardTripped('42S')"), "the first resume already ended"

    def until_question_or_ready():
        page = tabs.ctx.new_page()
        page.on("pageerror", lambda error: tabs.errors.append(str(error)[:200]))
        page.goto(tabs.base + ("/42s.html" if tabs.lite else "#42s"))
        page.wait_for_function("() => document.getElementById('confirmdlg')?.open || globalThis.__emuwebReady")
        return page

    b = until_question_or_ready()
    assert not question(b, "did not start", .3), "a live tab was mistaken for a failed resume"
    tabs.wait(b)
    expect(value(b), "123", "the second tab")
    # A stranded note from a failed start still gives a way out.
    b.evaluate("""() => writePref(RESUME_GUARD, JSON.stringify({modelId:"42S", t:Date.now(), owner:"gone"}))""")
    c = until_question_or_ready()
    assert question(c, "did not start"), "missing recovery question after a failed resume"


def case_both_new(tabs):
    """Nothing is stored yet; the first tab that saves is kept."""
    a, b = tabs.open(), tabs.open()
    start(a, "111")
    hide(a)
    start_after_other_save(b, "222")
    expect(value(b), "222", "the second tab keeps its own calculator")
    leave(b)
    expect(value(tabs.open()), "111", "the next visit")


def case_same_moment(tabs):
    a = tabs.open()
    start(a, "111")
    hide(a)
    b = tabs.open()
    enter(b, "222")
    for page in (a, b):
        page.evaluate("persistQueue")
        page.evaluate("globalThis.saves = 0; setTimeout(() => saveSession().then(ok => { saves = ok ? 1 : -1; }), 700)")
    for page in (a, b):
        wait_condition(page, "() => saves !== 0")
    saves = [page.evaluate("saves") for page in (a, b)]
    expect(sorted(saves), [-1, 1], "two saves at the same moment")
    a.close()
    b.close()
    expect(value(tabs.open()), ("111", "222")[saves.index(1)], "the tab that was told it had saved")


def case_rightful(tabs):
    """What a tab that was overtaken leaves in localStorage does not stop the other one."""
    a = tabs.open()
    start(a, "111")
    hide(a)
    b = tabs.open()
    enter(b, "222")
    hide(b)
    a.evaluate("persistQueue.then(() => { Mod.FS.syncfs = () => {}; })")   # its save hangs, its copy stays
    enter(a, "333")
    hide(a, settle=False)
    a.wait_for_timeout(500)
    show(b)
    enter(b, "444")
    leave(b)
    a.close()
    expect(value(tabs.open()), "444", "the next visit")


def case_typing(tabs):
    """The question waits for a pause in the typing: Enter goes to the calculator and does not answer it. The status line says it at once."""
    a = overtaken(tabs)
    a.evaluate("""() => {
        Object.defineProperty(document, "visibilityState", { get: () => "visible", configurable: true });
        globalThis.answered = 0;
        $("confirmdlg").addEventListener("close", () => answered++);
    }""")
    a.locator("#screen").focus()
    for key in "55555":
        a.keyboard.press(key, delay=90)
        a.wait_for_timeout(350)
    assert not a.evaluate("answered || $('confirmdlg').open"), "the question came between two keys"
    assert a.locator("#status").is_visible() and "not saved" in a.locator("#status").text_content(), "typing on, and nothing says that it is not saved"
    a.keyboard.press("Enter", delay=90)
    a.wait_for_timeout(300)
    assert not a.evaluate("answered"), "typing answered the question"
    told(a)
    answer(a, False)
    expect(value(a), "55555", "what was typed")


def case_after_key(tabs):
    """Once the calculator rests, save soon even if the preceding entry was just saved."""
    page = tabs.open()
    start(page, "37")
    page.wait_for_timeout(800)
    page.evaluate("""() => {
        const save = C.fileSaveAs;
        globalThis.times = [];
        C.fileSaveAs = path => { times.push(performance.now() - lastUp); return save(path); };
        addEventListener("keyup", () => globalThis.lastUp = performance.now(), true);
    }""")
    page.locator("#screen").focus()
    page.keyboard.press("4", delay=100)
    page.wait_for_timeout(700)
    times = page.evaluate("times")
    print("    save after key release (ms)", times)
    assert times and 0 < times[0] < 350, "no prompt save after the key"


def case_own_saves(tabs):
    """A tab never stands in its own way."""
    # Without threads: saves as close as these can hang the build with threads.
    a = tabs.open(query="?build=coop")
    start(a, "111")
    a.evaluate("""() => { globalThis.saves = [];
        for (const wait of [0, 60, 120]) setTimeout(() => saveSession(wait === 60).then(ok => saves.push(ok)), wait); }""")
    wait_condition(a, "() => saves.length === 3")
    expect(a.evaluate("saves"), [True] * 3, "three saves in a row")
    enter(a, "222")
    hide(a, settle=False)
    show(a)
    enter(a, "333")
    hide(a)
    show(a)
    a.wait_for_timeout(2500)
    assert not question(a, "", 0.3), "the tab takes its own save for another tab's"
    a.reload()
    tabs.wait(a)
    expect(value(a), "333", "after a reload")
    leave(a)
    expect(value(tabs.open()), "333", "the next visit")


def case_clock_back(tabs):
    """Two changes with only the quick copy available, setting the clock back between them."""
    a = tabs.open()
    a.evaluate("() => { const now = Date.now; Date.now = () => now() + 3600000; }")
    start(a, "12")
    hide(a)
    show(a)
    refuse = """() => {
        const put = IDBObjectStore.prototype.put;
        IDBObjectStore.prototype.put = function (value, key) {
            const request = put.apply(this, arguments);
            if (String(key).includes("/sessions/"))
                request.addEventListener("success", () => this.transaction.abort());
            return request;
        };
    }"""
    a.evaluate(refuse)
    a.add_init_script(f"({refuse})()")
    enter(a, "37")
    hide(a)
    a.reload()
    tabs.wait(a)
    expect(value(a), "37", "the first copy after correcting the clock")
    enter(a, "38")
    hide(a)
    a.reload()
    tabs.wait(a)
    expect(value(a), "38", "the second copy after correcting the clock")


def failing(page):
    """One tab; storage takes no session for four saves. The page must not blame another tab."""
    start(page, "111")
    hide(page)
    show(page)
    page.evaluate("""() => {
        const put = IDBObjectStore.prototype.put;
        globalThis.storageWorks = () => { IDBObjectStore.prototype.put = put; };
        IDBObjectStore.prototype.put = function (value, key) {
            if (String(key).includes("/sessions/")) throw new DOMException("full", "QuotaExceededError");
            return put.apply(this, arguments);
        };
    }""")
    for number in ("222", "333", "444", "555"):
        enter(page, number)
        hide(page)
        show(page)
        assert not question(page, "", 2.5), f"a question after a save that failed ({number})"
    copy, stored = page.evaluate("""() => { const path = sessionPath("42S");
        return [LITE ? LITE.storedCheckpoint() : storedCheckpoint(checkpointKey(EMU, "42S")), storedTime(path)]; }""")
    assert copy and stored in copy["follows"], f"the copy does not name the stored session: {copy and copy['follows']}, {stored}"


def case_storage_fails(tabs):
    a = tabs.open()
    failing(a)
    a.evaluate("storageWorks()")
    enter(a, "666")
    leave(a)
    expect(value(tabs.open()), "666", "the next visit")


def case_storage_fails_killed(tabs):
    a = tabs.open()
    failing(a)
    a.close()
    a = tabs.open()
    expect(value(a), "555", "the copy after the tab was closed")
    enter(a, "666")
    leave(a)
    expect(value(tabs.open()), "666", "the next visit")


def case_old_copy(tabs):
    """A copy that follows an older session than the stored one is not used, whether it has the
    form of this version or an earlier one; one of version 1.0 still is."""
    a = tabs.open()
    start(a, "111")
    assert a.evaluate("saveSession()")
    key, copy, follows = a.evaluate("""() => {
        const path = sessionPath("42S"), key = checkpointKey(EMU, "42S"), at = Mod.FS.stat(path).mtime.getTime();
        writeCheckpoint(key, Mod.FS.readFile(path), at + 3600000, String(at));
        const copy = readPref(key), follows = readPref(followsKey(key));
        dropCheckpoint(key);
        return [`${PREF}:${key}`, copy, follows];
    }""")
    enter(a, "222")
    leave(a)
    time, data = copy.split(":")
    assert follows.split(":")[0] == time, f"the times of the copy are not beside it: {follows}"
    for saved, beside, wanted, what in ((copy, follows, "222", "a copy that follows an older session"),
                                        (f"{follows}:{data}", None, "222", "the same in the earlier form"),
                                        (copy, None, "111", "a copy of version 1.0")):
        page = tabs.ctx.new_page()
        page.goto(f"{tabs.base}no-such-page")
        page.evaluate("""([key, saved, beside]) => { localStorage.setItem(key, saved);
            if (beside) localStorage.setItem(key.replace(":checkpoint", ":checkpoint-follows"), beside); }""", [key, saved, beside])
        page.close()
        page = tabs.open()
        expect(value(page), wanted, what)
        leave(page)


def choose(page, model):
    page.evaluate("""model => {
        const calc = $("calc"), option = [...calc.options].find(o => parsePickerValue(o.value)[1].toLowerCase() === model);
        calc.value = option.value;
        calc.dispatchEvent(new Event("change", { bubbles: true }));
    }""", model)


def case_switch(tabs):
    """A model is opened as it is stored now, also when the page was loaded before."""
    a = tabs.open()
    start(a, "111")
    choose(a, "17bii")
    a.wait_for_function("() => currentModel?.modelId === '17BII' && C.docAvail()")
    a.wait_for_timeout(1500)
    b = tabs.open()
    enter(b, "222")
    leave(b)
    choose(a, "42s")
    a.wait_for_function("() => currentModel?.modelId === '42S' && C.docAvail()")
    a.wait_for_timeout(1500)
    expect(value(a), "222", "the calculator that another tab saved")
    enter(a, "333")
    leave(a)
    expect(value(tabs.open()), "333", "it is saved from this tab again")


def case_leave_model(tabs, other="17bii"):
    """A tab that no longer saves can still go to another calculator."""
    a = overtaken(tabs)
    if question(a, "Another tab has saved", 3):   # the browser gave the tab the focus
        answer(a, False)
    choose(a, other)
    assert question(a, "without saving"), "the tab does not ask before it leaves the calculator"
    answer(a, False)
    a.wait_for_timeout(500)
    expect(a.evaluate("currentModel.modelId"), "42S", "after Cancel")
    expect(value(a), "111", "after Cancel")
    choose(a, other)
    assert question(a, "without saving"), "the tab does not ask again"
    answer(a, True)
    a.wait_for_function("id => currentModel?.modelId.toLowerCase() === id && C.docAvail()", arg=other, timeout=60000)
    expect(value(tabs.open()), "222", "the other tab's calculator")


def case_leave_family(tabs):
    case_leave_model(tabs, "28c")


def case_other_files(tabs):
    """Only the calculator is held back; other files of the tab are stored."""
    a = overtaken(tabs)
    hide(a)
    assert a.evaluate("persistBytes('states/kept.bin', new Uint8Array([1, 2, 3]))"), "the file was not stored"
    leave(a)
    page = tabs.open()
    expect(page.evaluate("[...Mod.FS.readFile('/persist/states/kept.bin')]"), [1, 2, 3], "the file on the next visit")
    expect(value(page), "222", "the next visit")


def case_reset(tabs):
    """Factory reset in the other tab: this one is saved until the new calculator is."""
    a = tabs.open()
    start(a, "111")
    hide(a)
    b = tabs.open()
    assert b.evaluate("restartCalculator(currentModel)")
    b.evaluate(SETTLED)
    enter(a, "222")
    hide(a)
    start_after_other_save(b, "333")
    expect(value(b), "333", "the reset tab keeps its own calculator")
    leave(b)
    expect(value(tabs.open()), "222", "the next visit")


def case_reset_here(tabs):
    """Factory reset in the tab that was overtaken leaves the other tab's calculator alone."""
    a = overtaken(tabs)
    assert a.evaluate("restartCalculator(currentModel)")
    start(a, "333")
    leave(a)
    expect(value(tabs.open()), "222", "the next visit")


BOTH = {"stay": case_stay, "reload": case_reload, "untold": case_untold, "both-new": case_both_new,
        "same-moment": case_same_moment, "rightful": case_rightful, "own-saves": case_own_saves, "killed": case_killed,
        "clock-back": case_clock_back, "after-key": case_after_key, "typing": case_typing,
        "storage-fails": case_storage_fails, "storage-fails-killed": case_storage_fails_killed}
HOSTED = {"old-copy": case_old_copy, "switch": case_switch, "leave-model": case_leave_model, "leave-family": case_leave_family,
          "other-files": case_other_files, "reset": case_reset, "reset-here": case_reset_here}


BOTH["resuming"] = case_resuming


def run(playwright, name, cases, base, lite=False):
    """Each case in a profile of its own; how many failed."""
    failed = 0

    def stop(*_):
        print(f"FAIL {title}: no end after {LIMIT} seconds; the cases after it were not run", flush=True)
        os._exit(1)

    signal.signal(signal.SIGALRM, stop)
    with getattr(playwright, name).launch() as browser:
        for title, case in cases.items():
            signal.alarm(LIMIT)
            tabs = Tabs(browser, base, lite)
            try:
                case(tabs)
                assert not tabs.errors, f"page errors: {tabs.errors}"
                print(f"PASS {title}", flush=True)
            except Exception as error:
                failed += 1
                print(f"FAIL {title}: {str(error).splitlines()[0][:300]}", flush=True)
            tabs.ctx.close()
            signal.alarm(0)
    print(f"{len(cases) - failed} passed, {failed} failed, {name}{', Lite' if lite else ''}", flush=True)
    return failed


def main(both, hosted):
    parser = argparse.ArgumentParser(description="See the head of this file.")
    parser.add_argument("base", nargs="?")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--lite", type=Path, help="the Lite package (ZIP or folder)")
    parser.add_argument("--only", nargs="+", help="these cases")
    args = parser.parse_args()
    cases = {name: case for name, case in (both if args.lite else {**both, **hosted}).items()
             if not args.only or name in args.only}
    assert cases and (args.lite or args.base)
    with sync_playwright() as playwright:
        if args.lite:
            with lite_pages(args.lite) as folder:
                return run(playwright, args.browser, cases, folder.as_uri(), True)
        return run(playwright, args.browser, cases, args.base.rstrip("/") + "/")


if __name__ == "__main__":
    sys.exit(1 if main(BOTH, HOSTED) else 0)
