#!/usr/bin/env python3
"""Fast typing gives what slow typing gives (keys are never swapped, repeated or lost).
GPL-2.0-or-later.

    python3 tools/test_typing_order.py http://127.0.0.1:8000/ [--browser chromium|firefox] [--repeats 10]
    python3 tools/test_typing_order.py --lite out/lite/emu-web-HP-17BII.html [...]

Cases (a calculator and a text): HP 17BII "TO" and "ABCDEFGHI" (one letter is two menu keys, T = F5 F3, O = F4 F2:
typed fast the second key of one letter and the first of the next could swap), HP 38G ";" typed twice and
repeated, HP 48GX "1234567890". For each case the page is started fresh and the text is typed slowly (one key
every 0.7 s) twice: the two screens must agree. Then it is typed fast, 10, 20 and 40 characters a second (the
slowest of the speeds with --speeds), on a fresh start each time, and once the calculator is idle again its screen
must equal the slow one. A wrong screen is saved as a picture next to the failure message.
Hosted: the page is chosen with selectKml; Lite: the page of the one model is opened as it is.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import topbar_controls                                                  # noqa: E402
from browser_helpers import CHROME, open_page, running                  # noqa: E402
from playwright.sync_api import sync_playwright                         # noqa: E402

# name, family, kml for the hosted page, model of the Lite page, texts
CASES = [
    ("17BII", "emu42", "real17bii-adaptive.kml", "17BII", ["TO", "ABCDEFGHI", "HELLO"], ["F2", "F5", "F4"]),   # English, SOLVE, NEW: an equation name is typed
    ("38G", "emu48", "real38g-adaptive.kml", "38G", [";;", ";;;;;;"], []),
    ("48GX", "emu48", "real48gx-adaptive.kml", "48GX", ["1234567890", "9182736455"], ["F6", "Escape"]),   # NO to "Try To Recover Memory?", which ignores digits
]
KEY = {";": "Semicolon", "0": "Digit0"}


def key_name(ch):
    if ch in KEY:
        return KEY[ch]
    if ch.isdigit():
        return "Digit" + ch
    if ch.isalpha():
        return "Key" + ch.upper()
    return ch


def idle(page, hold=1.0, limit=40):
    t0, since = time.time(), None
    while time.time() - t0 < limit:
        if page.evaluate("() => Mod._emuIsAsleep()") == 1:
            since = since or time.time()
            if time.time() - since >= hold:
                return True
        else:
            since = None
        time.sleep(0.05)
    return False


def screen(page, samples=14):
    """The pictures the canvas shows over about two seconds, as a set of checksums: a blinking cursor gives two of
    them, the same for the same text. LCD, annunciators and keys are all in it. A picture seen once is a frame in
    between (a loaded computer draws one now and then) and is left out."""
    seen = {}
    for _ in range(samples):
        h = page.evaluate("""() => { const c = document.getElementById('screen');
            const d = c.getContext('2d', {willReadFrequently: true}).getImageData(0, 0, c.width, c.height).data;
            let s = 0; for (let i = 0; i < d.length; i += 4) s = (s * 33 + d[i] + 3 * d[i + 1] + 7 * d[i + 2]) >>> 0; return s; }""")
        seen[h] = seen.get(h, 0) + 1
        time.sleep(0.15)
    return frozenset(h for h, n in seen.items() if n >= 2) or frozenset(seen)


def start(page, args, kml, mode="authentic", setup=()):
    if args.lite:
        # A Lite page forbids eval: only functions are given to the page. It has one speed, the authentic one.
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("() => globalThis.__emuwebReady === true", timeout=120000)
        page.wait_for_function("() => globalThis.__emuwebReady && C.docAvail() && !!kmiScancodes && Mod._emuIsAsleep() === 1", timeout=60000)
    else:
        page.evaluate("(k) => selectKml(k, { fresh: true })", kml)
        running(page)
        topbar_controls.select(page, "#speed", "1" if mode == "authentic" else "0")
    time.sleep(2.5)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=60)       # ON/ATTN: out of a memory-lost prompt
    time.sleep(1)
    for k in setup:
        page.keyboard.press(k, delay=60)
        time.sleep(1.2)
    idle(page)


def type_text(page, text, per_second):
    gap = 1.0 / per_second if per_second else 0.7
    for ch in text:
        page.keyboard.press(key_name(ch), delay=min(30, gap * 500))
        time.sleep(max(0.0, gap - min(30, gap * 500) / 1000))


def run_case(b, args, name, family, kml, text, rounds, speeds, shots, mode, setup):
    # The 38G and 48GX blink their entry cursor and are never asleep for long, on the 48GX at authentic speed
    # hardly 0.3 s. Looking too early can only make the test fail, never pass.
    hold = 0.15 if name in ("38G", "48GX") else 1.0
    ctx = b.new_context(viewport={"width": 1280, "height": 1100})
    errors = []
    try:
        if args.lite:
            page = ctx.new_page()
            page.goto(args.page, wait_until="domcontentloaded")
            page.wait_for_function("() => globalThis.__emuwebReady === true", timeout=120000)
        else:
            page = open_page(ctx, args.page + f"?emu={family}&sessions=off")
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        refs = []
        for _ in range(2):
            start(page, args, kml, mode, setup)
            untyped = screen(page)
            type_text(page, text, 0)
            idle(page, hold)
            refs.append(screen(page, 40))
        reference = refs[0] | refs[1]          # a blinking cursor shows one or two of its pictures in any two seconds
        if not (refs[0] & refs[1]):
            return [f"{name} {text!r} ({mode}): slow typing does not agree with itself"], 0
        if untyped & reference:
            return [f"{name} {text!r} ({mode}): the calculator shows the same as before typing"], 0
        fails, runs = [], 0
        for speed in speeds:
            for r in range(rounds):
                start(page, args, kml, mode, setup)
                type_text(page, text, speed)
                if not idle(page, hold):
                    fails.append(f"{name} {text!r} at {speed}/s: the calculator did not settle"); continue
                runs += 1
                # Every picture must be one that slow typing gives. A wrong text stays; a picture caught
                # while the page was still drawing does not: look again before calling it wrong.
                if not screen(page) <= reference and not screen(page) <= reference:
                    shot = shots / f"{name}-{text}-{mode}-{speed}-{r}-{args.browser}.png"
                    page.screenshot(path=str(shot))
                    fails.append(f"{name} {text!r} at {speed} characters a second ({mode}), repeat {r + 1}: not what slow typing gives ({shot.name})")
        if errors:
            fails.append(f"{name}: page errors {errors[:2]}")
        return fails, runs
    finally:
        ctx.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("page", nargs="?", help="the hosted page, e.g. http://127.0.0.1:8000/")
    ap.add_argument("--lite", help="a Lite page, one model (file path)")
    ap.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    ap.add_argument("--repeats", type=int, default=10)
    ap.add_argument("--speeds", default="10,20,40")
    ap.add_argument("--modes", default="authentic,maximum", help="Authentic Calculator Speed on, off")
    ap.add_argument("--only", help="one calculator name (17BII, 38G, 48GX)")
    ap.add_argument("--shots", default="typing-wrong")
    args = ap.parse_args()
    if bool(args.page) == bool(args.lite):
        ap.error("give a hosted page or --lite FILE")
    if args.lite:
        args.page = Path(args.lite).resolve().as_uri()
    speeds = [int(s) for s in args.speeds.split(",")]
    shots = Path(args.shots); shots.mkdir(exist_ok=True)
    total, bad = 0, []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME) if args.browser == "chromium" else p.firefox.launch()
        for name, family, kml, lite_model, texts, setup in CASES:
            if args.only and args.only != name:
                continue
            if args.lite and lite_model.lower() not in args.lite.lower().replace("-", ""):
                continue
            for text in texts:
              for mode in (["authentic"] if args.lite else args.modes.split(",")):
                fails, runs = run_case(b, args, name, family, kml, text, args.repeats, speeds, shots, mode, setup)
                total += runs; bad += fails
                print(("ok   " if not fails else "FAIL ") + f"{args.browser} {name} {text!r} {mode}: {runs} fast runs, {len(fails)} wrong", flush=True)
                for f in fails: print("   " + f)
        b.close()
    print(f"{total} fast runs, {len(bad)} failures")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
