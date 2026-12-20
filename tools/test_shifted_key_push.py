#!/usr/bin/env python3
"""A calculator key pressed by a shifted PC key shows pushed in, like the
others. GPL-2.0-or-later.

    python3 tools/test_shifted_key_push.py --base http://127.0.0.1:PORT/

The key scripts of many skins press and release such a button in one step
(the 17BII's "(" is Shift+9), so it has to stay drawn pushed for a moment."""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_helpers import CHROME, open_page    # noqa: E402
from playwright.sync_api import sync_playwright           # noqa: E402

# family, skin, shifted PC key, the button that key presses
CASES = [
    ("emu28", "real28c-adaptive.kml", "Digit0", 156),
    ("emu42", "real14b-adaptive.kml", "Digit9", 33),
    ("emu42", "real17bii-adaptive.kml", "Digit9", 33),
    ("emu42", "real17bii-adaptive.kml", "Digit0", 34),
    ("emu48", "real38g-adaptive.kml", "Digit0", 53),
    ("emu48", "real48gx-adaptive.kml", "Digit9", 65),
    ("emu48", "real50g-adaptive.kml", "Digit9", 85),
    ("emu71", "real71b-adaptive.kml", "Digit9", 308),
]

# Looks at the pixels around a button's centre in every animation frame (a
# look from outside could come after the button is up again).
WATCH = """([kml, id]) => skinButtonMap(kml).then(map => {
  const p = map.byId[id], c = document.getElementById('screen');
  const look = () => c.getContext('2d').getImageData(p.x - 12, p.y - 10, 24, 20).data.join();
  const idle = look();
  const watch = window.__watch = { pushed: false, released: true };
  const frame = () => {
    if (window.__watch !== watch) return;
    watch.released = look() === idle;
    watch.pushed = watch.pushed || !watch.released;
    requestAnimationFrame(frame);
  };
  frame(); })"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    args = parser.parse_args()
    failed = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME)
        context = browser.new_context(viewport={"width": 1400, "height": 1100})
        pages = {}
        for family, kml, key, button in CASES:
            page = pages.get(family)
            if not page:
                page = pages[family] = open_page(context, f"{args.base}?emu={family}")
            page.evaluate("k => selectKml(k, { fresh: true })", kml)
            page.wait_for_function("k => currentModel?.kml === k && C.docAvail()", arg=kml, timeout=90000)
            time.sleep(3)
            page.locator("#screen").focus()
            page.bring_to_front()
            page.evaluate(WATCH, [kml, button])
            page.keyboard.down("Shift")
            page.keyboard.down(key)
            time.sleep(0.02)
            page.keyboard.up(key)
            page.keyboard.up("Shift")
            time.sleep(1.5)
            pushed, released = page.evaluate("[__watch.pushed, __watch.released]")
            ok = pushed and released and not page.errors
            failed += not ok
            print(f"{'PASS' if ok else 'FAIL'} {family} {kml.split('-')[0]} Shift+{key[-1]}: "
                  f"button {button} pushed={pushed} released={released} {page.errors[:2] or ''}", flush=True)
        browser.close()
    print(f"{len(CASES) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
