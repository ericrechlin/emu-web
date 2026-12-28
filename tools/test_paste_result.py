#!/usr/bin/env python3
"""Paste says what happened: pasted only when the text has arrived, and a text of any length leaves the page alive.
GPL-2.0-or-later.

    python3 tools/test_paste_result.py http://127.0.0.1:8000/ [--browser firefox] [--models 48gx ...]
    python3 tools/test_paste_result.py --lite PACKAGE

The cores do not tell the page whether they took a text. The page compares the stack before and after,
on the calculators with registers and on the HP-42S what Copy gives, and says nothing when it cannot be certain.
A text goes to the engine over its stack: the longest one that the page lets through must be handed over safely,
and a longer one is refused.
"""
import argparse
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import finish_memory_recovery, stack_x
from lite_pages import lite_pages
from test_two_tabs_card import asleep

ROOT = Path(__file__).resolve().parent.parent
NOTHING = "Nothing was pasted. The calculator can’t take the contents of the clipboard at the moment."
TOO_LONG = "The text is too long. Nothing was pasted."
DONE = ("pasted into stack", "value pasted into calculator")
# model: a text that it cannot take. More than its memory, or no number for a calculator without texts.
MODELS = {"28c": None, "28s": "x" * 100000, "42s": None, "48sx": "x" * 150000, "48gx": "x" * 150000, "50g": None,
          "10b": "abc", "20s": "abc", "22s": "abc", "32s": "abc", "32sii": "abc"}
REGISTERS = ("10b", "20s", "22s", "32s", "32sii")
# What shows the number below X: DROP on the stacks that grow, by the page's keyboard.
BELOW = {"28c": "drop", "28s": "drop"}
# Where the pointer to the top of the stack is; the one to its end follows it.
TOP = {"28s": 0xC0064, "48sx": 0x70579, "48gx": 0x806F8}
# Where X is, with Y and Z below it, 16 nibbles each.
X_AT = {"32s": 0x200D4, "32sii": 0x200D6}
CLIPBOARD = """() => { globalThis.prompt = () => globalThis.words;
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { readText: async () => globalThis.words, writeText: async () => {} } }); }"""


def limit():
    """The page's limit, and that it is three quarters of the engines' stack."""
    a, b = re.search(r"const PASTE_LIMIT = (\d+) \* (\d+);", (ROOT / "web/app.js").read_text()).groups()
    stack = int(re.search(r"^STACK_KB = (\d+)$", (ROOT / "Makefile").read_text(), re.M)[1]) * 1024
    assert int(a) * int(b) * 4 == stack * 3, f"the limit is {int(a) * int(b)}, the stack has {stack}"
    return int(a) * int(b)


def paste(page, words, times=1):
    said = page.evaluate("""async ([words, times]) => { globalThis.words = words.repeat(times); $('status').textContent = ''; await $('b-paste').onclick();
        return $('status').textContent; }""", [words, times])
    asleep(page)
    return said


def value(page):
    """What Copy gives. While the page saves the calculator, Copy can come back empty-handed: try again, and say so."""
    for _ in range(4):
        x = stack_x(page)
        if x is not None:
            return x
        print(f"      Copy gave nothing, the page says {page.evaluate("$('status').textContent")!r}", flush=True)
        page.wait_for_timeout(1500)
        asleep(page)
    tops = "EMU === 'emu28' ? 0x4F064 : EMU === 'emu48' ? (C.model() === 'S' ? 0x70579 : 0x806F8) : 0xC0064"
    levels, place = stack(page, page.evaluate(tops))
    raise AssertionError(f"Copy gave nothing four times: {levels} levels, in level 1 {page.evaluate('at => readNibbles(at, 26)', place)} at {place:05X}")


def stack(page, top):
    """The number of levels, and where the object in level 1 is."""
    return page.evaluate("top => { const at = readPointer(top); return [(readPointer(top + 5) - at) / 5 - 1, readPointer(at)]; }", top)


def press(page, words):
    page.locator("#screen").focus()
    page.keyboard.type(words, delay=150)
    page.keyboard.press("Enter", delay=120)
    page.wait_for_timeout(800)
    asleep(page)


def done(page, words):
    said = paste(page, words)
    assert said in DONE, f"{words} pasted: {said!r}, X is {value(page)!r}"


def number(text):
    last = (text or "").replace("\r", "").split("\n")[-1].split(":")[-1].strip()
    return float(last.replace(",", "")) if re.fullmatch(r"[-0-9.,E]+", last) else last


def expect(got, wanted, what):
    assert got == wanted, f"{what}: {got!r}, not {wanted!r}"


def check(browser, address, model, lite):
    ctx = browser.new_context(viewport=dict(width=1200, height=900))
    page, errors = ctx.new_page(), []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    page.on("crash", lambda: errors.append("the page crashed"))
    page.goto(f"{address}/{model}.html" if lite else f"{address}#{model}", wait_until="domcontentloaded")
    page.wait_for_function("() => { try { return globalThis.__emuwebReady && C.docAvail(); } catch { return false; } }", timeout=120000)
    page.wait_for_timeout(1500)
    page.evaluate(CLIPBOARD)
    if model in ("48sx", "48gx", "50g"):
        finish_memory_recovery(page)
    else:
        page.locator("#screen").focus()
        page.keyboard.press("Escape", delay=150)
        page.wait_for_timeout(1200)
    asleep(page)
    # The same number again and again: with four levels nothing changes in the end. Then the page may be silent, but never
    # say that nothing was pasted.
    said = [paste(page, "123") for _ in range(12)]
    expect(number(value(page)), 123.0, "123 pasted twelve times")
    levels = model in ("28c", "28s", "48sx", "48gx", "50g")
    assert said[0] in DONE and all(one in DONE or (not levels and one == "") for one in said), f"the same number: {said}"
    print(f"      {model}: the same number twelve times, {said.count('')} times silent", flush=True)
    done(page, "-4.5")
    expect(number(value(page)), -4.5, "-4.5 pasted")
    # Two quick clicks: both texts arrive, one after the other.
    page.evaluate("""async () => { const both = ["11", "-4.5"].map(words => { globalThis.words = words; return $('b-paste').onclick(); }); await Promise.all(both); }""")
    asleep(page)
    expect(number(value(page)), -4.5, "the second of two quick pastes")
    if model in BELOW:
        press(page, BELOW[model])
        expect(number(value(page)), 11.0, "the first of two quick pastes")
        done(page, "-4.5")
    # The second of two quick pastes is refused: its message stays, and the first one has arrived.
    page.evaluate("""async long => { const both = ["22", "x".repeat(long)].map(words => { globalThis.words = words; return $('b-paste').onclick(); }); await Promise.all(both); }""", limit() + 1)
    asleep(page)
    expect(page.evaluate("$('status').textContent"), TOO_LONG, "the message after a text that is too long, clicked at once after another")
    expect(number(value(page)), 22.0, "the first of these two")
    if model in REGISTERS:
        # A digit and a key while the page compares: the change of X is not the paste's.
        done(page, "123")
        for moment in ("right after the first Copy", "0.7 s later"):
            page.locator("#screen").focus()
            page.evaluate("() => { lastCopied = null; globalThis.words = 'abc'; $('status').textContent = ''; globalThis.pasted = $('b-paste').onclick(); }")
            page.wait_for_function("() => lastCopied !== null", polling=5)
            if moment.startswith("0.7"):
                page.wait_for_timeout(700)
            page.keyboard.press("7", delay=90)
            page.keyboard.press("Enter", delay=90)
            page.evaluate("pasted")
            said = page.evaluate("$('status').textContent")
            assert said in ("", NOTHING), f"abc, and 7 ENTER {moment}: {said!r}"
            asleep(page)
            # The number is still being typed: the core takes nothing until it is finished or cleared.
            page.keyboard.press("Escape", delay=120)
            page.wait_for_timeout(800)
            asleep(page)
            done(page, "123")
    done(page, "-4.5")
    if model in REGISTERS:
        # No number for the calculator, though its digits are the ones in X.
        done(page, "123")
        said = paste(page, "1,2,3")
        assert said in ("", NOTHING), f"1,2,3 with 123 in X: {said!r}"
        done(page, "-4.5")
    if model in REGISTERS or model == "42s":
        # Numbers beyond the browser's own range: twice the same one is no refusal, for the core has taken both.
        for words in ("1E400", "1E-400"):
            done(page, "77")
            below = page.evaluate("x => readNibbles(x, 16)", X_AT[model]) if model in X_AT else ""
            done(page, words)
            said = paste(page, words)
            assert said == "" or said in DONE, f"{words} pasted twice: {said!r}"
            print(f"      {model}: {words} pasted twice, X is {value(page)!r}", flush=True)
            if model in X_AT:
                x, y, z = page.evaluate("x => [x, x - 16, x - 32].map(at => readNibbles(at, 16))", X_AT[model])
                assert x == y and z == below != x, f"{words} pasted twice: X {x}, Y {y}, Z {z}, 77 is {below}"
            done(page, "-4.5")
    if model == "42s":
        # A text is cut after six characters: what Copy gives then is not what was pasted, and still both have arrived.
        done(page, "77")
        below = page.evaluate("readNibbles(readPointer(0x500F4), 21)")
        done(page, "123456 7")
        said = paste(page, "123456 7")
        assert said == "" or said in DONE, f"123456 7 pasted twice: {said!r}"
        x, y, z = page.evaluate("[0x500F4, 0x500EF, 0x500EA].map(at => readNibbles(readPointer(at), 22))")
        assert x == y and z[:21] == below != x[:21], f"123456 7 pasted twice: X {x}, Y {y}, Z {z}, 77 is {below}"
        expect(value(page), "123456", "123456 7 pasted")
        done(page, "-4.5")
    if model in TOP:
        # Something dropped lies below the number in level 1: the core tidies up for the long text and moves the number,
        # and then there still is not enough memory. That is no paste.
        done(page, "y" * 1000)
        if model in BELOW:
            press(page, BELOW[model])
        else:
            page.locator("#screen").focus()
            page.keyboard.press("Backspace", delay=120)
            page.wait_for_timeout(800)
            asleep(page)
        done(page, "-4.5")
        levels, place = stack(page, TOP[model])
        expect(paste(page, MODELS[model]), NOTHING, "a text that does not fit, with a dropped one in memory")
        after = stack(page, TOP[model])
        expect(after[0], levels, "the levels after it")
        assert after[1] != place, f"the core did not move the number at {place:05X}: this test shows nothing"
        expect(number(value(page)), -4.5, "the value after it")
    if MODELS[model]:
        expect(paste(page, MODELS[model]), NOTHING, "a text that the calculator cannot take")
        expect(number(value(page)), -4.5, "the value after it")
    if model in REGISTERS:
        # The core takes a pair in brackets for a complex number, which these calculators do not have.
        expect(paste(page, "(1,2)"), NOTHING, "a complex number")
        expect(number(value(page)), -4.5, "the value after a complex number")
    longest = limit()
    for words, times in (("x", longest + 1), ("≤", longest // 3 + 1), ("x", 1000000)):
        expect(paste(page, words, times), TOO_LONG, f"{times} times {words}")
        expect(number(value(page)), -4.5, f"the value after {times} times {words}")
    for words, times in (("x", longest), ("≤", longest // 3)):
        said, x = paste(page, words, times), value(page)
        print(f"      {model}, {times} times {words}: {said!r}, copied {len(x)} characters", flush=True)
        if said in DONE:
            assert words in x and (model == "42s" or x.count(words) == times), f"{times} times {words} pasted: {x.count(words)} arrived"
        else:
            assert "Nothing was pasted" in said or "There isn’t enough free memory" in said, f"{times} times {words}: {said!r}"
            expect(number(x), -4.5, f"the value after {times} times {words}")
            continue
        done(page, "-4.5")
    if not lite:
        # The Debugger shows another memory: Paste reads the right one, and the view stays.
        page.evaluate("Mod._emuMemSetMap(1)")
        done(page, "67")
        expect(number(value(page)), 67.0, "pasted with another memory view")
        expect(page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuMemDescribe())).current"), 1, "the Debugger's memory view")
    assert not errors, f"page errors: {errors}"
    ctx.close()


def waits(browser, address, model):
    """HP 48: Paste waits up to 10 s for a rest. A clock and a cursor in the display are no work, a program is."""
    from test_regular_save import run_text
    ctx = browser.new_context(viewport=dict(width=1200, height=900))
    page = ctx.new_page()
    page.goto(f"{address}#{model}", wait_until="domcontentloaded")
    page.wait_for_function("() => { try { return globalThis.__emuwebReady && C.docAvail(); } catch { return false; } }", timeout=120000)
    page.wait_for_timeout(1500)
    page.evaluate(CLIPBOARD)
    finish_memory_recovery(page)
    asleep(page)
    timed = """async words => { globalThis.words = words; $('status').textContent = ''; const start = performance.now(), told = alerts;
        await $('b-paste').onclick(); return [$('status').textContent, (performance.now() - start) / 1000, alerts - told]; }"""

    def pasted(words, what, most, silent=False):
        said, seconds, _ = page.evaluate(timed, words)
        print(f"      {model}, {what}: {said!r} after {seconds:.1f} s", flush=True)
        assert (said in DONE or (silent and said == "")) and seconds < most, f"{what}: {said!r} after {seconds:.1f} s"
        page.wait_for_timeout(500)
        expect(number(value(page)), float(words), what)

    def typed(most, what, silent=False):
        page.locator("#screen").focus()
        page.keyboard.press("7", delay=120)
        page.wait_for_timeout(2000)
        pictures = set()
        for _ in range(12):
            pictures.add(page.evaluate("$('screen').toDataURL()"))
            page.wait_for_timeout(150)
        assert len(pictures) > 1, "VOID: no cursor in the display"
        pasted("34", what, most, silent)

    done(page, "5")
    typed(6, "with a number being typed")
    run_text(page, "-40 SF")
    page.wait_for_timeout(2500)
    pictures = set()
    for _ in range(6):
        pictures.add(page.evaluate("$('screen').toDataURL()"))
        page.wait_for_timeout(700)
    assert len(pictures) > 2, "VOID: no clock in the display"
    for words in ("12", "13", "14", "15"):
        pasted(words, "with the clock in the display", 5)
    typed(10, "with the clock and a number being typed", True)      # it arrives, but the page cannot always be certain
    # The calculator draws the clock with objects of its own on the stack: they are not the text, which does not fit.
    for round_ in range(5):
        page.locator("#screen").focus()
        page.keyboard.press("7", delay=120)
        page.wait_for_timeout(1000 + 230 * round_)
        said, seconds, _ = page.evaluate(timed, "x" * 150000)
        print(f"      {model}, a text without room, with the clock and a number being typed: {said!r} after {seconds:.1f} s", flush=True)
        assert said in ("", NOTHING), f"a text without room, with the clock: {said!r}"
        page.keyboard.press("Escape", delay=120)
        page.wait_for_timeout(1500)
        asleep(page)
        expect(number(value(page)), 34.0, "the number after a text without room")
    run_text(page, "\u00ab 1 1200 START NEXT \u00bb EVAL")
    page.wait_for_timeout(700)
    assert not page.evaluate("Mod._emuIsAsleep()"), "VOID: the short program does not run"
    pasted("56", "while a short program runs", 10.5)
    run_text(page, "\u00ab WHILE 1 REPEAT 1 DROP END \u00bb EVAL")
    page.wait_for_timeout(2000)
    assert not page.evaluate("Mod._emuIsAsleep()"), "VOID: the program does not run"
    said, seconds, told = page.evaluate(timed, "78")
    print(f"      {model}, while a program runs: {said!r} after {seconds:.1f} s", flush=True)
    expect((said, told), ("Nothing was pasted because the calculator is busy. Try again when it has finished.", 0), "while a program runs, and messages of the core")
    assert 9.5 < seconds < 15, f"told after {seconds:.1f} s"
    page.keyboard.press("Escape", delay=200)
    page.wait_for_timeout(1500)
    asleep(page)
    assert number(value(page)) != 78.0, "pasted all the same"
    ctx.close()


def run(args, address):
    failed = 0
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for model in args.models:
            try:
                check(browser, address, model, bool(args.lite))
                if model in ("48sx", "48gx") and not args.lite:
                    waits(browser, address, model)
                print(f"PASS {model}", flush=True)
            except Exception as error:
                failed += 1
                print(f"FAIL {model}: {(str(error).splitlines() or [repr(error)])[0][:300]}", flush=True)
                for ctx in browser.contexts:
                    ctx.close()
    print(f"{len(args.models) - failed} passed, {failed} failed, {args.browser}{', Lite' if args.lite else ''}", flush=True)
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--models", nargs="+", default=list(MODELS), choices=list(MODELS))
    args = parser.parse_args()
    if bool(args.base) == bool(args.lite):
        parser.error("give an address or --lite PACKAGE")
    limit()
    if args.lite:
        with lite_pages(args.lite) as folder:
            return run(args, folder.as_uri())
    return run(args, args.base.rstrip("/") + "/")


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
