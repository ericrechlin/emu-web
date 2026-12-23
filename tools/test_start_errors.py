#!/usr/bin/env python3
"""Start and reload one model of each family in Chromium and Firefox. Run under
tools/run_checks.py, the page-error guard fails this check on any uncaught error
or unhandled rejection (such as "Can't close an AudioContext twice" in
Firefox). GPL-2.0-or-later."""
import sys

from playwright.sync_api import sync_playwright

READY = "globalThis.__emuwebReady === true && C.docAvail()"


def main(base):
    with sync_playwright() as p:
        for name in ("chromium", "firefox"):
            browser = getattr(p, name).launch()
            for model in ("28C", "42S", "48GX", "71B"):
                context = browser.new_context()
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)[:200]))
                page.goto(f"{base}?model={model}")
                page.wait_for_function(READY, timeout=120000)
                page.wait_for_timeout(1500)
                page.reload()
                page.wait_for_function(READY, timeout=120000)
                page.wait_for_timeout(1500)
                assert not errors, f"{name} {model}: {errors}"
                print(f"PASS {name} {model}: start and reload without page errors", flush=True)
                context.close()
            browser.close()


if __name__ == "__main__":
    main(sys.argv[1])
