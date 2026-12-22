#!/usr/bin/env python3
"""Compact mode is a plain rectangle: nothing of the outer case shows at its corners.

The Compact canvas of every Emu48 face that rounds or edges its case is read back and
its corners checked:

  - the 39g+, 39gs, 40gs, 48gII, 49g+ and 50g: no transparent pixel, the lower corners
    included (the case behind them is rounded, Compact crops it away);
  - the 39G, 40G and 49G: the bezel's own colour runs out to the left and right edges in
    the rows above the display, with none of the case's light edge layers;
  - the 48G, 48GX and 48SX turned to landscape: the nameplate keeps a margin below the
    top edge of the Compact crop (the case's shell above it is hidden there).

    python3 tools/test_compact_corners.py http://127.0.0.1:8000/
"""
import argparse
import base64
import io
import sys
import time

from PIL import Image
from playwright.sync_api import sync_playwright

READY = ("() => window.__emuwebReady && C.docAvail() && faceLoading.hidden && "
         "document.getElementById('screen').width > 300")
ROUND = ("39g+", "39gs", "40gs", "48gII", "49g+", "50g")
EDGED = ("39G", "40G", "49G")
NAMEPLATE = ("48G", "48G+", "48GX", "48SX")
# The page has no 48G+ entry of its own: it is a faceplate of the 48GX.
VARIANTS = {"48G+": ("48GX", "real48gp-adaptive.kml")}
BEZEL_ROWS, SIDE, MARGIN = 330, 20, 40


def compact(browser, base, model, turned=False):
    """The Compact canvas of a model's Adaptive face, as an RGBA picture."""
    page = browser.new_page(viewport={"width": 1100, "height": 1000})
    opened, face = VARIANTS.get(model, (model, None))
    page.goto(f"{base}?build=coop&sessions=off#{opened}")
    page.wait_for_function(READY, timeout=120_000)
    if face:
        assert page.evaluate("kml => selectKml(kml)", face), face
        page.wait_for_function(READY, timeout=120_000)
    time.sleep(1.5)
    page.evaluate("() => { const c = document.getElementById('compact-mode'); if (c && !c.checked) c.click(); }")
    page.wait_for_function(READY, timeout=120_000)
    time.sleep(2.5)
    if turned and page.locator("#b-rotate").is_visible():       # turned after Compact is on, as a user does
        page.locator("#b-rotate").click()
        time.sleep(3)
        page.wait_for_function(READY, timeout=120_000)
        time.sleep(1.5)
    url = page.evaluate("() => document.getElementById('screen').toDataURL('image/png')")
    page.close()
    return Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))).convert("RGBA")


def opaque(image):
    clear = sum(1 for p in image.getdata() if p[3] < 255)
    return None if not clear else f"{clear} transparent pixels (corners {[image.getpixel(c)[3] for c in ((0, 0), (image.width - 1, 0), (0, image.height - 1), (image.width - 1, image.height - 1))]})"


def plain_sides(image):
    """Each pixel of the outer SIDE columns equals the bezel colour three SIDE columns in."""
    w = image.width
    bad = 0
    for y in range(BEZEL_ROWS):
        left, right = image.getpixel((SIDE + 10, y))[:3], image.getpixel((w - SIDE - 11, y))[:3]
        for x in range(SIDE):
            bad += image.getpixel((x, y))[:3] != left
            bad += image.getpixel((w - 1 - x, y))[:3] != right
    return None if not bad else f"{bad} pixels at the sides above the display differ from the bezel"


def nameplate_margin(image):
    """The first row in the right half that is not the panel's own colour."""
    w = image.width
    for y in range(image.height // 3):
        row = [image.getpixel((x, y))[:3] for x in range(w // 2, w, 4)]
        reference = row[len(row) // 2]
        if any(sum(abs(a - b) for a, b in zip(p, reference)) > 90 for p in row):
            return None if y >= MARGIN else f"the nameplate starts {y} pixels from the top, not {MARGIN}"
    return "no nameplate found"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    args = parser.parse_args()
    failures = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for models, turned, check in ((ROUND, False, opaque), (EDGED, False, plain_sides),
                                      (NAMEPLATE, True, nameplate_margin)):
            for model in models:
                found = check(compact(browser, args.base, model, turned))
                failures += bool(found)
                print(f"{'FAIL' if found else 'ok  '} {model} {'landscape ' if turned else ''}compact "
                      f"{found or ''}", flush=True)
        browser.close()
    print(f"{failures} failures")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
