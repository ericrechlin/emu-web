#!/usr/bin/env python3
"""Switch from a Large Screen HP-71B to a calculator of another family, and
back: by default an HP-14B (the HP-42 family) and an HP 50g (the HP 48
family); --targets takes any. GPL-2.0-or-later.

    python3 tools/test_family_switch.py --base URL [--build threads|coop]
        [--targets emu28/28C,emu42/14B,...] [--evidence DIR]

URL serves emu-web: a release folder with its own serve.py (the release tier
of tools/run_checks.py), or tools/serve.py on a source tree. Each target gets
a fresh browser profile:

  1. the HP-71B starts; its face becomes the Large Screen (real71b-terminal.kml);
  2. after 2.5 s, so the HP-71B has configured the HP-IL interface that came
     with the face and its state is saved, the page reloads and must resume
     that Large Screen calculator from the saved state;
  3. the picker switches to the target: the page must end "running" with the
     target selected, no "could not switch", no Large Screen tab, the zoom
     menu enabled and no "calculator switch failed" in the console;
  4. the picker switches back to the HP-71B, which must resume on its Large
     Screen face, with its HP-IL tab (hidden on the other family).

A last case starts the page on the Emu48 family (?emu=emu48, its default
model) and switches to the HP-71B: the
HP-IL tab must show and the Load program and Doslink controls must be wired
(not only when the page starts on the HP-71B).

Step 3 fails if the Large Screen state of the HP-71B stays when another engine
takes over: applyZoom then calls the HP-71B-only export emuTerminalFit on it
("could not switch to 14B").

Prints a JSON summary on stdout and PASS/FAIL lines on stderr. Exit 0 only if
every check passed.
"""
import argparse
import glob
import json
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import topbar_controls

DEFAULT_TARGETS = "emu42/14B,emu48/50g"
LARGE_SCREEN = "real71b-terminal.kml"
SETTLE = "/running$|resumed|could not|failed/.test(document.getElementById('status').textContent)"


def chromium():
    found = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
    return found[-1] if found else None


class Run:
    def __init__(self, evidence):
        self.rows, self.evidence = [], evidence

    def check(self, target, name, ok, info=""):
        self.rows.append({"target": target, "name": name, "ok": bool(ok), "info": str(info)[:500]})
        print(f"{'PASS' if ok else 'FAIL'} {target} {name} — {info}", file=sys.stderr, flush=True)
        return ok

    def shot(self, page, name):
        if self.evidence:
            page.screenshot(path=str(self.evidence / f"{name}.png"))


def state(page):
    return page.evaluate("""() => ({
        status: document.getElementById('status').textContent,
        calc: document.getElementById('calc').value,
        skin: document.getElementById('skin').value,
        terminal: document.getElementById('screen').classList.contains('terminal'),
        largeScreenTab: !document.querySelector('#tabs button[data-tab="largescreen"]').hidden,
        hpilTab: !document.querySelector('#tabs button[data-tab="hpil"]').hidden,
        loadWired: typeof document.getElementById('f-load').onchange === 'function',
        doslinkWired: typeof document.getElementById('dl-in-choose').onclick === 'function',
        zoomDisabled: document.getElementById('zoom').disabled,
    })""")


def one(run, browser_path, base, build, target):
    tag = target.replace("/", "-")
    query = f"/?emu=emu71" + (f"&build={build}" if build else "")
    with tempfile.TemporaryDirectory(prefix="emuweb-switch-") as profile, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, executable_path=browser_path, headless=True,
                                                   viewport={"width": 1300, "height": 1000})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        problems = []
        page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
        page.on("console", lambda m: problems.append(f"{m.type}: {m.text[:300]}")
                if m.type == "warning" and "switch failed" in m.text else None)
        try:
            page.goto(base.rstrip("/") + query)
            page.wait_for_function("globalThis.__emuwebReady === true", timeout=120000)
            page.wait_for_function(SETTLE, timeout=120000)
            page.wait_for_function(f"!!document.querySelector('#skin option[value=\"{LARGE_SCREEN}\"]')", timeout=30000)
            topbar_controls.select(page, "#skin", LARGE_SCREEN)
            page.wait_for_function("/faceplate|could not|failed/.test(document.getElementById('status').textContent)",
                                   timeout=60000)
            s = state(page)
            run.check(target, "71b-large-screen", s["terminal"] and s["largeScreenTab"], s["status"])
            time.sleep(2.5)
            page.reload()
            page.wait_for_function("globalThis.__emuwebReady === true", timeout=120000)
            page.wait_for_function(SETTLE, timeout=120000)
            time.sleep(1)
            s = state(page)
            run.check(target, "71b-large-screen-resumed",
                      s["calc"] == "emu71/71B" and s["terminal"] and "could not" not in s["status"], s["status"])
            run.shot(page, f"{tag}-0-from-large-screen")

            page.wait_for_function(f"!!document.querySelector('#calc option[value=\"{target}\"]')", timeout=30000)
            page.select_option("#calc", target)
            page.wait_for_function("!/switching/.test(document.getElementById('status').textContent)", timeout=120000)
            page.wait_for_function(SETTLE, timeout=120000)
            time.sleep(1)
            s = state(page)
            run.shot(page, f"{tag}-1-switched")
            run.check(target, "switched", s["calc"] == target and "could not" not in s["status"]
                      and s["status"].endswith("running"), s["status"])
            run.check(target, "no-large-screen-left",
                      not s["terminal"] and not s["largeScreenTab"] and not s["zoomDisabled"], s)
            run.check(target, "no-hp-il-tab", not s["hpilTab"], s)
            run.check(target, "no-switch-error", not problems, problems)

            page.select_option("#calc", "emu71/71B")
            page.wait_for_function("!/switching/.test(document.getElementById('status').textContent)", timeout=120000)
            page.wait_for_function(SETTLE, timeout=120000)
            time.sleep(1)
            s = state(page)
            run.shot(page, f"{tag}-2-back-to-71b")
            run.check(target, "back-to-71b-large-screen",
                      s["calc"] == "emu71/71B" and s["terminal"] and "could not" not in s["status"], s["status"])
            run.check(target, "back-to-71b-hp-il-tab", s["hpilTab"], s)
            run.check(target, "no-error-after-return", not problems, problems)
        except Exception as e:   # a timeout is a failure of this target, not of the others
            run.shot(page, f"{tag}-error")
            run.check(target, "completed", False, f"{type(e).__name__}: {str(e).splitlines()[0]}")
        finally:
            ctx.close()


def start_elsewhere(run, browser_path, base, build, emu="emu48"):
    """A page that starts on another family (its default model), then
    switches to the HP-71B, must show the HP-IL tab and have the HP-71B
    controls wired."""
    tag = f"start-{emu}"
    query = f"/?emu={emu}" + (f"&build={build}" if build else "")
    with tempfile.TemporaryDirectory(prefix="emuweb-switch-") as profile, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, executable_path=browser_path, headless=True,
                                                   viewport={"width": 1300, "height": 1000})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        problems = []
        page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
        try:
            page.goto(base.rstrip("/") + query)
            page.wait_for_function("globalThis.__emuwebReady === true", timeout=120000)
            page.wait_for_function(SETTLE, timeout=120000)
            s = state(page)
            run.check(tag, "starts-without-hp-il-tab", not s["hpilTab"], s)
            page.select_option("#calc", "emu71/71B")
            page.wait_for_function("!/switching/.test(document.getElementById('status').textContent)", timeout=120000)
            page.wait_for_function(SETTLE, timeout=120000)
            time.sleep(1)
            s = state(page)
            run.shot(page, f"{tag}-to-71b")
            run.check(tag, "71b-hp-il-tab-and-controls",
                      s["calc"] == "emu71/71B" and s["hpilTab"] and s["loadWired"] and s["doslinkWired"], s)
            run.check(tag, "no-page-error", not problems, problems)
        except Exception as e:
            run.shot(page, f"{tag}-error")
            run.check(tag, "completed", False, f"{type(e).__name__}: {str(e).splitlines()[0]}")
        finally:
            ctx.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--build", choices=("threads", "coop"))
    ap.add_argument("--targets", default=DEFAULT_TARGETS)
    ap.add_argument("--evidence")
    args = ap.parse_args()
    browser_path = chromium()
    if not browser_path:
        print("Playwright Chromium is missing: python3 -m playwright install chromium", file=sys.stderr)
        return 2
    evidence = Path(args.evidence) if args.evidence else None
    if evidence:
        evidence.mkdir(parents=True, exist_ok=True)
    run = Run(evidence)
    for target in args.targets.split(","):
        one(run, browser_path, args.base, args.build, target)
    start_elsewhere(run, browser_path, args.base, args.build)
    failed = [r for r in run.rows if not r["ok"]]
    print(json.dumps({"base": args.base, "build": args.build or "auto", "rows": run.rows,
                      "passed": len(run.rows) - len(failed), "failed": len(failed)}, indent=1))
    print(f"{len(run.rows) - len(failed)} passed, {len(failed)} failed", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
