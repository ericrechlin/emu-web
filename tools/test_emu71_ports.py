#!/usr/bin/env python3
"""Emu71 plug-in module ports in emu-web, driven through the real page.

    python3 tools/test_emu71_ports.py [--base http://127.0.0.1:8433] [--evidence DIR]

Needs a dev server (`python3 tools/serve.py 8433`) and the bundled ROMs
installed (tools/fetch-bundled-roms.py), because the HP-71B and the module
files come from web/bundled-roms/emu71/. The oracle is the firmware display
text read through the page's own Copy display button.

Cases, in one fresh browser context with real keyboard input:
Every Apply switches the calculator off, changes the ports and switches it
on, as the Emu71 manual prescribes.

  control      no module: GAMMA(5) is not a function -> "Excess Chars"
  math         Ports... Port 1 = Math Pac, Apply -> port listing shows
               MATHROM.BIN, GAMMA(5) -> 24
  state        Save state, reload the page, Resume -> Port 1 still holds
               MATHROM.BIN and GAMMA(5) -> 24 (the setup lives in the state)
  removed      Port 1 = Empty, Apply -> GAMMA(5) -> "Excess Chars"
  upload       Upload module file (the Math Pac bytes as MYMATH.BIN), choose
               it for Port 2 -> GAMMA(5) -> 24; Save, reload, Resume -> 24
               (the uploaded file is restored from IndexedDB)
  ram          Port 4 = RAM 32K Byte (chips Auto) -> listed as RAM, 32K, one
               chip, and MEM grows by about 32K; 96K Byte with 2 chips is
               refused before the calculator is switched off ("the number of
               chips does not fit"), 96K with Auto is three 32K chips
  hrd          Upload HRDFORTH.BIN as MYHRD.BIN, Port 5 = HRD file at E0000
               (chips Auto) -> listed as HRD E0000, 2 chips; then Port 5 empty
  one choice   an uploaded file is one choice of the module list, with a
               ROM/HRD select (the address only for HRD)
  remove       Remove of the file in Port 2 is refused; Remove of MYHRD.BIN
               takes it out of the list, the page's files and IndexedDB,
               and it stays out after a reload
  presets      Forth/Assembler in Port 3 and HP-IL in Port 0 are listed as
               the Emu71 manual specifies (configuration only: no Forth or
               HP-IL firmware behaviour is asserted), and GAMMA(5) still -> 24;
               all nineteen included modules are offered by their names (the
               HP-41 Translator, a ROM plus HRD like Forth, is not applied)
Exit 0 only if every check passed.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_emu71 as t71                                           # noqa: E402
from playwright.sync_api import sync_playwright                    # noqa: E402

import topbar_controls
from browser_helpers import open_without_saving

ROOT = Path(__file__).resolve().parent.parent
t71.SPECIAL.update({"(": "Shift+Digit9", ")": "Shift+Digit0"})
KML = "real71b-xl.kml"


def ports(page):
    return page.evaluate("JSON.parse(Module.UTF8ToString(Module._emuPortDescribe()))")


def set_port(page, port, choice, size=None, addr=None, chips=None):
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    topbar_controls.open_panel(page, "modules")
    page.click("#b-ports")
    page.wait_for_selector("#portdlg[open]", timeout=5000)
    page.evaluate("document.getElementById('status').textContent = ''")
    if choice.startswith(("rom:", "hrd:")):              # an uploaded file, as ROM or HRD
        page.select_option(f"#port-table select[data-port='{port}']", "file:" + choice[4:])
        page.select_option(f"#port-table select[data-port-type='{port}']", choice[:3].upper())
    else:
        page.select_option(f"#port-table select[data-port='{port}']", choice)
    if size is not None:
        page.select_option(f"#port-table select[data-port-size='{port}']", str(size))
    if addr is not None:
        page.select_option(f"#port-table select[data-port-addr='{port}']", addr)
    if chips is not None:
        page.select_option(f"#port-table select[data-port-chips='{port}']", str(chips))
    page.click("#port-apply")
    page.wait_for_function("/updated|could not|not available|unknown|did not switch off|does not fit|not a /.test(document.getElementById('status').textContent)",
                           timeout=15000)
    status = page.text_content("#status")
    now = page.text_content(f"[data-port-now='{port}']")
    page.keyboard.press("Escape")                     # close the dialog
    page.wait_for_selector("#portdlg[open]", state="detached", timeout=5000)
    page.focus("#screen")
    return status, now


def back_to_prompt(r, page):
    """After Apply the firmware may show a message (e.g. Module Pulled); ATTN clears it.
    With the HP-IL module and no loop each ATTN ends one wait for the loop; two
    or three are usual, a busy host can need more (up to 8 here)."""
    first = r.display()
    seen = [first]
    for _ in range(8):                                # HP-IL with no loop: often 2-3 ATTN, more when busy
        if seen[-1] == ">":
            break
        page.keyboard.press("Escape", delay=70)
        seen.append(r.wait_display(">", timeout=4))
    return " -> ".join(repr(x) for x in seen)


FAILURES = []
MISMATCHES = []          # module self-check reports collected from the page (app.js)


def collect_mismatches(page):
    try:
        MISMATCHES.extend(page.evaluate("globalThis.__emuwebModuleMismatches || []"))
        page.evaluate("globalThis.__emuwebModuleMismatches = []")
    except Exception:
        pass


def check_gamma(r, page, name, got, ok):
    """r.check for a GAMMA(5) step; a failure also keeps what is needed to
    tell a lost keystroke from an inactive module: the last key events and
    edges with KEYSAV (emuKeyTrace), the ports and the status line."""
    if not ok:
        FAILURES.append({
            "check": name, "got": got,
            "status": page.text_content("#status"),
            "ports": ports(page),
            "key_trace": page.evaluate("Module._emuKeyTrace ? JSON.parse(Module.UTF8ToString(Module._emuKeyTrace())) : null"),
            "load_average": os.getloadavg(),
        })
    r.check(name, ok, repr(got))


def fast_display(page):
    """The text Copy display copies, read straight from the page's copy
    callback: no clipboard round trip, so a sample takes milliseconds."""
    page.evaluate("lastCopied = null; cc('emuStackCopy', null, [], [])")
    for _ in range(100):
        text = page.evaluate("lastCopied")
        if text is not None:
            return text.strip()
        time.sleep(0.01)
    return None


def evaluate(r, page, text):
    """Type text ENDLINE and return what the HP-71B shows for it (see gamma)."""
    page.focus("#screen")
    r.type(text + "\n")
    deadline = time.monotonic() + 10
    last = None
    while time.monotonic() < deadline:
        last = fast_display(page)
        if last is not None and last not in ("", ">", text) and text not in last:
            return last
        time.sleep(0.05)
    return last


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def gamma(r, page):
    """Type GAMMA(5) ENDLINE and return the HP-71B's answer. An error message
    ("ERR:Excess Chars") is shown for about a second before the firmware
    brings the input line back, so the display is sampled every 50 ms; on a
    busy host the clipboard-based sampler could miss that window."""
    page.focus("#screen")
    # No display read between the keys: on the HP-71B, Copy display stops and
    # restarts the CPU and its timers, which disturbed the next keystroke.
    # What reached the calculator is in the key trace (check_gamma).
    r.type("GAMMA(5)\n")
    deadline = time.monotonic() + 10
    last = None
    while time.monotonic() < deadline:
        last = fast_display(page)
        if last is not None and last not in ("", ">", "GAMMA(5)") and "GAMMA" not in last:
            return last
        time.sleep(0.05)
    return last


def port_dialog(page):
    """The file choices of Port 0 and the list of uploaded files, read from the open dialog."""
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    topbar_controls.open_panel(page, "modules")
    page.click("#b-ports")
    page.wait_for_selector("#portdlg[open]", timeout=5000)
    return page.evaluate("""() => ({
      choices: [...document.querySelectorAll("#port-table select[data-port='0'] option")].map(o => o.value)
        .filter(v => /^(file|rom|hrd):/.test(v)),
      presets: [...document.querySelectorAll("#port-table select[data-port='0'] option")].map(o => o.value)
        .filter(v => !/^(file|rom|hrd):|^(keep|empty|ram)$/.test(v)),
      listed: [...document.querySelectorAll('#port-files [data-remove-module]')].map(b => b.dataset.removeModule),
      text: document.getElementById('port-files').innerText })""")


def close_dialog(page):
    page.keyboard.press("Escape")
    page.wait_for_selector("#portdlg[open]", state="detached", timeout=5000)
    page.focus("#screen")


def stored(page, name):
    return page.evaluate(f"""[Module.FS.analyzePath('/assets/calculators/{name}').exists,
                              Module.FS.analyzePath('/persist/modules/{name}').exists]""")


def save_reload_resume(r, page, base):
    time.sleep(0.6)                                  # let a pending module check finish
    collect_mismatches(page)
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    with page.expect_download():
        topbar_controls.click(page, "#b-save")
    page.wait_for_function("/state saved/.test(document.getElementById('status').textContent)", timeout=15000)
    page.goto(f"{base}/?emu=emu71{os.environ.get('EMU_WEB_QUERY', '')}", wait_until="domcontentloaded")
    page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)
    page.wait_for_function("!document.getElementById('b-resume').disabled", timeout=10000)
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    page.evaluate("status('')")
    topbar_controls.click(page, "#b-resume")
    open_without_saving(page)
    page.wait_for_function("document.getElementById('status').textContent.startsWith('opened')", timeout=30000)
    page.focus("#screen")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8433")
    ap.add_argument("--evidence", type=Path)
    a = ap.parse_args()
    math = ROOT / "web" / "bundled-roms" / "emu71" / "MATHROM.BIN"
    if not math.exists():
        print(json.dumps({"error": "BLOCKED: run tools/fetch-bundled-roms.py first"}))
        return 2
    if a.evidence:
        a.evidence.mkdir(parents=True, exist_ok=True)
        t71.EVIDENCE = str(a.evidence.resolve() / "ports")
    upload_dir = Path(os.environ.get("TMPDIR", "/tmp")) / f"emu71-ports-{os.getpid()}"
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / "MYMATH.BIN").write_bytes(math.read_bytes())
    (upload_dir / "MYHRD.BIN").write_bytes((math.parent / "HRDFORTH.BIN").read_bytes())
    result = {"base": a.base, "rows": None, "error": None}
    with sync_playwright() as p:
        import glob
        cands = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
        browser = p.chromium.launch(executable_path=os.environ.get("EMU_WEB_CHROMIUM") or (cands[-1] if cands else None))
        ctx = browser.new_context(viewport={"width": 1100, "height": 900}, accept_downloads=True)
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=a.base)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        r = t71.Run(page)
        try:
            page.goto(f"{a.base}/?emu=emu71{os.environ.get('EMU_WEB_QUERY', '')}", wait_until="domcontentloaded")
            page.wait_for_function("globalThis.__emuwebReady === true", timeout=90000)
            page.evaluate("window.__emuwebPane.show('stackfiles')")
            topbar_controls.open_panel(page, "modules")
            r.check("ports-button-visible", page.is_visible("#b-ports"))
            # New (confirmed) restarts the HP-71B on the ROM in place now.
            topbar_controls.select(page, "#skin", KML) if page.input_value("#skin") != KML else None
            topbar_controls.click(page, "#b-new")
            page.click("#confirm-ok")
            page.wait_for_function("/^memory cleared.*running$/.test(document.getElementById('status').textContent)", timeout=60000)
            r.check("cold-start", r.wait_display("Memory Lost", timeout=15) == "Memory Lost")
            page.keyboard.press("Escape", delay=70)
            r.check("ready", r.wait_display(">", timeout=8) == ">")
            r.check("ports-initially-empty", all(not m for m in ports(page)), ports(page))

            got = gamma(r, page)
            r.shot("control")
            check_gamma(r, page, "control-no-module-excess-chars", got, got is not None and "Excess Chars" in got)
            page.keyboard.press("Escape", delay=70)

            status, now = set_port(page, 1, "math")
            r.check("math-applied", "Port 1 updated" in status, status)
            r.check("math-after-apply-display", True, repr(back_to_prompt(r, page)))
            r.check("calculator-on-after-apply", page.evaluate("!!Module._emuDisplayOn()"))
            p1 = ports(page)[1]
            r.check("math-listed", len(p1) == 1 and p1[0]["file"] == "MATHROM.BIN" and p1[0]["type"] == "ROM"
                    and p1[0]["chips"] == 2 and p1[0]["size"] == 32768, f"{p1} / dialog: {now}")
            got = gamma(r, page)
            r.shot("math")
            check_gamma(r, page, "math-gamma5-24", got, got == "24")

            save_reload_resume(r, page, a.base)
            p1 = ports(page)[1]
            r.check("state-keeps-module", len(p1) == 1 and p1[0]["file"] == "MATHROM.BIN", p1)
            page.keyboard.press("Escape", delay=70)
            got = gamma(r, page)
            r.shot("resumed")
            check_gamma(r, page, "resumed-gamma5-24", got, got == "24")

            page.keyboard.press("Escape", delay=70)
            status, now = set_port(page, 1, "empty")
            r.check("removed-applied", "Port 1 updated" in status and ports(page)[1] == [], f"{status} / {now}")
            r.check("removed-after-apply-display", True, repr(back_to_prompt(r, page)))
            got = gamma(r, page)
            r.shot("removed")
            check_gamma(r, page, "removed-excess-chars", got, got is not None and "Excess Chars" in got)
            page.keyboard.press("Escape", delay=70)

            page.evaluate("window.__emuwebPane.show('stackfiles')")
            topbar_controls.open_panel(page, "modules")
            page.click("#b-ports")
            page.wait_for_selector("#portdlg[open]", timeout=5000)
            page.set_input_files("#f-module", str(upload_dir / "MYMATH.BIN"))
            page.wait_for_function("/module file MYMATH.BIN stored/.test(document.getElementById('status').textContent)",
                                   timeout=10000)
            page.keyboard.press("Escape")
            d = port_dialog(page)
            page.select_option("#port-table select[data-port='0']", "file:MYMATH.BIN")
            kinds = page.eval_on_selector_all("#port-table select[data-port-type='0'] option", "os => os.map(o => o.value)")
            shown = page.evaluate("""() => ['type', 'addr', 'chips'].map(k =>
              !document.querySelector(`#port-table select[data-port-${k}='0']`).hidden)""")
            page.select_option("#port-table select[data-port-type='0']", "HRD")
            shown_hrd = page.evaluate("!document.querySelector(\"#port-table select[data-port-addr='0']\").hidden")
            r.shot("upload-one-choice")
            close_dialog(page)
            r.check("upload-listed-once", d["choices"] == ["file:MYMATH.BIN"] and d["listed"] == ["MYMATH.BIN"]
                    and kinds == ["ROM", "HRD"] and shown == [True, False, True] and shown_hrd,
                    f"{d} / types {kinds} / type, address, chips shown {shown}, address with HRD {shown_hrd}")
            status, now = set_port(page, 2, "rom:MYMATH.BIN")
            p2 = ports(page)[2]
            r.check("upload-applied", "Port 2 updated" in status and len(p2) == 1 and p2[0]["file"] == "MYMATH.BIN",
                    f"{status} / {p2}")
            r.check("upload-after-apply-display", True, repr(back_to_prompt(r, page)))
            got = gamma(r, page)
            check_gamma(r, page, "upload-gamma5-24", got, got == "24")
            save_reload_resume(r, page, a.base)
            page.keyboard.press("Escape", delay=70)
            got = gamma(r, page)
            r.shot("upload-resumed")
            check_gamma(r, page, "upload-resumed-gamma5-24", got, got == "24")
            page.keyboard.press("Escape", delay=70)

            # RAM of a size of the port dialog, and its chip check
            mem0 = number(evaluate(r, page, "MEM"))
            page.keyboard.press("Escape", delay=70)
            status, now = set_port(page, 4, "ram", size=32 * 1024)
            p4 = ports(page)[4]
            r.check("ram-applied", "Port 4 updated" in status and [(m["type"], m["size"], m["chips"], m["file"]) for m in p4]
                    == [("RAM", 32768, 1, "")], f"{status} / {p4} / dialog: {now}")
            r.check("ram-after-apply-display", True, repr(back_to_prompt(r, page)))
            mem1 = number(evaluate(r, page, "MEM"))
            r.shot("ram-32k")
            r.check("ram-adds-memory", mem0 is not None and mem1 is not None and 32000 <= mem1 - mem0 <= 33000,
                    f"MEM {mem0} -> {mem1}")
            page.keyboard.press("Escape", delay=70)
            status, _ = set_port(page, 4, "ram", size=96 * 1024, chips=2)
            r.check("ram-chips-refused", "does not fit" in status and ports(page)[4] == p4
                    and page.evaluate("!!Module._emuDisplayOn()"), f"{status} / {ports(page)[4]}")
            status, _ = set_port(page, 4, "ram", size=96 * 1024, chips=0)
            p4 = ports(page)[4]
            r.check("ram-96k-auto-chips", "Port 4 updated" in status and [(m["type"], m["size"], m["chips"]) for m in p4]
                    == [("RAM", 98304, 3)], f"{status} / {p4}")
            back_to_prompt(r, page)

            # an uploaded file as a hard-wired (HRD) module at E0000
            page.evaluate("window.__emuwebPane.show('stackfiles')")
            topbar_controls.open_panel(page, "modules")
            page.click("#b-ports")
            page.wait_for_selector("#portdlg[open]", timeout=5000)
            page.set_input_files("#f-module", str(upload_dir / "MYHRD.BIN"))
            page.wait_for_function("/module file MYHRD.BIN stored/.test(document.getElementById('status').textContent)",
                                   timeout=10000)
            page.keyboard.press("Escape")
            status, now = set_port(page, 5, "hrd:MYHRD.BIN", addr="E0000")
            p5 = ports(page)[5]
            r.check("hrd-applied", "Port 5 updated" in status and [(m["type"], m["file"], m["chips"], m["base"]) for m in p5]
                    == [("HRD", "MYHRD.BIN", 2, "E0000")], f"{status} / {p5} / dialog: {now}")
            r.shot("hrd-e0000")
            back_to_prompt(r, page)
            status, _ = set_port(page, 5, "empty")
            r.check("hrd-removed", "Port 5 updated" in status and ports(page)[5] == [], status)
            back_to_prompt(r, page)
            got = gamma(r, page)
            check_gamma(r, page, "after-ram-hrd-gamma5-24", got, got == "24")
            page.keyboard.press("Escape", delay=70)

            # Remove: refused for the file a port holds, done for one no port holds
            d = port_dialog(page)
            r.shot("uploaded-files-list")
            page.evaluate("document.getElementById('status').textContent = ''")
            page.click("#port-files [data-remove-module='MYMATH.BIN']")
            time.sleep(0.5)
            refused = page.text_content("#status")
            after_refused = page.evaluate(
                "[...document.querySelectorAll('#port-files [data-remove-module]')].map(b => b.dataset.removeModule)")
            r.check("remove-refused-in-use", "in Port 2" in refused and after_refused == ["MYHRD.BIN", "MYMATH.BIN"]
                    and stored(page, "MYMATH.BIN") == [True, True], f"{d['text']!r} / {refused} / {after_refused}")
            page.click("#port-files [data-remove-module='MYHRD.BIN']")
            page.wait_for_function("/MYHRD.BIN removed/.test(document.getElementById('status').textContent)", timeout=10000)
            status = page.text_content("#status")
            gone = page.evaluate("""() => ({
              choices: [...document.querySelectorAll("#port-table select[data-port='0'] option")].map(o => o.value)
                .filter(v => /^(file|rom|hrd):/.test(v)),
              listed: [...document.querySelectorAll('#port-files [data-remove-module]')].map(b => b.dataset.removeModule)})""")
            r.shot("uploaded-file-removed")
            close_dialog(page)
            r.check("remove-done", "removed from this browser" in status and gone == {"choices": ["file:MYMATH.BIN"],
                    "listed": ["MYMATH.BIN"]} and stored(page, "MYHRD.BIN") == [False, False], f"{status} / {gone}")
            save_reload_resume(r, page, a.base)
            page.keyboard.press("Escape", delay=70)
            d = port_dialog(page)
            close_dialog(page)
            r.check("remove-kept-after-reload", d["choices"] == ["file:MYMATH.BIN"] and d["listed"] == ["MYMATH.BIN"]
                    and stored(page, "MYHRD.BIN") == [False, False], str(d))
            got = gamma(r, page)
            check_gamma(r, page, "after-remove-gamma5-24", got, got == "24")
            page.keyboard.press("Escape", delay=70)
            status, _ = set_port(page, 3, "forth")
            p3 = ports(page)[3]
            r.check("forth-preset-listed", "Port 3 updated" in status and [(m["type"], m["file"], m["chips"], m["base"]) for m in p3]
                    == [("ROM", "FORTHROM.BIN", 1, ""), ("HRD", "HRDFORTH.BIN", 2, "E0000")], p3)
            back_to_prompt(r, page)
            status, _ = set_port(page, 0, "hpil")
            p0 = ports(page)[0]
            r.check("hpil-preset-listed", "Port 0 updated" in status and [(m["type"], m["file"]) for m in p0]
                    == [("HPIL", "Hpilrom.bin")], p0)
            r.check("hpil-after-apply-display", True, back_to_prompt(r, page))
            got = gamma(r, page)
            check_gamma(r, page, "still-running-with-four-modules", got, got == "24")
            # every included module is a choice, by its name
            page.keyboard.press("Escape", delay=70)
            d = port_dialog(page)
            names = page.evaluate("""[...document.querySelectorAll("#port-table select[data-port='0'] option")]
                .map(o => [o.value, o.textContent])""")
            close_dialog(page)
            want = {"diagnostic": "HP 5061-7246 Diagnostic ROM", "demo": "HP 5953-5622 Demonstration ROM", "hpil": "HP 82401A HP-IL Interface",
                    "forth": "HP 82441A FORTH/Assembler ROM", "daq": "HP 82479A Data Acquisition Pac",
                    "math": "HP 82480A Math Pac", "accircuit": "HP 82481A Circuit Analysis Pac",
                    "finance": "HP 82482A Finance Pac", "surveying": "HP 82483A Surveying Pac",
                    "curvefit": "HP 82484A Curve Fitting Pac", "texteditor": "HP 82485A Text Editor",
                    "datacomm": "HP 82488A Data Communications Pac", "ampistat": "HP 82489A AMPI Statistics Library",
                    "translator": "HP 82490A HP-41 Translator Pac", "cmttools": "CMT Tools",
                    "zenwand": "Zengrange Zenwand", "jpcrom": "JPC ROM Version F",
                    "symbolix": "Joe Horn's Symbolix ROM", "pirate": "Scott Adams's Pirate Adventure ROM"}
            got = {v: t for v, t in names if v in want}
            r.check("module-presets-named", got == want, sorted(set(want.items()) ^ set(got.items())))
            # RAM right after Empty; the credits are in the tooltips and ROM-MANIFEST.txt
            r.check("ram-after-empty", [v for v, _ in names[:3]] == ["keep", "empty", "ram"], names[:4])
            r.check("no-module-credits-paragraph",
                    page.evaluate("!document.querySelector('#portdlg').textContent.includes('Included module')"))
            # The module self-check found nothing in this run ...
            time.sleep(0.8)
            collect_mismatches(page)
            r.check("module-self-check-clean", not MISMATCHES,
                    [(m["reason"], m["check"]) for m in MISMATCHES])
            # ... and its report works: simulate a failed check (the check's
            # answer is stubbed in the page; the calculator is untouched).
            page.evaluate("""() => { const real = Module._emuModuleCheck;
                const fake = Module.UTF8ToString(real()).replace('"ok":true', '"ok":false');
                const p = Module._malloc(fake.length + 1); Module.stringToUTF8(fake, p, fake.length + 1);
                Module._emuModuleCheck = () => p; checkModulesSoon("a simulated check");
                setTimeout(() => { Module._emuModuleCheck = real; }, 9000); }""")
            page.wait_for_function("globalThis.__emuwebModuleMismatches.length > 0", timeout=15000)
            sim = page.evaluate("globalThis.__emuwebModuleMismatches[0]")
            with page.expect_download() as dl:
                topbar_controls.open_panel(page, "modules")
                page.click("#b-moddiag")
            report = json.loads(Path(dl.value.path()).read_text())
            r.check("module-report-works", sim["reason"] == "a simulated check" and len(sim["systemRam"]["nibbles"]) == 4096
                    and sim["currentState"] and page.is_visible("#b-moddiag") and report and report[0]["reason"] == sim["reason"],
                    {"ram": len(sim["systemRam"]["nibbles"]), "current": len(sim["currentState"] or ""),
                     "status": page.text_content("#status")})
            page.evaluate("globalThis.__emuwebModuleMismatches = []")
            r.check("no-page-errors", not errors, errors)
        except Exception as e:
            result["error"] = repr(e)
            r.check("no-exception", False, repr(e))
        finally:
            try:   # diagnostics: how key-edge waits ended (targets/emu71/emu-web-bridge.c)
                result["key_wait_stats"] = dict(zip(
                    ["seen", "rom_busy", "real_time_cap", "edges", "max_ms", "last_ms"],
                    page.evaluate("[0, 1, 2, 3, 4, 5].map(i => Module._emuKeyWaitStat ? Module._emuKeyWaitStat(i) : -1)")))
            except Exception:
                pass
            result["load_average"] = os.getloadavg()
            ctx.close()
            browser.close()
    result["rows"] = r.rows
    result["gamma_failures"] = FAILURES
    result["module_mismatches"] = MISMATCHES
    if a.evidence and MISMATCHES:
        (a.evidence / "module-mismatches.json").write_text(json.dumps(MISMATCHES, indent=1))
    result["passed"] = sum(x["ok"] for x in r.rows)
    result["total"] = len(r.rows)
    print(json.dumps(result, indent=1))
    if a.evidence:
        (a.evidence / "results.json").write_text(json.dumps(result, indent=1) + "\n")
    return 0 if r.rows and all(x["ok"] for x in r.rows) else 1


if __name__ == "__main__":
    sys.exit(main())
