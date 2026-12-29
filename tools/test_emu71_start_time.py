#!/usr/bin/env python3
"""A new HP-71B starts in time on a busy computer.
GPL-2.0-or-later.

    python3 tools/test_emu71_start_time.py http://127.0.0.1:8000/

At its start the ROM measures the speed of its CPU: it waits for one certain value
of the timer, which lasts 2 ms and only returns after half a second. If the timer
jumps over it, the calculator is still busy when the user begins to type. New
calculators are made while workers of the page keep every processor busy, and the
time until each one rests at its first prompt is taken. A busy computer can make a
single one slow, so half of them must be in time. The measured speed at 2F977 must
be the right one each time.
"""
import argparse
import json

from playwright.sync_api import sync_playwright

from test_keys_after_pause import READY

LIMIT = 4000                    # ms for half of the calculators; without lost values it takes 1 to 2 s
SPEED = "00890"                 # as test_emu71_beep.py expects it
BUSY = """() => {
    const url = URL.createObjectURL(new Blob(["for (;;);"], { type: "text/javascript" }));
    window.busy = Array.from({ length: 2 * navigator.hardwareConcurrency }, () => new Worker(url));
}"""
START = """async limit => {
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    const pc = () => new Uint32Array(Mod.HEAPU8.buffer, Mod._emuDbgRegs(), 1)[0];
    if (C.fileNew(currentModel.coreKml || currentModel.kml, currentModel.folder || "") !== 1) return null;
    const start = performance.now();
    let rest = null, last = start, gap = 0;
    while (rest === null && performance.now() - start < limit) {
        await wait(3);
        const now = performance.now();
        gap = Math.max(gap, now - last);
        last = now;
        if (Mod._emuIsAsleep() && pc() === 0x6ed) rest = Math.round(now - start);
    }
    return { rest, gap: Math.round(gap), speed: Mod.UTF8ToString(Mod._emuMemRead(0x2f977, 5)) };
}"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", help="address of the site")
    parser.add_argument("--build", choices=("coop", "threads"), action="append")
    parser.add_argument("--tries", type=int, default=30)
    args = parser.parse_args()
    failures = 0
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        for build in args.build or ("threads", "coop"):
            page = browser.new_page()
            page.goto(f"{args.base.rstrip('/')}/?build={build}&sessions=off#71b")
            page.wait_for_function(READY, timeout=120_000)
            assert page.evaluate("() => globalThis.__emuwebBuild.coop") == (build == "coop")
            page.wait_for_timeout(1500)
            page.evaluate(BUSY)
            page.wait_for_timeout(500)
            rounds = [page.evaluate(START, 15000) for _ in range(args.tries)]
            times = sorted(15000 if r["rest"] is None else r["rest"] for r in rounds)
            half = times[len(times) // 2]
            wrong = [r for r in rounds if r["rest"] is not None and r["speed"] != SPEED]
            bad = half > LIMIT or bool(wrong)
            print(f"{'FAIL' if bad else 'PASS'} {build}: {len(rounds)} new calculators, half of them rest within {half} ms, "
                  f"all {times} ms (15000: not yet); wrong speed {json.dumps(wrong)}", flush=True)
            failures += bad
            page.close()
    print(f"{failures} failures")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
