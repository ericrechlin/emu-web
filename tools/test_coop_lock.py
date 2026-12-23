#!/usr/bin/env python3
"""Regression test for the single-thread (cooperative) build's lock hang
(fixed in shim/emscripten/coop.c). GPL-2.0-or-later.

    python3 tools/test_coop_lock.py --base http://LAN_IP:PORT/ [--emus emu28,emu42,emu71]
        [--rounds 6] [--timeout 240] [--out FILE]

Before the fix, pressing a key while the emulated CPU was busy at Authentic
speed froze the page: the page's thread waited for csSlowLock, which the CPU
thread only ever gave up the processor while holding. Holding ON keeps the
CPU busy, so each round here holds ON (right-click) and presses keys on the
keyboard and with the mouse, on the single-thread build (&build=coop) at
Authentic speed, then checks the page still answers and the emulator still
runs. The lock is in the shared shim, so the default is one emulator, the
HP-28C, whose running program keeps the CPU busy in every round; --emus adds
emu42 and emu71.

A hang must fail, not hang the runner: each emulator runs in its own
process with a time limit, and inside it a watchdog that sees no progress
for 15 s pauses the page through the DevTools protocol (the debugger was
enabled before the test began, so the pause reaches even a page that is
stuck in WebAssembly), prints the frozen stack mapped through the build's
source map, and exits. Exit status 0 only if every emulator passed.

    python3 tools/test_coop_lock.py --base ... --stress [--seconds 60]

--stress checks the mutex hand-off for fairness and deadlock instead: per
emulator, at Authentic and at Maximum speed, with sound on, the calculator
runs a loop that beeps (the audio path) while its timers tick, and keys and
mouse clicks arrive every 60-150 ms for the whole time (ON held now and
then). It fails on a hang (watchdog, as above), on the CPU standing still
while it should run, or if the calculator does not answer afterwards.
"""
import argparse
import bisect
import json
import os
import socket
import subprocess
import sys

import topbar_controls
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# emulator: (KML, ON button, a digit button, another key to click)
CASES = {
    "emu42": ("real42s-xxxl.kml", 71, 42, 43),   # HP 42S: ON/EXIT, 7, 8
    "emu28": ("real28c-xl.kml", 71, 62, 63),     # HP 28C: ON, 1, 2
    "emu71": ("real71b-xl.kml", 401, 311, 301),  # HP-71B: ON (ATTN), 1, a letter
}
def _busy_typed(text):
    def run(page, kml):
        from test_emu71 import key_name
        page.locator("#screen").focus()
        for ch in text:
            page.keyboard.press({"@": "Shift+Digit2"}.get(ch) or key_name(ch), delay=70)
            time.sleep(0.12)
        page.keyboard.press("Enter", delay=70)
    return run


# emulator: start a long-running loop (none for Emu42: ON held keeps it busy)
BUSY = {
    "emu28": _busy_typed("1 99999 START NEXT"),
    "emu71": _busy_typed("FOR I=1 TO 99999 @ NEXT I"),
}
B64 = {c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")}


def source_map(path):
    def vlq(seg):
        out, val, shift = [], 0, 0
        for ch in seg:
            d = B64[ch]
            val += (d & 31) << shift
            if d & 32:
                shift += 5
            else:
                out.append(-(val >> 1) if val & 1 else val >> 1)
                val = shift = 0
        return out
    sm = json.load(open(path))
    cols, ent = [], []
    col = src = line = 0
    for seg in sm["mappings"].split(","):
        if not seg:
            continue
        v = vlq(seg)
        col += v[0]
        if len(v) >= 4:
            src += v[1]
            line += v[2]
        cols.append(col)
        ent.append((src, line))

    def where(off):
        i = bisect.bisect_right(cols, off) - 1
        if i < 0:
            return "?"
        s, ln = ent[i]
        return f"{sm['sources'][s].split('/')[-1]}:{ln + 1}"
    return where


# Loops that beep (the audio path) while the timers tick.
BEEPING = {
    "emu28": "1 9999 START 440 .05 BEEP NEXT",
    "emu71": "FOR I=1 TO 9999 @ BEEP 440,.05 @ NEXT I",
}


def _type(page, text):
    from test_emu71 import key_name
    page.locator("#screen").focus()
    for ch in text:
        page.keyboard.press({"@": "Shift+Digit2"}.get(ch) or key_name(ch), delay=70)
        time.sleep(0.12)
    page.keyboard.press("Enter", delay=70)


def stress_child(base, emu, seconds):
    sys.path.insert(0, str(ROOT / "tools"))
    from browser_helpers import CHROME, open_page, running, lcd_hash, click_key, keys
    from playwright.sync_api import sync_playwright
    import random
    kml, on, digit, key = CASES[emu]
    rnd = random.Random(7)
    out = {"emu": emu, "ok": False, "speeds": {}}
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME)
        ctx = b.new_context(viewport={"width": 1280, "height": 1100})
        page = open_page(ctx, base + f"?emu={emu}&sessions=off&build=coop")
        running(page)
        beat = [time.time()]

        def watchdog():
            while time.time() - beat[0] < 20:
                time.sleep(1)
            out["hung"] = True
            print(json.dumps(out), flush=True)
            os._exit(3)
        threading.Thread(target=watchdog, daemon=True).start()
        if page.evaluate("Module._emuSoundAvailable ? Module._emuSoundAvailable() : 1") and \
                not page.is_checked("#b-sound"):
            topbar_controls.check_box(page, "#b-sound")
        for speed in ("1", "0"):                                   # Authentic, Maximum
            beat[0] = time.time() + 60
            topbar_controls.select(page, "#speed", speed)
            page.evaluate("(k) => selectKml(k, { fresh: true })", kml)
            running(page)
            time.sleep(3)
            if emu in BEEPING:
                _type(page, BEEPING[emu])
            beat[0] = time.time()
            row = {"events": 0, "stalls": 0}
            t_end = time.time() + seconds
            last = page.evaluate("Module._emuCycles()")
            while time.time() < t_end:
                r = rnd.random()
                if r < 0.15:
                    click_key(page, kml, on, button="right")       # ON held until the next click
                elif r < 0.55:
                    keys(page, [rnd.choice(["Digit1", "Digit2", "Digit3", "Digit7", "Digit8"])], 0.0)
                else:
                    click_key(page, kml, rnd.choice([digit, key]))
                row["events"] += 1
                time.sleep(rnd.uniform(0.06, 0.15))
                if row["events"] % 10 == 0:
                    now = page.evaluate("[Module._emuCycles(), Module._emuIsAsleep(), Module._getState()]")
                    if now[2] != 0 or (now[0] == last and now[1] != 1):
                        row["stalls"] += 1
                    last = now[0]
                    beat[0] = time.time()
            click_key(page, kml, key)                              # release anything held
            keys(page, ["Escape", "Escape"], 0.4)                  # stop the loop
            time.sleep(1.5)
            h0 = lcd_hash(page)
            keys(page, ["Digit4", "Digit5"], 0.3)
            time.sleep(1.0)
            row["answers_after"] = lcd_hash(page) != h0
            row["ok"] = row["stalls"] == 0 and row["answers_after"]
            out["speeds"]["authentic" if speed == "1" else "maximum"] = row
            beat[0] = time.time()
        beat[0] = time.time() + 3600
        out["no_page_errors"] = not page.errors
        out["ok"] = all(r["ok"] for r in out["speeds"].values()) and out["no_page_errors"]
        print(json.dumps(out), flush=True)
        b.close()
    os._exit(0)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def child(base, emu, rounds):
    sys.path.insert(0, str(ROOT / "tools"))
    from browser_helpers import CHROME, open_page, running, lcd_hash, click_key, keys
    from playwright.sync_api import sync_playwright
    import websocket
    kml, on, digit, key = CASES[emu]
    port = free_port()
    result = {"emu": emu, "kml": kml, "rounds": 0, "ok": False}
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=[f"--remote-debugging-port={port}"])
        ctx = b.new_context(viewport={"width": 1280, "height": 1100})
        page = open_page(ctx, base + f"?emu={emu}&sessions=off&build=coop")
        running(page)
        page.evaluate("(k) => selectKml(k, { fresh: true })", kml)
        running(page)
        time.sleep(3)
        result["build"] = page.evaluate("COOP ? 'coop' : 'threads'")
        result["authentic"] = page.evaluate("Module._emuGetSpeed()") == 1
        targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
        tg = next(t for t in targets if t["type"] == "page" and t["url"] == page.url)
        ws = websocket.create_connection(tg["webSocketDebuggerUrl"], timeout=60)
        ws.send(json.dumps({"id": 1, "method": "Debugger.enable", "params": {}}))
        scripts = {}
        while True:
            m = json.loads(ws.recv())
            if m.get("method") == "Debugger.scriptParsed":
                scripts[m["params"]["scriptId"]] = m["params"].get("url", "")
            if m.get("id") == 1:
                break
        beat = [time.time()]

        def watchdog():
            while time.time() - beat[0] < 15:
                time.sleep(1)
            ws.send(json.dumps({"id": 2, "method": "Debugger.pause", "params": {}}))
            frames = None
            deadline = time.time() + 20
            while frames is None and time.time() < deadline:
                m = json.loads(ws.recv())
                if m.get("method") == "Debugger.scriptParsed":
                    scripts[m["params"]["scriptId"]] = m["params"].get("url", "")
                if m.get("method") == "Debugger.paused":
                    frames = m["params"]["callFrames"]
            where = source_map(ROOT / f"build/{emu}/{emu}-coop.wasm.map")
            stack = []
            for f in frames or []:
                url = scripts.get(f["location"]["scriptId"], "")
                loc = f["location"]
                stack.append(f"{f.get('functionName') or '?'} " + (where(loc.get("columnNumber", 0)) if url.endswith(".wasm")
                                                                  else f"{url.split('/')[-1]}:{loc.get('lineNumber', 0) + 1}"))
            result.update(hung=True, stack=stack[:30])
            print(json.dumps(result), flush=True)
            os._exit(3)
        threading.Thread(target=watchdog, daemon=True).start()

        digits = ["Digit1", "Digit2", "Digit3", "Digit4", "Digit5"]
        for i in range(rounds):
            beat[0] = time.time()
            # Keep the CPU busy: hold ON (Pioneer models run while ON is down)
            # or, every other round, a digit (the ROM scans it for repeat).
            click_key(page, kml, on if i % 2 == 0 else digit, button="right")
            keys(page, [digits[i % 5], digits[(i + 2) % 5]], 0.15)  # keyboard keys meanwhile
            click_key(page, kml, key)                             # a mouse key; the click releases all
            if i % 2:
                keys(page, ["Escape"], 0.2)                       # clear the repeated digits
            time.sleep(0.3)
            c0 = page.evaluate("Module._emuCycles()")
            time.sleep(0.6)
            alive = page.evaluate("[Module._getState(), Module._emuCycles(), Module._emuIsAsleep()]")
            result["rounds"] = i + 1
            if alive[0] != 0 or (alive[1] == c0 and alive[2] != 1):
                result["stuck"] = {"round": i, "state": alive[0], "cycles_moved": alive[1] != c0, "asleep": alive[2]}
                break
        # Phase 2: a program keeps the CPU busy (not asleep) at Authentic
        # speed for minutes, the condition the hang needs; on these models ON
        # alone doesn't keep it busy. Keys are pressed while it runs.
        if "stuck" not in result and emu in BUSY:
            beat[0] = time.time() + 45                            # typing the loop takes a while
            BUSY[emu](page, kml)
            beat[0] = time.time()
            time.sleep(2)
            s0 = page.evaluate("[Module._emuCycles(), Module._emuIsAsleep()]")
            time.sleep(1)
            s1 = page.evaluate("[Module._emuCycles(), Module._emuIsAsleep()]")
            result["busy_seen"] = s1[0] - s0[0] > 100000 and s1[1] == 0
            for i in range(rounds):
                beat[0] = time.time()
                keys(page, [digits[i % 5]], 0.15)
                click_key(page, kml, key)
                c0 = page.evaluate("Module._emuCycles()")
                time.sleep(0.5)
                alive = page.evaluate("[Module._getState(), Module._emuCycles()]")
                result["busy_rounds"] = i + 1
                if alive[0] != 0 or alive[1] == c0:
                    result["stuck"] = {"phase": "busy", "round": i, "state": alive[0]}
                    break
            beat[0] = time.time()
            keys(page, ["Escape", "Escape"], 0.4)                 # ON / ATTN stops the program
        beat[0] = time.time() + 3600
        result["no_page_errors"] = not page.errors
        result["ok"] = (result["rounds"] == rounds and "stuck" not in result and result["no_page_errors"]
                        and result["build"] == "coop" and result["authentic"]
                        and (emu not in BUSY or (result.get("busy_seen") and result.get("busy_rounds") == rounds)))
        print(json.dumps(result), flush=True)
        b.close()
    os._exit(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--emus", default="emu28")
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--child")
    ap.add_argument("--stress", action="store_true")
    ap.add_argument("--seconds", type=int, default=60)
    a = ap.parse_args()
    base = a.base if a.base.endswith("/") else a.base + "/"
    if a.child:
        if a.stress:
            stress_child(base, a.child, a.seconds)
        else:
            child(base, a.child, a.rounds)
        return
    rows = []
    for emu in a.emus.split(","):
        t0 = time.time()
        try:
            cmd = [sys.executable, __file__, "--base", base, "--child", emu, "--rounds", str(a.rounds),
                   "--seconds", str(a.seconds)] + (["--stress"] if a.stress else [])
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=a.timeout + (4 * a.seconds if a.stress else 0))
            lines = [ln for ln in r.stdout.splitlines() if ln.startswith("{")]
            row = json.loads(lines[-1]) if lines else {"emu": emu, "ok": False, "error": r.stderr[-400:]}
        except subprocess.TimeoutExpired:
            row = {"emu": emu, "ok": False, "error": f"no result within {a.timeout} s"}
        row["seconds"] = round(time.time() - t0, 1)
        rows.append(row)
        print(f"[{emu}] {'PASS' if row['ok'] else 'FAIL'} {json.dumps(row)[:600]}", file=sys.stderr, flush=True)
    report = {"base": base, "rows": rows, "ok": all(r["ok"] for r in rows)}
    print(json.dumps(report, indent=1))
    if a.out:
        a.out.write_text(json.dumps(report, indent=1))
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
