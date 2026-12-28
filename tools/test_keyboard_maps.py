#!/usr/bin/env python3
"""Every model's shipped keyboard map types what the browser tests expect, without a browser.

tools/test_keyboard_symbols.py types each symbol on a running calculator and compares the LCD with the
calculator keys the symbol stands for. That is slow (a calculator start and a settle per key) and almost all
of it re-checks the same two things: which calculator buttons a typed key presses in the model's keyboard
map, and what those buttons do. This test checks the first for every model and every case of that test
(kbdScriptLines, kbdParse, kbdRun and calculatorKeyCode of web/app.js, run by node on the model's default
face), so the browser run can stay on one model per calculator family and keyboard-map family.

    python3 tools/test_keyboard_maps.py [--mutate]   (--mutate: the self-test alone)

The self-test drops a button from a copy of a map and checks that the check notices.
"""
import json
import runpy
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# event.code -> (keyCode, character, shifted character)
KEYS = {"Comma": (188, ",", "<"), "Period": (190, ".", ">"), "Digit6": (54, "6", "^"), "Slash": (191, "/", "?"),
        "Quote": (222, "'", '"'), "BracketLeft": (219, "[", "{"), "BracketRight": (221, "]", "}"),
        "Semicolon": (186, ";", ":"), "Backquote": (192, "`", "~"), "Minus": (189, "-", "_"),
        "Equal": (187, "=", "+"), "Backslash": (220, "\\", "|"), "Digit1": (49, "1", "!"), "Digit3": (51, "3", "#"),
        "Tab": (9, "Tab", "Tab"), "Escape": (27, "Escape", "Escape"), "Enter": (13, "Enter", "Enter"),
        "Backspace": (8, "Backspace", "Backspace"), "End": (35, "End", "End"),
        "NumpadMultiply": (106, "*", "*"), "NumpadSubtract": (109, "-", "-"), "NumpadAdd": (107, "+", "+"),
        **{f"F{n}": (111 + n, f"F{n}", f"F{n}") for n in range(1, 13)},
        **{str(d): (48 + d, str(d), str(d)) for d in range(10)},
        **{chr(c).lower(): (c, chr(c).lower(), chr(c)) for c in range(65, 91)}}

# The default face of each model, and its folder.
FACES = {"28s": ("emu42", "real28s-adaptive.kml"), "19bii": ("emu42", "real19bii-adaptive.kml"),
         "17b": ("emu42", "real17b-adaptive.kml"), "17bii": ("emu42", "real17bii-adaptive.kml"),
         "38g": ("emu48", "real38g-adaptive.kml"), "39g": ("emu48", "real39g-adaptive.kml"),
         "39gplus": ("emu48", "real39gp-adaptive.kml"), "39gs": ("emu48", "real39gs-adaptive.kml"),
         "40g": ("emu48", "real40g-adaptive.kml"), "40gs": ("emu48", "real40gs-adaptive.kml"),
         "48s": ("emu48", "real48s-adaptive.kml"), "48sx": ("emu48", "real48sx-adaptive.kml"),
         "48g": ("emu48", "real48g-adaptive.kml"), "48gplus": ("emu48", "real48gp-adaptive.kml"),
         "48gx": ("emu48", "real48gx-adaptive.kml"), "48gii": ("emu48", "real48gii-adaptive.kml"),
         "49g": ("emu48", "real49g-adaptive.kml"), "49gplus": ("emu48", "real49gp-adaptive.kml"),
         "50g": ("emu48", "real50g-adaptive.kml")}
for _model in ("20s", "21s", "10b", "10b-new"):
    FACES[_model] = ("emu42", f"real{_model}-adaptive.kml")
    if _model != "10b-new":
        FACES[f"{_model} photo"] = ("emu42", f"real{_model}-xxxl.kml")
FACES["28c"] = FACES["28s"]   # the 28C and 28S share their map (the browser test types on the 28C's own page)


def event_for(pc):
    """'Shift+Comma' -> the event the page sees; an int is a calculator button, pressed as it is."""
    shift = pc.startswith("Shift+")
    name = pc.removeprefix("Shift+")
    code, plain, shifted = KEYS[name]
    return {"keyCode": code, "key": shifted if shift else plain, "shift": shift}


def load_cases():
    """The case tables of test_keyboard_symbols.py (it imports Playwright, which this check does not need)."""
    fake = types.ModuleType("playwright.sync_api")
    fake.sync_playwright = None
    sys.modules.setdefault("playwright", types.ModuleType("playwright"))
    sys.modules["playwright.sync_api"] = fake
    return runpy.run_path(str(ROOT / "tools" / "test_keyboard_symbols.py"))


def comparisons(tables):
    """model -> [(label, typed PC key, expected PC keys or buttons)]"""
    out = {}
    for model in ("28s", "28c"):
        out[model] = [(f"{model} {s}", k, e) for s, (k, e) in tables["CASES_28"].items()]
    out["19bii"] = [(f"19bii {s}", k, e) for s, (k, e) in tables["CASES_19BII"].items()]
    for model in ("17b", "17bii"):
        out[model] = [(f"{model} {s}", k, [e]) for s, (k, lead, e) in tables["CASES_17B"].items()]
        out[model] += [(f"{model} letter {c}", c.lower(), tables["letters"](c)) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]
    for model in ("38g",):
        out[model] = [(f"{model} {s}", k, e) for s, (k, e) in tables["CASES_38"].items()]
    for model in ("39g", "39gplus", "39gs", "40g", "40gs"):
        out[model] = [(f"{model} {s}", k, e) for s, (k, e) in tables["CASES_39"].items()]
    for model in ("48s", "48sx", "48g", "48gplus", "48gx"):
        out[model] = [(f"{model} {s}", k, ([tables["ALPHA_48"], *b] if alpha else b))
                      for s, (k, b, alpha) in tables["CASES_48"].items()]
    for model in ("48gii", "49g", "49gplus", "50g"):
        out[model] = [(f"{model} {s}", k, ([tables["ALPHA_49"], *b] if alpha else b))
                      for s, (k, b, alpha) in tables["CASES_49"].items()]
    # A to F are printed on the top row of the 20S and 21S. Shift+E is the exponent, the shifted key 32. The 10B has no letters and keeps the keys of 1.0.
    for model in ("20s", "20s photo", "21s", "21s photo"):
        out[model] = [(f"{model} {shift}{c}", shift + c, [51, 32] if shift and c == "e" else [11 + n])
                      for shift in ("", "Shift+") for n, c in enumerate("abcdef")]
        out[model] += [(f"{model} F{n}", f"F{n}", [10 + n]) for n in range(1, 7)]
    for model in ("10b", "10b photo", "10b-new"):
        out[model] = [(f"{model} {c}", c, keys) for c, keys in
                      zip("abcdef", ([26], [33], [24], [], [61, 41], [15]))]
    return out


def collapse(buttons):
    """kbdRun lists a button once per key, so a letter's F1 F1 is [F1]: compare without repeats in a row."""
    return [b for n, b in enumerate(buttons) if n == 0 or buttons[n - 1] != b]


def evaluate(cases, web):
    """Run every case; returns the failures."""
    requests, wanted = [], {}
    for model, rows in cases.items():
        family, face = FACES[model]
        keys, expect = {}, {}
        for label, typed, expected in rows:
            if any(isinstance(e, tuple) for e in expected):
                continue   # a key held while another is clicked needs a browser
            keys[f"typed {label}"] = event_for(typed)
            for n, e in enumerate(expected):
                if not isinstance(e, int):
                    keys[f"{label} #{n} {e}"] = event_for(e)
            expect[label] = (f"typed {label}", [(f"{label} #{n} {e}" if not isinstance(e, int) else e) for n, e in enumerate(expected)])
        requests.append({"model": model, "family": family, "face": face, "keys": list(keys.items())})
        wanted[model] = expect
    run = subprocess.run(["node", str(ROOT / "tools" / "test_keyboard_maps.cjs")], input=json.dumps({"requests": requests}),
                         capture_output=True, text=True, cwd=ROOT)
    if run.returncode:
        return [f"node: {run.stderr.strip()[-400:]}"], 0
    got = json.loads(run.stdout)
    failures, count = [], 0
    for model, expect in wanted.items():
        buttons = got[model]["buttons"]
        if got[model]["scancodes"] < 20:
            failures.append(f"{model}: only {got[model]['scancodes']} scancodes in its keyboard map")
        for label, (typed_key, expected) in expect.items():
            want = []
            for e in expected:
                want += [e] if isinstance(e, int) else buttons[e]
            count += 1
            typed = buttons[typed_key]
            if not typed and want:
                failures.append(f"{label}: the typed key presses nothing")
            elif collapse(typed) != collapse(want):
                failures.append(f"{label}: typed {typed}, the calculator keys are {want}")
    return failures, count


def main():
    tables = load_cases()
    cases = comparisons(tables)
    web = ROOT / "web"
    failures, count = [], 0
    if "--mutate" not in sys.argv[1:]:
        failures, count = evaluate(cases, web)
    # Self-test: the 28S map without the scancode that types "<" must fail.
    kmi = web / "calculators" / "emu42"
    backup = tempfile.mkdtemp()
    victim = None
    try:
        shutil.copytree(kmi, Path(backup) / "emu42")
        victim = kmi / "kb28-us.kmi"
        text = victim.read_bytes()
        mutated = text.replace(b"Scancode 200", b"Scancode 2000", 1)
        if mutated == text:
            failures.append("self-test: no `Scancode 200` in the 28S map to remove")
        else:
            victim.write_bytes(mutated)
            broken, _ = evaluate({"28s": cases["28s"]}, web)
            if not any(f.startswith("28s <") for f in broken):
                failures.append("self-test: a map without the scancode of "<" passed")
    finally:
        if victim is not None:
            victim.write_bytes(text)
        shutil.rmtree(backup, ignore_errors=True)
    for failure in failures:
        print("FAIL", failure)
    print(f"{'FAIL' if failures else 'PASS'} keyboard maps: {count} typed keys on {len(cases)} models"
          + (f", {len(failures)} failures" if failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
