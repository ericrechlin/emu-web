#!/usr/bin/env python3
"""Paste says what happened: pasted only when the text has arrived, and a text of any length leaves the page alive.
GPL-2.0-or-later.

    python3 tools/test_paste_result.py http://127.0.0.1:8000/ [--browser firefox] [--models 48gx ...]
    python3 tools/test_paste_result.py --lite PACKAGE

The cores do not tell the page whether they took a text. The page compares the stack before and after,
on the calculators with registers the value of X, and says nothing when it cannot be certain. A text goes to the engine over its stack: the longest
one that the page lets through must be handed over safely, and a longer one is refused.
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


def press(page, words):
    page.locator("#screen").focus()
    page.keyboard.type(words, delay=150)
    page.keyboard.press("Enter", delay=120)
    page.wait_for_timeout(800)
    asleep(page)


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
    expect(number(stack_x(page)), 123.0, "123 pasted twelve times")
    levels = model in ("28c", "28s", "48sx", "48gx", "50g")
    assert said[0] in DONE and all(one in DONE or (not levels and one == "") for one in said), f"the same number: {said}"
    print(f"      {model}: the same number twelve times, {said.count('')} times silent", flush=True)
    assert paste(page, "-4.5") in DONE, f"-4.5: {page.evaluate('$(`status`).textContent')!r}"
    expect(number(stack_x(page)), -4.5, "-4.5 pasted")
    # Two quick clicks: both texts arrive, one after the other.
    page.evaluate("""async () => { const both = ["11", "-4.5"].map(words => { globalThis.words = words; return $('b-paste').onclick(); }); await Promise.all(both); }""")
    asleep(page)
    expect(number(stack_x(page)), -4.5, "the second of two quick pastes")
    if model in BELOW:
        press(page, BELOW[model])
        expect(number(stack_x(page)), 11.0, "the first of two quick pastes")
        assert paste(page, "-4.5") in DONE
    # The second of two quick pastes is refused: its message stays, and the first one has arrived.
    page.evaluate("""async long => { const both = ["22", "x".repeat(long)].map(words => { globalThis.words = words; return $('b-paste').onclick(); }); await Promise.all(both); }""", limit() + 1)
    asleep(page)
    expect(page.evaluate("$('status').textContent"), TOO_LONG, "the message after a text that is too long, clicked at once after another")
    expect(number(stack_x(page)), 22.0, "the first of these two")
    if model in REGISTERS:
        # A digit and a key while the page compares: the change of X is not the paste's.
        assert paste(page, "123") in DONE
        page.evaluate("() => { globalThis.words = 'abc'; $('status').textContent = ''; globalThis.pasted = $('b-paste').onclick(); }")
        page.wait_for_function("() => $('status').textContent === ''")
        page.wait_for_timeout(700)
        page.locator("#screen").focus()
        page.keyboard.press("7", delay=90)
        page.keyboard.press("Enter", delay=90)
        page.evaluate("pasted")
        said = page.evaluate("$('status').textContent")
        assert said in ("", NOTHING), f"abc, and 7 ENTER meanwhile: {said!r}"
        asleep(page)
    assert paste(page, "-4.5") in DONE
    if model in REGISTERS:
        # No number for the calculator, though its digits are the ones in X.
        assert paste(page, "123") in DONE
        said = paste(page, "1,2,3")
        assert said in ("", NOTHING), f"1,2,3 with 123 in X: {said!r}"
        assert paste(page, "-4.5") in DONE
    if MODELS[model]:
        expect(paste(page, MODELS[model]), NOTHING, "a text that the calculator cannot take")
        expect(number(stack_x(page)), -4.5, "the value after it")
    if model in REGISTERS:
        # The core takes a pair in brackets for a complex number, which these calculators do not have.
        expect(paste(page, "(1,2)"), NOTHING, "a complex number")
        expect(number(stack_x(page)), -4.5, "the value after a complex number")
    longest = limit()
    for words, times in (("x", longest + 1), ("≤", longest // 3 + 1), ("x", 1000000)):
        expect(paste(page, words, times), TOO_LONG, f"{times} times {words}")
        expect(number(stack_x(page)), -4.5, f"the value after {times} times {words}")
    for words, times in (("x", longest), ("≤", longest // 3)):
        said, x = paste(page, words, times), stack_x(page) or ""
        print(f"      {model}, {times} times {words}: {said!r}, copied {len(x)} characters", flush=True)
        if said in DONE:
            assert words in x and (model == "42s" or x.count(words) == times), f"{times} times {words} pasted: {x.count(words)} arrived"
        else:
            assert "Nothing was pasted" in said or "There isn’t enough free memory" in said, f"{times} times {words}: {said!r}"
            expect(number(x), -4.5, f"the value after {times} times {words}")
            continue
        assert paste(page, "-4.5") in DONE
    if not lite:
        # The Debugger shows another memory: Paste reads the right one, and the view stays.
        page.evaluate("Mod._emuMemSetMap(1)")
        assert paste(page, "67") in DONE, f"with another memory view: {page.evaluate('$(`status`).textContent')!r}"
        expect(number(stack_x(page)), 67.0, "pasted with another memory view")
        expect(page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuMemDescribe())).current"), 1, "the Debugger's memory view")
    assert not errors, f"page errors: {errors}"
    ctx.close()


def run(args, address):
    failed = 0
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for model in args.models:
            try:
                check(browser, address, model, bool(args.lite))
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
