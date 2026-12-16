#!/usr/bin/env python3
"""Every Compact layout, and its full face, shows its display and every annunciator.

Lights each annunciator in the hosted app and checks the pixels where the
layout puts it. On the HP-17B, 17BII, 27S and 42S it also presses the shift
key on the PC keyboard.

    python3 tools/test_compact_annunciators.py http://127.0.0.1:8000/
"""
import argparse
import base64
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("emu28", "emu42", "emu48", "emu71")
SHIFT_MODELS = ("17B", "17BII", "27S", "42S")
READY = "() => window.__emuwebReady && C.docAvail() && faceLoading.hidden"
SETTLED = "() => faceLoading.hidden && C.docAvail() && Mod._emuIsAsleep()"

FRAMES = """() => new Promise(done => setTimeout(() =>
  requestAnimationFrame(() => requestAnimationFrame(done)), 250))"""
KEEP = "() => { window.unlit = ctx.getImageData(0, 0, canvas.width, canvas.height).data; }"
# A segment face places its annunciators relative to the LCD.
# For each annunciator box: how many of its pixels differ from the kept
# picture, its darkest to lightest range, and whether it lies on the screen.
BOXES = """(now, unlit, segments) =>
  JSON.parse(Mod.UTF8ToString(Mod._emuAnnunciatorGeometry())).map(([number, x, y, w, h]) => {
    if (segments) { x += Mod._getScreenPositionX(); y += Mod._getScreenPositionY(); }
    let changed = 0, low = 255, high = 0;
    for (let row = Math.max(y, 0); row < Math.min(y + h, canvas.height); row++)
      for (let col = Math.max(x, 0); col < Math.min(x + w, canvas.width); col++) {
        const at = 4 * (row * canvas.width + col);
        const light = (now[at] + now[at + 1] + now[at + 2]) / 3;
        low = Math.min(low, light);
        high = Math.max(high, light);
        if (Math.abs(now[at] - unlit[at]) + Math.abs(now[at + 1] - unlit[at + 1]) +
            Math.abs(now[at + 2] - unlit[at + 2]) > 60) changed++;
      }
    return { number, x, y, w, h, changed, range: high - low,
             inside: x >= 0 && y >= 0 && x + w <= canvas.width && y + h <= canvas.height };
  })"""
SHOWN = f"""() => ({BOXES})(ctx.getImageData(0, 0, canvas.width, canvas.height).data, window.unlit)"""
# The darkest to lightest range of the LCD, where a start-up message stands.
LCD = """() => {
  const data = ctx.getImageData(Mod._getScreenPositionX(), Mod._getScreenPositionY(),
                                Mod._getScreenWidth(), Mod._getScreenHeight()).data;
  let low = 255, high = 0;
  for (let at = 0; at < data.length; at += 4) {
    const light = (data[at] + data[at + 1] + data[at + 2]) / 3;
    low = Math.min(low, light);
    high = Math.max(high, light);
  }
  return high - low;
}"""
# The page repaints from the calculator's registers on its next frame, so
# light the annunciators and read the screen buffer in one turn.
FORCE = f"""() => {{
  const screen = () => {{
    const stride = Mod._screenStride(), width = 4 * canvas.width, start = Mod._screenBuffer();
    const pixels = new Uint8ClampedArray(width * canvas.height);
    for (let row = 0; row < canvas.height; row++)
      pixels.set(Mod.HEAPU8.subarray(start + row * stride, start + row * stride + width), row * width);
    return pixels;
  }};
  const boxes = ({BOXES});
  const unlit = screen();
  const segments = Mod._emuAnnunciatorForce();
  const lit = screen();
  const before = boxes(unlit, unlit, segments);
  const picture = document.createElement("canvas");
  picture.width = canvas.width;
  picture.height = canvas.height;
  picture.getContext("2d").putImageData(new ImageData(lit, canvas.width, canvas.height), 0, 0);
  return {{ already: before.filter(box => box.range > 60).map(box => box.number),
           boxes: boxes(lit, unlit, segments), picture: picture.toDataURL() }};
}}"""


def layouts():
    for family in FAMILIES:
        catalog = json.loads((ROOT / "web/calculators" / family / "catalog.json").read_text())
        names = {entry["kml"] for entry in catalog}
        for entry in catalog:
            if entry["kml"].endswith("-compact.kml"):
                full = entry["kml"].removesuffix("-compact.kml") + ".kml"
                for kml in (entry["kml"], full):
                    if kml in names:
                        model = entry["modelId"]
                        yield family, model, kml


def settle(page, kml):
    assert page.evaluate("kml => selectKml(kml)", kml), kml
    page.wait_for_function(SETTLED, timeout=120_000)
    page.wait_for_timeout(500)


def covered(box):
    return box["changed"] * 50 >= box["w"] * box["h"]


def check_layout(page, model, kml):
    failures = []
    settle(page, kml)
    page.evaluate(FRAMES)
    if page.evaluate(LCD) <= 60:
        failures.append(f"{kml}: the display is blank")
    if model in SHIFT_MODELS:
        page.evaluate(FRAMES)
        page.evaluate(KEEP)
        page.locator("#screen").focus()
        page.keyboard.press("Tab")
        page.wait_for_function(SETTLED, timeout=30_000)
        page.evaluate(FRAMES)
        if not any(covered(box) for box in page.evaluate(SHOWN)):
            failures.append(f"{kml}: the shift key lit no annunciator")
        page.keyboard.press("Tab")
        page.wait_for_function(SETTLED, timeout=30_000)
    page.evaluate(FRAMES)
    result = page.evaluate(FORCE)
    boxes = result["boxes"]
    if not boxes:
        failures.append(f"{kml}: no annunciators")
    for box in boxes:
        shown = covered(box) or box["number"] in result["already"]
        if not (box["inside"] and shown and box["range"] > 60):
            failures.append(f"{kml}: annunciator {box['number']} at {box['x']},{box['y']} is missing "
                            f"({box['changed']} pixels changed, range {box['range']:.0f})")
    return len(boxes), failures, result["picture"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", choices=("chromium", "firefox"), action="append")
    parser.add_argument("--model", action="append")
    parser.add_argument("--pictures", type=Path, help="save each lit canvas here")
    args = parser.parse_args()
    wanted = [item for item in layouts() if not args.model or item[1] in args.model]
    failures = []
    with sync_playwright() as playwright:
        for name in args.browser or ("chromium", "firefox"):
            browser = getattr(playwright, name).launch()
            count = 0
            page = opened = None
            for family, model, kml in wanted:
                if (family, model) != opened:
                    if page:
                        page.close()
                    page = browser.new_page(viewport={"width": 1200, "height": 900})
                    page.goto(f"{args.base}?build=coop&sessions=off#{model.lower().replace('+', 'plus')}",
                              wait_until="commit")
                    page.wait_for_function(READY, timeout=120_000)
                    opened = (family, model)
                boxes, found, picture = check_layout(page, model, kml)
                count += boxes
                failures += [f"{name} {text}" for text in found]
                if args.pictures:
                    args.pictures.mkdir(parents=True, exist_ok=True)
                    (args.pictures / f"{name}-{kml[:-4]}.png").write_bytes(
                        base64.b64decode(picture.split(",", 1)[1]))
                print(f"{'FAIL' if found else 'ok  '} {name} {model} {kml}: {boxes} annunciators", flush=True)
            browser.close()
            print(f"{name}: {len(wanted)} layouts, {count} annunciators checked", flush=True)
    print("\n".join(failures))
    print(f"{len(failures)} failures")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
