#!/usr/bin/env python3
"""After a click or a tap on the toolbar, typing goes to the calculator without another click.
GPL-2.0-or-later.

    python3 tools/test_toolbar_focus.py URL [--browser firefox]
    python3 tools/test_toolbar_focus.py --lite FOLDER [--browser firefox]

Every control that stays in place is used with the mouse and the arrow that
hides and shows the toolbar also with a finger. Then 7 is typed and must be in
the calculator. With the keyboard, Enter and Space on one arrow leave the focus
on the other, so that the same key goes back.
"""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition

READY = "() => globalThis.__emuwebReady && C.docAvail() && faceLoading.hidden && Mod._emuIsAsleep()"
FOCUS = "() => document.activeElement?.id || document.activeElement?.tagName"
COPY = """async () => {
    lastCopied = null;
    cc("emuStackCopy", null, [], []);
    for (let i = 0; i < 100 && lastCopied === null; ++i) await new Promise(resolve => setTimeout(resolve, 20));
    return (lastCopied || "").trim();
}"""
failures = passed = 0


def check(ok, text):
    global failures, passed
    passed, failures = passed + bool(ok), failures + (not ok)
    print(("PASS " if ok else "FAIL ") + text, flush=True)


def start(page):
    """The calculator with 1 in X and the focus."""
    wait_condition(page, READY, timeout=120000)
    page.wait_for_timeout(800)
    page.locator("#screen").focus()
    for key in ("Escape", "1", "Enter"):
        page.keyboard.press(key, delay=120)
        page.wait_for_timeout(400)


def types(page, name, digit="7"):
    """The digit reaches the calculator: with ENTER it is in X."""
    focus = page.evaluate(FOCUS)
    page.keyboard.press(digit, delay=120)
    page.wait_for_timeout(300)
    # The digit is in the calculator by now, or it is lost. Enter must not press a button that took the focus.
    page.locator("#screen").focus()
    page.keyboard.press("Enter", delay=120)
    page.wait_for_timeout(500)
    wait_condition(page, "() => Mod._emuIsAsleep()", timeout=30000)
    got = page.evaluate(COPY)
    try:
        ok = float(got.lstrip(">")) == float(digit)
    except ValueError:
        ok = False
    check(ok and focus == "screen", f"{name}: {digit} is in the calculator (X is {got!r}, the focus was on {focus})")
    # Whatever happened, the next case starts with 1 in X and the calculator focused.
    page.locator("#screen").focus()
    for key in ("1", "Enter"):
        page.keyboard.press(key, delay=120)
        page.wait_for_timeout(300)


def run(browser, address, lite):
    hide, show, bar = ("#collapse-header", "#expand-header", "#toolbar") if lite else ("#b-collapse", "#b-expand", "header")
    for touch in (False, True):
        context = browser.new_context(viewport={"width": 1100, "height": 900}, has_touch=touch)
        page, errors = context.new_page(), []
        page.on("pageerror", lambda error: errors.append(str(error)[:200]))
        page.goto(address, wait_until="commit")
        start(page)
        use, how = (page.tap, "tap") if touch else (page.click, "click")
        for again in ("", " again"):
            use(hide)
            page.wait_for_timeout(400)
            check(not page.locator(bar).is_visible(), f"{how}{again}: the toolbar is hidden")
            types(page, f"{how} on hide{again}")
            use(show)
            page.wait_for_timeout(400)
            check(page.locator(bar).is_visible(), f"{how}{again}: the toolbar is back")
            types(page, f"{how} on show{again}")
        if not touch:
            controls(page, lite)
            keyboard(page, hide, show, bar)
        check(not errors, f"{how}: no page errors {errors[:3]}")
        context.close()


def controls(page, lite):
    """The other controls that stay in place: once to open or change, once back."""
    if lite:
        buttons = ["#theme", "#keyboard", "#stack-link"]
    else:
        buttons = ["#b-theme"] + [f'#tabs [data-tab="{name}"]' for name in ("stackfiles", "keyboard", "debugger", "settings")]
    for button in buttons:
        for time in ("first", "second"):
            page.click(button)
            page.wait_for_timeout(700)
            types(page, f"{button}, {time} click")
    if not lite:
        other = page.evaluate("[...$('zoom').options].map(o => o.value).find(v => v !== $('zoom').value)")
        for value in (other, page.evaluate("$('zoom').value")):
            page.locator("#zoom").focus()
            page.select_option("#zoom", value)
            page.wait_for_timeout(500)
            types(page, f"zoom {value}")


def keyboard(page, hide, show, bar):
    for key in ("Enter", "Space"):
        page.locator(hide).focus()
        page.keyboard.press(key)
        page.wait_for_timeout(400)
        check(not page.locator(bar).is_visible() and page.evaluate(FOCUS) == show[1:], f"{key} on hide: the focus is on show")
        page.keyboard.press(key)
        page.wait_for_timeout(400)
        check(page.locator(bar).is_visible() and page.evaluate(FOCUS) == hide[1:], f"{key} on show: the focus is on hide")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    arguments = parser.parse_args()
    if bool(arguments.url) == bool(arguments.lite):
        parser.error("a URL or --lite FOLDER")
    address = ((arguments.lite / "42s.html").resolve().as_uri() if arguments.lite
               else arguments.url.rstrip("/") + "/?sessions=off#42s")
    with sync_playwright() as playwright:
        browser = getattr(playwright, arguments.browser).launch()
        run(browser, address, bool(arguments.lite))
        browser.close()
    print(f"{passed} passed, {failures} failed, {arguments.browser}{', Lite' if arguments.lite else ''}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
