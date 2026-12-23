#!/usr/bin/env python3
"""Turning Compact on or off keeps the calculator's orientation, whatever orientation the other face was
last left in. The HP 48G and 48SX, and a Pioneer, the 42S."""

import argparse

from playwright.sync_api import sync_playwright

from browser_helpers import CHROME, open_page, running

CASES = [("emu48", "real48g-adaptive.kml"), ("emu48", "real48sx-adaptive.kml"), ("emu42", "real42s-adaptive.kml")]
SHAPE = "canvas.width > canvas.height ? 'landscape' : 'portrait'"
OTHER = {"portrait": "landscape", "landscape": "portrait"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", default="http://127.0.0.1:8421/")
    args = parser.parse_args()
    failures = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME)
        for emu, skin in CASES:
            with browser.new_context(viewport={"width": 1400, "height": 900}) as context:
                page = open_page(context, f"{args.base.rstrip('/')}/?emu={emu}&sessions=off")
                assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", skin), skin
                running(page)
                page.wait_for_timeout(1500)

                def shape():
                    page.wait_for_timeout(2000)
                    return page.evaluate(SHAPE)

                def rotate():
                    page.evaluate("document.getElementById('b-rotate').click()")
                    return shape()

                def compact(want):
                    page.evaluate("document.getElementById('compact-mode').click()")
                    page.wait_for_function("(want) => currentModel.kml.includes('compact') === want", arg=want)
                    return shape()

                start = shape()
                compact(True)
                assert rotate() == OTHER[start], f"{skin}: the compact face does not rotate"
                # the full face is still as it started: going there and back must keep each orientation
                seen = [("full after rotating compact", compact(False), OTHER[start])]
                seen.append(("compact again", compact(True), OTHER[start]))
                seen.append(("compact turned back", rotate(), start))
                seen.append(("full again", compact(False), start))
                seen.append(("full turned", rotate(), OTHER[start]))
                seen.append(("compact after the full face was turned", compact(True), OTHER[start]))
                bad = [f"{what}: {got}, not {want}" for what, got, want in seen if got != want]
                ok = not bad and not page.errors
                print(f"{'PASS' if ok else 'FAIL'} {skin} {bad or page.errors or ''}", flush=True)
                if not ok:
                    failures.append(skin)
        browser.close()
    assert not failures, f"compact changed the orientation: {failures}"


if __name__ == "__main__":
    main()
