#!/usr/bin/env python3
"""The page saves a calculator soon after it was used, not only when it is left.
GPL-2.0-or-later.

    python3 tools/test_regular_save.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...] [--rounds 5]

killed-*  a number is typed, the browser is killed a few seconds later: the next visit has the number
half      the browser is killed in the middle of a save with a 4 MB card: the old or the new calculator, whole
asked     after a kill the page asks whether to resume: Resume anyway has all of it, Start new keeps the old one and offers it
program   a program that runs is saved from time to time, not without end
killed-program*  the same, killed after one to three minutes without a key: at most the last ten seconds are lost, with a large card the last minute
same      a program that counts gives the same result in the same time while the page saves
off       a calculator that is switched off is not saved
clock     a clock in the display alone is no reason to save
clock-read  save again and again while the HP-48GX reads its clock: no file stands between the time and its checksum
resume-at-clock  a setting or another faceplate at such a stop keeps the stack, and the clock is right
stopped-commands  Copy, Paste, objects, programs and modules at a stop: refused with a message, no hang
debugger  the same with the debugger on, and a save at a stop
unsafe-stop  at a stop between the time and its checksum nothing is saved over the last save, and the page says so
storage   ask once for persistent storage after a successful save, except in Firefox
idle      an unused calculator is not saved
after-paste   a save as soon as Paste finishes must leave the stack intact
other     two tabs, each with a card of its own: the closing one takes nothing from the other
held      a key that is held while the page saves is neither released nor doubled
typing    fast typing and pasting while the page saves
sound     a tone and the calculator's clock while the page saves
unopened  a saved calculator that cannot be opened (no ROM file, damaged) is never written over
question  a question or a dialog that stands open while a save is due: Cancel leaves what was there
taking    cards are put in and taken out while the page saves (disk images are not covered)
refused   a save that fails is said once
time      how long a save holds up the page, and how long it takes, also on a processor four times slower (Chromium)
"""
import argparse
from contextlib import nullcontext
import hashlib
import os
import re
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import click_key, stack_x, upload_state
from test_back_to_1_0 import REFUSE, displays
from test_emu48_flash import download
from test_sound_output import private_sound_server
from test_two_tabs import SETTLED, enter, value
from test_two_tabs_card import TOLD, Tabs, apply_cards, asleep, card_answer, cards_panel

LIMIT = 900
WATCH = """() => { globalThis.saves = []; const save = C.fileSaveAs;
    C.fileSaveAs = (path) => { const begin = performance.now(), result = save(path);
        const one = { at: begin, state: performance.now() - begin }; saves.push(one);
        setTimeout(() => { one.held = performance.now() - begin; persistQueue.then(() => { one.whole = performance.now() - begin; }); });
        return result; }; }"""


class Browser:
    """A browser with a profile that stays, and that can be killed as a power cut does it."""

    def __init__(self, kind, base, env=None):
        self.kind, self.base = kind, base
        self.env = env
        self.profile = tempfile.mkdtemp(prefix="emu-web-kill-")
        self.start()

    def start(self):
        self.ctx = self.kind.launch_persistent_context(self.profile, viewport=dict(width=1200, height=900), env=self.env)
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
        self.tabs.killed = True

    def end(self):
        try:
            self.ctx.close()
        finally:
            shutil.rmtree(self.profile, ignore_errors=True)


def card(page, size, name="large.bin"):
    """A new card in port 2, set up by the dialog's own functions."""
    page.evaluate("""([size, name]) => {
        if (!LITE) $("b-cards").click();
        else if (!$("cardsdlg").open) $("stack-link").click();
        cardPending[2] = { name, size, bytes: new Uint8Array(size * 2048) }; renderCards(false); }""", [size, name])
    apply_cards(page)
    result = page.evaluate('[$("cards-status").textContent, cardsInfo().port2]')
    file = (result[1].get("file") or "").split("/")[-1]       # a second card of that name gets a number
    assert re.fullmatch(re.escape(name[:-4]) + r"(-\d+)?\.bin", file), f"no card in port 2: {result}"
    asleep(page)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=120)
    page.wait_for_timeout(1500)
    asleep(page)


def run_text(page, text):
    """The text on the stack, then OBJ-> of the PRG TYPE menu runs it (HP 48GX and 48SX)."""
    if page.evaluate("typeof Mod._emuPasteByte === 'function'"):
        page.evaluate("""text => { cc("emuSetPasteText", null, ["string"], [text]); cc("emuStackPaste", null, [], []); }""", text)
    else:
        # Public 1.0 takes the calculator's own bytes without a translation.
        page.evaluate("""codes => { cc("emuSetPasteText", null, ["array"], [codes]); cc("emuStackPaste", null, [], []); }""",
                      [*text.replace("\u2192", "\x8d").encode("latin1"), 0])
    page.wait_for_timeout(800)
    asleep(page)
    kml = page.evaluate("currentModel.kml")
    for key in (22, 12 if kml.startswith("real48s") else 13):
        click_key(page, kml, key)
        asleep(page)
    click_key(page, kml, 11)


def fresh(browser, model):
    """A new calculator, past its first screen."""
    page = browser.tabs.open(model)
    if model in ("42s", "28c"):
        page.locator("#screen").focus()
        page.keyboard.press("Escape", delay=200)
        page.wait_for_timeout(1500)
    return page


def settled(page):
    """All that was begun is saved, and the pause after it is over."""
    page.wait_for_timeout(9000)
    page.evaluate(SETTLED)


def killed(model, size=0, wait=5):
    def case(browser, _):
        page = fresh(browser, model)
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
    print(f"      killed during the save, found: {seen}; the page asked whether to resume {browser.tabs.asked} times after the last kill", flush=True)


# A card with something in every part of it, and its sum.
FILL = """path => { const fs = Mod.FS, bytes = fs.readFile(path); for (let i = 0; i < bytes.length; i++) bytes[i] = (i * 7 + (i >> 9)) & 15;
    fs.writeFile(path, bytes); }"""
CARD_SUM = """async () => { const file = cardsInfo().port2.file, bytes = file && Mod.FS.analyzePath(file).exists && Mod.FS.readFile(file);
    return bytes ? [file.split("/").pop(), bytes.length, [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(b => b.toString(16).padStart(2, "0")).join("")] : [file]; }"""
FILE_SUM = CARD_SUM.replace("cardsInfo().port2.file", '"/persist/cards/large.bin"')
# Sums, not the bytes: the calculator with this card has 9 MB.
SUM = """const sum = async path => { const bytes = Mod.FS.readFile(path);
    return [bytes.length, [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(b => b.toString(16).padStart(2, "0")).join("")]; };"""
SAVED = "async () => { " + SUM + " return sum(sessionPath('48GX')); }"
ASIDE = "async () => { " + SUM + " const names = Mod.FS.readdir('/persist/sessions').filter(name => name.includes('set-aside')); return Promise.all(names.map(async name => [name, await sum('/persist/sessions/' + name)])); }"
NOTE = """() => { const note = JSON.stringify({ modelId: "48GX", t: Date.now(), owner: "gone" });
    writePref(RESUME_GUARD, note); return [`${PREF}:${RESUME_GUARD}`, note]; }"""


def note_is_there(browser, key, note):
    """A browser stores a page's settings when it likes, Chromium also later than eight seconds.
    A file of the same site, without the calculator's code, puts the note there if the kill came first."""
    page = browser.ctx.new_page()
    page.goto(browser.base + "app.js")
    kept = page.evaluate("""([key, note]) => { const kept = localStorage.getItem(key) === note; localStorage.setItem(key, note); return kept; }""", [key, note])
    page.close()
    return kept


def asked(browser, _):
    """The note of the start is still there, as when the browser was killed before it stored the removal."""
    page = browser.tabs.open("48gx")
    card(page, 4096)
    page.evaluate(FILL, "/persist/cards/large.bin")
    page.evaluate("async () => { await syncPersist(); }")
    for number in ("111", "222", "333"):
        enter(page, number)
    settled(page)
    page.evaluate("async () => { await saveSession(); await persistQueue; }")
    stack, large = levels(page), page.evaluate(CARD_SUM)
    assert large[:2] == ["large.bin", 4096 * 2048], large
    for way in ("Resume anyway", "Start new"):
        key, note = page.evaluate(NOTE)
        page.wait_for_timeout(8000)
        old = page.evaluate(SAVED)
        browser.kill()
        browser.tabs.reply = way
        print(f"      {way}: the note was {'stored before the kill' if note_is_there(browser, key, note) else 'not yet stored at the kill, and was added'}", flush=True)
        page = browser.tabs.open("48gx")
        assert browser.tabs.asked == 1, f"{way}: the page did not ask"
        if way == "Resume anyway":
            assert levels(page) == stack, f"{way}: {levels(page)}, not {stack}"
            assert page.evaluate(CARD_SUM) == large, f"{way}: the card is {page.evaluate(CARD_SUM)}, not {large}"
            settled(page)
            page.evaluate("async () => { await saveSession(); await persistQueue; }")
    assert levels(page) != stack, "Start new: it is the old calculator"
    aside = page.evaluate(ASIDE)
    assert len(aside) == 1 and aside[0][1] == old, f"Start new: set aside {aside}, not the old calculator {old}"
    assert page.evaluate(FILE_SUM) == large, "Start new: the card's file was changed"
    link = page.locator("#set-aside-link")
    said = page.locator("#status").text_content()
    assert link.is_visible() and "set aside" in said, f"Start new: the page says {said!r}"
    with page.expect_download() as exported:
        link.click()
    state = exported.value.path().read_bytes()
    assert [len(state), hashlib.sha256(state).hexdigest()] == old, "Start new: the download is not the old calculator"
    settled(page)
    page.close()
    page = browser.tabs.open("48gx")
    assert [one[1] for one in page.evaluate(ASIDE)] == [old], "Start new: the old calculator is gone after a reload"
    upload_state(page, "old.e48", state)
    page.wait_for_function("$('status').textContent.includes('opened old.e48')", timeout=60000)
    asleep(page)
    assert levels(page) == stack, f"the downloaded calculator has {levels(page)}, not {stack}"
    assert page.evaluate(CARD_SUM) == large, f"the downloaded calculator's card is {page.evaluate(CARD_SUM)}, not {large}"
    print(f"      Resume anyway: stack {stack} and the card of {large[1]} nibbles; Start new: {aside[0][0]}, {old[0]} bytes, the same as the download, which opens with both", flush=True)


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
    assert 2 <= len(saves) <= 15, f"{len(saves)} saves in 40 s"


STORED = """async () => { const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
    const db = await new Promise(done => { const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const times = await new Promise(done => { const out = [], ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").openCursor();
        ask.onsuccess = () => { const at = ask.result; if (!at) return done(out);
            if (at.key.includes("/sessions/") && at.value.contents) out.push(+at.value.timestamp); at.continue(); }; });
    db.close(); return Math.max(...times); }"""


def killed_program(size=0, seconds=60, limit=10):
    """A program that counts and never ends, no key, the page in view: what the browser has when it is killed."""
    def case(browser, _):
        page = browser.tabs.open("48gx")
        if size:
            card(page, size)

        def stop():
            page.locator("#screen").focus()
            page.keyboard.press("Escape", delay=200)
            page.wait_for_timeout(1500)
            asleep(page)
            run_text(page, "N")
            asleep(page)
            return float(value(page))

        count = "0 'N' STO \u00ab WHILE 1 REPEAT 1 'N' STO+ END \u00bb EVAL"
        run_text(page, count)
        page.wait_for_timeout(20000)
        rate = stop() / 20
        assert rate > 1, f"VOID: the program does not count ({rate} a second)"
        settled(page)
        page.evaluate(WATCH)
        run_text(page, count)
        page.wait_for_timeout(seconds * 1000)
        assert not page.evaluate("Mod._emuIsAsleep()"), "VOID: the program does not run"
        saves = [one for one in page.evaluate("saves") if "whole" in one]
        killed = time.time()
        browser.kill()
        # What was stored, before the calculator is opened again and saves by itself.
        page = browser.ctx.new_page()
        page.route("**/nothing.html", lambda route: route.fulfill(content_type="text/html", body="<!doctype html>"))
        page.goto(browser.base + "nothing.html")
        age = killed - page.evaluate(STORED) / 1000
        page.close()
        opened = time.time()
        page = browser.tabs.open("48gx", soon=True)      # it does not wait for the calculator to rest
        page.wait_for_timeout(1000)
        assert not page.evaluate("Mod._emuIsAsleep()"), "the program does not go on after the calculator is opened"
        counted_on = time.time() - opened + 3
        number = stop()
        # A save that is not complete is lost with the browser: the one before it is what remains.
        most = max([(after["at"] + after["whole"] - before["at"]) / 1000 for before, after in zip(saves, saves[1:])] or [seconds])
        print(f"      card {size} KB: {len(saves)} saves in {seconds} s, a kill takes at most the last {most:.1f} s, this one took {age:.1f} s; "
              f"the page stood still for at most {max([one['held'] for one in saves] or [0]):.0f} ms; "
              f"counter {number:.0f}, {rate:.0f} a second", flush=True)
        assert rate * (seconds - 10) * 0.8 < number < rate * (seconds + counted_on) * 1.3, f"the counter is {number}, {rate:.0f} a second"
        assert age <= limit and most <= limit, f"{age:.1f} s were lost, at most {most:.1f} s can be"
        if size:
            assert (page.evaluate("cardsInfo().port2.file") or "").endswith("/large.bin"), "the card is gone"
    return case


def same(browser, _):
    """A program's result and its time by the calculator's own clock: without a save, as shipped, and with a save each second."""
    for size in (0, 4096):
        page = browser.tabs.open("48gx")
        if size:
            card(page, size)
        settled(page)
        # A run that goes on from the one before can take longer, also without a save: all start from one state.
        page.evaluate("regularSave.running = true")
        state, got = download(page), []
        for way in ("no save", "as shipped", "each second", "no save again"):
            page.evaluate("regularSave.running = false")
            upload_state(page, "same.e48", state)
            settled(page)
            inside = page.evaluate("(cardsInfo().port2.file || '').split('/').pop()")
            assert inside == ("large.bin" if size else ""), f"VOID: port 2 has {inside!r} before the run '{way}'"
            page.evaluate("on => { regularSave.running = on; }", way.startswith("no save"))
            page.evaluate(WATCH if not got else "() => { saves.length = 0; }")
            if way == "each second":
                page.evaluate(SAVING, 1000)
            run_text(page, "TICKS 0 1 3000 FOR I I + NEXT SWAP TICKS SWAP - B\u2192R")
            page.wait_for_timeout(5000)
            assert not page.evaluate("Mod._emuIsAsleep()"), "VOID: the program is too short"
            asleep(page)
            count = page.evaluate("clearInterval(globalThis.often), saves.length")
            took = float(value(page)) / 8192
            page.evaluate("regularSave.running = false")
            run_text(page, "SWAP")
            asleep(page)
            got.append((way, float(value(page)), round(took, 2), count, inside))
        print(f"      card {size} KB: result, seconds, saves, card in port 2: {got}", flush=True)
        assert not got[0][3] and not got[3][3] and got[1][3] and got[2][3] > 5, f"VOID: saves {got}"
        assert {one[1] for one in got} == {4501500}, f"the result differs: {got}"
        assert all(abs(one[2] / got[0][2] - 1) < 0.02 for one in got), f"the time differs: {got}"
        page.close()


def off(browser, _):
    page = browser.tabs.open("48gx")
    enter(page, "5")
    run_text(page, "OFF")
    settled(page)
    saves = counted(page, 20)
    assert not saves, f"{len(saves)} saves in 20 s while the calculator is off"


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


STOPPED = "() => JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).stopped"
# Save again and again, and note the program counter and the return stack of each file
# (header, KML name, chipset size, then PC at 32 and the return stack at 48 of CHIPSET).
MANY = """async (count) => { const places = [];
    for (let i = 0; i < count; i++) {
        if (C.fileSaveAs("/tmp/clock.e48") !== 1) throw new Error("not saved");
        const bytes = Mod.FS.readFile("/tmp/clock.e48"), view = new DataView(bytes.buffer, bytes.byteOffset);
        const at = 24 + view.getUint32(16, true);
        places.push([32, 48, 52, 56, 60, 64, 68, 72, 76].map((offset) => view.getUint32(at + offset, true)));
        await new Promise((resolve) => setTimeout(resolve, 3 + i % 7));
    }
    return places; }"""


def levels(page):
    asleep(page)
    # Read all four real objects without further pauses or keys.
    return page.evaluate("""() => {
        const read = (a, n) => Mod.UTF8ToString(Mod._emuMemRead(a, n)).split("").reverse().join("");
        const ptr = a => parseInt(read(a, 5), 16);
        const at = currentModel.model === "S" ? 0x70579 : 0x806F8;
        const top = ptr(at), depth = (ptr(at + 5) - top) / 5 - 1;
        return [depth, ...Array.from({length: Math.min(depth, 4)}, (_, i) => read(ptr(top + i * 5), 21))];
    }""")


FOUR = [4, "057900000000000202933", *[f"0{digit}{'0' * 14}02933" for digit in "321"]]


def waiting(browser, seconds):
    """The WAIT of a program reads the clock all the time."""
    browser.tabs.base += "?sessions=off"
    page = browser.tabs.open("48gx")
    for digit in "123":
        enter(page, digit)
    run_text(page, f"« 123 {seconds} WAIT 456 + » EVAL")
    page.wait_for_timeout(450)
    return page


def clock_read(browser, _):
    """The GX ROM reads the time at 01230 and checks its checksum at 0124C: no file may stand between the two."""
    page = waiting(browser, 12)
    places = page.evaluate(MANY, 500)
    assert not page.evaluate("Mod._emuIsAsleep()"), "the WAIT was over too soon"
    reading = sum(any(0x12F0 <= place < 0x1320 for place in places) for places in places)
    between = [f"{place:05X}" for places in places for place in places if 0x1234 <= place <= 0x124C]
    print(f"      {len(places)} saves, {reading} of them in the clock routine, {len(between)} between time and checksum", flush=True)
    assert reading and not between, between
    # one more file, of a calculator that waits
    state = download(page)
    after_save = levels(page)
    upload_state(page, "clock.e48", state)
    page.wait_for_function("$('status').textContent.includes('opened clock.e48')")
    after_open = levels(page)
    assert after_save == after_open == FOUR, f"after Save {after_save}, after Open {after_open}"


def unsafe_stop(browser, _):
    """At a stop between the time and its checksum no file is made, and the saved calculator stays."""
    base = browser.tabs.base
    for model, codes in (("48gx", (0x1234, 0x123D, 0x124C)), ("48sx", (0x123D, 0x124C))):
        browser.tabs.base = base
        page = browser.tabs.open(model)
        for digit in "123":
            enter(page, digit)
        page.evaluate("async () => { await saveSession(); await persistQueue; }")
        for code in codes:
            run_text(page, "« 123 5 WAIT 456 + » EVAL")
            page.wait_for_timeout(450)
            page.evaluate("cc('emuDbgBreak', null, [], [])")
            page.wait_for_function(STOPPED, timeout=5000)
            page.evaluate("""code => { cc("emuDbgBpAdd", "number", ["number", "number"], [1, code]); cc("emuDbgRun", null, [], []); }""", code)
            page.wait_for_function(STOPPED, timeout=5000)
            page.evaluate("async () => { while (regularSave.running) await new Promise(r => setTimeout(r, 20)); await persistQueue; globalThis.before = storedTime(sessionPath(currentModel.modelId)); }")
            page.evaluate("$('b-save').click()")
            page.wait_for_function("() => $('status').textContent === SAVE_REFUSED", timeout=5000)
            got = page.evaluate("async () => [C.fileSaveAs('/tmp/none.e48'), Mod.FS.analyzePath('/tmp/none.e48').exists, await saveSession()]")
            page.wait_for_timeout(4000)
            assert got == [0, False, False], got
            assert page.evaluate("storedTime(sessionPath(currentModel.modelId)) === before"), "the saved calculator was replaced"
            page.evaluate("cc('emuDbgBpClear', null, [], []); cc('emuDbgOff', null, [], [])")
            asleep(page)
            page.wait_for_function("storedTime(sessionPath(currentModel.modelId)) > before", timeout=15000)
            expect_top(page, "579")
        page.reload()
        page.wait_for_function("() => globalThis.__emuwebReady && C.docAvail()", timeout=120000)
        asleep(page)
        expect_top(page, "579")
        page.close()
    browser.tabs.base = base


CLOCK = """() => { const at = currentModel.model === "S" ? 0x70052 : 0x80058;
    const read = (a, n) => BigInt("0x" + Mod.UTF8ToString(Mod._emuMemRead(a, n)).split("").reverse().join(""));
    const now = new Date(), local = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate(), now.getHours(), now.getMinutes(), now.getSeconds(), now.getMilliseconds());
    const timer = BigInt.asIntN(32, read(0x138, 8));
    return Number(read(at, 13) - timer) / 8192 - (local / 1000 + 719528 * 86400); }"""


def resume_at_clock(browser, _):
    """The calculator stops and goes on between the time and its checksum: for a setting, for another faceplate.
    It stays at the debugger's stop meanwhile."""
    base = browser.tabs.base
    for model, build, codes in (("48gx", "threads", (0x1234, 0x124C)), ("48gx", "coop", (0x124C,)), ("48sx", "threads", (0x124C,))):
        for code in codes:
            for what in ("lcd-delay", "compact-mode"):
                browser.tabs.base = f"{base}?sessions=off&build={build}"
                page = browser.tabs.open(model)
                assert page.evaluate("COOP") == (build == "coop")
                for digit in "123":
                    enter(page, digit)
                run_text(page, "« 123 5 WAIT 456 + » EVAL")
                page.wait_for_timeout(450)
                page.evaluate("cc('emuDbgBreak', null, [], [])")
                page.wait_for_function(STOPPED, timeout=5000)
                page.evaluate("""code => { cc("emuDbgBpAdd", "number", ["number", "number"], [1, code]); cc("emuDbgRun", null, [], []); }""", code)
                page.wait_for_function(STOPPED, timeout=5000)
                page.evaluate("cc('emuDbgBpClear', null, [], [])")
                kml = page.evaluate("currentModel.kml")
                page.evaluate("syncAppearance()")
                page.evaluate("id => { $(id).checked = !$(id).checked; $(id).dispatchEvent(new Event('change', { bubbles: true })); }", what)
                page.wait_for_timeout(2500)
                here = page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()))")
                assert here["stopped"] == 1 and int(here["pc"], 16) == code, f"the stop at {code:05X} moved: {here}"
                page.evaluate("cc('emuDbgStepInto', null, [], [])")
                page.wait_for_function(STOPPED, timeout=5000)
                then = page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()))")
                assert then["pc"] != here["pc"], "the step after it did nothing"
                assert what != "compact-mode" or page.evaluate("currentModel.kml") != kml, "the faceplate did not change"
                page.evaluate("cc('emuDbgOff', null, [], [])")
                asleep(page)
                page.wait_for_timeout(1500)
                got, off = levels(page), page.evaluate(CLOCK)
                print(f"  {model} {build} at {code:05X}, {what}: {got}, clock off by {off:.3f} s", flush=True)
                assert got == FOUR, got
                assert abs(off) < 1, f"the clock is {off} s off"
                page.close()
    browser.tabs.base = base


def stopped_commands(browser, _):
    """At a stop outside its sleep the calculator does nothing for the page: each command says so and comes back at once."""
    base = browser.tabs.base
    everywhere = {"Copy": "cc('emuStackCopy', null, [], [])",
                  "Paste": "(cc('emuSetPasteText', null, ['string'], ['7']), cc('emuStackPaste', null, [], []))"}
    objects = {"load an object": "(Mod.FS.writeFile('/tmp/o', '7'), cc('emuObjectLoad', 'number', ['string'], ['/tmp/o']))",
               "save an object": "cc('emuObjectSave', 'number', ['string'], ['/tmp/p'])"}
    modules = {"LIF export": "cc('emuLifSnapshot', 'number', [], [])", "Load program": "cc('emuLoadStart', 'number', ['string'], ['/tmp/none'])",
               "ports": "applyPortChanges([[1, 'empty', {}]])"}
    for model, build, dark, commands in (("48gx", "threads", True, everywhere | objects), ("48gx", "coop", True, everywhere | objects),
                                         ("28c", "threads", False, everywhere | objects), ("42s", "threads", False, everywhere), ("71b", "threads", False, everywhere | modules)):
        browser.tabs.base = f"{base}?sessions=off&build={build}"
        page = fresh(browser, model)
        asleep(page)
        page.evaluate("cc('emuDbgBreak', null, [], [])")
        page.wait_for_function(STOPPED, timeout=5000)
        page.evaluate("cc('emuDbgStepInto', null, [], [])")
        page.wait_for_timeout(500)
        if dark:        # its display is off: Paste presses ON first
            page.evaluate("""() => { const now = parseInt(Mod.UTF8ToString(Mod._emuMemRead(0x100, 1)), 16);
                cc("emuMemWrite", "number", ["number", "string"], [0x100, (now & 7).toString(16)]); }""")
        place = page.evaluate("() => { const at = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())); return [at.stopped, at.shutdn, at.pc]; }")
        assert place[:2] == [1, 0], f"VOID: {model} is not at such a stop: {place}"
        for name, command in commands.items():
            page.evaluate("""command => { globalThis.done = false; status("");
                globalThis.todo = new Function("return " + command); setTimeout(async () => { const start = performance.now(); await todo(); done = performance.now() - start + 1; }); }""", command)
            try:
                page.wait_for_function("() => globalThis.done", timeout=15000)
            except Exception:
                raise AssertionError(f"{model} {build}, {name}: the page hangs") from None
            took, said, now = page.evaluate("""() => { const at = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()));
                return [done, $("status").textContent, [at.stopped, at.shutdn, at.pc]]; }""")
            print(f"  {model} {build}, {name}: {took:.0f} ms, {said!r}, {now}", flush=True)
            assert "debugger has stopped" in said and now == place and took < 1000, f"{model} {build}, {name}: {took:.0f} ms, {said!r}, {now}"
        page.evaluate("cc('emuDbgOff', null, [], [])")
        page.close()
    browser.tabs.base = base


def expect_top(page, want):
    page.wait_for_timeout(1500)
    got = value(page)
    assert got.strip() == want, f"{got!r} instead of {want}"


def debugger(browser, _):
    """The debugger is on: a save does not disturb the program, and none waits for a calculator that stands at a stop."""
    page = waiting(browser, 8)
    page.evaluate("cc('emuDbgBreak', null, [], [])")
    page.wait_for_function(STOPPED, timeout=5000)
    page.evaluate("cc('emuDbgRun', null, [], [])")
    page.evaluate(MANY, 150)
    page.evaluate("cc('emuDbgBreak', null, [], [])")
    page.wait_for_function(STOPPED, timeout=5000)
    took, saved, refused = page.evaluate("""() => { const begin = performance.now(), saved = C.fileSaveAs('/tmp/stop.e48') === 1;
        return [performance.now() - begin, saved, Mod._emuSaveRefused() === 1]; }""")
    print(f"      at a stop the save took {took:.0f} ms, {'refused in the clock routine' if refused else 'saved'}", flush=True)
    assert took < 1000 and saved != refused, (took, saved, refused)      # where it stands is chance: unsafe-stop tests the refusal
    page.evaluate("cc('emuDbgRun', null, [], [])")
    got = levels(page)
    page.evaluate("cc('emuDbgOff', null, [], [])")
    assert got == FOUR == levels(page), got


def storage(browser, _):
    """A pending storage request must not hold up this save or the next one."""
    browser.ctx.add_init_script("""globalThis.storageCalls = [];
        Object.defineProperty(navigator, "storage", {value: {
            persisted: async () => { storageCalls.push("checked"); return false; },
            persist: () => { storageCalls.push("asked"); return new Promise(() => {}); }
        }});""")
    page = browser.tabs.open("42s")
    page.evaluate("""async () => {
        const write = persistBytes;
        if (storageCalls.length) throw Error("asked at startup");
        persistBytes = async () => false;
        try {
            if (await saveSession() || storageCalls.length) throw Error("asked on a failed save");
        } finally { persistBytes = write; }
    }""")
    asleep(page)
    calls = page.evaluate("""async () => {
        const write = persistBytes;
        persistBytes = async (...args) => {
            const ok = await write(...args);
            if (ok) storageCalls.push("saved");
            return ok;
        };
        try {
            for (let i = 0; i < 2; i++) {
                if (!await Promise.race([saveSession(), new Promise(resolve => setTimeout(resolve, 5000, false))]))
                    throw Error("save failed or blocked on the storage request");
            }
            return storageCalls;
        } finally { persistBytes = write; }
    }""")
    print("  Storage requests", browser.kind.name, calls, flush=True)
    expected = [] if browser.kind.name == "firefox" else ["checked", "asked"]
    assert calls == ["saved", *expected, "saved"], calls


def idle(browser, _):
    page = browser.tabs.open("48gx")
    enter(page, "5")
    settled(page)
    saves = counted(page, 20)
    assert not saves, f"{len(saves)} saves in 20 s without use"


def after_paste(browser, _):
    page = browser.tabs.open("48gx")
    enter(page, "4")
    asleep(page)
    for text in ("123", "456"):
        # Save in the same turn as Paste, before the next animation frame.
        assert page.evaluate("""async text => {
            Object.defineProperty(navigator, "clipboard", { configurable: true, value: {readText: async () => text} });
            globalThis.prompt = () => text;
            await $("b-paste").onclick();
            return saveSession();
        }""", text)
    page.wait_for_timeout(2200)
    asleep(page)
    for wanted in ("456", "123", "4"):
        got = stack_x(page)
        assert got == wanted, (got, wanted)
        page.locator("#screen").focus()
        page.keyboard.press("Backspace", delay=150)  # DROP
        asleep(page)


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


# Only read: what the browser has stored of the calculator, and whether the real number is in its memory.
HELD = """async number => { const state = { failed: regularSave.failed, running: regularSave.running, waiting: Boolean(regularSave.first), status: $("status").textContent };
    const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
    const db = await new Promise(done => { const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const one = await new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").get(sessionPath(currentModel.modelId)); ask.onsuccess = () => done(ask.result); });
    db.close();
    const digits = String(number), real = "33920" + String(digits.length - 1) + "00" + [...digits.padEnd(12, "0")].reverse().join("") + "0";
    let single = "", packed = "";
    for (const byte of one.contents) { single += (byte & 15).toString(16); packed += (byte & 15).toString(16) + (byte >> 4).toString(16); }
    return { ...state, age: Date.now() - +one.timestamp, number: single.includes(real) || packed.includes(real) }; }"""
SAVING = """ms => { globalThis.often = setInterval(() => { globalThis.done = (globalThis.done || 0) + 1; void saveSession(); }, ms); }"""
SILENT = """registerProcessor("gap", class extends AudioWorkletProcessor {
    constructor() { super(); this.now = this.most = this.heard = 0; this.port.onmessage = () => this.port.postMessage([this.heard, this.most]); }
    process(inputs) { for (const v of inputs[0][0] || new Float32Array(128)) {
        if (Math.abs(v) > 0.01) { if (this.heard) this.most = Math.max(this.most, this.now); this.heard++; this.now = 0; } else this.now++; }
        return true; } });"""


def slowly(browser, page, rate=4):
    """The processor at a quarter of its speed (Chromium)."""
    if browser.kind.name == "chromium":
        browser.ctx.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", dict(rate=rate))


def held(browser, _):
    """A key that is held while the page saves gives what it gives without a save."""
    for model, size in (("48gx", 0), ("48gx", 2048), ("42s", 0), ("28c", 0)):
        page = fresh(browser, model)
        if size:
            card(page, size)
            slowly(browser, page)
        enter(page, "5")
        settled(page)
        page.evaluate(WATCH)
        page.locator("#screen").focus()
        page.keyboard.down("7")
        page.wait_for_timeout(8000)             # longer than SAVE_LATEST: the page saves by itself
        during = len(page.evaluate("saves"))
        page.keyboard.up("7")
        page.wait_for_timeout(300)
        enter(page, "1")
        assert during, f"VOID: {model}, no save while the key was down"
        assert value(page) == "71", f"{model}, card {size} KB: a held 7, then 1 gave {value(page)!r}"
        assert page.evaluate("heldKeys.size") == 0, f"{model}: a key is still down"
        page.close()
    # A key that repeats: digits left after Backspace was held, without and with a save each half second.
    page = browser.tabs.open("48gx")
    card(page, 2048)
    slowly(browser, page)
    enter(page, "5")
    left = []
    for saving in (False, True) * 4:
        settled(page)
        page.evaluate("on => { regularSave.running = !on; }", saving)
        for _ in range(60):
            page.keyboard.press("1", delay=60)
            page.wait_for_timeout(40)
        if saving:
            page.evaluate(SAVING, 500)
        page.keyboard.down("Backspace")
        page.wait_for_timeout(3000)
        page.keyboard.up("Backspace")
        page.evaluate("clearInterval(globalThis.often)")
        page.wait_for_timeout(1000)
        for key in ("Enter",):
            page.keyboard.press(key, delay=90)
        page.wait_for_timeout(1000)
        got = value(page)
        left.append(len(got.split("E")[0].replace(".", "")) + 0 if "E" not in got else 1 + int(got.split("E")[1]))
    page.evaluate("regularSave.running = false")
    without, saving = left[::2], left[1::2]
    print(f"      digits left of 60 after 3 s of Backspace: {without} without a save, {saving} with six", flush=True)
    # The browser's own clock makes the runs differ. What the saves do must be less than that.
    spread = max(3, max(without) - min(without))
    assert max(left) < 55 and abs(sum(saving) - sum(without)) / 4 <= spread, f"the repeat differs: {without} without, {saving} with saves"
    # The HP-71B cannot be read as text: the key repeats, and nothing goes on after it.
    page = browser.tabs.open("71b")
    settled(page)
    page.evaluate(WATCH)
    page.locator("#screen").focus()
    page.keyboard.press("7", delay=90)
    page.wait_for_timeout(500)
    once = displays(page, 3)
    page.keyboard.down("7")
    page.wait_for_timeout(8000)
    page.keyboard.up("7")
    page.wait_for_timeout(500)
    after = displays(page, 3)
    page.wait_for_timeout(3000)
    assert page.evaluate("saves.length"), "VOID: 71B, no save"
    assert not once & after and after & displays(page, 3), "71B: the key did not repeat, or went on after its release"


def typing(browser, _):
    """Fast typing and pasting while the page saves all the time."""
    for size in (0, 4096):
        page = browser.tabs.open("48gx")
        if size:
            card(page, size)
            if browser.kind.name == "chromium":
                browser.ctx.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", dict(rate=4))
        text = "".join(chr(65 + n % 26) for n in range(2000))

        def pastes(when):
            """Five texts, each with a number of its own; what is not there is told with what is there instead."""
            missing = []
            for number in range(3):
                page.evaluate("told.splice(0)")
                page.evaluate("""t => { cc("emuSetPasteText", null, ["string"], [t]); cc("emuStackPaste", null, [], []); }""", f"{chr(65 + number)}-{text}")
                page.wait_for_timeout(1500)
                asleep(page)
                got = stack_x(page)
                if f"{chr(65 + number)}-{text}" not in (got or ""):
                    missing.append(f"{when}, text {number}: {len(got or '')} characters {(got or 'nothing')[:30]!r}, told {page.evaluate('told')}")
            return missing

        page.evaluate("regularSave.running = true")
        alone = pastes("without a save")
        page.evaluate("regularSave.running = false")
        enter(page, "5")
        page.evaluate(SAVING, 400)
        wrong = []
        for number in range(50 if not size else 20):
            digits = str(1234567890 + number * 97654321)[-10:].replace("0", "7")
            page.locator("#screen").focus()
            for key in digits:
                page.keyboard.press(key, delay=30)
                page.wait_for_timeout(20)
            asleep(page)
            page.keyboard.press("Enter", delay=90)
            asleep(page)
            if value(page) != digits:
                wrong.append((digits, value(page)))
        wrong += pastes("with saves")
        count = page.evaluate("clearInterval(globalThis.often), globalThis.done")
        print(f"      card {size} KB: {count} saves while typing", flush=True)
        assert not alone, f"VOID: {alone}"
        assert count > 20 and not wrong, f"card {size} KB, {len(wrong)} wrong, first {wrong[:5]}"
        page.close()


def sound(browser, _):
    """The longest silence in a tone of five seconds, and the calculator's clock, with and without saves."""
    # Only Chromium exposes the test's CPU throttling control.
    for size, rate in ((2048, 4 if browser.kind.name == "chromium" else 1), (4096, 1)):
        tone(browser, size, rate)


def tone(browser, size, rate):
    page = browser.tabs.open("48gx")
    card(page, size)
    slowly(browser, page, rate)
    x, y = page.locator("#screen").bounding_box()["x"], page.locator("#screen").bounding_box()["y"]
    page.mouse.click(x + 5, y + 5)
    enter(page, "5")
    gaps, clocks = [], []
    for saving in (False, True):
        settled(page)
        run_text(page, "TICKS B\u2192R")
        asleep(page)
        begin = float(value(page)) / 8192, time.time()
        page.evaluate("on => { regularSave.running = !on; }", saving)
        page.evaluate("""async code => { const a = globalThis.__emuwebAudio; if (!globalThis.gap) {
            await a.ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([code], { type: "text/javascript" }))); }
            if (a.ctx.state !== "running") throw new Error("no running audio context");
            globalThis.gap = new AudioWorkletNode(a.ctx, "gap");
            a.node.connect(gap);
            gap.connect(a.ctx.destination); }""", SILENT)
        if saving:
            page.evaluate(SAVING, 1000)
        run_text(page, "1000 5 BEEP")
        page.wait_for_timeout(9000)
        page.evaluate("clearInterval(globalThis.often)")
        heard, most = page.evaluate("new Promise(done => { gap.port.onmessage = event => done(event.data); gap.port.postMessage(0); })")
        samples = page.evaluate("globalThis.__emuwebAudio.ctx.sampleRate")
        assert heard > samples, f"VOID: no tone was heard ({heard} samples)"
        gaps.append(round(1000 * most / samples))
        run_text(page, "TICKS B\u2192R")
        asleep(page)
        clocks.append(round(float(value(page)) / 8192 - begin[0] - (time.time() - begin[1]), 2))
    page.evaluate("regularSave.running = false")
    print(f"      card {size} KB, processor 1/{rate}: longest silence in the tone: {gaps[0]} ms without a save, {gaps[1]} ms with one each second; "
          f"the clock differs by {clocks[0]} s and {clocks[1]} s", flush=True)
    assert abs(clocks[1] - clocks[0]) < 0.5, f"the clock: {clocks}"


FILES = """async () => { await persistQueue; const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
    const db = await new Promise(done => { const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const files = await new Promise(done => { const out = {}, ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").openCursor();
        ask.onsuccess = () => { const at = ask.result; if (!at) return done(out);
            if (at.key.includes("/sessions/") && at.value.contents) out[at.key.split("/").pop()] = [at.value.contents.length, [...at.value.contents.slice(0, 3000)], at.value.contents.reduce((sum, byte) => Math.imul(sum ^ byte, 16777619) >>> 0, 7)]; at.continue(); }; });
    db.close(); return files; }"""


ONE_BYTE = """async ([name, step]) => { const db = await new Promise(async done => { const all = await indexedDB.databases();
        const open = indexedDB.open(all.map(db => db.name).find(name => name.endsWith("/persist"))); open.onsuccess = () => done(open.result); });
    await new Promise((done, bad) => { const files = db.transaction("FILE_DATA", "readwrite").objectStore("FILE_DATA"), key = `/persist/sessions/${name}`, ask = files.get(key);
        ask.onsuccess = () => { const value = ask.result; value.contents[value.contents.length - 9] += step; files.put(value, key); };
        files.transaction.oncomplete = done; files.transaction.onabort = files.transaction.onerror = bad; }); db.close(); }"""


# The quick copy that a closing page leaves, as FILES gives a stored state, and the times of both.
QUICK = """async name => { const key = Object.keys(localStorage).find(key => key.endsWith(":checkpoint:48GX")); if (!key) return null;
    const parts = localStorage.getItem(key).split(":"), bytes = Uint8Array.from(atob(parts.at(-1)), one => one.charCodeAt(0));
    const db = await new Promise(async done => { const all = await indexedDB.databases();
        const open = indexedDB.open(all.map(db => db.name).find(name => name.endsWith("/persist"))); open.onsuccess = () => done(open.result); });
    const stored = await new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").get(`/persist/sessions/${name}`); ask.onsuccess = () => done(+ask.result.timestamp); }); db.close();
    return { newer: Number(parts[0]) > stored, state: [bytes.length, [...bytes.slice(0, 3000)], bytes.reduce((sum, byte) => Math.imul(sum ^ byte, 16777619) >>> 0, 7)] }; }"""


def unopened(browser, _):
    """A saved calculator that cannot be opened stays as it is, whatever is typed afterwards."""
    page = browser.tabs.open("48gx")
    enter(page, "111")
    settled(page)
    rom, name = page.evaluate("[currentModel.rom, sessionPath(currentModel.modelId).split('/').pop()]")
    page.close()                # it saves once more
    page = browser.ctx.new_page()
    page.goto(browser.base + "style.css")
    page.wait_for_timeout(2000)
    # The browser has kept the ROM file of the first visit.
    page.evaluate("""async () => { for (const name of await caches.keys()) await caches.delete(name);
        await new Promise(done => { const ask = indexedDB.deleteDatabase("emu-web-assets"); ask.onsuccess = ask.onerror = ask.onblocked = () => done(); }); }""")
    whole, copy = page.evaluate(FILES.replace("await persistQueue; ", ""))[name], page.evaluate(QUICK, name)
    if copy and copy["newer"]:
        whole = copy["state"]
    print(f"      expected: {'the quick copy' if copy and copy['newer'] else 'the stored state'}, {whole[0]} bytes, sum {whole[2]}", flush=True)
    page.close()
    # The ROM file does not come.
    page = browser.ctx.new_page()
    page.route(lambda url: rom.lower() in url.lower(), lambda route: route.abort())
    page.goto(browser.base + "#48gx", wait_until="domcontentloaded")
    page.wait_for_timeout(15000)
    assert not page.evaluate("typeof Mod !== 'undefined' && Boolean(Mod && C.docAvail())"), "VOID: the calculator runs without its ROM"
    # A quick copy that is newer than the stored state takes its place at the start, byte for byte.
    at_start = page.evaluate(FILES).get(name)
    assert at_start == whole, f"without the ROM: the start left {at_start and (at_start[0], at_start[2])}, not {(whole[0], whole[2])}"
    for key in "222":
        page.keyboard.press(key, delay=90)
    page.wait_for_timeout(10000)
    assert page.evaluate(FILES).get(name) == whole, "without the ROM: the saved calculator changed"
    # Control: one changed byte near the end of what is stored is noticed. Then it is put back.
    for step in (1, -1):
        page.evaluate(ONE_BYTE, [name, step])
        assert (page.evaluate(FILES).get(name) == whole) == (step < 0), f"VOID: the comparison does not notice a changed byte ({step})"
    page.close()
    # The state is damaged.
    page = browser.tabs.open("48gx")
    assert value(page) == "111", "VOID: the calculator did not come back"
    settled(page)
    page.evaluate("""async () => { regularSave.running = true; const path = sessionPath(currentModel.modelId);
        Mod.FS.writeFile(path, Mod.FS.readFile(path).slice(0, 2500)); await syncPersist(); globalThis.saveSession = async () => false; }""")
    damaged = page.evaluate(FILES)[name]
    assert damaged[0] == 2500, "VOID: the state is not damaged"
    page.close()
    page = browser.tabs.open("48gx")
    enter(page, "333")
    settled(page)
    files = page.evaluate(FILES)
    aside = [key for key, one in files.items() if one == damaged]
    assert aside and name not in aside, f"the damaged state is not set aside: {[(key, one[0]) for key, one in files.items()]}"


def question(browser, _):
    """A question and a dialog that stand open while a save is due."""
    page = browser.tabs.open("48gx")
    enter(page, "111")
    settled(page)
    state = page.evaluate("[...Mod.FS.readFile(sessionPath(currentModel.modelId))]")
    enter(page, "222")
    page.locator("#f-state").set_input_files(dict(name="other.e48", mimeType="application/octet-stream", buffer=bytes(state)))
    page.wait_for_function("() => $('confirmdlg').open", timeout=15000)
    page.evaluate("queueSave()")
    page.wait_for_timeout(8000)
    page.locator("#confirm-cancel").click()
    page.wait_for_timeout(1000)
    assert value(page) == "222", f"after Cancel: {value(page)!r}"
    page.evaluate("""() => { $("b-cards").click(); cardPending[2] = { name: "not-wanted.bin", size: 128, bytes: new Uint8Array(128 * 2048) }; renderCards(false); queueSave(); }""")
    page.wait_for_timeout(8000)
    page.evaluate("$('cardsdlg').close()")
    settled(page)
    browser.kill()
    page = browser.tabs.open("48gx")
    got = value(page), page.evaluate("cardsInfo().port2.file") or ""
    assert got == ("222", ""), f"the next visit has {got}"


def card_restarts(browser, _):
    """A second Apply waits for the first restart. A busy calculator refuses both ports."""
    page = browser.tabs.open("48gx")
    run_text(page, "HOME 789 'KEPT' STO 1 2 3")
    asleep(page)
    assert value(page) == "3"
    cards_panel(page)
    page.evaluate("""() => {
        cardPending[2] = { name: "first.bin", size: 128, bytes: new Uint8Array(128 * 2048) };
        renderCards(false);
    }""")
    result = card_answer(page, True)
    assert "Port 2 card inserted." in result, result
    page.locator("#card2-remove").click()
    result = card_answer(page, True)
    assert "Port 2 card removed." in result, result
    page.evaluate('$("cardsdlg").close()')
    page.wait_for_timeout(2500)
    asleep(page)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=120)
    page.wait_for_timeout(1300)
    run_text(page, "HOME KEPT")
    asleep(page)
    assert value(page) == "789", "the variable was lost after two quick changes"
    run_text(page, "0 1 3000 FOR I I + NEXT")
    page.wait_for_timeout(800)
    assert not page.evaluate("Mod._emuIsAsleep()")
    cards_panel(page)
    snapshot = "[cardsInfo(), libraryCards().map(c => c.name), readPref(cardPrefKey(currentModel))]"
    previous = page.evaluate(snapshot)
    page.evaluate("""() => {
        cardPending[1] = null;
        cardPending[2] = { name: "later.bin", size: 128, bytes: new Uint8Array(128 * 2048) };
        renderCards(false);
    }""")
    cycles = page.evaluate("Mod._emuCycles()")
    result = card_answer(page, True)
    assert result == "The calculator is busy. Change the card when it has finished.", result
    assert page.evaluate(snapshot) == previous
    assert page.evaluate("Mod._emuCycles()") != cycles
    page.evaluate('$("cardsdlg").close()')
    asleep(page)
    assert value(page) == "4501500"


def taking(browser, _):
    """Cards put in and taken out while the page saves all the time; then the browser is killed."""
    page = browser.tabs.open("48gx")
    enter(page, "222")
    settled(page)
    first = page.evaluate(HELD, 222)
    print(f"      control, 222 saved before any card: {first}; 333, never typed: {page.evaluate(HELD, 333)['number']}", flush=True)
    assert first["number"], "VOID: the number is not found in the stored calculator"
    enter(page, "111")
    page.evaluate(SAVING, 40)
    for name in ("first.bin", "second.bin", "third.bin"):
        card(page, 128, name)
        print(f"      {name} is in: {value(page)!r}", flush=True)
        browser.tabs.remove(page, 2)
        asleep(page)
        print(f"      {name} is out: {value(page)!r}", flush=True)
    card(page, 128, "last.bin")
    count = page.evaluate("clearInterval(globalThis.often), globalThis.done")
    assert count, "no saves attempted during the card changes"
    # A port change resets the calculator. The 40 ms saves can prolong a
    # temporary sleep during that reset, so finish them before the final
    # ON and entry. The normal save timer must store the new stack.
    page.evaluate(SETTLED)
    asleep(page)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=120)
    asleep(page)
    enter(page, "444")
    before = value(page)
    settled(page)
    print(f"      before the kill: {before!r}, then {value(page)!r}, stored {page.evaluate(HELD, 444)}", flush=True)
    assert before == "444", f"VOID: the calculator shows {before!r} before the kill"
    browser.kill()
    page = browser.tabs.open("48gx")
    got = value(page), (page.evaluate("cardsInfo().port2.file") or "").split("/")[-1]
    sizes = page.evaluate("Object.fromEntries(Mod.FS.readdir('/persist/cards').filter(name => name[0] !== '.').map(name => [name, Mod.FS.stat(`/persist/cards/${name}`).size]))")
    print(f"      {count} saves meanwhile, cards {sizes}", flush=True)
    assert got == ("444", "last.bin"), f"the next visit has {got}"
    assert all(sizes.get(name) == 128 * 2048 for name in ("first.bin", "second.bin", "third.bin", "last.bin")), f"cards: {sizes}"


def times(browser, _):
    page = browser.tabs.open("48gx")
    for slow in (1, 4) if browser.kind.name == "chromium" else (1,):
        if slow > 1:
            browser.ctx.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", dict(rate=slow))
        print("      ten 4 MB cards summed at the start, processor 1/%d: %.0f ms" % (slow, page.evaluate("""() => {
            const cards = Array.from({ length: 10 }, (_, n) => new Uint8Array(4096 * 2048).fill(n)), begin = performance.now();
            cards.forEach(cardSum); return performance.now() - begin; }""")), flush=True)
    rows = [("48gx", 0), ("48gx", 2048), ("48gx", 4096), ("50g", 0), ("42s", 0), ("28c", 0), ("71b", 0)]
    for model, size in rows:
        browser.end()
        browser.profile = tempfile.mkdtemp(prefix="emu-web-kill-")
        browser.start()
        page = fresh(browser, model)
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
            for number in range(3):
                enter(page, str(number + 1))
                page.wait_for_timeout(9000 * (2 if size and slow > 1 else 1))
            page.evaluate(SETTLED)
            saves, pause = page.evaluate("[saves, regularSave.pause]")
            assert saves, f"{model}: no save"
            most = {key: round(max(one.get(key) or 0 for one in saves), 1) for key in ("state", "held", "whole")}
            print(f"      {model}, card {size} KB, processor 1/{slow}: {len(saves)} saves, longest: state {most['state']} ms, "
                  f"page held {most['held']} ms, stored after {most['whole']} ms; pause between saves {pause / 1000:.1f} s", flush=True)


CASES = {"killed-42s": killed("42s"), "killed-48gx": killed("48gx"), "killed-50g": killed("50g"), "killed-71b": killed_71b, "killed-28c": killed("28c"),
         "killed-1s": killed("48gx", wait=1), "killed-2mb": killed("48gx", 2048, 10), "killed-4mb": killed("48gx", 4096, 10),
         "card-restarts": card_restarts,
         "half": half, "asked": asked, "program": program, "killed-program": killed_program(), "killed-program-2mb": killed_program(2048, 150, 60), "killed-program-4mb": killed_program(4096, 150, 60), "same": same, "off": off, "clock": clock, "idle": idle, "refused": refused, "other": other, "held": held, "typing": typing,
         "clock-read": clock_read, "debugger": debugger, "unsafe-stop": unsafe_stop, "resume-at-clock": resume_at_clock, "stopped-commands": stopped_commands, "storage": storage, "after-paste": after_paste, "sound": sound, "unopened": unopened, "question": question, "taking": taking, "time": times}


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
    server = private_sound_server() if args.browser == "firefox" and "sound" in names else nullcontext()
    with server as env, sync_playwright() as playwright:
        for name in names:
            browser = Browser(getattr(playwright, args.browser), args.base.rstrip("/") + "/", env if name == "sound" else None)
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
