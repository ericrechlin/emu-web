#!/usr/bin/env python3
"""Nothing sticks out of an Adaptive calculator's case.

Each model's face is drawn in Chromium, upright and (where it turns) on its
side, and the left and right edges of what is painted are followed from top to
bottom. A case's sides only ever run smoothly: a step of several pixels from
one row to the next is a corner of something behind the case reaching past it.

    python3 tools/test_face_outline.py http://127.0.0.1:8000/
"""
import argparse
from pathlib import Path
import json
import sys
import time

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("emu28", "emu42", "emu48", "emu71")
READY = ("() => window.__emuwebReady && C.docAvail() && faceLoading.hidden && "
         "document.getElementById('screen').width > 300")
# Away from the top and bottom ends, where a rounded corner turns level.
STEPS = """() => {
  const c = document.getElementById('screen'), w = c.width, h = c.height;
  const data = c.getContext('2d').getImageData(0, 0, w, h).data;
  const solid = (x, y) => data[(y * w + x) * 4 + 3] > 128;
  const edge = (y, from, step) => { for (let x = from; x >= 0 && x < w; x += step) if (solid(x, y)) return x; return null; };
  const limit = Math.max(3, Math.round(w * 0.004)), found = [];
  for (const [side, from, step] of [["left", 0, 1], ["right", w - 1, -1]]) {
    let last = null;
    for (let y = Math.ceil(h * 0.03); y < h * 0.97; y++) {
      const x = edge(y, from, step);
      if (last !== null && x !== null && Math.abs(x - last) > limit) found.push([side, y, last, x]);
      last = x;
    }
  }
  return found.slice(0, 6);
}"""


def models():
    """One Adaptive layout for each model."""
    for family in FAMILIES:
        seen = set()
        for entry in json.loads((ROOT / "web/calculators" / family / "catalog.json").read_text()):
            if entry["kml"].endswith("-adaptive.kml") and entry["modelId"] not in seen:
                seen.add(entry["modelId"])
                yield entry["modelId"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--model", action="append")
    args = parser.parse_args()
    wanted = args.model or list(models())
    failures = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for model in wanted:
            page = browser.new_page(viewport={"width": 1100, "height": 1000})
            route = model.lower().replace("+", "plus")
            page.goto(f"{args.base}?build=coop&sessions=off#{route}")
            page.wait_for_function(READY, timeout=120_000)
            time.sleep(1.5)
            for side in ("upright", "turned"):
                found = page.evaluate(STEPS)
                failures += bool(found)
                print(f"{'FAIL' if found else 'ok  '} {model} {side} {found if found else ''}", flush=True)
                rotate = page.locator("#b-rotate")
                if side == "turned" or not rotate.is_visible():
                    break
                rotate.click()
                time.sleep(2.5)
            page.close()
        browser.close()
    print(f"{len(wanted)} models, {failures} failures")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
