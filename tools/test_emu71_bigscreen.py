#!/usr/bin/env python3
"""Emu71 Large Screen, Load Program, HP-IL drives and Doslink in emu-web.

    python3 tools/test_emu71_bigscreen.py [--base http://127.0.0.1:8431] [--build threads|coop]
                                          [--life-dir DIR] [--reversi FILE] [--only reversi]
                                          [--evidence DIR]

Drives the real page in headless Chromium against a dev server
(`python3 tools/serve.py 8431`) with the bundled ROMs installed
(tools/fetch-bundled-roms.py); the HP-71B firmware is local-roms/HP71B.ROM if
present, else the bundled one.
The oracle for what the calculator shows is the Large Screen's own text
(Module._emuTerminalText) and the display of the HP-71B itself; nothing is
computed here. --life-dir holds LIFELEX.dat and LIFEVID.dat (Joe Horn's Game
of Life, http://holyjoe.org/HP71/lexlist.htm), which are not part of the
repository; without them those cases are SKIPPED. --reversi is
reversi.b71 from J-F Garnier's Emu71 page, not part of the repository either:
the case starts an HP-71B with an LCD face, which has no HP-IL interface,
changes the face to the Large Screen, loads the game and makes a move (the
HP-IL interface must come with the face: without it the move stops with
"XFN Not Found"), then saves the state, reloads the page and resumes: the
board must be on the Large Screen as before; without the file it is SKIPPED.

Cases: the Large Screen face and every control of its tab; the Emu71/DOS
keyboard; Load Program (file input and drop) of the Game of Life with the
Windows messages, then RUN on the large screen; a bad file and the replace
question that defaults to No; HP-IL drives (mount a LIF volume whose
directory is in sector 1, CAT :HDRIVE1, a volume LIF.C refuses, read-only,
detach, persistence across a reload); Doslink (COPY to :DOSLINK, download,
purge, upload, Clear input, the same file chosen again, COPY back, Clear
pointer with PRINT and ENTER); the
labels of the controls; no Import LIF control. Results go to stdout as
JSON; the process exits with 1 on any failure and with 77 when a case was
skipped.
"""
import argparse
import glob
import hashlib
import json
import re
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import topbar_controls
from run_checks import SKIPPED

ROOT = Path(__file__).resolve().parent.parent
ROM = ROOT / "local-roms" / "HP71B.ROM"
if not ROM.exists():
    ROM = ROOT / "web" / "bundled-roms" / "emu71" / "HP71B.ROM"
KEYS = {" ": "Space", "+": "Shift+Equal", "*": "Shift+Digit8", "=": "Equal", '"': "Shift+Quote", "-": "Minus",
        "/": "Slash", ".": "Period", ",": "Comma", "\n": "Enter", ":": "Shift+Semicolon",
        ";": "Semicolon", "$": "Shift+Digit4", "&": "Shift+Digit7", "<": "Shift+Comma", ">": "Shift+Period"}


def key_name(ch):
    if ch.isalpha():
        return ("Shift+" if ch.isupper() else "") + "Key" + ch.upper()
    if ch.isdigit():
        return "Digit" + ch
    return KEYS[ch]


class Case:
    def __init__(self, args):
        self.args = args
        self.rows = []
        self.evidence = Path(args.evidence) if args.evidence else None
        if self.evidence:
            self.evidence.mkdir(parents=True, exist_ok=True)

    def check(self, name, ok, info=""):
        self.rows.append({"name": name, "ok": bool(ok), "info": str(info)[:400]})
        print(("PASS " if ok else "FAIL ") + name + (f" — {info}" if info else ""), file=sys.stderr)
        return ok

    def skipped(self, name, why):
        self.rows.append({"name": name, "ok": None, "info": "SKIPPED: " + why})
        print(f"SKIPPED {name}: {why}", file=sys.stderr)


class Page:
    def __init__(self, p, args, viewport=(1200, 900), dpr=1, ctx=None):
        cands = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
        exe = os.environ.get("EMU_WEB_CHROMIUM") or (cands[-1] if cands else None)
        self.browser = p.chromium.launch(executable_path=exe)
        self.ctx = self.browser.new_context(viewport={"width": viewport[0], "height": viewport[1]},
                                            accept_downloads=True, device_scale_factor=dpr)
        self.page = self.ctx.new_page()
        self.logs = []
        self.page.on("console", lambda m: self.logs.append(m.type + ": " + m.text[:300]))
        self.page.on("pageerror", lambda e: self.logs.append("PAGEERROR: " + str(e)[:300]))
        self.args = args
        self.start()

    def start(self, kml="real71b-terminal.kml", rom=True):
        query = "/?emu=emu71" + (f"&build={self.args.build}" if self.args.build else "")
        self.page.goto(self.args.base + query)
        self.page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)
        if rom:
            self.page.set_input_files("#f-rom", str(ROM))
            time.sleep(0.8)
        if kml:
            topbar_controls.select(self.page, "#skin", kml)
            # New captures currentModel when clicked. Wait for the asynchronous
            # face change so New cannot restart the previous face.
            self.page.wait_for_function("""kml => currentModel?.kml === kml && kmiScancodes
                && Module.UTF8ToString(Module._getCurrentKml()).endsWith(kml)""", arg=kml, timeout=60000)
            topbar_controls.click(self.page, "#b-new")
            self.page.locator("#confirm-ok").click()
            # The page has already started the HP-71B on its default face, so
            # "running" alone can be the old face: wait for the chosen KML.
            self.page.wait_for_function("""kml => /running$/.test(document.getElementById('status').textContent)
                && Module.UTF8ToString(Module._getCurrentKml()).endsWith(kml)""", arg=kml, timeout=60000)
            time.sleep(1)
            topbar_controls.select(self.page, "#speed", "0" if self.args.speed == "maximum" else "1")

    def focus(self):
        # The HP-IL and Large Screen settings are in a modal dialog: leave it.
        self.page.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        self.page.focus("#screen")

    def type(self, text, delay=60):
        self.focus()
        for ch in text:
            self.page.keyboard.press(key_name(ch), delay=delay)
            time.sleep(0.04)

    def text(self):
        return self.page.evaluate("Module.UTF8ToString(Module._emuTerminalText())")

    def rows(self):
        """The rows of the glass without the internal-screen row (the calculator's display line)."""
        rows = self.text().split("\n")
        st = self.state()
        return rows[:st["rows"] - 1] if st.get("internal") else rows[:st["rows"]]

    def internal_line(self):
        st = self.state()
        return self.text().split("\n")[st["rows"] - 1].strip() if st.get("internal") else ""

    def lines(self, n=4):
        return [line for line in self.rows() if line.strip()][-n:]

    def state(self):
        return self.page.evaluate("JSON.parse(Module.UTF8ToString(Module._emuTerminalState()))")

    def tab(self, name):
        self.page.evaluate(f"window.__emuwebPane.show('{name}')")
        time.sleep(0.4)

    def wait_text(self, want, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if want in self.text():
                return True
            time.sleep(0.3)
        return False

    def shot(self, case, name):
        if case.evidence:
            self.page.evaluate("window.scrollTo(0, 0)"); self.page.screenshot(path=str(case.evidence / f"{name}.png"), full_page=True)

    def close(self):
        self.browser.close()


def reversi_board(rows):
    """(squares, what stands left of the board) of the Reversi board in the rows of the glass:
    squares[row, column] is "[]" (you), "<>" (the HP-71B) or "  "."""
    top = next((i for i, row in enumerate(rows) if row.startswith("     1  2  3  4  5  6  7  8")), None)
    if top is None:
        return {}, "no board"
    squares, stray = {}, []
    for i, row in enumerate(rows[top + 1:top + 18]):
        number = (i + 1) // 2 if i % 2 else 0
        if row[:4] != (f" {number} |" if number else "   |"):
            stray.append(row[:4])
        if number:
            squares.update({(number, column): row[1 + 3 * column:3 + 3 * column] for column in range(1, 9)})
    return squares, stray


def reversi_move(squares, row, column, piece):
    """The board after `piece` is set at row, column: the other's pieces in between are turned."""
    after = {**squares, (row, column): piece}
    for down, right in ((d, r) for d in (-1, 0, 1) for r in (-1, 0, 1) if d or r):
        line, at = [], (row + down, column + right)
        while squares.get(at, "  ") not in ("  ", piece):
            line.append(at)
            at = (at[0] + down, at[1] + right)
        if squares.get(at) == piece:
            after.update(dict.fromkeys(line, piece))
    return after


def run_reversi(p, args, case, reversi):
    """An LCD face, then the Large Screen face by the skin list: the HP-IL interface comes with it, and
    Reversi takes a move (it stopped with XFN Not Found at its HP-IL keywords)."""
    b = Page(p, args, viewport=(1400, 1000))
    page = b.page
    ports = lambda: page.evaluate("Module.UTF8ToString(Module._emuPortDescribe())")
    try:
        b.start(kml="real71b-adaptive.kml")
        case.check("reversi-lcd-face-has-no-hpil", "HPIL" not in ports().upper(), ports()[:300])
        topbar_controls.select(page, "#skin", "real71b-terminal.kml")
        page.wait_for_function("/new faceplate/.test(document.getElementById('status').textContent)", timeout=60000)
        status = page.text_content("#status")
        case.check("reversi-face-change-adds-hpil", "HPIL" in ports().upper() and "HP-IL interface" in status,
                   status + " | " + ports()[:300])
        time.sleep(1.5)
        topbar_controls.select(page, "#speed", "0")
        b.focus()
        page.keyboard.press("Escape")                  # the HP-71B says Module Pulled until a key
        time.sleep(1)
        page.set_input_files("#f-load", [str(reversi)])
        page.wait_for_selector("#load-ok:not([hidden])", timeout=30000)
        report = page.text_content("#load-report")
        case.check("reversi-loaded", "REVERSI" in report and "BASIC program" in report, report[:200])
        page.click("#load-ok")
        time.sleep(0.8)
        # The game draws with PRINT ...; and never ends the line: at its PWIDTH the HP-71B puts a line end in,
        # and a piece lands at the left edge.
        b.type("PWIDTH INF\n")
        time.sleep(0.8)
        b.type('RUN "REVERSI"\n')
        started = b.wait_text("rules", 30)
        line = b.internal_line()                     # the display line of the HP-71B: where an error goes
        b.shot(case, "reversi-run")
        if not case.check("reversi-runs-without-xfn", started and "XFN" not in line, f"display line: {line!r}"):
            return
        for prompt in ("(M/P)", "your name", "(P/D)", "go first", "YOUR MOVE"):
            time.sleep(0.7)
            b.type("\n")
            if not case.check(f"reversi-prompt {prompt}", b.wait_text(prompt, 30), repr(b.lines(3))):
                return
        time.sleep(1)
        b.shot(case, "reversi-before-move")
        first, stray = reversi_board(b.rows())
        case.check("reversi-first-board", not stray and sorted(first.values()).count("[]") == 2
                   and sorted(first.values()).count("<>") == 2 and set(first.values()) == {"  ", "[]", "<>"},
                   f"{ {at: piece for at, piece in first.items() if piece != '  '} } left of the board: {stray}")
        b.type("3,5\n")
        moved = b.wait_text("I MOVE IN", 60)
        end = time.monotonic() + 60                  # its pieces are drawn before it asks for the next move
        while moved and time.monotonic() < end and "YOUR MOVE" not in b.text().split("I MOVE IN")[-1]:
            time.sleep(0.3)
        time.sleep(0.5)
        b.shot(case, "reversi-after-move")
        text = b.text()
        case.check("reversi-move-no-xfn", moved and "XFN" not in text and "XFN" not in b.internal_line(),
                   repr(b.lines(4)) + " | " + b.internal_line())
        if not moved:
            return
        answer = re.search(r"I MOVE IN +(\d) +(\d)", text)
        shown, stray = reversi_board(b.rows())
        wanted = reversi_move(first, 3, 5, "[]")
        wanted = reversi_move(wanted, int(answer[1]), int(answer[2]), "<>") if answer else None
        case.check("reversi-pieces-in-their-squares", shown == wanted and not stray,
                   f"{answer and answer[0]}: { {at: piece for at, piece in shown.items() if piece != '  '} }"
                   f" left of the board: {stray}")
        # Save, reload the page, Resume: the Large Screen shows the board and the move as before
        # (it came back blank: the screen was not part of the saved state)
        time.sleep(1.5)
        board = b.rows()
        b.tab("stackfiles")
        with page.expect_download(timeout=30000):
            topbar_controls.click(page, "#b-save")
        page.wait_for_function("/state saved/.test(document.getElementById('status').textContent)", timeout=30000)
        case.check("reversi-board-before-save", sum("|--|" in r for r in board) >= 8 and any("I MOVE IN" in r for r in board),
                   repr([r.rstrip() for r in board if r.strip()][:6]))
        page.goto(args.base + "/?emu=emu71" + (f"&build={args.build}" if args.build else ""))
        page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)
        b.tab("stackfiles")
        page.wait_for_function("!document.getElementById('b-resume').disabled", timeout=30000)
        topbar_controls.click(page, "#b-resume")
        time.sleep(1)
        if page.is_visible("#confirm-ok"):
            print("resume asks: " + (page.text_content("#confirm-text") or "")[:300], file=sys.stderr)
            page.click("#confirm-ok")
        try:
            page.wait_for_function("/running$|resumed|opened/.test(document.getElementById('status').textContent)", timeout=60000)
        finally:
            print("status after Resume: " + page.text_content("#status"), file=sys.stderr)
        back = b.wait_text("I MOVE IN", 20)
        time.sleep(2)
        after = b.rows()
        b.shot(case, "reversi-after-resume")
        case.check("reversi-board-after-resume", back and sum("|--|" in r for r in after) >= 8,
                   repr([r.rstrip() for r in after if r.strip()][:6]))
        same = [r.rstrip() for r in after] == [r.rstrip() for r in board]
        case.check("reversi-screen-same-after-resume", same,
                   "" if same else repr([(i, a.rstrip(), c.rstrip()) for i, (a, c) in enumerate(zip(board, after)) if a.rstrip() != c.rstrip()][:4]))
    except Exception as error:
        case.check("reversi-completed", False, f"{type(error).__name__}: {str(error)[:300]}")
        if case.evidence:
            try:
                page.screenshot(path=str(case.evidence / "reversi-failure.png"))
            except Exception:
                pass
    finally:
        b.close()


def run(args):
    case = Case(args)
    life = Path(args.life_dir) if args.life_dir else None
    have_life = bool(life and (life / "LIFELEX.dat").is_file() and (life / "LIFEVID.dat").is_file())
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"emu71-bigscreen-{os.getpid()}"
    tmp.mkdir(parents=True, exist_ok=True)
    if not ROM.exists():
        print(json.dumps({"error": f"BLOCKED: {ROM} missing"}))
        return 2
    with sync_playwright() as p:
        b = None if args.only == "reversi" else Page(p, args, viewport=(1400, 1000))
        page = b.page if b else None
        try:
            if b is None:
                raise StopIteration
            # ---- the face ----------------------------------------------------
            st = b.state()
            case.check("large-screen-face-active", st.get("active") and st["cols"] == 80 and st["rows"] == 25, json.dumps(st))
            case.check("large-screen-tab-shown", not page.evaluate("document.querySelector('[data-tab=largescreen]').hidden"))
            case.check("hpil-tab-shown", not page.evaluate("document.querySelector('[data-tab=hpil]').hidden"))
            case.check("face-fits-window", page.evaluate("canvas.getBoundingClientRect().width") <= 1400 and
                       page.evaluate("canvas.getBoundingClientRect().height") <= 1000,
                       page.evaluate("JSON.stringify(canvas.getBoundingClientRect())"))
            b.focus()
            page.keyboard.press("Escape")
            time.sleep(0.3)
            b.type("DISPLAY IS DISPLAY\n")
            case.check("display-is-display", b.wait_text(">display is display"), repr(b.lines(2)))
            b.type("PRINT 6*7\n")
            case.check("print-on-glass", b.wait_text(" 42"), repr(b.lines(3)))
            # the colors of the face: f is gold/orange and g is blue on the HP-71B (red and blue are not swapped)
            colors = page.evaluate("""() => {
                const w = canvas.width, h = canvas.height, ctx = canvas.getContext("2d");
                const avg = (fx, fy) => {
                    const d = ctx.getImageData(Math.round(w * fx) - 3, Math.round(h * fy) - 3, 7, 7).data;
                    let r = 0, g = 0, b = 0, n = d.length / 4;
                    for (let i = 0; i < d.length; i += 4) { r += d[i]; g += d[i + 1]; b += d[i + 2]; }
                    return [r / n, g / n, b / n];
                };
                return { w, h, f: avg(115 / 790, 686 / 748), g: avg(162 / 790, 686 / 748) };
            }""")
            f, g = colors["f"], colors["g"]
            case.check("f-key-is-orange", f[0] > f[2] + 40, json.dumps(colors))
            case.check("g-key-is-blue", g[2] > g[0] + 40, json.dumps(colors))
            # Show Internal Screen is on by default: the last row is the display line of the HP-71B
            st = b.state()
            case.check("internal-screen-default-on", st["internal"] == 1, json.dumps(st))
            case.check("internal-row-shows-display-line", b.internal_line() == "42", repr(b.internal_line()))
            case.check("loop-display-has-rows-above-the-internal-row", len(b.rows()) == 24 and "42" not in b.rows()[-1], len(b.rows()))
            b.tab("stackfiles")
            b.shot(case, "tab-stack-files")

            # ---- the Large Screen tab: every item of the Windows menu ----------
            b.tab("largescreen")
            b.shot(case, "tab-large-screen")
            page.uncheck("#ls-internal")
            time.sleep(0.8)
            case.check("internal-screen-off", b.state()["internal"] == 0 and b.internal_line() == "" and "42" in " ".join(b.rows()), repr(b.lines(3)))
            b.shot(case, "large-screen-internal-off")
            page.check("#ls-internal")
            time.sleep(0.8)
            case.check("internal-screen-on-again", b.state()["internal"] == 1 and b.internal_line() == "42", repr(b.internal_line()))
            b.shot(case, "large-screen-internal-on")
            for index, (cols, rows) in enumerate([(40, 25), (80, 25), (80, 43), (80, 50), (80, 60)]):
                page.select_option("#ls-size", str(index))
                time.sleep(0.8)
                st = b.state()
                case.check(f"size-{cols}x{rows}", st["cols"] == cols and st["rows"] == rows, f"{st['cols']}x{st['rows']}")
            page.select_option("#ls-size", "1")
            time.sleep(0.8)
            for kbd, name in enumerate(["full", "partial", "collapsed"]):
                page.select_option("#ls-keyboard", str(kbd))
                time.sleep(0.8)
                case.check(f"keyboard-{name}", b.state()["keyboard"] == kbd)
                b.shot(case, f"large-screen-keyboard-{name}")
            page.select_option("#ls-keyboard", "0")
            time.sleep(0.5)
            case.check("hints-need-dos-keyboard", page.is_disabled("#ls-hints"))
            page.check("#ls-dos")
            time.sleep(0.6)
            case.check("dos-keyboard-on", b.state()["dos"] == 1)
            page.check("#ls-hints")
            time.sleep(0.8)
            case.check("key-hints-on", b.state()["hints"] == 1)
            b.shot(case, "large-screen-dos-hints")
            for value, name in [(0, "spleen"), (1, "terminus"), (2, "inconsolata"), (4, "jetbrains-mono"), (5, "cascadia")]:
                page.select_option("#ls-font", str(value))
                time.sleep(1.0)
                case.check(f"font-{name}", b.state()["font"] == value, b.state()["font"])
            b.shot(case, "large-screen-font-cascadia")
            page.select_option("#ls-font", "0")
            for value, name in [(2, "tcp-first"), (0, "internal-off"), (1, "internal-first")]:
                page.select_option("#ls-order", str(value))
                time.sleep(0.3)
                case.check(f"display-order-{name}", b.state()["order"] == value)
            # the DOS keyboard types for the calculator
            b.focus()
            b.page.keyboard.type("PRINT 3+4")
            page.keyboard.press("Enter")
            case.check("dos-keyboard-typing", b.wait_text(" 7"), repr(b.lines(3)))
            b.tab("largescreen")
            page.uncheck("#ls-hints")
            page.uncheck("#ls-dos")
            time.sleep(0.5)
            case.check("dos-keyboard-off", b.state()["dos"] == 0)
            # settings survive a reload
            page.uncheck("#ls-internal")
            page.select_option("#ls-size", "3")
            time.sleep(0.8)
            page.reload()
            page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)
            time.sleep(3)
            case.check("settings-saved", page.evaluate("readPref('emu71:settings','')").count("Size") == 1, page.evaluate("readPref('emu71:settings','')")[:200])
            b.start(kml="real71b-terminal.kml", rom=False)
            case.check("size-restored-after-reload", b.state()["rows"] == 50, f"{b.state()['cols']}x{b.state()['rows']}")
            case.check("internal-screen-off-restored-after-reload", b.state()["internal"] == 0)
            b.tab("largescreen")
            page.check("#ls-internal")
            time.sleep(0.5)
            case.check("internal-screen-grids", b.state()["internal"] == 1 and len(b.rows()) == 49, len(b.rows()))
            page.select_option("#ls-size", "1")
            time.sleep(0.8)

            # ---- Load Program ------------------------------------------------
            b.focus()
            page.keyboard.press("Escape")
            b.type("DISPLAY IS DISPLAY\n")
            b.tab("stackfiles")
            bad = tmp / "BAD.TXT"
            bad.write_bytes(b"\x00\x01\x02 this is not a program " * 4)
            page.set_input_files("#f-load", [str(bad)])
            page.wait_for_selector("#load-ok:not([hidden])", timeout=30000)
            report = page.text_content("#load-report")
            case.check("bad-file-says-so-and-changes-nothing", "not" in report.lower() or "no " in report.lower(), report[:200])
            case.check("title-warning-for-a-bad-file", page.text_content("#load-title") == "Warning", page.text_content("#load-title"))
            b.shot(case, "load-program-bad-file")
            page.click("#load-ok")
            time.sleep(0.5)
            if have_life:
                page.set_input_files("#f-load", [str(life / "LIFELEX.dat"), str(life / "LIFEVID.dat")])
                page.wait_for_selector("#load-ok:not([hidden])", timeout=30000)
                report = page.text_content("#load-report")
                case.check("load-program-report", "LIFELEX  LEX file, 457 bytes" in report and "LIFEVID  BASIC program, 382 bytes" in report,
                           repr(report))
                case.check("title-information-for-the-report", page.text_content("#load-title") == "Information", page.text_content("#load-title"))
                b.shot(case, "load-program-report")
                page.click("#load-ok")
                time.sleep(1)
                # load again: the replace questions default to No
                page.set_input_files("#f-load", [str(life / "LIFELEX.dat")])
                question_seen = False
                end = time.monotonic() + 20
                while time.monotonic() < end:
                    if page.is_visible("#load-question"):
                        question_seen = True
                        break
                    if page.is_visible("#load-ok"):
                        break
                    time.sleep(0.1)
                if question_seen:
                    case.check("title-question-for-the-replace-question", page.text_content("#load-title") == "Question", page.text_content("#load-title"))
                    b.shot(case, "load-program-replace-question")
                    focused = page.evaluate("document.activeElement && document.activeElement.id")
                    case.check("replace-question-defaults-to-no", focused == "load-no", f"focus {focused}: {page.text_content('#load-question')[:120]}")
                    page.click("#load-no")
                    page.wait_for_selector("#load-ok:not([hidden])", timeout=30000)
                    case.check("replace-answered-no-changes-nothing", "not" in page.text_content("#load-report").lower() or
                               "no change" in page.text_content("#load-report").lower() or "kept" in page.text_content("#load-report").lower(),
                               page.text_content("#load-report")[:200])
                else:
                    case.check("replace-question-asked", False, page.text_content("#load-report")[:200])
                page.click("#load-ok")
                time.sleep(0.8)
                b.type("CAT ALL\n")
                time.sleep(1.5)
                names = []
                for _ in range(5):
                    page.keyboard.press("ArrowDown", delay=80)
                    time.sleep(0.7)
                    names.extend(b.lines(1))
                joined = " ".join(names)
                case.check("loaded-files-in-catalog", "LIFELEX" in joined and "LIFEVID" in joined, joined[:200])
                page.keyboard.press("Escape")
                time.sleep(0.5)
                # drag and drop
                page.evaluate("""() => { const t = document.createElement('input'); t.type = 'file'; t.id = 'tmp-drop'; document.body.append(t); }""")
                page.set_input_files("#tmp-drop", [str(life / "LIFEVID.dat")])
                page.evaluate("""() => {
                    const dt = new DataTransfer();
                    dt.items.add(document.getElementById('tmp-drop').files[0]);
                    for (const type of ['dragenter', 'dragover', 'drop'])
                      document.getElementById('face-frame').dispatchEvent(new DragEvent(type, { dataTransfer: dt, bubbles: true, cancelable: true }));
                }""")
                page.wait_for_selector("#load-question:not([hidden]), #load-ok:not([hidden])", timeout=30000)
                if page.is_visible("#load-question"):       # LIFEVID is in the calculator already
                    page.click("#load-no")
                page.wait_for_selector("#load-ok:not([hidden])", timeout=30000)
                case.check("drop-goes-to-load-program", "LIFEVID" in page.text_content("#load-report"), page.text_content("#load-report")[:160])
                page.click("#load-ok")
                time.sleep(0.5)
                # RUN on the large screen
                topbar_controls.select(page, "#speed", "0")
                b.type("RUN LIFEVID\n")
                done = b.wait_text("STABLE AT GENERATION", timeout=1200 if args.build == "coop" else 120)
                b.shot(case, "game-of-life-large-screen")
                case.check("game-of-life-runs-on-large-screen", done, repr(b.lines(2)))
                topbar_controls.select(page, "#speed", "0" if args.speed == "maximum" else "1")
            else:
                case.skipped("load-program-life", "--life-dir with LIFELEX.dat and LIFEVID.dat is missing")

            # ---- HP-IL drives ---------------------------------------------------
            b.focus()
            page.keyboard.press("Escape")
            b.tab("hpil")
            b.shot(case, "tab-hpil")
            if have_life:
                with page.expect_file_chooser() as chooser:
                    page.click("#drive-upload-0")
                chooser.value.set_files(str(life / "LIFELEX.dat"))
                time.sleep(1.5)
                status = page.text_content("#drive-status-0")
                case.check("drive-mounts-sector1-volume", "LIFELEX.dat" in status and "LIF volume" in status, status)
                previous = page.evaluate("driveStatus(1)")
                with page.expect_file_chooser() as chooser:
                    page.click("#drive-upload-1")
                chooser.value.set_files(str(life / "LIFEVID.dat"))
                time.sleep(1.5)
                msg = page.text_content("#drive-message")
                current = page.evaluate("driveStatus(1)")
                case.check("drive-refuses-corrupt-volume", "corrupt LIF directory" in msg and current == previous,
                           f"{msg}, drive before {previous}, after {current}")
                b.shot(case, "hpil-drive-mounted")
                attach = page.evaluate("""() => { const b = document.getElementById('drive-attach-0');
                                                  return { text: b.textContent, disabled: b.disabled }; }""")
                case.check("drive-attach-shows-attached", attach == {"text": "Attached", "disabled": True}, attach)
                # no RESET HPIL: the loop is addressed again after the drive changed
                b.type("CAT :HDRIVE1\n")
                time.sleep(3)
                page.keyboard.press("ArrowDown", delay=80)
                time.sleep(0.8)
                shown = " ".join(b.lines(3))
                case.check("cat-hdrive1", "LIFELEX" in shown and "LEX" in shown and "457" in shown, shown)
                b.shot(case, "hpil-cat-hdrive1")
                page.keyboard.press("Escape")
                time.sleep(0.5)
                # read-only: INITIALIZE or COPY to the drive is refused
                page.check("#drive-ro-0")                # Attach comes back: the same image, read-only now
                case.check("drive-attach-again-for-read-only", page.text_content("#drive-attach-0") == "Attach"
                           and page.is_enabled("#drive-attach-0"), page.text_content("#drive-attach-0"))
                page.click("#drive-attach-0")
                time.sleep(1)
                case.check("drive-read-only", "read-only" in page.text_content("#drive-status-0"), page.text_content("#drive-status-0"))
                # persistence: the image is still there after a reload
                time.sleep(2.5)
                page.reload()
                page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)
                time.sleep(2)
                kept = page.evaluate("hpilLibrary()")
                case.check("image-kept-in-browser", "LIFELEX.dat" in kept, kept)
                b.start(kml="real71b-terminal.kml", rom=False)
                b.tab("hpil")
                case.check("drive-attached-after-reload", "LIFELEX.dat" in page.text_content("#drive-status-0"), page.text_content("#drive-status-0"))
                page.click("#drive-detach-0")
                time.sleep(0.8)
                case.check("drive-detach", "No image attached" in page.text_content("#drive-status-0"))
            else:
                case.skipped("hpil-drives", "--life-dir with LIFELEX.dat is missing")

            # ---- Doslink ---------------------------------------------------------
            if have_life:
                b.tab("stackfiles")
                b.focus()
                page.keyboard.press("Escape")            # the Memory Lost message of the new calculator
                time.sleep(0.5)
                page.set_input_files("#f-load", [str(life / "LIFELEX.dat"), str(life / "LIFEVID.dat")])
                page.wait_for_selector("#load-ok:not([hidden])", timeout=30000)
                case.check("doslink-setup-load", "LIFEVID  BASIC program" in page.text_content("#load-report"),
                           page.text_content("#load-report")[:160])
                page.click("#load-ok")
                time.sleep(0.8)
                b.tab("hpil")
                page.check("#dl-on")
                b.type("DISPLAY IS DISPLAY\n")       # no RESET HPIL: Doslink joining re-addresses the loop
                time.sleep(2)
                b.type("COPY LIFEVID TO :DOSLINK\n")
                time.sleep(4)
                b.tab("hpil")
                time.sleep(2)
                info = page.text_content("#dl-out-info")
                b.shot(case, "hpil-doslink-output")
                case.check("doslink-output-received", "bytes received" in info, info + " " + repr(b.lines(5)))
                with page.expect_download() as download:
                    page.click("#dl-out-get")
                out = tmp / "doslink-out.bin"
                download.value.save_as(out)
                data = out.read_bytes()
                case.check("doslink-output-is-the-lif-file", data[:7] == b"LIFEVID" and len(data) > 382,
                           f"{len(data)} bytes {hashlib.sha256(data).hexdigest()[:16]}")
                b.type("PURGE LIFEVID\n")
                time.sleep(1.5)
                page.set_input_files("#f-dl", str(out))
                time.sleep(0.5)
                # Clear input, as ILDoslink has it; then the same file again, with no other step
                case.check("doslink-clear-input-enabled", not page.is_disabled("#dl-in-clear"))
                page.click("#dl-in-clear")
                time.sleep(0.3)
                case.check("doslink-clear-input", page.text_content("#dl-in-info") == "no input file" and
                           page.is_disabled("#dl-in-clear"), page.text_content("#dl-in-info"))
                page.set_input_files("#f-dl", str(out))
                time.sleep(0.5)
                case.check("doslink-same-file-again", page.text_content("#dl-in-info").startswith("doslink-out.bin,"),
                           page.text_content("#dl-in-info"))
                b.type("COPY :DOSLINK TO LIFEVID\n")
                time.sleep(4)
                b.type("CAT ALL\n")
                time.sleep(1.5)
                names = []
                for _ in range(5):
                    page.keyboard.press("ArrowDown", delay=80)
                    time.sleep(0.7)
                    names.extend(b.lines(1))
                joined = " ".join(names)
                case.check("doslink-roundtrip-restores-program", "LIFEVID" in joined and "382" in joined, joined[:200])
                page.keyboard.press("Escape")
                b.tab("hpil")
                b.shot(case, "hpil-doslink-roundtrip")

                # Clear pointer: ILDoslink's "C" (ClearDevice). COPY clears the
                # device itself, so the pointers show with PRINT and ENTER: the
                # output grows with each PRINT until Clear pointer, after which
                # the next PRINT starts the file over; ENTER reads the next line
                # until Clear pointer, after which it reads the first line again.
                time.sleep(0.5)
                text_in = tmp / "lines.txt"
                text_in.write_bytes(b"FIRST\r\nSECOND\r\nTHIRD\r\n")
                b.tab("hpil")
                if not page.is_disabled("#dl-out-clear"):
                    page.click("#dl-out-clear")
                page.set_input_files("#f-dl", str(text_in))
                time.sleep(0.5)

                def out_bytes():
                    b.tab("hpil")
                    time.sleep(0.6)
                    m = re.search(r"(\d+) byte", page.text_content("#dl-out-info"))
                    return int(m.group(1)) if m else 0

                def run(line, wait=2.5):
                    b.type(line + "\n")
                    time.sleep(wait)

                run("PRINTER IS :DOSLINK")
                run('PRINT "AB"')
                o1 = out_bytes()
                run('PRINT "AB"')
                o2 = out_bytes()
                page.click("#dl-clear-pointer")
                time.sleep(0.3)
                case.check("doslink-clear-pointer-status", "pointers cleared" in page.text_content("#status"),
                           page.text_content("#status"))
                run('PRINT "AB"')
                o3 = out_bytes()
                case.check("doslink-output-continues-without-clear-pointer", o2 == 2 * o1 > 0, f"{o1} -> {o2} bytes")
                case.check("doslink-clear-pointer-starts-output-over", o3 == o1 > 0, f"{o2} -> {o3} bytes")

                def enter():
                    run("ENTER :DOSLINK;A$")
                    run('DISP "<"&A$&">"', 1.5)
                    return " ".join(b.lines(2))

                e1, e2 = enter(), enter()
                page.click("#dl-clear-pointer")
                time.sleep(0.3)
                e3 = enter()
                case.check("doslink-input-continues-without-clear-pointer", "<FIRST>" in e1 and "<SECOND>" in e2,
                           f"{e1!r} / {e2!r}")
                case.check("doslink-clear-pointer-reads-from-start", "<FIRST>" in e3, repr(e3))
                b.shot(case, "hpil-doslink-clear-pointer")
            else:
                case.skipped("doslink", "--life-dir with LIFELEX.dat and LIFEVID.dat is missing")

            # ---- the file type of Load Program is named HP-71B Files
            accept_load = page.evaluate("document.getElementById('f-load').getAttribute('accept')")
            case.check("load-program-file-type", accept_load == ".dat,.lif,.bin,.b71,.lex,.txt" and
                       "HP-71B Files (*.dat;*.lif;*.bin;*.b71;*.lex;*.txt)" in page.evaluate("document.getElementById('b-load').title"),
                       accept_load)

            # ---- the labels: sentence case
            for sel, want in (("#b-load", "Load program (LIF, LEX, BIN, BASIC, hex)…"),
                              ("#dl-in-clear", "Clear input"), ("#ls-copy", "Copy screen text")):
                case.check(f"label {sel}", page.text_content(sel).strip() == want, page.text_content(sel))
            internal = page.evaluate("document.getElementById('ls-internal').parentElement.textContent.trim()")
            case.check("label #ls-internal", internal == "Show internal screen", internal)

            # ---- Import LIF to RAM is gone: Load program does everything it did
            case.check("import-lif-removed", page.locator("#b-lif-in, #f-lif").count() == 0 and
                       "Import LIF" not in page.text_content("body"),
                       f"{page.locator('#b-lif-in, #f-lif').count()} import controls")
            case.check("no-page-errors", not [line for line in b.logs if line.startswith("PAGEERROR")],
                       " | ".join(line for line in b.logs if line.startswith("PAGEERROR"))[:300])
        except StopIteration:        # --only reversi
            pass
        except Exception as error:   # report what was done so far
            case.check("run-completed", False, f"{type(error).__name__}: {str(error)[:300]}")
            if case.evidence:
                try:
                    page.screenshot(path=str(case.evidence / "failure.png"))
                except Exception:
                    pass
        finally:
            if b:
                b.close()
    reversi = Path(args.reversi) if args.reversi else None
    if reversi and reversi.is_file():
        with sync_playwright() as p:
            run_reversi(p, args, case, reversi)
    else:
        case.skipped("reversi-after-face-change", "--reversi with reversi.b71 is missing")
    failed = [r for r in case.rows if r["ok"] is False]
    print(json.dumps({"build": args.build or "auto", "base": args.base, "rows": case.rows,
                      "passed": sum(1 for r in case.rows if r["ok"]), "failed": len(failed),
                      "skipped": sum(1 for r in case.rows if r["ok"] is None)}, indent=1))
    return 1 if failed else SKIPPED if any(r["ok"] is None for r in case.rows) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8431")
    parser.add_argument("--build", choices=("threads", "coop"))
    parser.add_argument("--speed", choices=("authentic", "maximum"), default="authentic",
                        help="the speed setting of the page for the whole run (Game of Life always runs at Maximum)")
    parser.add_argument("--life-dir")
    parser.add_argument("--reversi", help="reversi.b71, J-F Garnier's Reversi")
    parser.add_argument("--only", choices=("reversi",), help="run that case alone")
    parser.add_argument("--evidence")
    sys.exit(run(parser.parse_args()))
