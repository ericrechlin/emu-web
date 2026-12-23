#!/usr/bin/env python3
"""The page-error guard (tools/guard) fails a check on an uncaught error or an
unhandled rejection, in Chromium and Firefox. GPL-2.0-or-later."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = """
import sys
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = getattr(p, sys.argv[1]).launch()
    for expected in sys.argv[2:] or [""]:
        page = b.new_context().new_page()
        page.context.expect_page_errors = expected == "expected"
        page.set_content("<script>%s</script>")
        page.wait_for_timeout(300)
    b.close()
"""
CASES = {
    "unhandled rejection": "Promise.reject(new Error('rejection probe'))",
    "uncaught exception": "setTimeout(() => { throw new Error('exception probe'); }, 10)",
}


def run(browser, script, *contexts, **extra):
    env = dict(os.environ, EMU_WEB_PAGE_ERRORS="fail", PYTHONPATH=str(ROOT / "tools" / "guard"), **extra)
    return subprocess.run([sys.executable, "-c", PROBE % script, browser, *contexts], env=env, capture_output=True, text=True)


def main():
    bad = []
    for browser in ("chromium", "firefox"):
        for name, script in CASES.items():
            done = run(browser, script)
            if done.returncode != 1 or "probe" not in done.stderr:
                bad.append(f"{browser}: {name} was not reported ({done.returncode}) {done.stderr[-200:]}")
        done = run(browser, CASES["uncaught exception"], EMU_WEB_ALLOW_PAGE_ERRORS="exception probe")
        if done.returncode != 0:
            bad.append(f"{browser}: an allowed error still failed ({done.returncode})")
        # One context may expect errors; those of another one still count.
        for contexts, code in ((("expected",), 0), (("expected", "other"), 1), (("other", "expected"), 1)):
            done = run(browser, CASES["uncaught exception"], *contexts)
            if done.returncode != code or done.stderr.count("exception probe") != code:
                bad.append(f"{browser}: contexts {contexts}: {done.returncode} {done.stderr[-200:]}")
        done = run(browser, "1 + 1")
        if done.returncode != 0:
            bad.append(f"{browser}: a page without errors failed ({done.returncode})")
        print(f"{browser}: checked", flush=True)
    assert not bad, bad
    print("PASS the guard reports uncaught errors and unhandled rejections in Chromium and Firefox")


if __name__ == "__main__":
    main()
