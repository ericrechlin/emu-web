#!/usr/bin/env python3
"""Check silent speed changes, notice expiry, and bad-state dismissal."""
import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from browser_helpers import open_page
from lite_pages import lite_pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="the Lite package (ZIP or folder), or one of its pages")
    args = parser.parse_args()
    if args.package.suffix == ".html":
        run(args.package)
    else:
        with lite_pages(args.package) as folder:
            run(folder / "42s.html")


def run(file):
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        with browser.new_context(offline=True) as context:
            page = context.new_page()
            page.goto(file.resolve().as_uri())
            page.locator("#stack-link").wait_for(timeout=20000)
            assert page.is_visible("#on-top") == page.evaluate("!!window.documentPictureInPicture?.requestWindow")
            page.evaluate('() => status("")')
            notice = page.locator("#status")
            page.locator("#settings-link").click()
            page.locator("#speed").select_option("0")
            expect(notice).to_have_text("")
            assert page.evaluate("() => Mod._emuGetSpeed()") == 0
            page.locator("#settings button").first.click()

            # Fake only the notice timers on this page. The native scheduler
            # continues on the real clock while we exercise UI expiry.
            page.evaluate("""() => {
              const timers = new Map();
              const original = { setTimeout: setTimeout.bind(window), clearTimeout: clearTimeout.bind(window) };
              let now = 0, id = -1;
              window.setTimeout = (run, delay, ...args) => {
                if (![5000,15000].includes(delay)) return original.setTimeout(run, delay, ...args);
                timers.set(--id, { due: now + delay, run });
                return id;
              };
              window.clearTimeout = key => {
                if (key < 0) timers.delete(key);
                else original.clearTimeout(key);
              };
              window.advanceNotices = time => {
                now += time;
                for (const [key, {due, run}] of timers) {
                  if (due <= now) { timers.delete(key); run(); }
                }
              };
            }""")
            page.evaluate('() => status("Calculator state saved")')
            expect(notice).to_have_text("Calculator state saved")
            live = page.get_by_role("status").filter(has_text="Calculator state saved")
            expect(live).to_have_count(1)
            page.evaluate("advanceNotices(4999)")
            expect(notice).to_be_visible()
            page.evaluate("advanceNotices(1)")
            expect(notice).to_be_hidden()

            def bad_state():
                page.locator("#f-state").set_input_files({
                    "name": "bad.e42", "mimeType": "application/octet-stream", "buffer": b"invalid",
                })
                expect(page.locator("#status[data-error]")).to_be_visible(timeout=10000)
                expect(page.locator("#status-live")).to_have_text(notice.inner_text())

            bad_state()
            page.evaluate("advanceNotices(14999)")
            expect(notice).to_be_visible()
            page.evaluate("advanceNotices(1)")
            expect(notice).to_be_hidden()
            bad_state()
            notice.click()
            expect(notice).to_be_hidden()
            bad_state()
            page.keyboard.press("Escape")
            expect(notice).to_be_hidden()
        # With sessions off, releasing a key must not replace a genuine notice
        # with a warning that the browser could not save the calculator.
        with browser.new_context(offline=True) as context:
            page = open_page(context, file.resolve().as_uri() + "?sessions=off")
            screen = page.locator("#screen")
            page.locator("#about-link").press("Tab")
            expect(screen).to_be_focused()
            expect(screen).to_have_css("outline-style", "solid")
            page.locator("#about-link").focus()
            screen.focus()
            expect(screen).to_have_css("outline-style", "none")
            page.keyboard.press("Escape", delay=150)
            page.evaluate('() => status("The calculator is busy", true)')
            page.wait_for_timeout(1500)  # beyond the one-second checkpoint deadline
            expect(page.locator("#status")).to_have_text("The calculator is busy")
            assert not page.errors, page.errors
    print("PASS sessions off preserves the calculator notice")
    print("PASS silent speed, five-second notices, fifteen-second error cap, dismissal and live announcements")


if __name__ == "__main__":
    main()
