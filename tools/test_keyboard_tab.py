#!/usr/bin/env python3
"""The Keyboard tab and the faceplate cursor in emu-web. GPL-2.0-or-later.

    python3 tools/test_keyboard_tab.py [--base http://127.0.0.1:8421] [--evidence DIR]

Needs a dev server (`python3 tools/serve.py 8421`) and the bundled ROMs
(tools/fetch-bundled-roms.py). The real page in headless Chromium:

  cursor    over a key of the HP 50g the faceplate shows the hand, over its
            display and outside the calculator the arrow, as Emu48 for
            Windows (KML.C MouseIsButton); the same on the HP-71B
  50g       the Keyboard tab lists the PC keys keyb4950.kmi maps, named by
            the faceplate (Enter -> ENTER, Space -> SPC, Esc -> ON), each
            calculator key shown as a picture cut from the faceplate
  42S       Space presses R/S, F7 presses STO, and F10 presses SIN; a letter is two
            presses of the top row (A is F1 F1), listed as two keys, with a note; E is on `
  71B       the Large Screen with the kbd-us.kmi keyboard: Shift
            column (Enter -> END LINE or f END LINE); with the
            Emu71/DOS keyboard on, the core's DOS table (F1 -> f, F3 -> RUN),
            and back when it is switched off while the tab is shown
Exit 0 only if every check passed.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

DUMP = """() => ({ source: document.getElementById('kbd-source').textContent,
  images: document.querySelectorAll('#kbd-table .kbd-key').length,
  rows: [...document.querySelectorAll('#kbd-table tr')].map(tr => [...tr.children].map(c =>
    c.tagName === 'TH' ? c.textContent
      : [...c.childNodes].map(n => n.title || n.textContent).join(' + ') || c.textContent)) })"""


class Run:
    def __init__(self, evidence):
        self.rows, self.evidence = [], evidence

    def check(self, name, ok, info=""):
        self.rows.append({"name": name, "ok": bool(ok), "info": info})
        print(f"{'PASS' if ok else 'FAIL'} {name} {info if not ok or info else ''}"[:400], flush=True)

    def shot(self, page, name):
        if self.evidence:
            page.screenshot(path=str(self.evidence / f"{name}.png"), full_page=True)


def start(page, base, emu, kml=None):
    page.goto(f"{base}/?emu={emu}")
    page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)
    if kml:
        # Wait for this face to finish loading. The default HP-71B can
        # already say "running" while the Large Screen assets arrive.
        if not page.evaluate("kml => selectKml(kml, {fresh: true})", kml):
            raise RuntimeError(f"could not start {kml}")
        page.wait_for_function("kml => Module.UTF8ToString(Module._getCurrentKml()).endsWith(kml)",
                               arg=kml, timeout=60000)
    time.sleep(1.5)


def keyboard(page, show=True):
    if show:
        page.evaluate("window.__emuwebPane.show('keyboard')")
    time.sleep(1.5)
    d = page.evaluate(DUMP)
    d["map"] = {r[0]: r[1:] for r in d["rows"][1:]}
    d["head"] = d["rows"][0] if d["rows"] else []
    return d


def cursor_at(page, x, y):
    """Move the real mouse to skin pixel (x, y) and read the face's cursor."""
    box = page.evaluate("(() => { const r = canvas.getBoundingClientRect();"
                        " return [r.left, r.top, r.width / canvas.width, r.height / canvas.height]; })()")
    page.mouse.move(box[0] + x * box[2], box[1] + y * box[3])
    time.sleep(0.15)
    return page.evaluate("getComputedStyle(canvas).cursor")


def key_center(page, button=None):
    """The center of a button (any one on screen when none is named)."""
    return page.evaluate("""(button) => {
      const r = canvas.getBoundingClientRect();
      for (const [id, [x, y]] of globalThis.__emuwebButtonRects()) {
        const cy = r.top + y * r.height / canvas.height;
        if ((button === null ? cy > 0 && cy < innerHeight : id === button) && Module._emuIsButton(Math.round(x), Math.round(y)))
          return [x, y];
      }
      return null;
    }""", button)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8421")
    ap.add_argument("--evidence", type=Path)
    a = ap.parse_args()
    if a.evidence:
        a.evidence.mkdir(parents=True, exist_ok=True)
    r = Run(a.evidence)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport={"width": 1400, "height": 1000}).new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        try:
            # ---- HP 50g: cursor and keyboard ------------------------------
            start(page, a.base, "emu48")
            r.check("50g-face-default-cursor", page.evaluate("getComputedStyle(canvas).cursor") == "default")
            enter = key_center(page, 105)                       # keyb4950.kmi: Map 13 105 # ENTER
            d = keyboard(page)
            enter_hand = cursor_at(page, *enter) if enter else None
            r.check("50g-hand-over-key", enter_hand == "pointer", enter_hand)
            lcd = page.evaluate("(() => { for (let y = 40; y < canvas.height / 3; y += 8)"
                                " for (let x = canvas.width / 3; x < canvas.width * 2 / 3; x += 8)"
                                " if (!Module._emuIsButton(x, y)) return [x, y]; return null; })()")
            r.check("50g-arrow-off-keys", lcd and cursor_at(page, *lcd) == "default", lcd)
            r.check("50g-arrow-outside-calculator", cursor_at(page, 2, 2) == "default")
            r.check("50g-head", d["head"] == ["PC key", "Calculator", "with Shift"], d["head"])
            for pc, want in (("Enter", "ENTER"), ("Space", "SPC"), ("Esc", "ON"),
                             ("Tab", "Right Shift"), ("`", "Left Shift"), ("F7", "ALPHA")):
                r.check(f"50g-{pc}", d["map"].get(pc, [""])[0] == want, d["map"].get(pc))
            r.check("50g-shift-tab", d["map"].get("Tab", ["", ""])[1:] == ["ALPHA"], d["map"].get("Tab"))
            r.check("50g-named-from-face", not any("key " in c for cells in d["map"].values() for c in cells),
                    [k for k, v in d["map"].items() if any("key " in c for c in v)][:5])
            r.check("50g-key-pictures", d["images"] >= 60, d["images"])
            r.check("50g-source", "From " not in d["source"] and ".kml" not in d["source"], d["source"])
            r.check("50g-shift-only-where-it-differs",
                    all(len(c) < 2 or not c[1] or c[1] != c[0] for c in d["map"].values()),
                    [k for k, c in d["map"].items() if len(c) > 1 and c[1] == c[0]][:5])
            r.shot(page, "keyboard-50g")

            # ---- HP-42S: the script as the core runs it -------------------
            start(page, a.base, "emu42")
            d = keyboard(page)
            r.check("42s-enter", d["map"].get("Enter", [""])[0] == "ENTER", d["map"].get("Enter"))
            r.check("42s-space-runs-or-stops", d["map"].get("Space", [""])[0] == "R/S", d["map"].get("Space"))
            r.check("42s-F7", d["map"].get("F7") == ["STO", "Shift + ENTER"], d["map"].get("F7"))
            r.check("42s-F10", d["map"].get("F10", [""])[0] == "SIN", d["map"].get("F10"))
            r.check("42s-key-pictures", d["images"] >= 40, d["images"])
            # letters type through the ALPHA menus: two presses of the top row, listed as two keys
            two = lambda row: len(row[0].split(" + ")) == 2 if row else False
            r.check("42s-letters-two-presses", all(two(d["map"].get(c)) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
                    [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if not two(d["map"].get(c))])
            r.check("42s-letter-A-is-F1-F1", len(set(d["map"]["A"][0].split(" + "))) == 1, d["map"].get("A"))
            r.check("42s-letters-note", "letters type through the ALPHA" in d["source"], d["source"])
            r.check("42s-E-on-backquote", d["map"].get("`", [""])[0] == "E", d["map"].get("`"))
            r.shot(page, "keyboard-42s")

            # ---- HP-71B Large Screen: kbd-us.kmi, then Emu71/DOS ----------
            start(page, a.base, "emu71", "real71b-terminal.kml")
            d = keyboard(page)
            r.check("71b-head", d["head"] == ["PC key", "Calculator", "with Shift"], d["head"])
            r.check("71b-enter", d["map"].get("Enter") == ["END LINE", "f + END LINE"],
                    d["map"].get("Enter"))
            r.check("71b-a", d["map"].get("A", [""])[0] == "A", d["map"].get("A"))
            r.shot(page, "keyboard-71b")
            key = key_center(page)
            r.check("71b-hand-over-key", key and cursor_at(page, *key) == "pointer", key)
            r.check("71b-arrow-outside-keys", cursor_at(page, 2, 2) == "default")
            page.evaluate("window.__emuwebPane.show('largescreen')")
            page.check("#ls-dos")
            d = keyboard(page)
            r.check("71b-dos-head", d["head"] == ["PC key", "Calculator"], d["head"])
            r.check("71b-dos-f1", d["map"].get("F1") == ["f"], d["map"].get("F1"))
            r.check("71b-dos-f3", d["map"].get("F3") == ["RUN"], d["map"].get("F3"))
            r.check("71b-dos-source", "Emu71/DOS" in d["source"], d["source"])
            r.shot(page, "keyboard-71b-dos")
            page.evaluate("terminalCommand(3, 0)")               # switched off while the tab is shown
            d = keyboard(page, show=False)
            r.check("71b-dos-off-updates", d["head"][:2] == ["PC key", "Calculator"], d["head"])
            r.check("no-page-errors", not errors, errors)
        except Exception as e:
            r.check("completes", False, f"{type(e).__name__}: {str(e)[:300]}")
        browser.close()
    if a.evidence:
        (a.evidence / "keyboard-tab.json").write_text(json.dumps(r.rows, indent=1))
    failed = [x["name"] for x in r.rows if not x["ok"]]
    print("ALL PASS" if not failed else f"FAILED: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
