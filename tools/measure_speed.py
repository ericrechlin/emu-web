#!/usr/bin/env python3
"""Measure emulated CPU speed of the threaded and the cooperative builds.

The HP 48GX (Emu48, Eric's Real 48GX KML) runs a long START...NEXT loop
typed on its command line with real Playwright key presses; the page's
emuCycles() export (shim/emscripten/emu-settings.c) samples the CPU's
oscillator cycle counter while the loop runs. Authentic speed must match
the core's own target rate: dwGXCycles (123) cycles per 1/16384 s, i.e.
2,015,232 cycles per second. Maximum speed shows the headroom.

  python3 tools/serve.py 8472                       # isolated: threads
  python3 tools/serve.py 8471 --bind LAN_IP --plain # plain http: coop
  python3 tools/measure_speed.py http://127.0.0.1:8472/ http://LAN_IP:8471/

Prints one JSON object per (url, speed). Exit status 1 if an authentic run
is more than 3 % off the target rate.
"""
import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

GX_RATE = 123 * 16384
CHROME = os.environ.get("EMU_WEB_CHROMIUM") or str(
    sorted(Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux64/chrome"))[-1])


def boot_48gx(page, base):
    page.goto(base + "?emu=emu48")
    page.wait_for_function("document.getElementById('status').textContent.startsWith('ready')", timeout=60000)
    page.evaluate("document.getElementById('model').value = 'real48gx-l.kml';"
                  "document.getElementById('model').dispatchEvent(new Event('change'))")
    page.wait_for_function("document.getElementById('status').textContent.includes('running')", timeout=60000)
    time.sleep(3)
    # "Try To Recover Memory?" -> NO softkey (KML button 16), through the canvas.
    pt = page.evaluate("skinButtonMap('real48gx-l.kml').then(m => m.byId[16])")
    box = page.locator("#screen").bounding_box()
    w = page.evaluate("document.getElementById('screen').width")
    scale = box["width"] / w
    page.mouse.click(box["x"] + pt["x"] * scale, box["y"] + pt["y"] * scale)
    time.sleep(3)
    page.locator("#screen").focus()


def type_keys(page, seq):
    for k in seq:
        page.keyboard.press(k)
        time.sleep(0.12)


def run_loop(page, count):
    # 1 <count> START NEXT  (F7 F7 = alpha lock, F7 = unlock)
    keys = ["1", "Space"] + list(str(count)) + ["Space", "F7", "F7"] + list("START") + ["F7", "Space",
            "F7", "F7"] + list("NEXT") + ["F7", "Enter"]
    type_keys(page, keys)


def sample(page, seconds):
    c0 = page.evaluate("Module._emuCycles()")
    t0 = time.time()
    time.sleep(seconds)
    c1 = page.evaluate("Module._emuCycles()")
    t1 = time.time()
    return (c1 - c0) / (t1 - t0)


def measure(base, speeds):
    out = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        try:
            for authentic in speeds:
                page = browser.new_context().new_page()
                boot_48gx(page, base)
                info = page.evaluate("({coop: !!(globalThis.__emuwebBuild && globalThis.__emuwebBuild.coop),"
                                     " secure: isSecureContext, isolated: crossOriginIsolated})")
                page.evaluate(f"Module._emuSetSpeed({1 if authentic else 0})")
                run_loop(page, 400000 if not authentic else 60000)
                time.sleep(1.0)
                rates = [sample(page, 2.0) for _ in range(3)]
                fps = page.evaluate("""new Promise(r => { let n = 0; const t0 = performance.now();
                    (function f() { n++; if (performance.now() - t0 < 1000) requestAnimationFrame(f);
                    else r(n); })(); })""")
                res = {"url": base, "build": "coop" if info["coop"] else "threads",
                       "secure": info["secure"], "isolated": info["isolated"],
                       "speed": "authentic" if authentic else "max",
                       "cycles_per_s": [round(r) for r in rates],
                       "ratio_to_authentic": [round(r / GX_RATE, 3) for r in rates],
                       "page_frames_per_s": fps}
                print(json.dumps(res), flush=True)
                out.append(res)
                page.context.close()
        finally:
            browser.close()
    return out


def main():
    bases = [u if u.endswith("/") else u + "/" for u in sys.argv[1:]]
    bad = False
    for base in bases:
        for r in measure(base, [True, False]):
            if r["speed"] == "authentic" and any(abs(x - 1) > 0.03 for x in r["ratio_to_authentic"]):
                bad = True
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
