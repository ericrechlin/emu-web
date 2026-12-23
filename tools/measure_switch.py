#!/usr/bin/env python3
"""Time emulator switching in emu-web.

For each family, in one browser context (so the browser's caches persist
like a real visitor's), load ?emu=<family>, wait until a calculator runs
(or, for pages that need a model chosen, until the page is ready and then
start the given KML), and record: seconds to a running calculator, number
of requests and bytes fetched over the network. Each family is visited
twice so the second visit shows what caching saves.

  python3 tools/measure_switch.py BASE_URL [--json OUT]

The server should send Cache-Control: no-store (tools/serve.py does), the
worst case for the HTTP cache: anything not re-downloaded then comes from
the page's own storage.
"""
import argparse
import json
import os
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

CHROME = os.environ.get("EMU_WEB_CHROMIUM") or str(
    sorted(Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux64/chrome"))[-1])
FAMILIES = [("emu42", "real42s-xxxl.kml"), ("emu48", "real50g-l.kml"), ("emu28", "real28c-xl.kml"),
            ("emu71", "real71b-xl.kml")]

RUNNING = ("() => { const s = document.getElementById('status'); return s && / running$/.test(s.textContent); }")
READY = ("() => { const s = document.getElementById('status'); return s && (/^ready/.test(s.textContent)"
         " || / running$/.test(s.textContent)); }")


def visit(page, base, family, kml):
    fetched = []
    on_resp = lambda r: fetched.append(r)
    page.on("response", on_resp)
    t0 = time.time()
    page.goto(f"{base}?emu={family}", wait_until="domcontentloaded")
    page.wait_for_function(READY, timeout=120000)
    page.wait_for_function(RUNNING, timeout=120000)
    seconds = time.time() - t0
    page.remove_listener("response", on_resp)
    net = [r for r in fetched if not r.from_service_worker]
    size = 0
    for r in net:
        try:
            size += int(r.headers.get("content-length") or 0)
        except ValueError:
            pass
    return {"family": family, "seconds": round(seconds, 2), "requests": len(net),
            "bytes": size, "status": page.text_content("#status")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--json")
    ap.add_argument("--mbps", type=float, default=0,
                    help="throttle downloads to this many Mbit/s with 40 ms latency (Chromium)")
    a = ap.parse_args()
    base = a.base if a.base.endswith("/") else a.base + "/"
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        ctx = browser.new_context()
        page = ctx.new_page()
        if a.mbps:
            cdp = ctx.new_cdp_session(page)
            cdp.send("Network.enable")
            cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 40,
                     "downloadThroughput": a.mbps * 1e6 / 8, "uploadThroughput": a.mbps * 1e6 / 8})
        for rnd in (1, 2):
            for fam, kml in FAMILIES:
                r = visit(page, base, fam, kml)
                r["visit"] = rnd
                r["mbps"] = a.mbps or None
                print(json.dumps(r), flush=True)
                rows.append(r)
        browser.close()
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
