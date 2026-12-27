#!/usr/bin/env python3
"""HP-22S, HP-32S and HP-32SII, Adaptive faceplate: GRAD does not read RAD.
GPL-2.0-or-later.

    python3 tools/test_angle_annunciators.py http://127.0.0.1:8000/ [--browser firefox] [--pictures DIR]
    python3 tools/test_angle_annunciators.py --lite PACKAGE

The angle modes are chosen on the calculator's keys. What each one adds to the
display is compared: RAD is one word, GRAD the same word with a G before it.
"""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition
from lite_pages import lite_pages
from test_two_tabs_card import asleep

MODELS = {"22s": (61, 44), "32s": (61, 33), "32sii": (51, 33)}      # shift, MODES
CLEAR, CHOICES = 71, (13, 14, 15, 16)
# What differs in the display from the picture kept as globalThis.degrees: left, top, right, bottom.
LCD = """keep => { const at = [Mod._getScreenPositionX(), Mod._getScreenPositionY(), Mod._getScreenWidth(), Mod._getScreenHeight()];
    const now = canvas.getContext("2d").getImageData(...at);
    if (keep) { globalThis.degrees = now; return at.slice(2); }
    let box = null;
    for (let i = 0; i < now.data.length; i += 4) if ([0, 1, 2].some(c => Math.abs(now.data[i + c] - degrees.data[i + c]) > 40)) {
        const x = i / 4 % now.width, y = Math.floor(i / 4 / now.width);
        box = box ? [Math.min(box[0], x), Math.min(box[1], y), Math.max(box[2], x), Math.max(box[3], y)] : [x, y, x, y]; }
    return box; }"""


def press(page, *keys):
    for key in keys:
        page.evaluate("key => { const [x, y] = faceButtonRects().get(key); C.buttonDown(x, y); }", key)
        page.wait_for_timeout(130)
        page.evaluate("() => { C.buttonUp(0, 0); }")
        page.wait_for_timeout(250)
    asleep(page)
    page.wait_for_timeout(500)


def check(page, model, mode, pictures):
    press(page, CLEAR, CLEAR)
    width, height = page.evaluate(LCD, True)
    boxes = {}
    for choice in CHOICES:
        press(page, *mode, choice, CLEAR)
        box = page.evaluate(LCD, False)
        if pictures:
            pictures.mkdir(parents=True, exist_ok=True)
            page.locator("#screen").screenshot(path=str(pictures / f"{model}-{choice}.png"))
        if box and box[3] - box[1] < height / 3:        # a word, no other digits
            boxes[choice] = box
    words = sorted(set(map(tuple, boxes.values())))
    print(f"      {model}: display {width} x {height}, added by the modes: {boxes}", flush=True)
    assert len(words) == 2, f"the modes add {len(words)} different words, not RAD and GRAD"
    grad, rad = words
    assert abs(grad[2] - rad[2]) <= 2 and (rad[0] - grad[0]) > .15 * (grad[2] - grad[0]), "there is no G before RAD"


def run(args, address):
    failed = 0
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for model, mode in MODELS.items():
            page = browser.new_page(viewport=dict(width=1000, height=1400))
            try:
                page.goto(f"{address}/{model}.html" if args.lite else f"{address}/?sessions=off#{model}", wait_until="domcontentloaded")
                wait_condition(page, "() => { try { return !!Mod && C.docAvail() && faceButtonRects().size > 20; } catch { return false; } }", timeout=90000)
                page.wait_for_timeout(3000)
                asleep(page)
                check(page, model, mode, args.pictures)
                print(f"PASS {model}: GRAD and RAD", flush=True)
            except Exception as error:
                failed += 1
                print(f"FAIL {model}: {str(error).splitlines()[0][:300]}", flush=True)
            page.close()
    return failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", help="the Lite package (ZIP or folder)")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--pictures", type=Path)
    options = parser.parse_args()
    if options.lite:
        with lite_pages(options.lite) as folder:
            result = run(options, folder.as_uri())
    else:
        result = run(options, options.base.rstrip("/"))
    raise SystemExit(1 if result else 0)
