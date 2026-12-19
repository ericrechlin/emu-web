#!/usr/bin/env python3
"""At Authentic speed the calculator never runs unthrottled.

The core switches its throttle off while the beeper's sound falls behind, and
once, at start, could leave it off for good: the HP-28C then ran hundreds of
times too fast, in about one start out of eight in Firefox. Starts the model
many times and, with a key held, measures the CPU cycles per second.

    python3 tools/test_speed_throttle.py http://127.0.0.1:8000/
"""
import argparse
import sys
import time

from playwright.sync_api import sync_playwright

# The HP-28C runs some 640,000 cycles a second; unthrottled, hundreds of millions.
MOST = 5_000_000
COUNT = "() => [Mod._emuCycles(), performance.now()]"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--starts", type=int, default=32)
    args = parser.parse_args()
    fast = []
    with sync_playwright() as playwright:
        browser = playwright.firefox.launch()
        for start in range(args.starts):
            context = browser.new_context()
            page = context.new_page()
            page.goto(f"{args.base}?sessions=off#28c")
            page.wait_for_function("window.__emuwebReady === true", timeout=120_000)
            time.sleep(1.5)
            page.click("#screen", position={"x": 3, "y": 3})
            page.keyboard.down("5")
            time.sleep(1)
            first = page.evaluate(COUNT)
            time.sleep(1)
            last = page.evaluate(COUNT)
            page.keyboard.up("5")
            rate = 1000 * (last[0] - first[0]) / (last[1] - first[1])
            if rate > MOST:
                fast.append(start)
            print(f"{'FAIL' if rate > MOST else 'ok  '} start {start}: {rate:,.0f} cycles a second", flush=True)
            context.close()
        browser.close()
    print(f"{args.starts} starts, {len(fast)} failures")
    return int(bool(fast))


if __name__ == "__main__":
    sys.exit(main())
