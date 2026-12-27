#!/usr/bin/env python3
"""Check viewport-independent Pioneer artwork and Sacajawea punctuation."""

import argparse
import json
from pathlib import Path
import time

from playwright.sync_api import sync_playwright

SMALL = {"width": 360, "height": 640}
LARGE = {"width": 1440, "height": 1000}
PUNCTUATION = Path(__file__).with_name("fixtures") / "pioneer-punctuation.json"
READY = "() => window.__emuwebReady && faceLoading.hidden && C.docAvail()"
MARKS = ((134, 165, 31, 49), (388, 165, 22, 49))

SNAPSHOT = """async marks => {
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const ink = (x, y, w, h) => ctx.getImageData(x, y, w, h).data;
  const bounds = canvas.getBoundingClientRect();
  const keyboardY = Math.floor(faceButtonRects().get(11)[1]) - 130;
  let faceHash = 2166136261;
  const keys = ink(0, keyboardY, canvas.width, canvas.height - keyboardY);
  for (let i = 0; i < keys.length; i += 28)
    for (let offset = 0; offset < 4; offset++)
      faceHash = Math.imul(faceHash ^ keys[i + offset], 16777619);
  const x = Mod._getScreenPositionX(), y = Mod._getScreenPositionY();
  const punctuation = marks.map(([left, top, w, h]) => {
    const pixels = ink(x+left, y+top, w, h);
    let hash = 2166136261;
    for (let i = 0; i < pixels.length; i += 4)
      hash = Math.imul(hash ^ (pixels[i] < 64 && pixels[i + 1] < 64 && pixels[i + 2] < 64), 16777619);
    return hash >>> 0;
  });
  return { source: [canvas.width, canvas.height], shown: [bounds.width, bounds.height],
           art: faceHash >>> 0, punctuation, dpr: devicePixelRatio };
}"""


def exercise(browser, url, initial, dpr, offline):
    with browser.new_context(viewport=initial, device_scale_factor=dpr, offline=offline) as context:
        page = context.new_page()
        page.goto(url, wait_until="commit")
        page.wait_for_function(READY, timeout=110_000, polling=100)
        page.locator("#screen").focus()
        # A busy host can deliver both events before the firmware scans the
        # key. Wait for a scan as in the standalone Lite replays.
        for key in ("Escape", "1", "2", "3", "4", "Period", "5", "6", "Enter"):
            cycles = page.evaluate("() => Mod._emuCycles()")
            page.keyboard.down(key)
            try:
                page.wait_for_timeout(100)
                page.wait_for_function("""start => {
                    const elapsed = (Mod._emuCycles() - start) >>> 0;
                    return elapsed >= 4096 || (elapsed > 0 && Mod._emuIsAsleep());
                }""", arg=cycles, polling=50, timeout=10_000)
            finally:
                page.keyboard.up(key)
            page.wait_for_timeout(150)
            page.wait_for_function("() => Mod._emuIsAsleep() === 1", polling=50)
        # On a busy host the released key can still be drawn as pressed. The
        # picture must stay the same for a second before it counts.
        initial_state, until = page.evaluate(SNAPSHOT, MARKS), time.monotonic() + 20
        while True:
            page.wait_for_timeout(1000)
            now = page.evaluate(SNAPSHOT, MARKS)
            if now == initial_state:
                break
            assert time.monotonic() < until, (url, "the picture does not settle", initial_state, now)
            initial_state = now
        if initial == LARGE:
            return initial_state
        page.set_viewport_size(LARGE)
        final_state = page.evaluate(SNAPSHOT, MARKS)
        assert initial_state["shown"][0] < final_state["shown"][0], (url, initial_state, final_state)
        assert initial_state["source"] == final_state["source"] and initial_state["art"] == final_state["art"], url
        assert initial_state["punctuation"] == final_state["punctuation"], url
        return final_state


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", nargs="?")
    p.add_argument("--lite", type=Path)
    p.add_argument("--browser", choices=("firefox", "chromium"), action="append")
    a = p.parse_args()
    if bool(a.base) == bool(a.lite):
        p.error("pass the hosted base URL or --lite")
    fixture = json.loads(PUNCTUATION.read_text())
    with sync_playwright() as pw:
        for kind in a.browser or ("firefox", "chromium"):
            with getattr(pw, kind).launch() as browser:
                for density in (1, 2):
                    for model, expected in fixture.items():
                        url = ((a.lite / f"{model}.html").resolve().as_uri() if a.lite
                               else f"{a.base}?build=coop&sessions=off#{model}")
                        resized = exercise(browser, url, SMALL, density, bool(a.lite))
                        direct = exercise(browser, url, LARGE, density, bool(a.lite))
                        assert resized == direct and direct["dpr"] == density, (model, kind, resized, direct)
                        assert direct["punctuation"] == expected, (model, kind, direct["punctuation"], expected)
                        print(f"PASS {kind} DPR {density} {model}: direct and resized keypad, comma and decimal point", flush=True)


if __name__ == "__main__":
    main()
