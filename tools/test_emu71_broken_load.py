#!/usr/bin/env python3
"""HP-71B: Load program and Paste of several lines, and what is left when they are broken off.
GPL-2.0-or-later.

    python3 tools/test_emu71_broken_load.py --base http://127.0.0.1:8123/ [--browser firefox] [--build coop] [--only NAME...] [--lex LIFELEX.dat]
    python3 tools/test_emu71_broken_load.py --lite DIRECTORY

A program of the same name is purged before the first line of the new one is typed. So a page that
is closed in the middle must open again with the calculator of before the load, and say so.

killed, closed      a text program of 300 lines replaces one of the same name; at line 100 the browser is
                    killed, or the tab closed: the old program is whole, one message until it is answered
hidden              the page is hidden during the load, which ends; the tab is closed: the new program is whole
regular             a regular save falls due during the load, then the browser is killed (page only); with --unguarded
                    the page's protection is switched off, and this must fail
escape              Esc three times during a load and during a paste: counts as Cancel, the report comes, the next paste goes in
stopped, refused    Cancel at line 50, or a line that is refused: saved as it is; the report is told again until it is read
full                the save before the load fails: a question, and Cancel changes nothing
lex                 the tab is closed at five moments of loading a LEX file: the calculator works, with the file or without
paste-*             texts of one line and of several, a line too long, a wrong line, a text already begun, Cancel
paste-killed, paste-closed  the same as with Load program, in the middle of 100 lines
"""
import argparse
import signal
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_emu71_drive_write import command
from test_regular_save import Browser

LIMIT = 600
OLD = ("EDIT BIG", "10 A=1", "20 A=A+1", '30 DISP "OLD";A')
NEW = "\n".join(["10 A=0"] + [f"{10 * n} A=A+1" for n in range(2, 300)] + ['3000 DISP "NEW";A']) + "\n"
THREE = '10 DISP "HELLO"\r\n20 DISP 6*7\r\n30 END\r\n'
HUNDRED = "\r\n".join(["1 A=0"] + [f"{10 * n} A=A+1" for n in range(1, 99)] + ["990 DISP A"]) + "\r\n"
LOAD = """([name, text]) => { globalThis.loadEnded = false;
    void __emuwebLoadPrograms([new File([typeof text === "string" ? text : Uint8Array.from(text)], name)]).finally(() => { loadEnded = true; }); }"""
PASTE = """([text, refused]) => { globalThis.pasteEnded = false;
    Object.defineProperty(navigator, "clipboard", { value: { readText: async () => { if (refused) throw new Error("refused"); return text; } }, configurable: true });
    window.prompt = () => text;
    void $("b-paste").onclick().finally(() => { pasteEnded = true; }); }"""
HIDE = """() => { Object.defineProperty(document, "visibilityState", { get: () => "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange")); }"""
OPTIONS = argparse.Namespace()


def open_page(browser):
    page = browser.ctx.new_page()
    page.on("pageerror", lambda error: browser.tabs.errors.append(str(error)[:200]))
    page.goto(f"file://{Path(OPTIONS.lite).resolve()}/71b.html" if OPTIONS.lite else f"{OPTIONS.base}?build={OPTIONS.build}#71b", wait_until="domcontentloaded")
    page.wait_for_function("() => { try { return EMU === 'emu71' && Boolean(C.docAvail()); } catch (e) { return false; } }", timeout=120000)
    page.wait_for_timeout(5000)              # past the guard of a new start
    return page


def saved(page):
    page.wait_for_timeout(6000)
    page.evaluate("async () => { await saveSession(); await persistQueue; }")


def run(page, line):
    ended, shown = command(page, line)
    assert ended, f"{line} did not end: {shown!r}"
    return " ".join(shown.split())


def with_old(browser):
    page = open_page(browser)
    for line in OLD:
        command(page, line)
    got = run(page, "RUN BIG")
    assert got == "OLD 2", f"VOID: the old program: {got!r}"
    size = run(page, "CAT BIG")
    saved(page)
    return page, size


def visible(page, name):
    return page.evaluate("name => { const e = $(name); return Boolean(e && !e.hidden && e.closest('dialog')?.open); }", name)


def until(page, script, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if page.evaluate(script):
            return
        page.wait_for_timeout(20)
    raise AssertionError(f"{what} did not come within {seconds} s")


def begin(page, text=NEW, line=100, name="BIG.txt"):
    page.evaluate(LOAD, [name, text])
    until(page, "!$('load-yes').hidden", 60, "the question whether to replace")
    page.evaluate("$('load-yes').click()")
    if line:
        until(page, f"$('load-progress').value >= {line}", 120, f"line {line}")


def message(page):
    """The message of a new start, answered with OK; empty if there is none."""
    page.wait_for_timeout(1500)
    if not visible(page, "confirm-ok"):
        return ""
    text = page.evaluate("$('confirm-title').textContent + ': ' + $('confirm-text').textContent")
    page.locator("#confirm-ok").click()
    page.wait_for_timeout(300)
    return text


def is_old(browser, size, words):
    """Opened twice without an answer, then once more after it."""
    page = open_page(browser)
    page.wait_for_timeout(1500)
    first = page.evaluate("$('confirmdlg').open && $('confirm-title').textContent")
    page.close(run_before_unload=True)
    page = open_page(browser)
    told = message(page)
    got = run(page, "RUN BIG"), run(page, "CAT BIG")
    assert got == ("OLD 2", size), f"the old program is not whole: {got}, before {size!r}; told {told!r}"
    assert words in told and first, f"told {first!r}, then {told!r}"
    saved(page)
    page.close(run_before_unload=True)
    told = message(open_page(browser))
    assert not told, f"told again after the answer: {told!r}"


def is_new(browser, message_wanted=""):
    page = open_page(browser)
    told = message(page)
    got = run(page, "RUN BIG")
    assert got == "NEW 298", f"the new program is not whole: {got!r}; told {told!r}"
    assert message_wanted in told if message_wanted else not told, f"told {told!r}"


def killed(browser):
    page, size = with_old(browser)
    begin(page)
    browser.kill()
    is_old(browser, size, "while BIG.txt was being loaded")


def closed(browser):
    page, size = with_old(browser)
    begin(page)
    page.close(run_before_unload=True)
    is_old(browser, size, "while BIG.txt was being loaded")


def regular(browser):
    page, size = with_old(browser)
    begin(page, line=1)
    page.evaluate("""() => { globalThis.photos = 0; const save = C.fileSaveAs; C.fileSaveAs = (path) => { photos++; return save(path); }; }""")
    if OPTIONS.unguarded:
        page.evaluate("() => { guardedLoad = null; }")
    begun = time.monotonic()
    until(page, "$('load-progress').value >= 100", 120, "line 100")
    page.wait_for_timeout(max(0, 12000 - 1000 * (time.monotonic() - begun)))       # a use is saved after 5 s at the latest
    photos, due, line = page.evaluate("[photos, regularSave.first > 0, $('load-progress').value]")
    assert page.evaluate("$('load-ok').hidden"), "VOID: the load had ended"
    print(f"    line {line}, {photos} saves since line 1, one is due: {due}", flush=True)
    if not OPTIONS.unguarded:
        assert due, "VOID: no save was due"
        assert not photos, f"{photos} saves in the middle of the load"
    browser.kill()
    is_old(browser, size, "while BIG.txt was being loaded")


def escape(browser):
    page, _ = with_old(browser)
    begin(page, line=10)
    for _ in range(3):
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)
    until(page, "!$('load-ok').hidden && $('loaddlg').open", 60, "the report of the load")
    said = page.evaluate("$('load-report').textContent")
    assert "stopped after line" in said, said
    page.locator("#load-ok").click()
    until(page, "loadEnded", 10, "the end of the load")
    command(page, "EDIT PASTED")
    command(page, "")
    page.evaluate(PASTE, [HUNDRED, False])
    until(page, "$('load-progress').value >= 10 && $('loaddlg').open", 60, "line 10 of the paste")
    for _ in range(3):
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)
    until(page, "!$('load-ok').hidden && $('loaddlg').open", 30, "the report of the paste")
    said = page.evaluate("$('load-report').textContent")
    assert said.startswith("Pasting was stopped before line "), said
    page.keyboard.press("Escape")
    until(page, "pasteEnded && !loadBusy && !$('loaddlg').open", 10, "the end of the paste")
    command(page, "")
    pasted(page, THREE.replace("30 END", "990 END"))
    got = run(page, "LIST 990")
    assert "END" in got, f"the next paste: {got!r}"


def hidden(browser):
    page, _ = with_old(browser)
    begin(page)
    page.evaluate(HIDE)
    until(page, "!$('load-ok').hidden", 180, "the end of the load")
    page.wait_for_timeout(1500)
    page.close(run_before_unload=True)
    is_new(browser)


def partly(browser, words):
    """The report of a load that did not finish: told by the next start, until it is read."""
    page = open_page(browser)
    told = message(page)
    assert words in told, f"told {told!r}, not {words!r}"
    size = run(page, "CAT BIG")
    saved(page)
    page.close(run_before_unload=True)
    page = open_page(browser)
    again = message(page)
    assert not again, f"told again after the answer: {again!r}"
    assert run(page, "CAT BIG") == size, "the lines are not the same after another start"


def stopped(browser):
    page, _ = with_old(browser)
    begin(page, line=50)
    page.evaluate("$('load-cancel').click()")
    until(page, "!$('load-ok').hidden", 60, "the report")
    page.wait_for_timeout(1500)
    page.close(run_before_unload=True)
    partly(browser, "stopped after line")


def refused(browser):
    page, _ = with_old(browser)
    begin(page, text="\n".join(f"{10 * n} A=A+1" if n != 40 else "400 FOR FOR" for n in range(1, 60)) + "\n", line=0)
    until(page, "!$('load-ok').hidden", 90, "the report")
    page.wait_for_timeout(1500)
    page.close(run_before_unload=True)
    partly(browser, "rejected line 40")


def full(browser):
    page, size = with_old(browser)
    page.evaluate("""() => { globalThis.failing = true; const put = IDBObjectStore.prototype.put, set = Storage.prototype.setItem;
        IDBObjectStore.prototype.put = function (...all) { if (failing) throw new DOMException("full", "QuotaExceededError"); return put.apply(this, all); };
        Storage.prototype.setItem = function (...all) { if (failing) throw new DOMException("full", "QuotaExceededError"); return set.apply(this, all); }; }""")
    page.evaluate(LOAD, ["BIG.txt", NEW])
    until(page, "$('confirmdlg').open", 30, "the question")
    text = page.evaluate("$('confirm-text').textContent")
    assert "could not be saved before loading" in text, text
    page.locator("#confirm-cancel").click()
    until(page, "loadEnded", 10, "the end")
    page.evaluate("failing = false")
    got = run(page, "RUN BIG"), run(page, "CAT BIG")
    assert got == ("OLD 2", size), f"Cancel changed something: {got}"


def lex(browser):
    if not OPTIONS.lex:
        return "SKIPPED lex: no --lex FILE"
    data = list(Path(OPTIONS.lex).read_bytes())
    page = open_page(browser)
    seen = []
    for wait in (0, 30, 80, 200, 3000):
        page.evaluate(LOAD, [Path(OPTIONS.lex).name, data])
        page.wait_for_timeout(wait)
        page.close(run_before_unload=True)
        page = open_page(browser)
        told = message(page)
        got = run(page, "DISP 6*7"), run(page, "CAT LIFELEX")
        assert got[0] == "42", f"after {wait} ms the calculator shows {got}"
        there = "LIFELEX" in got[1]
        assert there != ("being loaded" in told) or not told, f"after {wait} ms: {got[1]!r}, told {told!r}"
        seen.append(f"{wait} ms: {'there' if there else 'not there'}, {'told' if told else 'nothing told'}")
        if there:
            command(page, "PURGE LIFELEX")
            saved(page)
    print("    " + "; ".join(seen), flush=True)
    assert seen[-1].startswith("3000 ms: there"), "a load that had ended is not there"


def pasted(page, text, ok=True, limit=90, refused_clipboard=False):
    """What the page says after a paste, its report closed with OK."""
    page.evaluate("status('')")
    page.evaluate(PASTE, [text, refused_clipboard])
    if refused_clipboard:
        until(page, "$('pastedlg')?.open", 10, "the box for the text")
        page.locator("#paste-text").fill(text)
        page.locator("#paste-ok").click()
    until(page, "pasteEnded || !$('load-ok').hidden && $('loaddlg').open", limit, "the end of the paste")
    report = page.evaluate("$('loaddlg').open ? $('load-report').textContent : ''")
    if report and ok:
        page.locator("#load-ok").click()
        until(page, "pasteEnded", 10, "the end of the paste")
    page.wait_for_timeout(300)
    return report or page.evaluate("$('status').textContent")


def display(page):
    page.wait_for_timeout(300)
    page.evaluate("() => { lastCopied = ''; cc('emuStackCopy', null, [], []); }")
    page.wait_for_timeout(200)
    return " ".join((page.evaluate("lastCopied") or "").split())


def several(text, wanted, name="PASTED", box=False):
    def case(browser):
        page = open_page(browser)
        command(page, f"EDIT {name}")
        command(page, "")
        said = pasted(page, text, refused_clipboard=box)
        got = run(page, f"RUN {name}")
        assert got.split()[-1] == wanted, f"RUN shows {got!r}; the page said {said!r}"
    return case


def one(text):
    def case(browser):
        page = open_page(browser)
        command(page, "")
        said = pasted(page, text)
        assert display(page) == ">DISP 6*7", f"the display: {display(page)!r}; the page said {said!r}"
        page.wait_for_timeout(1500)
        assert display(page) == ">DISP 6*7", "END LINE was pressed"
    return case


def too_long(browser):
    page = open_page(browser)
    command(page, "EDIT PASTED")
    command(page, "")
    said = pasted(page, "10 A=1\r\n20 DISP \"" + "X" * 90 + "\"\r\n30 B=2\r\n")
    assert said == "Line 2 of the text has 100 characters, a line of the HP-71B takes 95. Nothing was pasted.", said
    assert display(page) == ">", f"something was typed: {display(page)!r}"
    said = pasted(page, "X" * 96)
    assert said == "The text has 96 characters, the line of the HP-71B takes 95 more. Nothing was pasted.", said
    assert pasted(page, "10 REM " + "Y" * 88 + "\n20 DISP 7\n") and run(page, "RUN PASTED").endswith("7"), "a line of 95 characters was not taken"


def wrong(browser):
    page = open_page(browser)
    command(page, "EDIT PASTED")
    command(page, "")
    said = pasted(page, "10 DISP 1\r\n20 DISP )(\r\n30 DISP 3\r\n")
    assert said.startswith("Pasting stopped at line 2 of the text: the HP-71B shows \"") and said.endswith("The lines after it were not typed."), said
    command(page, "")
    got = run(page, "RUN PASTED")
    assert got == "1", f"RUN shows {got!r}"
    print("    " + said, flush=True)


def strange(browser):
    page = open_page(browser)
    command(page, "EDIT PASTED")
    command(page, "")
    for sign, code in (("\u201c", "201C"), ("\u00e4", "00E4"), ("\u2260", "2260"),
                       ("\u2033", "2033"), ("\U0001f600", "1F600")):
        words = f'has a character that the HP-71B does not take: "{sign}" (U+{code}). Nothing was pasted.'
        # If any first line slips through, RUN below will skip DISP 8.
        said = pasted(page, f"5 GOTO 20\r\n\r\n20 DISP {sign}\r\n30 B=2\r\n")
        assert said == "Line 3 of the text " + words, said
        assert display(page) == ">", f"part of the first line was typed: {display(page)!r}"
        said = pasted(page, "DISP 12" + sign)
        assert said == "The text " + words, said
        assert display(page) == ">", f"something was typed: {display(page)!r}"
    pasted(page, "\ufeff10\tDISP\u00a08\r\n20 END\r\n")
    got = run(page, "RUN PASTED")
    assert got == "8", f"a text with a mark at its begin, a tab and a non-breaking space: RUN shows {got!r}"


def busy(browser):
    page = open_page(browser)
    command(page, "")
    said = pasted(page, "A=1\r\nFOR I=1 TO 1000000 @ NEXT I\r\nA=2\r\n")
    assert said == "Pasting stopped at line 2 of the text: the HP-71B is still busy with it. The lines after it were not typed.", said
    page.keyboard.press("Escape", delay=150)
    page.wait_for_timeout(1500)
    got = run(page, "DISP A")
    assert got == "1", f"the line after it was typed: A is {got!r}"


def output(browser):
    """Output in the middle of a text stands without the prompt: the paste stops there, on purpose."""
    page = open_page(browser)
    command(page, "EDIT PASTED")
    command(page, "")
    said = pasted(page, "DISP 5\r\n10 A=1\r\n")
    assert said == 'Pasting stopped at line 1 of the text: the HP-71B shows "5". The lines after it were not typed.', said


def last_runs(browser):
    page = open_page(browser)
    command(page, "EDIT PASTED")
    command(page, "")
    said = pasted(page, "10 GOTO 10\r\nRUN\r\n")
    assert "stopped" not in said and "nothing" not in said.lower(), f"a last line that still runs is told: {said}"
    assert not page.evaluate("Mod._emuIsAsleep()"), "VOID: the program does not run"


def begun(browser):
    page = open_page(browser)
    command(page, "")
    pasted(page, "DISP 1")
    said = pasted(page, THREE)
    assert said == "Several lines go into an empty command line only, and the HP-71B shows \">DISP 1\". Nothing was pasted.", said
    assert display(page) == ">DISP 1", "the line was changed"
    command(page, "")
    page.evaluate("() => { cc('emuSetPasteText', null, ['string'], ['WAIT 6']); cc('emuStackPaste', null, [], []); return pressKeys([13]); }")
    page.wait_for_timeout(700)
    said = pasted(page, THREE)
    assert "Nothing was pasted" in said or "nothing was pasted" in said, f"while a command runs: {said}"


def paste_cancel(browser):
    page = open_page(browser)
    command(page, "EDIT PASTED")
    command(page, "")
    page.evaluate(PASTE, [HUNDRED, False])
    until(page, "$('load-progress').value >= 20", 60, "line 20")
    page.evaluate("$('load-cancel').click()")
    until(page, "!$('load-ok').hidden", 30, "the report")
    said = page.evaluate("$('load-report').textContent")
    page.locator("#load-ok").click()
    assert said.startswith("Pasting was stopped before line ") and "were not typed" in said, said
    line = int(said.split("line ")[1].split()[0])
    command(page, f"{10 * line} DISP A")
    got = run(page, "RUN PASTED")
    assert got == str(line - 2), f"stopped before line {line}, RUN shows {got!r}"


def paste_broken(how):
    def case(browser):
        page, size = with_old(browser)
        command(page, "")
        page.evaluate(PASTE, [HUNDRED.replace("990 DISP A", '990 DISP "NEW";A'), False])
        until(page, "$('load-progress').value >= 40", 90, "line 40")
        browser.kill() if how == "killed" else page.close(run_before_unload=True)
        is_old(browser, size, "while text was being pasted")
    return case


CASES = {"killed": killed, "closed": closed, "regular": regular, "escape": escape, "hidden": hidden, "stopped": stopped, "refused": refused, "full": full, "lex": lex,
         "paste-three": several(THREE, "42"), "paste-lf": several(THREE.replace("\r\n", "\n"), "42"), "paste-cr": several(THREE.replace("\r\n", "\r"), "42"),
         "paste-empty-lines": several("\n \n" + THREE.replace("\r\n", "\n\n"), "42"), "paste-hundred": several(HUNDRED, "98"), "paste-box": several(THREE, "42", box=True),
         "paste-one": one("DISP 6*7"), "paste-one-end": one("DISP 6*7\r\n"), "paste-long": too_long, "paste-wrong": wrong, "paste-strange": strange, "paste-busy": busy, "paste-output": output, "paste-last-runs": last_runs, "paste-begun": begun, "paste-cancel": paste_cancel,
         "paste-killed": paste_broken("killed"), "paste-closed": paste_broken("closed")}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base")
    parser.add_argument("--lite")
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--lex")
    parser.add_argument("--unguarded", action="store_true", help="regular: without the page's protection, must fail")
    parser.add_argument("--only", nargs="+", choices=CASES)
    parser.parse_args(namespace=OPTIONS)
    if bool(OPTIONS.base) == bool(OPTIONS.lite):
        parser.error("give --base URL or --lite DIRECTORY")
    names, failed, skipped = OPTIONS.only or [name for name in CASES if not (OPTIONS.lite and name == "regular")], 0, 0

    def stop(*_):
        raise TimeoutError(f"no end after {LIMIT} seconds")

    signal.signal(signal.SIGALRM, stop)
    with sync_playwright() as playwright:
        for name in names:
            browser = Browser(getattr(playwright, OPTIONS.browser), OPTIONS.base or "http://127.0.0.1/")
            signal.alarm(LIMIT)
            try:
                skip = CASES[name](browser)
                assert not browser.tabs.errors, f"page errors: {browser.tabs.errors}"
                skipped += bool(skip)
                print(skip or f"PASS {name}", flush=True)
            except Exception as error:
                failed += 1
                print(f"FAIL {name}: {(str(error).splitlines() or [repr(error)])[0][:400]}", flush=True)
            signal.alarm(0)
            browser.end()
    print(f"{len(names) - failed - skipped} passed, {failed} failed, {skipped} skipped, {OPTIONS.browser}", flush=True)
    return 1 if failed else 77 if skipped else 0


if __name__ == "__main__":
    sys.exit(main())
