#!/usr/bin/env python3
"""The page is hidden or closed just while an opened state waits for its faceplate: both calculators are right afterwards.
GPL-2.0-or-later.

    python3 tools/test_hidden_while_opening.py http://127.0.0.1:8000/ [--browser firefox]
"""
import argparse
import struct
import sys

from playwright.sync_api import sync_playwright

from test_two_tabs import SETTLED, Tabs, hide, show, start, value

SAVED = "Mod.FS.analyzePath(sessionPath('48SX')).exists ? [...Mod.FS.readFile(sessionPath('48SX'))] : null"


def rotated(state, kml):
    """The state as Emu48+ for Windows saves it with a rotated faceplate: only the KML's name is another."""
    length = struct.unpack_from("<I", state, 16)[0]
    assert state[:14] == b"Emu48 Document" and state[20:20 + length].endswith(b".kml"), "VOID: another kind of state"
    return state[:16] + struct.pack("<I", len(kml)) + kml.encode() + state[20 + length:]


def case(tabs, way, state, face):
    held = []
    page = tabs.open("48sx")
    start(page, "111", "48sx")
    hide(page)
    show(page)
    page.route(lambda url: url.split("?")[0].endswith("/" + face), lambda route: held.append(route))
    page.locator("#f-state").set_input_files(dict(name="rotated.e48", mimeType="application/octet-stream", buffer=state))
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(100)
    assert held, "VOID: the second faceplate was not asked for"
    assert page.evaluate("C.docAvail() && runningSkin()?.modelId") == "48GX", "VOID: the opened calculator does not run yet"
    page.evaluate(SETTLED)
    before = page.evaluate(SAVED)
    assert before, "VOID: the calculator before is not saved"
    if way == "hidden":
        hide(page)
        show(page)
        for route in held:
            route.continue_()
        page.wait_for_function("name => $('status').textContent === `opened ${name}`", arg="rotated.e48", timeout=30000)
        page.close()
    else:
        with page.expect_event("close"):
            page.close(run_before_unload=True)
    page = tabs.open("48gx")
    opened, after = value(page), page.evaluate(SAVED)
    page.close()
    page = tabs.open("48sx")
    old = value(page)
    tabs.ctx.close()
    assert after == before, "the calculator before was written over"
    assert (old, opened) == ("111", "222"), f"before: {old!r}, opened: {opened!r}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = parser.parse_args()
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        other = Tabs(browser, args.base.rstrip("/") + "/")
        page = other.open("48gx")
        start(page, "222", "48gx")
        hide(page)
        state = bytes(page.evaluate("[...Mod.FS.readFile(sessionPath(currentModel.modelId))]"))
        face = page.evaluate("(({ kml, defaultKml }) => ({ kml, defaultKml }))(catalog.find(e => e.modelId === currentModel.modelId && e.defaultKml))")
        other.ctx.close()

        failed = 0
        for way in ("hidden", "closed"):
            try:
                case(Tabs(browser, args.base.rstrip("/") + "/"), way, rotated(state, face["kml"]), face["defaultKml"])
                print(f"PASS {way} while a state opens, {args.browser}", flush=True)
            except Exception as error:
                failed += 1
                print(f"FAIL {way} while a state opens, {args.browser}: {str(error).splitlines()[0][:300]}", flush=True)
    return failed


if __name__ == "__main__":
    sys.exit(main())
