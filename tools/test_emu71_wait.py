#!/usr/bin/env python3
"""Save an HP-71B in WAIT: the command goes on, and the saved copy can be used after ON.
GPL-2.0-or-later.
"""
import argparse
from pathlib import Path
from time import monotonic

from playwright.sync_api import sync_playwright

from browser_helpers import open_page, upload_state, wait_condition
from test_emu71_main_ram import prompt

# The ROM keeps its clock as an absolute deadline less a 512 Hz countdown.
# Read with the debugger's peek operation. Reading the timer as the CPU
# would do can affect the speed calibration.
OBSERVE = """() => {
    const read = (addr, n) => parseInt(Mod.UTF8ToString(Mod._emuMemRead(addr, n))
        .split("").reverse().join(""), 16);
    globalThis.clock71 = () => {
        const deadline = read(0x2f70d, 12), timer = read(0x2e2f8, 6);
        const local = Date.now() / 1000 - new Date().getTimezoneOffset() * 60;
        return {deadline, timer, error: (deadline - timer) / 512 - 719528 * 86400 - local,
                ctl: read(0x2e3ff, 1), display: shown71(), asleep: Mod._emuIsAsleep()};
    };
    globalThis.saves = [];
    const save = C.fileSaveAs;
    C.fileSaveAs = path => {
        const before = clock71(), ok = save(path);
        saves.push({path, before, ok, after: clock71()});
        return ok;
    };
}"""


def check_clock(page):
    prompt(page)
    page.wait_for_timeout(300)
    clock = page.evaluate("clock71()")
    print("Prompt", clock, flush=True)
    assert abs(clock["error"]) < 1, clock


def check(browser, url, build):
    with browser.new_context() as context:
        page = open_page(context, url)
        assert page.evaluate("C.docAvail() && EMU === 'emu71'")
        assert page.evaluate("COOP") == (build != "threads")
        page.evaluate(OBSERVE)
        check_clock(page)
        line = "WAIT 6 @ DISP 731"
        assert page.evaluate("line => paste71(line)", line)
        wait_condition(page, "line => shown71() === '>' + line", line)
        page.locator("#screen").focus()
        page.evaluate("saves.length = 0")
        started = monotonic()
        page.keyboard.press("Enter", delay=150)
        page.wait_for_timeout(1500)
        during = page.evaluate("clock71()")
        assert during["asleep"] and during["display"] == ">" + line, during
        with page.expect_download() as download:
            page.evaluate("document.getElementById('b-save').click()")
        state = download.value.path().read_bytes()
        saves = page.evaluate("saves")
        print(build, "Saved", saves, flush=True)
        assert state and any(s["path"].endswith("/state.e71") and s["ok"] for s in saves)
        wait_condition(page, "shown71().trim() === '731'", timeout=7000)
        took = monotonic() - started
        print(build, "Finished", took, page.evaluate("clock71()"), flush=True)
        assert abs(took - 6) < 1
        check_clock(page)
        upload_state(page, "wait.e71", state)
        wait_condition(page, "shown71() === '>" + line + "'", timeout=5000)
        print(build, "Reopened", page.evaluate("clock71()"), flush=True)
        # The core of this version does not go on with the WAIT of a saved file. ON ends it.
        page.locator("#screen").focus()
        page.evaluate("() => pressKeys([27])")
        prompt(page)
        assert page.evaluate("line => paste71(line)", "DISP 6*7")
        wait_condition(page, "shown71() === '>DISP 6*7'")
        page.keyboard.press("Enter", delay=150)
        wait_condition(page, "shown71().trim() === '42'", timeout=7000)
        assert not page.errors, page.errors
        print("PASS", build, "WAIT, Save, Open and clock", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    parser.add_argument("--base", default="http://127.0.0.1:8000/")
    parser.add_argument("--build", choices=("coop", "threads"), default="coop")
    parser.add_argument("--lite", type=Path, help="directory containing 71b.html")
    args = parser.parse_args()
    if args.lite:
        url = (args.lite / "71b.html").resolve().as_uri()
    else:
        url = f"{args.base.rstrip('/')}/?build={args.build}#71b"
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        check(browser, url, "lite" if args.lite else args.build)


if __name__ == "__main__":
    main()
