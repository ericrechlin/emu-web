#!/usr/bin/env python3
"""Replay HP 71B bracket typing with overlapping real browser keystrokes."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_emu71 import key_name


# A downstroke always precedes the next character's downstroke. Vary when
# Shift, 0 and the bracket key come up, including fast rollover into a letter.
SHIFT_ZERO = ("+Shift", "+Digit0")
BRACKET = ("+BracketRight", "-BracketRight")
CASES = (
    (SHIFT_ZERO + ("-Shift", "-Digit0") + BRACKET, ")]"),
    (SHIFT_ZERO + ("-Digit0", "wait", "-Shift") + BRACKET, ")]"),
    (SHIFT_ZERO + ("-Shift", "+BracketRight", "-Digit0", "-BracketRight"), ")]"),
    (SHIFT_ZERO + ("-Shift",) + BRACKET + ("-Digit0",), ")]"),
    (SHIFT_ZERO + ("-Shift", "-Digit0", "+BracketRight", "+KeyX", "-KeyX", "-BracketRight"), ")]X"),
    (("+BracketLeft", "-BracketLeft", "+KeyX", "-KeyX") + BRACKET, "[X]"),
    (SHIFT_ZERO + ("-Digit0",) + BRACKET + ("-Shift",), ")}"),
)


def replay(page, events):
    for event in events:
        if event == "wait":
            page.wait_for_timeout(100)
        elif event.startswith("+"):
            page.keyboard.down(event[1:])
        else:
            page.keyboard.up(event[1:])


def display(page):
    return page.evaluate("""async () => {
        // Use the same ROM display copy as the page's Copy button.
        const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
        for (let attempt = 0; attempt < 8; ++attempt) {
            await delay(attempt ? 100 : 220);
            lastCopied = null;
            cc("emuStackCopy", null, [], []);
            for (let i = 0; i < 50 && lastCopied === null; ++i) await delay(10);
            if (lastCopied && !lastCopied.trimStart().startsWith(">")) break;
        }
        return (lastCopied || "").trim();
    }""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--build", choices=("coop", "threads"), default="coop")
    parser.add_argument("--runs", type=int, default=len(CASES), help="runs per face")
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=True)

    lite = not args.base.startswith(("http://", "https://"))
    url = (Path(args.base).resolve().as_uri() if lite else
           f"{args.base}/?emu=emu71&build={args.build}&sessions=off")
    failures = 0
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        faces = [("adaptive", "real71b-adaptive.kml")]
        if not lite:
            faces.append(("photo", "real71b-xl.kml"))
        for face, kml in faces:
            with browser.new_context(viewport={"width": 1280, "height": 900}, offline=lite) as context:
                page = context.new_page()
                page.goto(url)
                page.wait_for_function("() => globalThis.__emuwebReady && C.docAvail()", timeout=60000)
                assert page.evaluate("() => globalThis.__emuwebBuild.coop") == (lite or args.build == "coop")
                assert page.evaluate("kml => selectKml(kml)", kml), kml
                page.locator("#screen").focus()
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
                for iteration in range(args.runs):
                    index = iteration % len(CASES)
                    events, wanted = CASES[index]
                    page.locator("#screen").focus()
                    for char in 'DISP "':
                        page.keyboard.press(key_name(char))
                    replay(page, events)
                    page.keyboard.press("Shift+Quote")
                    page.keyboard.press("Enter")
                    actual = display(page)
                    passed = actual == wanted
                    failures += not passed
                    print(json.dumps(dict(face=face, run=iteration + 1, case=index,
                                          expected=wanted, actual=actual, passed=passed)), flush=True)
                    if args.evidence and (iteration < len(CASES) or not passed):
                        evidence = args.evidence / f"{face}-{iteration+1}"
                        page.locator("#screen").screenshot(path=evidence.with_suffix(".png"))
                        trace = page.evaluate('() => cc("emuKeyTrace", "string", [], [])')
                        evidence.with_suffix(".json").write_text(trace + "\n")
                    page.locator("#screen").focus()
                    page.keyboard.press("Escape")
                    if not passed:
                        page.keyboard.press("Backspace")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
