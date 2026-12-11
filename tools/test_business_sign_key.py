#!/usr/bin/env python3
"""Verify the physical keyboard sign key on bundled HP-17B/II and HP-19BII skins."""

import argparse
import time

from playwright.sync_api import sync_playwright

from browser_helpers import CHROME, click_key, lcd_hash, open_page, running

SKINS = {
    "17BII": ("real17bii-adaptive.kml",),
    "19BII": ("real19bii-adaptive.kml",),
}


def press(page, key):
    page.keyboard.press(key, delay=150)
    page.wait_for_timeout(350)


def settle(page, done, seconds=5):
    """The display once done(hash) holds, or as it is after the timeout (a loaded machine is slow)."""
    deadline = time.time() + seconds
    while True:
        value = lcd_hash(page)
        if done(value) or time.time() > deadline:
            return value
        page.wait_for_timeout(100)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8421")
    args = parser.parse_args()
    failures = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME)
        for model, skins in SKINS.items():
            for skin in skins:
                with browser.new_context() as context:
                    page = open_page(context, f"{args.base.rstrip('/')}/?emu=emu42&sessions=off")
                    assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", skin), skin
                    assert page.input_value("#skin") == skin, page.input_value("#skin")
                    running(page)
                    page.wait_for_function("kmiScancodes?.has(49)")
                    page.wait_for_timeout(850)
                    page.locator("#screen").focus()
                    press(page, "F1")       # accept the cold-start language prompt
                    click_key(page, skin, 26)  # EXIT
                    click_key(page, skin, 11)  # FIN
                    click_key(page, skin, 11)  # TVM
                    page.locator("#screen").focus()
                    for digit in "123":
                        press(page, digit)
                    positive = lcd_hash(page)
                    click_key(page, skin, 32)
                    negative = settle(page, lambda h: h != positive)
                    press(page, "\\")
                    restored = settle(page, lambda h: h == positive)
                    passed = positive != negative and positive == restored and not page.errors
                    print(f"{'PASS' if passed else 'FAIL'} {model} {skin}", flush=True)
                    if not passed:
                        failures.append((skin, positive != negative, positive == restored, page.errors))
        browser.close()
    assert not failures, f"Backslash did not act like button 32: {failures}"


if __name__ == "__main__":
    main()
