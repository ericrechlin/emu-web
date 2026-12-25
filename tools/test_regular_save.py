#!/usr/bin/env python3
"""The page saves a calculator soon after it was used, not only when it is left.
GPL-2.0-or-later.

    python3 tools/test_regular_save.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...] [--rounds 5]

killed-*  a number is typed, the browser is killed a few seconds later: the next visit has the number
half      the browser is killed in the middle of a save with a 4 MB card: the old or the new calculator, whole
program   a program that runs is saved from time to time, not without end
clock     a clock in the display alone is no reason to save
idle      an unused calculator is not saved
other     two tabs, each with a card of its own: the closing one takes nothing from the other
refused   a save that fails is said once
time      how long a save holds up the page, and how long it takes, also on a processor four times slower (Chromium)
"""
import argparse
import os
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import click_key
from test_back_to_1_0 import REFUSE, displays
from test_two_tabs import SETTLED, enter, value
from test_two_tabs_card import TOLD, Tabs, asleep

LIMIT = 900
WATCH = """() => { globalThis.saves = []; const save = C.fileSaveAs;
    C.fileSaveAs = (path) => { const begin = performance.now(), result = save(path);
        const one = { at: begin, state: performance.now() - begin }; saves.push(one);
        setTimeout(() => { one.held = performance.now() - begin; persistQueue.then(() => { one.whole = performance.now() - begin; }); });
        return result; }; }"""


class Browser:
    """A browser with a profile that stays, and that can be killed as a power cut does it."""

    def __init__(self, kind, base):
        self.kind, self.base = kind, base
        self.profile = tempfile.mkdtemp(prefix="emu-web-kill-")
        self.start()

    def start(self):
        self.ctx = self.kind.launch_persistent_context(self.profile, viewport=dict(width=1200, height=900))
        self.tabs = Tabs(self.ctx, self.base)

    def processes(self):
        parents, own = {}, set()
        for path in Path("/proc").glob("[0-9]*"):
            try:
                parents[int(path.name)] = int((path / "stat").read_text().rsplit(")", 1)[1].split()[1])
                if self.profile.encode() in (path / "cmdline").read_bytes():
                    own.add(int(path.name))
            except OSError:
                pass
        while more := {pid for pid, parent in parents.items() if parent in own} - own:
            own |= more
        return own - {os.getpid()}

    def kill(self):
        found = self.processes()
        assert found, "the browser's processes were not found"
        for pid in found:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            self.ctx.close()
        except Exception:
            pass
        time.sleep(1)
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket", "lock", ".parentlock"):
            Path(self.profile, name).unlink(missing_ok=True)
        self.start()

    def end(self):
        try:
            self.ctx.close()
        finally:
            shutil.rmtree(self.profile, ignore_errors=True)


def card(page, size, name="large.bin"):
    """A new card in port 2, set up by the dialog's own functions."""
    result = page.evaluate("""async ([size, name]) => { $("b-cards").click();
        cardPending[2] = { name, size, bytes: new Uint8Array(size * 2048) }; renderCards(false); await applyCards();
        const text = $("cards-status").textContent; $("cardsdlg").close(); return [text, cardsInfo().port2]; }""", [size, name])
    assert (result[1].get("file") or "").endswith("/" + name), f"no card in port 2: {result}"
    asleep(page)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=120)
    page.wait_for_timeout(1500)
    asleep(page)


def run_text(page, text):
    """The text on the stack, then OBJ-> of the PRG TYPE menu runs it (HP-48GX)."""
    page.evaluate("""t => { cc("emuSetPasteText", null, ["string"], [t]); cc("emuStackPaste", null, [], []); }""", f'"{text}"')
    page.wait_for_timeout(800)
    asleep(page)
    kml = page.evaluate("currentModel.kml")
    for key in (22, 13):
        click_key(page, kml, key)
        asleep(page)
    click_key(page, kml, 11)


def settled(page):
    """All that was begun is saved, and the pause after it is over."""
    page.wait_for_timeout(9000)
    page.evaluate(SETTLED)


def killed(model, size=0, wait=5):
    def case(browser, _):
        page = browser.tabs.open(model)
        if size:
            card(page, size)
        enter(page, "111")
        settled(page)
        enter(page, "222")
        page.wait_for_timeout(wait * 1000)
        browser.kill()
        page = browser.tabs.open(model)
        got = value(page)
        assert got == "222", f"after the kill: {got!r}"
        if size:
            assert (page.evaluate("cardsInfo().port2.file") or "").endswith("/large.bin"), "the card is gone"
    return case


def killed_71b(browser, _):
    """The HP-71B has no stack to read: its display is compared."""
    page = browser.tabs.open("71b")
    page.locator("#screen").focus()
    page.keyboard.press("1", delay=90)
    settled(page)
    before = displays(page, 4)
    for _ in range(3):
        page.keyboard.press("7", delay=90)
        page.wait_for_timeout(200)
    page.wait_for_timeout(5000)
    typed = displays(page, 4)
    assert not before & typed, "VOID: the display does not show the keys"
    browser.kill()
    shown = displays(browser.tabs.open("71b"), 4)
    assert shown & typed and not shown & before, "after the kill the display is the older one"


def half(browser, rounds):
    page = browser.tabs.open("48gx")
    card(page, 4096)
    enter(page, "100")
    settled(page)
    seen, old = [], "100"
    for number in range(rounds):
        new = str(201 + number)
        page.evaluate("regularSave.running = true")      # the save comes when the test says so
        enter(page, new)
        page.evaluate("ms => { setTimeout(() => { globalThis.begun = true; void saveSession(); }, 50); }", 0)
        page.wait_for_function("() => globalThis.begun", polling=5)
        time.sleep(number * 0.06)
        browser.kill()
        page = browser.tabs.open("48gx")
        got = value(page)
        whole = page.evaluate("""() => { const file = cardsInfo().port2.file; return file && Mod.FS.stat(file).size; }""")
        assert got in (old, new), f"round {number}: {got!r}, neither {old} nor {new}"
        assert whole == 4096 * 2048, f"round {number}: the card has {whole} nibbles"
        seen.append("new" if got == new else "old")
        old = got
        settled(page)
    print(f"      killed during the save, found: {seen}", flush=True)


def counted(page, seconds):
    page.evaluate(WATCH)
    page.wait_for_timeout(seconds * 1000)
    return page.evaluate("saves")


def program(browser, _):
    page = browser.tabs.open("48gx")
    enter(page, "5")
    run_text(page, "\u00ab WHILE 1 REPEAT 1 DROP END \u00bb EVAL")
    page.wait_for_timeout(2000)
    assert not page.evaluate("Mod._emuIsAsleep()"), "VOID: the program does not run"
    settled(page)
    saves = counted(page, 40)
    print(f"      {len(saves)} saves in 40 s", flush=True)
    assert 2 <= len(saves) <= 13, f"{len(saves)} saves in 40 s"


def clock(browser, _):
    page = browser.tabs.open("48gx")
    enter(page, "5")
    run_text(page, "-40 SF")
    settled(page)
    screens = set()
    for _ in range(6):
        screens.add(page.evaluate("$('screen').toDataURL()"))
        page.wait_for_timeout(700)
    assert len(screens) > 2, "VOID: no clock in the display"
    saves = counted(page, 30)
    assert not saves, f"{len(saves)} saves in 30 s with a clock in the display"


def idle(browser, _):
    page = browser.tabs.open("48gx")
    enter(page, "5")
    settled(page)
    saves = counted(page, 20)
    assert not saves, f"{len(saves)} saves in 20 s without use"


def refused(browser, _):
    page = browser.tabs.open("48gx")
    enter(page, "5")
    settled(page)
    page.evaluate("told.splice(0)")
    page.evaluate(REFUSE)
    for number in ("6", "7", "8"):
        enter(page, number)
        settled(page)
    said = [text for text in page.evaluate("told") if "could not save" in text]
    assert len(said) == 1, f"said {len(said)} times: {said}"


def other(browser, _):
    """Two tabs, each with a card of its own; the first one closes without having seen the other one's save."""
    first = browser.tabs.open("48gx")
    card(first, 128, "first.bin")
    enter(first, "111")
    settled(first)
    first.evaluate("regularSave.running = true")            # it saves only when it closes
    second = browser.tabs.open("48gx")
    card(second, 128, "second.bin")
    enter(second, "222")
    settled(second)
    second.close()
    enter(first, "333")
    first.close(run_before_unload=True)
    page = browser.tabs.open("48gx")
    got, file = value(page), page.evaluate("cardsInfo().port2.file") or ""
    assert got == "222" and file.endswith("/second.bin"), f"the other tab's calculator became {got!r} with {file!r}"
    # A tab that stays open says it as soon as it is used.
    second = browser.tabs.open("48gx")
    enter(second, "444")
    settled(second)
    enter(page, "555")
    page.wait_for_function("() => $('confirmdlg').open && /Another tab has saved/.test($('confirm-title').textContent)", timeout=15000)


def times(browser, _):
    rows = [("48gx", 0), ("48gx", 4096), ("50g", 0), ("71b", 0)]
    for model, size in rows:
        browser.end()
        browser.profile = tempfile.mkdtemp(prefix="emu-web-kill-")
        browser.start()
        page = browser.tabs.open(model)
        if size:
            card(page, size)
        if model == "71b":
            page.evaluate("""async () => { Mod.FS.mkdirTree(HPIL_DIR);
                for (let i = 0; i < 4; i++) Mod.FS.writeFile(`${HPIL_DIR}/large${i}.dat`, new Uint8Array(630784)); await syncPersist(); }""")
        for slow in (1, 4) if browser.kind.name == "chromium" else (1,):
            settled(page)
            if slow > 1:
                browser.ctx.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", dict(rate=slow))
            page.evaluate("() => { delete globalThis.saves; }")
            page.evaluate(WATCH)
            for number in range(5):
                enter(page, str(number + 1))
                page.wait_for_timeout(9000 * (2 if size and slow > 1 else 1))
            page.evaluate(SETTLED)
            saves, pause = page.evaluate("[saves, regularSave.pause]")
            assert saves, f"{model}: no save"
            most = {key: round(max(one.get(key) or 0 for one in saves), 1) for key in ("state", "held", "whole")}
            print(f"      {model}, card {size} KB, processor 1/{slow}: {len(saves)} saves, longest: state {most['state']} ms, "
                  f"page held {most['held']} ms, stored after {most['whole']} ms; pause between saves {pause / 1000:.1f} s", flush=True)


CASES = {"killed-42s": killed("42s"), "killed-48gx": killed("48gx"), "killed-50g": killed("50g"), "killed-71b": killed_71b, "killed-28c": killed("28c"),
         "killed-1s": killed("48gx", wait=1), "killed-4mb": killed("48gx", 4096, 10),
         "half": half, "program": program, "clock": clock, "idle": idle, "refused": refused, "other": other, "time": times}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--only", nargs="+", choices=CASES)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    failed = 0

    def stop(*_):
        raise TimeoutError(f"no end after {LIMIT} seconds")

    signal.signal(signal.SIGALRM, stop)
    names = args.only or list(CASES)
    with sync_playwright() as playwright:
        for name in names:
            browser = Browser(getattr(playwright, args.browser), args.base.rstrip("/") + "/")
            signal.alarm(LIMIT)
            try:
                CASES[name](browser, args.rounds)
                assert not browser.tabs.errors, f"page errors: {browser.tabs.errors}"
                print(f"PASS {name}", flush=True)
            except Exception as error:
                failed += 1
                print(f"FAIL {name}: {(str(error).splitlines() or [repr(error)])[0][:300]}", flush=True)
            signal.alarm(0)
            browser.end()
    print(f"{len(names) - failed} passed, {failed} failed, {args.browser}", flush=True)
    return failed


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
