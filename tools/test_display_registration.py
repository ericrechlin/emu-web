#!/usr/bin/env python3
"""Compare Adaptive LCD placement with Lite test 10 (4fca43e).

LCD and annunciator geometry come from the hosted cooperative Test 10
build instrumented with emuAnnunciatorGeometry. The Pioneer and clamshell
keypad fixtures reflect the revised shared layouts, and the 48G series has the
48S series key table. Hosted mode covers
AlternateFace rotation. Pass --lite for standalone files and --upgrade-from
for earlier artwork caches.
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from time import monotonic

from playwright.sync_api import TimeoutError, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lite.pack import MODELS, standard_face

FIXTURE = ROOT / "tools/fixtures/display-test10.json"
VIEWPORTS = ((360, 640), (700, 900), (1200, 900), (1920, 1080), (2560, 1440))
DPRS = (1, 1.25, 1.5, 2)
# Some graphing ROMs can spend up to 90 seconds in the cold-screen wait.
BOOT_TIMEOUT = 110_000
READY = "() => window.__emuwebReady && C.docAvail() && faceLoading.hidden"
ART_ONLY_CHANGES = {"48g", "48gplus", "48gx"}

# Read actual rectangles from the core and the optional second LCD canvas.
# Sample the backing canvas at fixed native coordinates, excluding live LCD
# pixels and the nameplates intentionally redrawn in Round 13.
SNAPSHOT = """async ([art, nameplateModel]) => {
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const size = [canvas.width, canvas.height];
  const lcd = [Mod._getScreenPositionX(), Mod._getScreenPositionY(),
               Mod._getScreenWidth(), Mod._getScreenHeight()];
  const ann = JSON.parse(Mod.UTF8ToString(Mod._emuAnnunciatorGeometry()));
  const keys = [...faceButtonRects()].sort((a, b) => a[0] - b[0]);
  const bounds = canvas.getBoundingClientRect();
  const overlay = lcdCanvas.getBoundingClientRect();
  const cells = gridLayout && [gridLayout.x, gridLayout.y, gridLayout.width, gridLayout.height];
  const result = {size, lcd, ann, keys, matrix: lcdMatrix, cells,
                  css: [bounds.width, bounds.height], dpr: devicePixelRatio,
                  snap: lcdCanvas.hidden ? null : [
                    overlay.left - bounds.left, overlay.top - bounds.top,
                    overlay.width, overlay.height
                  ]};
  if (art) {
    const pixels = ctx.getImageData(0, 0, ...size).data;
    const masks = [lcd, ...ann.map(a => a.slice(1))];
    if (nameplateModel) {
      if (size[0] > size[1]) {
        // The landscape label runs beside the LCD. Compact removes a
        // 66 by 57 pixel inset from the left and top of the full drawing.
        const [dx, dy] = size[0] === 1867 ? [66, 57] : [0, 0];
        masks.push([1062 - dx, 64 - dy, 264, 60], [1770 - dx, 64 - dy, 130, 119]);
        if (nameplateModel === "48g") masks.push([1339 - dx, 77 - dy, 84, 44]);
      } else {
        masks.push([0, 0, size[0], lcd[1]]);
      }
    }
    let hash = 2166136261;
    for (let y = 7; y < size[1]; y += 7) {
      for (let x = 7; x < size[0]; x += 7) {
        if (masks.some(([a,b,w,h]) => x >= a - 2 && x < a + w + 2 &&
                                     y >= b - 2 && y < b + h + 2)) continue;
        const i = (y * size[0] + x) * 4;
        const alpha = pixels[i + 3];
        // Ignore color in partially transparent antialiased edge pixels.
        hash = Math.imul(hash ^ alpha, 16777619);
        if (alpha === 255)
          for (let j = 0; j < 3; j++) hash = Math.imul(hash ^ pixels[i + j], 16777619);
      }
    }
    result.art = (hash >>> 0).toString(16);
    // Those have the core's color, as exactly as the canvas can keep it at their alpha.
    const stride = Mod._screenStride();
    const source = new Uint8Array(Mod.HEAPU8.buffer, Mod._screenBuffer(), stride * size[1]);
    result.soft = 0;
    for (let y = 0; y < size[1]; y++) {
      for (let x = 0; x < size[0]; x++) {
        const from = y * stride + 4 * x, alpha = source[from + 3];
        if (alpha === 0 || alpha === 255) continue;
        for (let j = 0; j < 3; j++)
          result.soft = Math.max(result.soft, Math.abs(pixels[(y * size[0] + x) * 4 + j] - source[from + j]) * alpha / 255);
      }
    }
  }
  return result;
}"""


def snapshot(page, model, art):
    actual = page.evaluate(SNAPSHOT, [art, model if model in ART_ONLY_CHANGES else None])
    assert not art or actual["soft"] <= 2, (model, "soft edges differ from the core's color by", actual["soft"])
    return actual


def compare(actual, expected):
    # Both the native raster and the device-pixel projection must agree with
    # Test 10. Keep integer pitches exact even where a smaller window might
    # conceal a one-dot difference.
    for key in ("size", "lcd", "ann", "keys", "matrix", "art"):
        if key in actual and actual[key] != expected[key]:
            if key == "keys":
                detail = next(((a, b) for a, b in zip(actual[key], expected[key]) if a != b),
                              (len(actual[key]), len(expected[key])))
            else:
                detail = (actual[key], expected[key])
            raise AssertionError(f"{key} differs from Test 10: {detail}")
    sx, sy = [a / b for a, b in zip(actual["css"], expected["size"])]
    dpr = actual["dpr"]
    assert sx > 0 and sy > 0 and abs(sx - sy) * max(expected["size"]) * dpr <= 1, actual["css"]
    if actual["snap"] is not None:
        # The layer over the LCD covers the dot cells, with and without the
        # borders between them. They must lie inside the LCD of Test 10.
        area = actual["cells"] or expected["lcd"]
        x, y, w, h = expected["lcd"]
        assert x <= area[0] and y <= area[1] and area[0] + area[2] <= x + w and area[1] + area[3] <= y + h, (area, expected["lcd"])
        projected = [v * s for v, s in zip(area, (sx, sy, sx, sy))]
        errors = [abs(a - b) * dpr for a, b in zip(actual["snap"], projected)]
        assert max(errors) <= 1, (actual["snap"], projected, errors)


def open_page(page, url):
    page.goto(url, wait_until="commit")
    try:
        page.wait_for_function(READY, timeout=BOOT_TIMEOUT)
    except TimeoutError as error:
        status = page.locator("#status").text_content(timeout=5000)
        raise AssertionError(f"calculator did not open at {url} ({status})") from error


def cache_present(page):
    read_record = """async () => {
      const db = await new Promise((resolve, reject) => {
        const request = indexedDB.open("emu-web-lite-faces", 1);
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      if (!db.objectStoreNames.contains("faces")) { db.close(); return false; }
      const key = emuWebLite.namespace + ":/assets/calculators/" + currentModel.kml;
      const record = await new Promise((resolve, reject) => {
        const request = db.transaction("faces").objectStore("faces").get(key);
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      db.close();
      return record?.version === emuWebLite.rasterVersion;
    }"""
    # Wait for the resolved boolean from IndexedDB. A promise object itself
    # can satisfy wait_for_function before the idle writer commits the atlas.
    deadline = monotonic() + 30
    while monotonic() < deadline:
        if page.evaluate(read_record):
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"artwork was not committed at {page.url}")


def cache_hit(page):
    return page.evaluate("performance.getEntriesByName('emu-web-face-cache-hit').length")


def check_faces(page, args, model, full, expected, density):
    # The separate grid test checks the borders between the dots.
    page.evaluate("""() => {
        const grid = document.getElementById("lcd-grid");
        if (grid?.checked) grid.click();
    }""")
    lite = args.lite is not None
    for compact in (False, True):
        kml = full.removesuffix(".kml") + "-compact.kml" if compact else full
        if compact:
            if lite:
                page.evaluate("$('settings').showModal()")
                page.locator("#compact").check()
                page.wait_for_function("kml => currentModel.kml === kml && !$('compact').disabled", arg=kml)
                page.evaluate("$('settings').close()")
            else:
                assert page.evaluate("kml => selectKml(kml)", kml), kml
        rotatable = not lite and page.evaluate("Boolean(Mod._emuCanRotate())")
        mode = "compact" if compact else "full"
        if not lite and not args.record:
            assert rotatable == (f"{mode}-rotated" in expected), (model, mode, "rotation support")
        for rotation in range(1 + rotatable):
            if rotation:
                page.evaluate("$('b-rotate').click()")
            label = f"{mode}-rotated" if rotation else mode
            for i, (width, height) in enumerate(VIEWPORTS[1:2] if args.record else VIEWPORTS):
                page.set_viewport_size({"width": width, "height": height})
                actual = snapshot(page, model, art=i == 0)
                assert abs(actual["dpr"] - density) < 0.001, (actual["dpr"], density)
                if args.record:
                    expected[label] = {key: actual[key] for key in ("size", "lcd", "ann", "keys", "matrix", "art")}
                else:
                    try:
                        compare(actual, expected[label])
                    except AssertionError as error:
                        raise AssertionError(f"{model} {label} {width}x{height} DPR {actual['dpr']}: {error}") from error
            if rotation:
                page.evaluate("$('b-rotate').click()")
    if lite:
        page.evaluate("$('settings').showModal()")
        page.locator("#compact").uncheck()
        page.wait_for_function("kml => currentModel.kml === kml && !$('compact').disabled", arg=full)
        page.evaluate("$('settings').close()")
        cache_present(page)
        assert page.evaluate("() => saveSession()")
        page.reload(wait_until="commit")
        page.wait_for_function(READY, timeout=BOOT_TIMEOUT)
        assert cache_hit(page) == 1
        compare(snapshot(page, model, art=True), expected["full"])


def check_upgrades(browser, args, fixture):
    for before in args.upgrade_from:
        with tempfile.TemporaryDirectory() as directory, browser.new_context(offline=True) as context:
            path = Path(directory) / "48gx.html"
            page = context.new_page()
            shutil.copyfile(before / path.name, path)
            open_page(page, path.as_uri())
            cache_present(page)
            old_version = page.evaluate("emuWebLite.rasterVersion")
            old_fill = page.evaluate("Mod._getScreenWidth() / canvas.width")
            expected = fixture[path.stem]["full"]
            assert abs(old_fill - expected["lcd"][2] / expected["size"][0]) > 0.01, old_fill
            assert page.evaluate("() => saveSession()")
            shutil.copyfile(args.lite / path.name, path)
            page.reload(wait_until="commit")
            page.wait_for_function(READY, timeout=BOOT_TIMEOUT)
            assert page.evaluate("emuWebLite.rasterVersion") != old_version
            assert cache_hit(page) == 0
            compare(snapshot(page, path.stem, art=True), expected)
            cache_present(page)
            page.reload(wait_until="commit")
            page.wait_for_function(READY, timeout=BOOT_TIMEOUT)
            assert cache_hit(page) == 1
            compare(snapshot(page, path.stem, art=True), expected)
            print(f"PASS discarded old atlas and reopened saved artwork from {before.parent.name}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--upgrade-from", type=Path, action="append", default=[])
    parser.add_argument("--browser", choices=("chromium", "firefox"), action="append")
    parser.add_argument("--dpr", type=float, action="append")
    parser.add_argument("--model", choices=MODELS, action="append")
    args = parser.parse_args()
    if args.record and (args.lite or args.model or args.browser or args.dpr):
        parser.error("record a complete fixture against the hosted Test 10 reference")
    if not args.base and not args.lite:
        parser.error("provide a hosted base URL or --lite")
    if args.upgrade_from and not args.lite:
        parser.error("--upgrade-from requires --lite")

    fixture = {} if args.record else json.loads(FIXTURE.read_text())
    browsers = args.browser or (("firefox",) if args.record else ("firefox", "chromium"))
    densities = args.dpr or ((1,) if args.record else DPRS)
    with sync_playwright() as playwright:
        for name in browsers:
            with getattr(playwright, name).launch() as browser:
                for dpr in densities:
                    with browser.new_context(device_scale_factor=dpr, offline=bool(args.lite),
                                             viewport={"width": 700, "height": 900}) as context:
                        page = context.new_page()
                        for model in args.model or sorted(MODELS):
                            family, model_id, _ = MODELS[model]
                            full = standard_face(family, model_id)["kml"]
                            page.set_viewport_size({"width": 700, "height": 900})
                            if args.lite:
                                open_page(page, (args.lite / f"{model}.html").resolve().as_uri())
                            else:
                                # 48S and 48G+ are hosted face variants of the SX and GX.
                                hosted = {"48s": "48sx", "48gplus": "48gx"}.get(model, model)
                                page.goto("about:blank", wait_until="commit")
                                open_page(page, f"{args.base}?build=coop&sessions=off#{hosted}")
                                assert page.evaluate("kml => selectKml(kml)", full), full
                            assert page.evaluate("currentModel.kml") == full
                            expected = fixture.setdefault(model, {})
                            check_faces(page, args, model, full, expected, dpr)
                            layouts = [layout for layout in expected
                                       if not args.lite or not layout.endswith("-rotated")]
                            print(f"PASS {name} DPR {dpr} {model} {', '.join(layouts)}", flush=True)
                check_upgrades(browser, args, fixture)
    if args.record:
        FIXTURE.write_text("{\n" + ",\n".join(
            f"  {json.dumps(model)}: {json.dumps(layouts, separators=(',', ':'))}"
            for model, layouts in fixture.items()
        ) + "\n}\n")
    print("PASS Adaptive display and whole-face registration against Test 10")


if __name__ == "__main__":
    main()
