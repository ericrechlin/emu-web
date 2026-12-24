#!/usr/bin/env python3
"""A new HP-71B takes every letter typed right after its first ON.
GPL-2.0-or-later.

    python3 tools/test_emu71_first_start.py http://127.0.0.1:8000/ [--build coop] [--face ordinary]
    python3 tools/test_emu71_first_start.py --lite DIR|ZIP

A new calculator starts by itself for a moment. ON goes down in that time, at once
or 0.3 s after the calculator is made, for 80 ms, and DISPLAY is typed 0.3 s after
it, with Shift, which gives small letters. As from a real keyboard, no key waits
until the page has taken the one before. Each round has a page of its own.

A lost letter is a failure. A letter too many is only printed. With ON at once each
round must have met the start: one that did not is made up, a few times at most.
"""
import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

from lite_pages import lite_pages
from test_keys_after_pause import READY, VALUE

WORD, LINE = "DISPLAY", "display"
MAKE_UP = 3                                     # rounds more, when ON at once missed the start
FACES = {"ordinary": None, "large-screen": "real71b-terminal.kml"}

# When ON and the first letter went down, and whether the CPU was awake at ON.
WATCH = """() => {
    window.__keys = {};
    window.addEventListener("keydown", event => {
        window.__keys[event.code] ??= event.timeStamp;
        if (event.code === "Escape") window.__starting ??= !Mod._emuIsAsleep();
    }, true);
}"""

# As the page's New does it. The page itself goes on for a moment after this.
NEW = """() => {
    document.getElementById("screen").focus();
    return C.fileNew(currentModel.coreKml || currentModel.kml, currentModel.folder || "");
}"""


async def type_word(page, delay):
    """The keys at their times, whether or not the page has handled those before."""
    cdp = await page.context.new_cdp_session(page)
    sent = []

    def key(down, code, text, number, shift=False):
        event = dict(type="keyUp" if not down else "keyDown" if len(text) == 1 else "rawKeyDown", code=code, key=text,
                     windowsVirtualKeyCode=number, nativeVirtualKeyCode=number, modifiers=8 if shift else 0)
        if down and len(text) == 1:
            event["text"] = event["unmodifiedText"] = text
        sent.append(asyncio.ensure_future(cdp.send("Input.dispatchKeyEvent", event)))

    assert await page.evaluate(NEW) == 1, "no new calculator"
    await asyncio.sleep(delay / 1000)
    key(True, "Escape", "Escape", 27)
    await asyncio.sleep(0.08)
    key(False, "Escape", "Escape", 27)
    await asyncio.sleep(0.3)
    for letter in WORD:
        key(True, "ShiftLeft", "Shift", 16, True)
        await asyncio.sleep(0.008)
        key(True, "Key" + letter, letter, ord(letter), True)
        await asyncio.sleep(0.06)
        key(False, "Key" + letter, letter, ord(letter), True)
        await asyncio.sleep(0.008)
        key(False, "ShiftLeft", "Shift", 16)
        await asyncio.sleep(0.04)
    await asyncio.wait_for(asyncio.gather(*sent), 60)


async def one_round(browser, address, build, face, delay):
    """The line, whether ON met the start, the first letter's time after ON, page errors."""
    context = await browser.new_context(viewport={"width": 1400, "height": 1000}, offline=build == "lite")
    try:
        page = await context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)[:200]))
        await page.goto(address)
        await page.wait_for_function(READY, timeout=120_000)
        assert await page.evaluate("() => globalThis.__emuwebBuild.coop") == (build != "threads")
        if FACES[face]:
            assert await page.evaluate("kml => selectKml(kml, { fresh: true })", FACES[face])
        await page.wait_for_timeout(1500)
        await page.evaluate(WATCH)
        await type_word(page, delay)
        await page.wait_for_timeout(1500)
        line = (await page.evaluate(VALUE)).removeprefix(">")
        starting, letter = await page.evaluate("() => [window.__starting, window.__keys.KeyD - window.__keys.Escape]")
        return line, starting, round(letter), errors
    finally:
        await context.close()


def lost(line):
    """Whether a letter is missing: the word is not in the line, even with other letters between its own."""
    rest = iter(line)
    return not all(letter in rest for letter in LINE)


async def check(browser, address, build, face, tries):
    failures = 0
    for delay in (0, 300):
        rounds, missed = [], 0
        while len(rounds) < tries and missed <= MAKE_UP:
            result = await one_round(browser, address, build, face, delay)
            if delay == 0 and not result[1] and not lost(result[0]):
                missed += 1                     # ON came too late to test anything
            else:
                rounds.append(result)
        losses = [line for line, *_ in rounds if lost(line)]
        errors = [error for *_, errors in rounds for error in errors]
        print(json.dumps(dict(build=build, face=face, on_after_ms=delay, tries=len(rounds), lost=losses,
                              other=[line for line, *_ in rounds if line != LINE and not lost(line)],
                              on_met_start=sum(starting for _, starting, *_ in rounds), made_up=missed,
                              letter_after_on_ms=[letter for _, _, letter, _ in rounds], page_errors=errors[:3])), flush=True)
        failures += len(losses) + len(errors)
        if len(rounds) < tries:
            print(f"{build} {face}: nothing tested, ON missed the start {missed} times")
            failures += 1
    return failures


async def run(args, address, builds, faces):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        failures = 0
        for build in builds:
            for face in faces:
                failures += await check(browser, address.format(build=build), build, face, args.tries)
        await browser.close()
    print("%d failures" % failures)
    return int(failures > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?", help="address of the site")
    parser.add_argument("--lite", help="a Lite package, its folder or ZIP (it has no Large Screen)")
    parser.add_argument("--build", choices=("coop", "threads"), action="append")
    parser.add_argument("--face", choices=FACES, action="append")
    parser.add_argument("--tries", type=int, default=6)
    args = parser.parse_args()
    if bool(args.base) == bool(args.lite):
        parser.error("give the site's address or --lite")
    if args.lite:
        with lite_pages(args.lite) as folder:
            return asyncio.run(run(args, (Path(folder) / "71b.html").as_uri(), ["lite"], ["ordinary"]))
    address = args.base.rstrip("/") + "/?build={build}&sessions=off#71b"
    return asyncio.run(run(args, address, args.build or ["threads", "coop"], args.face or list(FACES)))


if __name__ == "__main__":
    raise SystemExit(main())
