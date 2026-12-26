#!/usr/bin/env python3
"""Paste through the browser and ask the running calculator to copy X.
GPL-2.0-or-later.
"""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import stack_x
from lite_pages import lite_pages
from test_two_tabs_card import Tabs, asleep

# Never trim a comparison into a number. A complete surrogate pair makes
# one character, and the HP-42S can hold exactly six characters in X.
ROWS = [
    # clipboard, HP-28C/S, HP-42S, HP-48
    ("12″", "12?", "12?", "12?"),
    ("A😀B", "A?B", "A?B", "A?B"),
    ("−12", "-12", "-12", "-12"),
    ("π→Σ√≤", "π→Σ√≤", "π→Σ√≤", "π→Σ√≤"),
    ("→←απΣ√", "→←απΣ√", "→←?πΣ√", "→←απΣ√"),
    ("≤≥≠∫∂", "≤≥≠∫∂", "≤≥≠∫?", "≤≥≠∫∂"),
    ("↑↓σωΩ", "?????", "↑↓???", "↑↓σωΩ"),
    ("é÷×µ°", "é÷×µ°", "é÷×µ°", "é÷×µ°"),
    ("12≤", "12≤", "12≤", "12≤"),
    ("12\x003", "12?3", "12?3", "12?3"),
    ("5′", "5?", "5?", "5?"),
    ("5‰", "5?", "5?", "5?"),
    ("123", "123", "123", "123"),
    ("1,234.5", "1234.5", "1234.5", "1234.5"),
    ("1E05", "100000", "100000", "100000"),
    # What the core would read as another number stays text; the HP-42S keeps six characters of it.
    ("(-1.5;2.5)", "(-1.5;2.5)", None, "(-1.5;2.5)"),
    ("(−1.5;2.5)", "(-1.5;2.5)", None, "(-1.5;2.5)"),
    ("(-1,5;2,5)", "(-1.5,2.5)", None, "(-1.5,2.5)"),
    ("( 1.5 , 2.5 )", "(1.5,2.5)", None, "(1.5,2.5)"),
    ("(1.234,5;2)", "(1234.5,2)", None, "(1234.5,2)"),
    ("(1,2,3)", "(1,2,3)", None, "(1,2,3)"),
    ("1E4294967297", "1E4294967297", None, "1E4294967297"),
]


def check(browser, url, model):
    tabs = Tabs(browser, url)
    try:
        page = tabs.open(model)
        if model in ("28c", "28s", "42s"):
            page.locator("#screen").focus()
            page.keyboard.press("Escape", delay=150)
            page.wait_for_timeout(1200)
            asleep(page)
        page.evaluate("""() => {
            globalThis.prompt = () => globalThis.symbols;
            if (navigator.clipboard) navigator.clipboard.readText = async () => globalThis.symbols;
        }""")
        column = {"28c": 1, "28s": 1, "42s": 2, "48gx": 3}[model]
        good = True
        for row in ROWS:
            if row[column] is None:
                continue
            page.evaluate("async text => { globalThis.symbols = text; await $('b-paste').onclick(); }", row[0])
            asleep(page)
            got = stack_x(page)
            if row[0] == "π→Σ√≤" and got == row[column]:
                page.evaluate("async text => { globalThis.symbols = text; await $('b-paste').onclick(); }", got)
                asleep(page)
                got = stack_x(page)
            ok = got == row[column]
            print("PASS" if ok else "FAIL", model, repr(row[0]), "copied", repr(got), "expected", repr(row[column]), flush=True)
            good &= ok
        assert not tabs.errors, tabs.errors
        return good
    finally:
        tabs.ctx.close()


def run(args, url):
    good = True
    with sync_playwright() as engine, getattr(engine, args.browser).launch() as browser:
        for model in args.models:
            try:
                good &= check(browser, url, model)
            except Exception as exc:
                print("FAIL", model, repr(exc), flush=True)
                good = False
    return int(not good)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=["chromium", "firefox"])
    parser.add_argument("--build", choices=["threads", "coop"], default="threads")
    parser.add_argument("--models", nargs="+", default=["28c", "28s", "42s", "48gx"])
    args = parser.parse_args()
    if args.lite:
        with lite_pages(args.lite) as folder:
            return run(args, folder.as_uri())
    return run(args, args.base.rstrip("/") + "/?build=" + args.build)


if __name__ == "__main__":
    raise SystemExit(main())
