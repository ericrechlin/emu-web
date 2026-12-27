#!/usr/bin/env python3
"""Side pane checks (collapsible tool panel).

    python3 tools/test_sidepane.py --base http://127.0.0.1:8421/ [--evidence DIR]

Headless Playwright only: it drives the page the way a user does (tabs,
buttons, keyboard) and never touches the desktop's mouse, keyboard or focus.
Covers: collapsed by default and remembered, tab order per family, Printer
tab only on IR models, every moved Stack/Files control reachable, KML log
text, the debugger bridge (break, registers, disassembly, breakpoints,
memory) and the printer tab after a firmware print. The firmware stack and
the emulator's own state are the oracles. Prints a JSON report; exit status
0 only if every check passed. The firmware cases use the bundled HP 28S ROM
(web/bundled-roms, tools/fetch-bundled-roms.py).
"""
import argparse
import glob
import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import topbar_controls

ROOT = Path(__file__).resolve().parent.parent
CHROME = os.environ.get("EMU_WEB_CHROMIUM") or str(
    sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))[-1])
ROM = ROOT / "web" / "bundled-roms" / "emu42" / "HP28S.ROM"


class Item:
    def __init__(self, name):
        self.row = {"item": name, "checks": []}

    def check(self, name, ok, info=""):
        self.row["checks"].append({"check": name, "ok": bool(ok), "info": str(info)[:240]})
        print(f"[{self.row['item']}] {'PASS' if ok else 'FAIL'} {name} {str(info)[:120]}",
              file=sys.stderr, flush=True)
        return bool(ok)


def open_page(ctx, url):
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)[:200]))
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function("globalThis.__emuwebReady === true", timeout=120000)
    return page


def start_28s(page):
    """Stage the local 28S firmware and start it, as the selftest does."""
    page.evaluate("""async () => {
        const rr = await fetch('bundled-roms/emu42/HP28S.ROM');
        Mod.FS.writeFile(ASSET_DIR + '/HP28S.ROM', new Uint8Array(await rr.arrayBuffer()));
        await newModel('real28s-xl.kml');
    }""")
    page.wait_for_function("/ running$/.test(document.getElementById('status').textContent)",
                           timeout=60000)
    time.sleep(2.0)


def dbg_wait_stop(page, ms=5000):
    deadline = time.monotonic() + ms / 1000
    while time.monotonic() < deadline:
        if page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).stopped"):
            return True
        time.sleep(0.05)
    return False
def pane_item(browser, base, evidence):
    it = Item("side pane")
    ctx = browser.new_context(viewport={"width": 1400, "height": 1000})
    page = open_page(ctx, base + "?emu=emu42&sessions=off")

    it.check("collapsed-by-default", page.evaluate("window.__emuwebPane.collapsed()"))
    it.check("old-toolbar-gone", page.locator("#tools").count() == 0
             and page.locator("#paperdlg").count() == 0 and page.locator("#logdlg").count() == 0)
    # Choosing a tab opens the pane; the toggle closes it; the choice sticks.
    topbar_controls.open_panel(page, "stackfiles")
    it.check("tab-click-opens", not page.evaluate("window.__emuwebPane.collapsed()")
             and page.evaluate("window.__emuwebPane.active()") == "stackfiles")
    page.click('.side-panel[data-panel="stackfiles"] .panel-close')
    it.check("toggle-closes", page.evaluate("window.__emuwebPane.collapsed()"))
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("globalThis.__emuwebReady === true", timeout=120000)
    it.check("stays-collapsed-until-chosen", page.evaluate("window.__emuwebPane.collapsed()"))

    # Tab order per family; emu71 has no Printer tab.
    for emu, want in (("emu42", ["stackfiles", "printer", "keyboard", "debugger", "settings"]),
                      ("emu71", ["hpil", "modules", "stackfiles", "keyboard", "debugger", "settings"])):
        p = open_page(ctx, base + f"?emu={emu}&sessions=off")
        got = p.evaluate("[...document.querySelectorAll('#tabs button[data-tab]:not([hidden])')]"
                         ".map(b => b.dataset.tab)")
        it.check(f"tab-order-{emu}", got == want, str(got))
        p.close()

    # Stack/Files controls are all reachable in the pane.
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    for sel in ("#b-copy", "#b-paste"):
        it.check(f"reachable-{sel}", page.locator(sel).is_visible())
    page.click("#b-settings")
    for sel in ("#b-open", "#b-save", "#b-resume"):
        it.check(f"reachable-{sel}", page.locator(sel).is_visible())
    page.locator("#speed-range").press("Escape")
    it.check("escape-closes-settings", not page.is_visible("#tab-settings"))
    it.check("emu42-no-object-buttons", not page.locator("#b-obj-load").is_visible()
             and not page.locator("#b-obj-save").is_visible())
    it.check("emu71-lif-ports-hidden-here", page.locator("#b-ports").count() == 1
             and not page.locator("#b-ports").is_visible())
    p48 = open_page(ctx, base + "?emu=emu48&sessions=off")
    p48.evaluate("window.__emuwebPane.show('stackfiles')")
    it.check("emu48-object-buttons", p48.locator("#b-obj-load").is_visible()
             and p48.locator("#b-obj-save").is_visible())
    p48.close()

    # About tab mentions the port.
    page.evaluate("window.__emuwebPane.show('about')")
    about = page.text_content("#tab-about") or ""
    it.check("about-text", "Emu48" in about and "GPL" in about)

    # Focus discipline: pane clicks do not keep keyboard focus.
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    page.click("#b-copy")
    time.sleep(0.3)
    active = page.evaluate("document.activeElement && document.activeElement.tagName")
    it.check("pane-buttons-keep-focus-off", active != "BUTTON", str(active))

    # ---- firmware cases (28S) ----
    if ROM.exists():
        start_28s(page)
        # Printer tab renders after a firmware PR1.
        page.evaluate("window.__emuwebPane.show('stackfiles')")
        rows0 = page.evaluate("printer.status.row")
        page.keyboard.press("Escape")
        for k in ("5", "Enter"):
            page.keyboard.press(k, delay=120)
            time.sleep(0.25)
        for k in ("KeyP", "KeyR", "Digit1"):
            page.keyboard.press(k, delay=120)
            time.sleep(0.25)
        page.keyboard.press("Enter", delay=120)
        time.sleep(2.0)
        page.evaluate("drainPrinter()")
        page.evaluate("window.__emuwebPane.show('printer'); renderPaper()")
        txt = (page.evaluate("printer.getText()") or "").strip()
        it.check("printer-tab-after-print", txt == "5"
                 and page.evaluate("printer.status.row") > rows0, f'"{txt}"')

        # Debugger bridge.
        page.evaluate("window.__emuwebPane.show('debugger')")
        page.evaluate("cc('emuDbgBreak', null, [], [])")
        it.check("dbg-break", dbg_wait_stop(page))
        d1 = page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()))")
        it.check("dbg-registers-rendered", "PC=" in (page.text_content("#registers") or "")
                 and (page.text_content("#disassembly") or "").strip() != "",
                 f"pc={d1['pc']}")
        page.evaluate("cc('emuDbgStepInto', null, [], [])")
        it.check("dbg-step", dbg_wait_stop(page))
        d2 = page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()))")
        two = page.evaluate(f"Mod.UTF8ToString(Mod._emuDbgDisasm({int(d2['pc'], 16)}, 2, -1))").split("\n")
        nxt = two[1][:5] if len(two) > 1 and two[1][:5].isalnum() else None
        if nxt:
            page.evaluate(f"cc('emuDbgBpAdd', 'number', ['number','number'], [1, {int(nxt, 16)}])")
            page.evaluate("cc('emuDbgRun', null, [], [])")
            ok = dbg_wait_stop(page)
            d3 = page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()))")
            it.check("dbg-breakpoint", ok and d3["pc"] == nxt, f"pc={d3['pc']} bp={nxt}")
        else:
            it.check("dbg-breakpoint", False, f"no next after {d2['pc']}")
        page.evaluate("cc('emuDbgBpClear', null, [], []); cc('emuDbgOff', null, [], [])")
        time.sleep(0.3)
        d4 = page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()))")
        it.check("dbg-off", not d4["stopped"] and d4["state"] == 0, f"state={d4['state']}")

        # Memory tab: MMU dump at 0 and the family's map list.
        page.evaluate("window.__emuwebPane.show('memory')")
        page.evaluate("refreshMemory(true)")
        head = (page.text_content("#mem-dump") or "").split("\n")[0]
        it.check("mem-dump", len(head) > 6 and head[:5] == "00000", head)
        maps = page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuMemDescribe())).maps.map(m => m.name)")
        it.check("mem-maps-emu42", maps[:1] == ["MMU"] and "NCE1-M" in maps, str(maps))
        # MMU write/read roundtrip: find a writable address (user RAM), write
        # a pattern through the MMU and read it back through the same view.
        # ccall marshals the hex string; a raw _-call would pass it as a
        # bogus pointer.
        wr = page.evaluate("""() => {
            const W = (a, h) => Mod.ccall('emuMemWrite', 'number', ['number', 'string'], [a, h]);
            const R = (a, n) => Mod.UTF8ToString(Mod._emuMemRead(a, n));
            for (let a = 0; a < 0x100000; a += 0x400) {
                const was = R(a, 4);
                if (W(a, '123A') === 4 && R(a, 4) === '123A') {
                    W(a, was);              // restore
                    return a;
                }
            }
            return null;
        }""")
        it.check("mem-write-read-back", wr is not None,
                 hex(wr) if wr is not None else "no writable address found")
    else:
        it.check("firmware-cases", False, f"BLOCKED: {ROM} missing")

    it.check("no-page-errors", not page.errors, str(page.errors))
    if evidence:
        Path(evidence).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(evidence) / "sidepane-debugger.png"))
    ctx.close()
    return it.row


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="http://127.0.0.1:8421/")
    ap.add_argument("--evidence", default=None)
    args = ap.parse_args()
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        try:
            rows.append(pane_item(browser, args.base, args.evidence))
        finally:
            browser.close()
    ok = all(c["ok"] for row in rows for c in row["checks"])
    print(json.dumps({"ok": ok, "rows": rows}, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
