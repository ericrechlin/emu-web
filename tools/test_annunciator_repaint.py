#!/usr/bin/env python3
"""The page shows the annunciators the calculator has set, and no others.

Types a few keys on every model and, after each, compares the picture on the
page with a fresh repaint of the same calculator: an annunciator that changed
without the page being told stays on (or off) until something else is drawn.
On the HP 48S, 48SX, 48G, 48G+ and 48GX it also checks the hourglass pixels
after ENTER, the CHARS screen and OFF against the calculator's registers.

    python3 tools/test_annunciator_repaint.py http://127.0.0.1:8000/
"""
import argparse
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright

from browser_helpers import finish_memory_recovery

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("emu28", "emu42", "emu48", "emu71")
HOURGLASS = ("real48s", "real48sx", "real48g", "real48gp", "real48gx")
READY = "() => window.__emuwebReady && C.docAvail() && faceLoading.hidden"
FRAMES = "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
KEEP = "() => { window.shown = ctx.getImageData(0, 0, canvas.width, canvas.height).data; }"
# Forgetting the last frame makes the page draw the calculator again.
REPAINT = "() => { screenImg = null; }"
STALE = """() => {
  const now = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  let count = 0, left = canvas.width, top = canvas.height, right = 0, bottom = 0;
  for (let at = 0; at < now.length; at += 4) {
    if (Math.abs(now[at] - window.shown[at]) + Math.abs(now[at + 1] - window.shown[at + 1]) +
        Math.abs(now[at + 2] - window.shown[at + 2]) <= 9) continue;
    const x = at / 4 % canvas.width, y = Math.floor(at / 4 / canvas.width);
    count++;
    left = Math.min(left, x); right = Math.max(right, x);
    top = Math.min(top, y); bottom = Math.max(bottom, y);
  }
  return { count, box: [left, top, right, bottom] };
}"""
# The busy bit of the annunciator register, and the darkest to lightest range
# of the hourglass on the page.
BUSY = """() => {
  const nibbles = cc("emuMemRead", "string", ["number", "number"], [0x10b, 2]);
  const [, x, y, w, h] = JSON.parse(Mod.UTF8ToString(Mod._emuAnnunciatorGeometry()))
    .find(box => box[0] === 5);
  const data = ctx.getImageData(x, y, w, h).data;
  let low = 255, high = 0;
  for (let at = 0; at < data.length; at += 4) {
    const light = (data[at] + data[at + 1] + data[at + 2]) / 3;
    low = Math.min(low, light);
    high = Math.max(high, light);
  }
  return { set: (parseInt(nibbles[1], 16) & 1) === 1, range: high - low };
}"""


# A box of the picture kept (window.shown) and of the canvas now, as one number each.
REGION_KEPT = """box => { const [l, t, r, b] = box, d = window.shown, w = canvas.width; let s = 0;
  for (let y = t; y <= b; y++) for (let x = l; x <= r; x++) { const i = (y * w + x) * 4;
    s = (s * 31 + d[i] + 3 * d[i + 1] + 7 * d[i + 2]) >>> 0; } return s; }"""
REGION_NOW = """box => { const [l, t, r, b] = box;
  const d = ctx.getImageData(l, t, r - l + 1, b - t + 1).data; let s = 0;
  for (let i = 0; i < d.length; i += 4) s = (s * 31 + d[i] + 3 * d[i + 1] + 7 * d[i + 2]) >>> 0; return s; }"""


def blinks(page, box):
    """True when the box differs only because something in it changes by itself (a blinking mark): the picture kept
    and the picture drawn again are both ones the page shows over the next three seconds. A repaint that was
    missed leaves a picture that the page never shows again."""
    kept = page.evaluate(REGION_KEPT, box)
    seen = set()
    for _ in range(20):
        seen.add(page.evaluate(REGION_NOW, box))
        page.wait_for_timeout(150)
    return kept in seen and len(seen) > 1


def layouts():
    """One Adaptive layout for each model, and one for each of the 48 series."""
    for family in FAMILIES:
        catalog = json.loads((ROOT / "web/calculators" / family / "catalog.json").read_text())
        seen = set()
        for entry in catalog:
            kml = entry["kml"]
            if not kml.endswith("-adaptive.kml"):
                continue
            stem = kml.removesuffix("-adaptive.kml")
            key = stem if stem in HOURGLASS else entry["modelId"]
            if key not in seen:
                seen.add(key)
                yield entry["modelId"], kml


def steps(stem):
    yield "ENTER", ["Enter"]
    yield "shift", ["Tab"]
    yield "shift again", ["Tab"]
    if stem in ("real48g", "real48gp", "real48gx"):
        yield "CHARS", ["Tab", "h"]
        yield "leaving CHARS", ["Escape"]
    yield "OFF", ["Tab", "Escape"]
    yield "ON", ["Escape"]


def settle(page):
    page.wait_for_function("C.docAvail() && Mod._emuIsAsleep()", timeout=60_000)
    page.wait_for_timeout(1500)
    page.wait_for_function("Mod._emuIsAsleep()", timeout=60_000)
    page.evaluate(FRAMES)


def check_layout(page, model, kml):
    stem = kml.removesuffix("-adaptive.kml")
    assert page.evaluate("kml => selectKml(kml)", kml), kml
    page.wait_for_function(READY, timeout=120_000)
    page.wait_for_timeout(2000)
    if model.startswith(("48", "49", "50")):
        finish_memory_recovery(page)
    page.locator("#screen").focus()
    failures = []
    for label, keys in steps(stem):
        for key in keys:
            page.keyboard.press(key, delay=150)
            page.wait_for_timeout(300)
        settle(page)
        page.evaluate(KEEP)
        busy = page.evaluate(BUSY) if stem in HOURGLASS else None
        page.evaluate(REPAINT)
        page.evaluate(FRAMES)
        stale = page.evaluate(STALE)
        if stale["count"] > 20 and not blinks(page, stale["box"]):
            failures.append(f"{kml}: after {label} the page is stale in {stale['count']} pixels "
                            f"at {stale['box']}")
        # The hourglass after these three, unless the calculator is still busy.
        if busy and label in ("ENTER", "CHARS", "OFF"):
            if busy["set"]:
                failures.append(f"{kml}: the calculator is still busy after {label}")
            elif busy["range"] > 11:
                failures.append(f"{kml}: the hourglass shows after {label} "
                                f"(range {busy['range']:.0f})")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", choices=("chromium", "firefox"), action="append")
    parser.add_argument("--model", action="append")
    args = parser.parse_args()
    wanted = [item for item in layouts() if not args.model or item[0] in args.model]
    failures = []
    with sync_playwright() as playwright:
        for name in args.browser or ("chromium", "firefox"):
            browser = getattr(playwright, name).launch()
            for model, kml in wanted:
                page = browser.new_page(viewport={"width": 1200, "height": 900})
                try:
                    route = model.lower().replace("+", "plus")
                    page.goto(f"{args.base}?build=coop&sessions=off#{route}", wait_until="commit")
                    page.wait_for_function(READY, timeout=120_000)
                    found = check_layout(page, model, kml)
                except Exception as error:
                    found = [f"{kml}: {str(error).splitlines()[0]}"]
                page.close()
                failures += [f"{name} {text}" for text in found]
                print(f"{'FAIL' if found else 'ok  '} {name} {model} {kml}", flush=True)
            browser.close()
    print("\n".join(failures))
    print(f"{len(wanted)} layouts, {len(failures)} failures")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
