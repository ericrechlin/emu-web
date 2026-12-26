#!/usr/bin/env python3
"""Emu71 (HP-71B) browser acceptance for emu-web.

Drives the real page with Playwright keyboard/pointer input in a fresh
browser context against a running dev server (default port 8430:
`python3 tools/serve.py 8430`) and the HP-71B firmware: the gitignored
local-roms/HP71B.ROM if present, else the bundled one. The oracle for calculator output is the
firmware display buffer, read through the page's own "Copy display" button
(core OnStackCopy: DSPBFS..DSPBFE as text) — never a value computed here.

Cases: boot to the READY prompt, BASIC arithmetic, a BASIC program entered
and RUN, state save + reopen (file) and Resume after a page reload
(IndexedDB), LIF import of an independently produced program volume and
RUN, LIF export -> import roundtrip, and keyboard focus surviving page
controls. Results go to stdout as JSON, live assertions to stderr; the
process exits nonzero on any failure. EMU_WEB_EVIDENCE=/abs/prefix saves
screenshots and exported files next to that prefix.
"""
import fcntl
import glob
import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import topbar_controls
from browser_helpers import open_without_saving, upload_state

ROOT = Path(__file__).resolve().parent.parent
# The base URL: the first argument, else EMU_WEB_BASE.
BASE = (sys.argv[1] if len(sys.argv) > 1 and sys.argv[1].startswith("http") else os.environ.get("EMU_WEB_BASE", "http://127.0.0.1:8430")).rstrip("/")
ROM = ROOT / "local-roms" / "HP71B.ROM"
if not ROM.exists():
    ROM = ROOT / "web" / "bundled-roms" / "emu71" / "HP71B.ROM"
ROM_SHA256 = "0863507b7cd8a326515ede1ce29bcd66b46857b261ec852d94559ed5ccb2576f"
# Exported on Android (real ROM) from a firmware-created
# WORKFILE: 10 DISP 1 / 20 END. See tools/fixtures/emu71/README.md.
WORKFILE_LIF = ROOT / "tools" / "fixtures" / "emu71" / "workfile-android.lif"
EVIDENCE = os.environ.get("EMU_WEB_EVIDENCE")
KML = "real71b-adaptive.kml"

# DOM key names for the HP-71B "Super-Keyboard US" map (kbd-us.kmi): plain
# letters/digits, Shift+= for '+', Shift+8 for '*', Shift+' for '"'.
SPECIAL = {" ": "Space", "+": "Shift+Equal", "*": "Shift+Digit8", "=": "Equal",
           '"': "Shift+Quote", "-": "Minus", "/": "Slash", ".": "Period",
           ",": "Comma", "\n": "Enter"}


def key_name(ch):
    if ch.isalpha():
        return "Key" + ch.upper()
    if ch.isdigit():
        return "Digit" + ch
    return SPECIAL[ch]


class Run:
    def __init__(self, page):
        self.page = page
        self.rows = []

    def check(self, name, ok, info=""):
        self.rows.append({"name": name, "ok": bool(ok), "info": info})
        print(f"[emu71] {'PASS' if ok else 'FAIL'} {name} {info}", file=sys.stderr, flush=True)
        return ok

    def shot(self, tag):
        if EVIDENCE:
            self.page.locator("#screen").screenshot(path=f"{EVIDENCE}-{tag}.png")

    def type(self, text, gap=0.12):
        for ch in text:
            self.page.keyboard.press(key_name(ch), delay=70)
            time.sleep(gap)

    def click_button(self, bid, hold=0.12, gap=0.15):
        """Real mouse press at the centre of KML Button <bid> on the canvas."""
        if not hasattr(self, "_buttons"):
            self._buttons = self.page.evaluate("async kml => (await skinButtonMap(kml)).byId", KML)
        point = self._buttons[str(bid)]
        x, y = point["x"], point["y"]
        box = self.page.locator("#screen").bounding_box()
        w, h = self.page.eval_on_selector("#screen", "c => [c.width, c.height]")
        self.page.mouse.move(box["x"] + x * box["width"] / w, box["y"] + y * box["height"] / h)
        self.page.mouse.down()
        time.sleep(hold)
        self.page.mouse.up()
        time.sleep(gap)

    def display(self, settle=0.8):
        time.sleep(settle)
        self.page.evaluate("navigator.clipboard.writeText('')")
        self.page.evaluate("window.__emuwebPane.show('stackfiles')")
        self.page.click("#b-copy")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            st = self.page.text_content("#status") or ""
            if "copy returned nothing" in st or "clipboard" in st:
                break
            time.sleep(0.05)
        text = self.page.evaluate("navigator.clipboard.readText()")
        self.page.evaluate("document.getElementById('status').textContent = ''")
        return text

    def wait_display(self, want, timeout=8.0):
        """Poll the display until it equals want (or want(text) is true)."""
        match = want if callable(want) else (lambda t: t == want)
        deadline = time.monotonic() + timeout
        got = None
        while time.monotonic() < deadline:
            got = self.display(settle=0.3)
            if got is not None and match(got):
                return got
        return got

    def status(self):
        return self.page.text_content("#status") or ""


def boot(page):
    page.goto(f"{BASE}/?emu=emu71{os.environ.get('EMU_WEB_QUERY', '')}", wait_until="domcontentloaded")
    page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)


def main():
    results = {"family": "emu71", "base": BASE, "rows": [], "error": None}
    if not ROM.exists():
        print(json.dumps({**results, "error": f"BLOCKED: {ROM} missing (user-supplied firmware)"}))
        return 2
    import hashlib
    rom_sha = hashlib.sha256(ROM.read_bytes()).hexdigest()
    results["rom_sha256"] = rom_sha
    lock = open("/tmp/emu-web-emu71-acceptance.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    with sync_playwright() as p:
        cands = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
        exe = os.environ.get("EMU_WEB_CHROMIUM") or (cands[-1] if cands else None)
        browser = p.chromium.launch(executable_path=exe)
        ctx = browser.new_context(viewport={"width": 1100, "height": 900}, accept_downloads=True)
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
        page = ctx.new_page()
        logs = []
        page.on("console", lambda m: logs.append(m.type + ": " + m.text[:200]))
        page.on("pageerror", lambda e: logs.append("PAGEERROR: " + str(e)[:200]))
        r = Run(page)
        tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"emu71-accept-{os.getpid()}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            r.check("rom-identity", rom_sha == ROM_SHA256, rom_sha)
            boot(page)
            # Firmware enters through the production "Add ROM…" file input.
            page.set_input_files("#f-rom", str(ROM))
            page.wait_for_function("document.getElementById('status').textContent.startsWith('ROM ')", timeout=10000)
            # Model selection via the real <select>; New runs on change.
            # New (confirmed) restarts the HP-71B on the ROM in place now.
            topbar_controls.select(page, "#skin", KML) if page.input_value("#skin") != KML else None
            topbar_controls.click(page, "#b-new")
            page.click("#confirm-ok")
            page.wait_for_function("/^memory cleared.*running$/.test(document.getElementById('status').textContent)", timeout=30000)
            r.check("focus-after-model-select",
                    page.evaluate("document.activeElement && document.activeElement.id") == "screen",
                    f"activeElement={page.evaluate('document.activeElement && document.activeElement.id')}")

            # ---- boot to READY -------------------------------------------
            first = r.wait_display("Memory Lost", timeout=15)
            r.check("cold-start-message", first == "Memory Lost", repr(first))
            page.keyboard.press("Escape", delay=70)     # ATTN clears the message
            ready = r.wait_display(">", timeout=6)
            r.shot("ready")
            r.check("boot-ready-prompt", ready == ">", repr(ready))

            # ---- BASIC arithmetic: 2+3 ENDLINE -> 5 ------------------------
            r.type("2+3\n")
            got = r.wait_display("5")
            r.shot("arith")
            r.check("basic-arithmetic", got == "5", repr(got))

            # ---- pointer input on the skin: 8 * 4 ENDLINE -> 32 -------------
            # KML button ids (kbd-us.kmi Map targets): 112 '8', 214 '*',
            # 211 '4', 310 ENDLINE; centers come from the KML Button blocks.
            for bid in (112, 214, 211, 310):
                r.click_button(bid)
            got = r.wait_display("32")
            r.shot("pointer")
            r.check("pointer-arithmetic", got == "32", repr(got))

            # ---- keyboard focus vs. page controls --------------------------
            # A click on the side pane's KML log tab must not take focus:
            # ENDLINE afterwards reaches the calculator instead of the button.
            page.evaluate("window.__emuwebPane.show('kmllog')")
            r.check("kml-log-tab-has-text", (page.text_content("#logtext") or "") != "",
                    repr((page.text_content("#logtext") or "")[:60]))
            topbar_controls.open_panel(page, "kmllog")
            page.locator("#kmllogdlg button").click()
            r.type("7*6\n")
            got = r.wait_display("42")
            active = page.evaluate("document.activeElement && document.activeElement.tagName")
            r.check("focus-not-stolen-by-controls", got == "42" and active != "BUTTON",
                    f"display={got!r} activeElement={active}")

            # ---- BASIC program entered and RUN -----------------------------
            r.type("10 A=314\n")
            r.type("20 DISP A*2\n")
            r.type("RUN\n")
            got = r.wait_display("628", timeout=10)
            r.shot("program-run")
            r.check("basic-program-run", got == "628", repr(got))

            # ---- state save (download + IDB) and reopen --------------------
            page.evaluate("window.__emuwebPane.show('stackfiles')")
            with page.expect_download() as dl:
                topbar_controls.click(page, "#b-save")
            state = tmp / "state.e71"
            dl.value.save_as(state)
            saved_status = r.status()
            r.check("state-save", state.stat().st_size > 0 and "saved for Resume state" in saved_status,
                    f"{state.stat().st_size} bytes; {saved_status}")
            # mutate live RAM and display, then reopen the saved file
            r.type("10 A=99\n")
            r.type("RUN\n")
            mutated = r.wait_display("198")
            upload_state(page, "state.e71", state.read_bytes())
            page.wait_for_function("document.getElementById('status').textContent.startsWith('opened')", timeout=20000)
            r.type("RUN\n")
            got = r.wait_display("628", timeout=10)
            r.check("state-reopen-roundtrip", mutated == "198" and got == "628",
                    f"mutated={mutated!r} after-reopen RUN={got!r}")

            # ---- Resume after a full page reload (IndexedDB) ---------------
            r.type("10 A=1\n")
            boot(page)                                  # same context: same IDB
            page.wait_for_function("!document.getElementById('b-resume').disabled", timeout=10000)
            page.evaluate("window.__emuwebPane.show('stackfiles')")
            page.evaluate("status('')")
            topbar_controls.click(page, "#b-resume")
            open_without_saving(page)
            page.wait_for_function("document.getElementById('status').textContent.startsWith('opened')", timeout=20000)
            r.type("RUN\n")
            got = r.wait_display("628", timeout=10)
            r.shot("resume")
            r.check("state-resume-after-reload", got == "628", repr(got))

            # ---- LIF export of the program (UI dialog + download) ----------
            r.type("EDIT PRG42\n")     # new BASIC file PRG42 becomes current
            # The firmware shows the new file's catalog line; the next key
            # only dismisses it, so wait for it before entering the line.
            edit = r.wait_display(lambda t: t.startswith("PRG42"), timeout=6)
            page.keyboard.press("Escape", delay=70)
            r.wait_display(">", timeout=6)
            r.type("10 DISP 6*7\n")
            r.type("RUN\n")
            before = r.wait_display("42", timeout=10)
            r.check("lif-source-program-run", before == "42", f"EDIT -> {edit!r}; RUN PRG42 -> {before!r}")
            page.evaluate("window.__emuwebPane.show('stackfiles')")
            page.click("#b-lif-out")
            page.wait_for_selector("#lifdlg[open]", timeout=5000)
            labels = page.eval_on_selector_all("#lif-list label", "ls => ls.map(l => l.textContent.trim())")
            ok_disabled = page.is_disabled("#lif-ok")
            target = next((i for i, t in enumerate(labels) if t.startswith("PRG42")), None)
            if target is not None:
                page.locator("#lif-list input").nth(target).check()
            with page.expect_download() as dl:
                page.click("#lif-ok")
            exported = tmp / dl.value.suggested_filename
            dl.value.save_as(exported)
            data = exported.read_bytes()
            entry = data[512:544]
            nibs = int.from_bytes(entry[28:31], "little")   # HP-71 implementation field
            r.check("lif-export", ok_disabled and target is not None and data[:2] == b"\x80\x00"
                    and entry[:10] == b"PRG42     " and entry[10:12] == b"\xe2\x14" and nibs > 12,
                    f"labels={labels} file={exported.name} {len(data)} bytes dir={entry[:12]!r} nibbles={nibs}")
            if EVIDENCE:
                Path(f"{EVIDENCE}-PRG42.lif").write_bytes(data)

            # ---- the LIF files into a fresh machine with Load program, and RUN --
            topbar_controls.click(page, "#b-new")
            page.click("#confirm-ok")                      # New asks before clearing memory
            page.wait_for_function("/^memory cleared.*running$/.test(document.getElementById('status').textContent)", timeout=30000)
            r.wait_display("Memory Lost", timeout=15)
            page.keyboard.press("Escape", delay=70)
            r.wait_display(">", timeout=6)

            def load_program(path, tries=4):
                """Load program with one file; a replace question is answered Yes. Returns the report.
                A calculator still finishing a program is busy: the load waits and tries again."""
                for _ in range(tries):
                    report = load_program_once(path)
                    if "busy" not in report:
                        return report
                    time.sleep(1.5)
                return report

            def load_program_once(path):
                page.set_input_files("#f-load", [str(path)])
                page.wait_for_selector("#load-question:not([hidden]), #load-ok:not([hidden])", timeout=30000)
                if page.is_visible("#load-question"):
                    page.click("#load-yes")
                    page.wait_for_selector("#load-ok:not([hidden])", timeout=30000)
                report = page.text_content("#load-report") or ""
                page.click("#load-ok")
                time.sleep(0.8)
                return report

            # independent fixture: Android-exported WORKFILE (10 DISP 1)
            rep1 = load_program(WORKFILE_LIF)
            r.type("RUN WORKFILE\n")
            got1 = r.wait_display("1", timeout=10)
            r.shot("lif-load-run")
            r.check("lif-load-run-independent", got1 == "1", f"report={rep1[:160]!r} RUN WORKFILE -> {got1!r}")
            # web export roundtrip, back in through Load program
            rep2 = load_program(exported)
            r.type("RUN PRG42\n")
            got2 = r.wait_display("42", timeout=10)
            r.check("lif-export-load-roundtrip", "PRG42" in rep2 and got2 == "42",
                    f"report={rep2[:160]!r} RUN PRG42 -> {got2!r}")
            # Import LIF to RAM is gone: Load program does everything it did
            r.check("import-lif-removed", page.locator("#b-lif-in, #f-lif").count() == 0,
                    f"{page.locator('#b-lif-in, #f-lif').count()} import controls")
        except Exception as e:  # recorded as a failure, never swallowed
            results["error"] = f"{type(e).__name__}: {e}"
            print(f"[emu71] ERROR {results['error']}", file=sys.stderr, flush=True)
        finally:
            results["rows"] = r.rows
            results["page_errors"] = [l for l in logs if l.startswith("PAGEERROR")]
            ctx.close()
            browser.close()
    results["passed"] = sum(x["ok"] for x in results["rows"])
    results["total"] = len(results["rows"])
    print(json.dumps(results, indent=1))
    ok = results["error"] is None and results["total"] and results["passed"] == results["total"] \
        and not results["page_errors"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
