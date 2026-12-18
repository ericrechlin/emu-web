#!/usr/bin/env python3
"""Key order and key loss under load, both builds.
GPL-2.0-or-later.

    python3 tools/test_key_order.py --base http://LAN_IP:PORT/ --secure-base http://127.0.0.1:PORT/
        [--emus emu42,emu71] [--rounds 4] [--throttle 6] [--out FILE]

Each round types a number of distinct digits as fast as a person can
(keyboard presses ~30 ms apart, some digits clicked with the mouse), ends it
with ENTER/ENDLINE and reads the calculator's own result back (Copy stack /
Copy display). The result must be exactly the digits typed, in order: a
missing digit is a lost key, a different order a reordered one. --throttle
slows the page with DevTools CPU throttling (1 = none); the single-thread
build runs the emulator on the page's thread, so it starves with the page.
DevTools throttling exists only in Chromium; --load 0.8 instead keeps the
page's thread busy 80% of the time with an in-page loop, in any browser
(--browsers chromium,firefox). --pin 1 also runs everything with the
browser confined to one CPU core (taskset), alone and with the load: the
only way here to starve the threaded build's emulator thread. --workers 3
adds runs with three busy Web Workers in the page on that core.

    python3 tools/test_key_order.py --latency --base ... --secure-base ... [--browsers chromium,firefox]
        [--speeds authentic,maximum] [--keys 24] [--max-median 250] [--max-ms 1000]

--latency measures keypress latency instead, on a normal (unthrottled) page:
from the keydown event (timestamped in the page before the app sees it) to
the first frame whose LCD differs, for digits typed one at a time. It fails
when the median or the slowest key exceeds the limits, so a hold that makes
keys slow (as in 0.5.1) cannot pass. The emulator's own hold counters
(emuKeyHoldStat: holds, completed, real-time cap hits, longest ms) are
reported too.
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_helpers import CHROME, open_page, running, stack_x, click_key   # noqa: E402
from playwright.sync_api import sync_playwright                              # noqa: E402

import topbar_controls

# emulator: KML, digit buttons 0-9 on that faceplate (for mouse clicks), ENTER key name,
#           keys that clear the entry before a round
CASES = {
    "emu42": ("real42s-xxxl.kml", {0: 72, 1: 62, 2: 63, 3: 64, 4: 52, 5: 53, 6: 54, 7: 42, 8: 43, 9: 44}, "Enter", ["Escape"]),
    "emu28": ("real28c-xl.kml", {}, "Enter", ["Escape"]),
    "emu71": ("real71b-xl.kml", {}, "Enter", ["Escape"]),
}


def prepare(page, emu, kml):
    page.evaluate("(k) => selectKml(k, { fresh: true })", kml)
    running(page)
    time.sleep(3)
    page.locator("#screen").focus()
    if emu == "emu71":                     # "Memory Lost" -> prompt
        time.sleep(1)
    page.keyboard.press("Escape", delay=60)
    time.sleep(1)


def wait_idle(page, hold_s=0.5, limit_s=15):
    """Wait until the CPU has slept for hold_s; returns the seconds waited, or
    None if it never settled within limit_s."""
    t0 = time.time()
    idle_since = None
    while time.time() - t0 < limit_s:
        if page.evaluate("Module._emuIsAsleep()") == 1:
            idle_since = idle_since or time.time()
            if time.time() - idle_since >= hold_s:
                return round(time.time() - t0, 2)
        else:
            idle_since = None
        time.sleep(0.05)
    return None


def one_round(page, emu, kml, buttons, enter, clear, rnd, n_digits):
    digits = rnd.sample("123456789", n_digits)
    for k in clear:
        page.keyboard.press(k, delay=60)
        time.sleep(0.4)
    # The clear (ESC = ON/ATTN) must have been handled before the digits:
    # under load an unhandled clear can wipe digits typed after it, which
    # looks like lost keys. Record whether the calculator settled after it.
    clear_settled = wait_idle(page)
    page.locator("#screen").focus(timeout=120000)          # slow under heavy load
    how = ""
    for d in digits:
        if buttons and rnd.random() < 0.25:
            how += "m"
            click_key(page, kml, buttons[int(d)])          # mouse: ~0.37 s per key
        else:
            how += "k"
            page.keyboard.press(f"Digit{d}", delay=25)     # keyboard: ~30 ms per key
            time.sleep(0.005)
    page.keyboard.press(enter, delay=40)
    # Read the result once the calculator is idle: keys it has scanned can
    # still wait in its own key buffer, which a slowed page works off later.
    t0 = time.time()
    idle_since = None
    while time.time() - t0 < 30:
        if page.evaluate("Module._emuIsAsleep()") == 1:
            idle_since = idle_since or time.time()
            if time.time() - idle_since >= 1.0:
                break
        else:
            idle_since = None
        time.sleep(0.1)
    time.sleep(0.3)
    want = "".join(digits)
    got = None
    for _ in range(6):
        got = stack_x(page)
        if got is not None:
            break
        time.sleep(0.5)
    norm = (got or "").replace(".", "").replace(",", "").strip()
    if emu == "emu71":                                     # the display shows the number as BASIC prints it
        norm = norm.split()[-1] if norm.split() else norm
    return want, got, norm, how, clear_settled


LATENCY_JS = """() => {
  if (window.__lat) return;
  window.__lat = []; window.__latPending = null;
  const lcdHash = () => {
    const c = document.getElementById('screen');
    const x = Module._getScreenPositionX(), y = Module._getScreenPositionY();
    const w = Module._getScreenWidth(), h = Module._getScreenHeight();
    const d = c.getContext('2d', { willReadFrequently: true }).getImageData(x, y, w, h).data;
    let s = 0; for (let i = 0; i < d.length; i += 4) s = (s * 33 + d[i] + 3 * d[i + 1] + 7 * d[i + 2]) >>> 0;
    return s; };
  window.addEventListener('keydown', (e) => {
    if (/^Digit[0-9]$/.test(e.code) && !e.repeat) window.__latPending = { t0: e.timeStamp, h0: lcdHash() };
  }, { capture: true });
  const frame = () => {
    const p = window.__latPending;
    if (p) {
      const now = performance.now();
      if (lcdHash() !== p.h0) { window.__lat.push(now - p.t0); window.__latPending = null; }
      else if (now - p.t0 > 15000) { window.__lat.push(-1); window.__latPending = null; }
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}"""


# Keeps the page's thread busy for `load` of every 20 ms (a browser-independent
# stand-in for a busy computer; the single-thread build starves with it).
LOAD_JS = """(load) => {
  window.__loadStop = false;
  const spin = () => {
    if (window.__loadStop) return;
    const end = performance.now() + 20 * load;
    while (performance.now() < end) { /* busy */ }
    setTimeout(spin, 20 * (1 - load));
  };
  spin();
}"""


# N busy Web Workers started by the page: with the browser on one core they
# leave the emulator's thread (threaded build) or the page (single-thread
# build) only a small share of it, in any browser.
WORKERS_JS = """(n) => {
  const src = URL.createObjectURL(new Blob(["for (;;) {}"], { type: "text/javascript" }));
  window.__hogs = Array.from({ length: n }, () => new Worker(src));
}"""


def launch_browser(p, bname, pin=0):
    """pin > 0: the whole browser (and every process it starts) runs on that
    many CPU cores (taskset), so the page, the emulator's thread and any
    load share them; this stresses the threaded build and Firefox too."""
    import glob
    import os
    import stat
    import tempfile
    if bname == "chromium":
        exe = CHROME
    else:
        ff = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/firefox-*/firefox/firefox")))
        exe = ff[-1] if ff else None
    if pin:
        wrapper = Path(tempfile.mkdtemp(prefix="emuweb-pin-")) / Path(exe).name
        wrapper.write_text(f'#!/bin/sh\nexec taskset -c 0-{pin - 1} "{exe}" "$@"\n')
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
        exe = str(wrapper)
    return p.chromium.launch(executable_path=exe) if bname == "chromium" else p.firefox.launch(executable_path=exe)


def latency_run(b, base, emu, label, speed, n_keys, rnd):
    kml = CASES[emu][0]
    ctx = b.new_context(viewport={"width": 1280, "height": 1100})
    page = open_page(ctx, base + f"?emu={emu}&sessions=off")
    running(page)
    topbar_controls.select(page, "#speed", "1" if speed == "authentic" else "0")
    prepare(page, emu, kml)
    page.evaluate(LATENCY_JS)
    page.locator("#screen").focus()
    for i in range(n_keys):
        if i and i % 6 == 0:
            page.keyboard.press("Escape", delay=60)        # clear the entry now and then
            time.sleep(0.6)
        n0 = page.evaluate("window.__lat.length")
        page.keyboard.press(f"Digit{rnd.choice('123456789')}", delay=40)
        t0 = time.time()
        while page.evaluate("window.__lat.length") == n0 and time.time() - t0 < 20:
            time.sleep(0.02)
        time.sleep(0.25)
    lat = page.evaluate("window.__lat")
    hold = page.evaluate("Module._emuKeyHoldStat ? [0,1,2,3].map((i) => Module._emuKeyHoldStat(i)) : null")
    errors = page.errors
    ctx.close()
    ok_lat = sorted(x for x in lat if x >= 0)
    timeouts = sum(1 for x in lat if x < 0)
    med = ok_lat[len(ok_lat) // 2] if ok_lat else None
    return {"emu": emu, "build": label, "speed": speed, "n": len(lat), "median_ms": round(med, 1) if med is not None else None,
            "max_ms": round(max(ok_lat), 1) if ok_lat else None, "timeouts": timeouts, "hold_stats": hold,
            "page_errors": errors}


def latency_main(a):
    rows = []
    rnd = random.Random(5)
    with sync_playwright() as p:
        for bname in a.browsers.split(","):
            b = launch_browser(p, bname)
            for label, base in (("single-thread", a.base), ("threaded", a.secure_base)):
                base = base if base.endswith("/") else base + "/"
                for emu in a.emus.split(","):
                    for speed in a.speeds.split(","):
                        try:
                            row = latency_run(b, base, emu, label, speed, a.keys, rnd)
                        except Exception as e:
                            row = {"emu": emu, "build": label, "speed": speed, "error": repr(e)[:300]}
                        row["browser"] = bname
                        row["ok"] = ("error" not in row and row["timeouts"] == 0 and row["median_ms"] is not None
                                     and row["median_ms"] <= a.max_median and row["max_ms"] <= a.max_ms
                                     and not row.get("page_errors"))
                        rows.append(row)
                        print(f"[{bname} {label} {emu} {speed}] {'PASS' if row['ok'] else 'FAIL'} "
                              f"median={row.get('median_ms')} max={row.get('max_ms')} timeouts={row.get('timeouts')} "
                              f"holds={row.get('hold_stats')} {row.get('error', '')}", file=sys.stderr, flush=True)
            b.close()
    report = {"mode": "latency", "limits": {"median_ms": a.max_median, "max_ms": a.max_ms}, "rows": rows,
              "ok": all(r["ok"] for r in rows)}
    print(json.dumps(report, indent=1))
    if a.out:
        a.out.write_text(json.dumps(report, indent=1))
    sys.exit(0 if report["ok"] else 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--secure-base", required=True)
    ap.add_argument("--emus", default="emu42,emu71", help="a sample by default; also emu28")
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--digits", type=int, default=7)
    ap.add_argument("--throttle", default="6")
    ap.add_argument("--load", default="0", help="comma-separated busy fractions of an in-page load, e.g. 0.8")
    ap.add_argument("--pin", type=int, default=0, help="also run with the browser confined to this many CPU cores")
    ap.add_argument("--only-pinned", action="store_true", help="with --pin: skip the unpinned conditions")
    ap.add_argument("--workers", default="0", help="with --pin: also run with N busy Web Workers, e.g. 3")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--latency", action="store_true")
    ap.add_argument("--browsers", default="chromium")
    ap.add_argument("--speeds", default="authentic")
    ap.add_argument("--keys", type=int, default=24)
    ap.add_argument("--max-median", type=float, default=250)
    ap.add_argument("--max-ms", type=float, default=1000)
    a = ap.parse_args()
    if a.latency:
        latency_main(a)
        return
    rows = []
    rnd = random.Random(11)
    with sync_playwright() as p:
        pins = [a.pin] if a.only_pinned and a.pin else sorted({0, a.pin})
        for bname, pin in [(bn, pn) for bn in a.browsers.split(",") for pn in pins]:
            b = launch_browser(p, bname, pin)
            # Chromium: DevTools CPU throttling; every browser: an in-page load
            # that keeps the page's thread busy (works in Firefox too); --pin:
            # the browser confined to that many cores, with and without load.
            if pin:
                conds = [(f"pin{pin}", 1.0, 0.0)] + [(f"pin{pin}+load{float(l):g}", 1.0, float(l))
                                                    for l in a.load.split(",") if float(l) > 0]
                conds += [(f"pin{pin}+workers{int(w)}", 1.0, -float(w)) for w in a.workers.split(",") if int(w) > 0]
            else:
                conds = [(f"x{float(r):g}", float(r), 0.0) for r in a.throttle.split(",")] if bname == "chromium" else [("x1", 1.0, 0.0)]
                conds += [(f"load{float(l):g}", 1.0, float(l)) for l in a.load.split(",") if float(l) > 0]
            for label, base in (("single-thread", a.base), ("threaded", a.secure_base)):
                base = base if base.endswith("/") else base + "/"
                for emu in a.emus.split(","):
                    kml, buttons, enter, clear = CASES[emu]
                    for cname, rate, load in conds:
                        ctx = b.new_context(viewport={"width": 1280, "height": 1100})
                        page = open_page(ctx, base + f"?emu={emu}&sessions=off")
                        running(page)
                        prepare(page, emu, kml)
                        cdp = ctx.new_cdp_session(page) if bname == "chromium" else None
                        if cdp:
                            cdp.send("Emulation.setCPUThrottlingRate", {"rate": rate})
                        if load > 0:
                            page.evaluate(LOAD_JS, load)
                        elif load < 0:
                            page.evaluate(WORKERS_JS, int(-load))
                        row = {"browser": bname, "build": label, "emu": emu, "condition": cname, "rounds": [], "lost": 0, "reordered": 0}
                        row["errors"] = 0
                        for i in range(a.rounds):
                            try:
                                want, got, norm, how, settled = one_round(page, emu, kml, buttons, enter, clear, rnd, a.digits)
                            except Exception as e:                  # e.g. a page too starved to answer
                                row["errors"] += 1
                                row["rounds"].append({"verdict": "error", "error": repr(e)[:200]})
                                continue
                            verdict = "ok" if norm == want else ("reordered" if sorted(norm) == sorted(want) else "lost/other")
                            if verdict == "reordered":
                                row["reordered"] += 1
                            elif verdict != "ok":
                                row["lost"] += 1
                            row["rounds"].append({"typed": want, "how": how, "got": got, "verdict": verdict,
                                                  "clear_settled_s": settled})
                        if load > 0:
                            page.evaluate("window.__loadStop = true")
                        elif load < 0:
                            page.evaluate("window.__hogs.forEach((w) => w.terminate())")
                        if cdp:
                            cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})
                        row["hold_stats"] = page.evaluate("Module._emuKeyHoldStat ? [0,1,2,3].map((i) => Module._emuKeyHoldStat(i)) : null")
                        row["clear_unsettled"] = sum(1 for r in row["rounds"] if r.get("verdict") != "error"
                                                     and r.get("clear_settled_s") is None)
                        row["ok"] = row["lost"] == 0 and row["reordered"] == 0 and row["errors"] == 0 and not page.errors
                        rows.append(row)
                        bad = [r for r in row["rounds"] if r["verdict"] != "ok"]
                        print(f"[{bname} {label} {emu} {cname}] {'PASS' if row['ok'] else 'FAIL'} lost={row['lost']} "
                              f"reordered={row['reordered']} errors={row['errors']} clear_unsettled={row['clear_unsettled']} "
                              f"holds={row['hold_stats']} {bad[:3]}", file=sys.stderr, flush=True)
                        ctx.close()
            b.close()
    report = {"rows": rows, "ok": all(r["ok"] for r in rows)}
    print(json.dumps(report, indent=1))
    if a.out:
        a.out.write_text(json.dumps(report, indent=1))
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
