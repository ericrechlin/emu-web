#!/usr/bin/env python3
"""Check the register panel against calculator operations. GPL-2.0-or-later."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import open_page, running


def keys(page, *sequence):
    for code in sequence:
        page.evaluate("code => pressKeys([code])", code)
        page.wait_for_timeout(100)
    page.wait_for_timeout(800)


def check(browser, args, model, free, allocated):
    good = True
    with browser.new_context(viewport={"width": 1400, "height": 1260}) as context:
        page = open_page(context, f"{args.base.rstrip('/')}/?emu=emu42&sessions=off")
        assert page.evaluate("kml => selectKml(kml, { fresh: true })", f"real{model}-adaptive.kml")
        running(page)
        page.wait_for_timeout(1500)
        keys(page, 27)  # clear the power-up message
        page.evaluate("__emuwebPane.show('stackfiles')")
        page.locator("#sr-list li").first.wait_for(state="visible")
        shift = 232 if model == "32sii" else 9

        def picture(stage):
            if args.pictures:
                args.pictures.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=args.pictures / f"{model}-{stage}.png")

        def read(stage, memory, summed=False, variables=False):
            nonlocal good
            page.wait_for_timeout(600)
            rows = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('#sr-list li')]
                .map(r => [r.children[0].textContent.slice(0,-1), r.children[1].textContent]))""")
            picture(stage)
            empty = "0"        # these cores do not tell a sum without storage from a zero
            want = {"n": "1", "Sum x": "7"} if summed else {
                key: empty for key in ("n", "Sum x", "Sum y", "Sum x^2", "Sum y^2", "Sum xy")}
            if summed:
                zero = empty if model == "32sii" else "0"
                want.update({"Sum x^2": "49", "Sum xy": zero, "Sum y": zero, "Sum y^2": zero})
            assert "MEM" not in rows, rows
            if variables:
                want.update(dict.fromkeys("ABCDEFGHIJKLMNOPQRSTUVWXYZi", "1"))
            wrong = {key: (rows.get(key), value) for key, value in want.items() if rows.get(key) != value}
            good &= not wrong
            print("FAIL" if wrong else "PASS", model, stage, "n", rows.get("n"), "Sum x", rows.get("Sum x"),
                  "MEM", rows.get("MEM"), wrong or "", flush=True)

        read("empty", free)
        keys(page, 55, 70)  # 7, Sigma+
        read("sample", allocated, summed=True)
        keys(page, shift, 8, 117)  # CLEAR, statistics on the sixth menu key
        read("cleared", free)
        if model == "32s" and args.full:
            for letter in [*range(65, 91), 190]:
                keys(page, 49, 71, letter)  # 1 STO A ... Z and i
            read("variables", 174, variables=True)
            keys(page, shift, 32)
            for _ in range(4):
                keys(page, *([69] * 24))
            picture("program")
            keys(page, shift, 32)
            read("loaded", 30, variables=True)
            keys(page, 50, 13, 51, 70)  # 2 ENTER 3 Sigma+ needs 48 bytes
            read("full", 30, variables=True)
        assert not page.errors, page.errors
    return good


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", choices=["chromium", "firefox"], default="chromium")
    parser.add_argument("--pictures", type=Path)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    good = True
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for row in (("32s", 390, 342), ("32sii", 384, 360), ("22s", None, None)):
            good &= check(browser, args, *row)
    return int(not good)


if __name__ == "__main__":
    raise SystemExit(main())
