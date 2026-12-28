#!/usr/bin/env python3
"""Typed symbols and letters reach the calculator keys that print them.

Every case types on the PC keyboard and compares the LCD with what the same
calculator keys give when pressed through their own PC bindings.

    python3 tools/test_keyboard_symbols.py http://127.0.0.1:8000/
"""
import argparse
from pathlib import Path
import string
from tempfile import gettempdir

from playwright.sync_api import sync_playwright

READY = "() => window.__emuwebReady && C.docAvail() && faceLoading.hidden"
ASLEEP = "() => Mod._emuIsAsleep()"
# The darkest each pixel gets in a second, so a blinking cursor
# cannot make two equal displays differ. The page draws the LCD once a frame:
# on a slow page the canvas still shows the display before the last key, so
# two frames pass first.
LCD = """async () => {
  await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
  const x = Mod._getScreenPositionX(), y = Mod._getScreenPositionY();
  const w = Mod._getScreenWidth(), h = Mod._getScreenHeight();
  const darkest = new Uint8Array(w * h).fill(255);
  for (let sample = 0; sample < 7; sample++) {
    const data = ctx.getImageData(x, y, w, h).data;
    for (let i = 0; i < darkest.length; i++)
      darkest[i] = Math.min(darkest[i], (data[4 * i] + data[4 * i + 1] + data[4 * i + 2]) / 3);
    await new Promise(done => setTimeout(done, 140));
  }
  return darkest.join();
}"""

# What is typed, as PC keys of a US layout, then the PC keys that press the
# calculator keys it stands for. Tab is each calculator's shift key.
CLAMSHELL = {"<": ("Shift+Comma", ["Tab", "y"]), ">": ("Shift+Period", ["Tab", "z"]),
             "^": ("Shift+Digit6", ["Tab", "NumpadMultiply"])}
CASES_28 = CLAMSHELL | {"?": ("Shift+Slash", ["Tab", "Shift+Backquote"]), '"': ("Shift+Quote", [21, 153])}
CASES_19BII = CLAMSHELL | {
    "'": ("Quote", ["Tab", "q"]), '"': ("Shift+Quote", ["Tab", "r"]),
    "{": ("Shift+BracketLeft", ["Tab", "i"]), "}": ("Shift+BracketRight", ["Tab", "j"]),
    "[": ("BracketLeft", ["Tab", "k"]), "]": ("BracketRight", ["Tab", "l"]),
    ";": ("Semicolon", ["Tab", "g"])}
# The 17B and 17BII: the key, the PC keys that lead to where it shows, and the
# function key of STO, RCL, DSP, PRT or EXIT. PRT alone only prints, so it is
# typed after shift, where it opens the PRINTER menu.
CASES_17B = {
    "[": ("BracketLeft", [], "F7"), "]": ("BracketRight", [], "F8"),
    ";": ("Semicolon", [], "F10"), "'": ("Quote", ["Tab"], "F11"),
    "`": ("Backquote", ["F10"], "F12")}


# The 39G and 40G family. A number is a calculator key clicked on the face:
# (-), which prints ";" after Alpha, has no other PC key.
MINUS_SIGN = 104
EEX_42S = 34  # the E key of the 42S, clicked on the face
CASES_39 = {
    ";": ("Semicolon", ["Backquote", MINUS_SIGN]), ":": ("Shift+Semicolon", ["Backquote", "Period"]),
    "{": ("Shift+BracketLeft", ["Tab", "8"]), "}": ("Shift+BracketRight", ["Tab", "9"]),
    "[": ("BracketLeft", ["Tab", "5"]), "]": ("BracketRight", ["Tab", "6"]),
    "!": ("Shift+Digit1", ["Tab", "NumpadMultiply"]), "\\": ("Backslash", [MINUS_SIGN]),
    "-": ("Minus", ["NumpadSubtract"]), "+": ("Shift+Equal", ["NumpadAdd"])}
# The 38G. "-X" is also on the letter I, and "," on Y.
CASES_38 = {
    ";": ("Semicolon", ["Tab", "y"]), ":": ("Shift+Semicolon", ["Period"]),
    "{": CASES_39["{"], "}": CASES_39["}"], "[": CASES_39["["], "]": CASES_39["]"],
    "\\": ("Backslash", ["i"]), "-": CASES_39["-"], "+": CASES_39["+"]}


def letters(chosen):
    """A letter on the 17B is its group's menu key and then its place in it."""
    groups = ["ABCDE", "FGHI", "JKLM", "NOPQ", "RSTUV", "WXYZ"]
    presses = []
    for letter in chosen:
        group = next(g for g in groups if letter in g)
        presses += [f"F{groups.index(group) + 1}", f"F{group.index(letter) + 1}"]
    return presses


class Calculator:
    def __init__(self, browser, base, model):
        # A graphing model's editor draws its boxes a moment after it looks idle.
        self.graphing = model[0] in "34" and model not in SERIES and model != "42s"
        self.pause = 450 if self.graphing or model in SERIES else 120
        model, skin = SERIES.get(model, (model, None))
        self.page = browser.new_page(viewport={"width": 900, "height": 1100})
        self.page.goto(f"{base.rstrip('/')}/?build=coop&sessions=off#{model}", wait_until="commit")
        self.page.wait_for_function(READY, timeout=120_000)
        if skin:
            self.page.evaluate("async kml => { await selectKml(kml) }", skin)
            self.page.wait_for_function(READY, timeout=120_000)
        self.settle()
        self.page.locator("#screen").focus()

    def settle(self):
        self.page.wait_for_timeout(self.pause)
        self.page.wait_for_function(ASLEEP, timeout=30_000)

    def press(self, *keys):
        for key in keys:
            if isinstance(key, tuple):  # ("held", PC modifier key, calculator key)
                self.hold(key[1], key[2])
                continue
            if isinstance(key, int):
                self.click(key)
            elif key.startswith("burst:"):  # typed without waiting for the calculator
                self.page.keyboard.type(key.removeprefix("burst:"), delay=15)
                self.page.wait_for_timeout(1500)
            else:
                self.page.keyboard.press(key, delay=60)
            self.settle()

    def hold(self, pc_key, button):
        """The calculator key clicked while the PC key for a modifier is down."""
        self.page.keyboard.down(pc_key)
        self.page.wait_for_timeout(500)  # it does not sleep while a key is down
        self.click(button)
        self.page.wait_for_timeout(700)
        self.page.keyboard.up(pc_key)
        self.settle()

    def click(self, button):
        x, y = self.page.evaluate("""button => {
          const [x, y] = new Map(__emuwebButtonRects()).get(button);  // its center
          const view = canvas.getBoundingClientRect(), scale = view.width / canvas.width;
          return [view.x + scale * x, view.y + scale * y];
        }""", button)
        self.page.mouse.click(x, y, delay=60)
        self.page.locator("#screen").focus()

    def alpha(self):
        """The annunciator register: bit 0 is Shift, bit 2 is Alpha."""
        return int(self.page.evaluate("Mod.UTF8ToString(Mod._emuMemRead(0x10B, 1))"), 16) & 5

    def reset(self, clear):
        if self.graphing and self.alpha() & 4:
            self.press("F5")  # off again, whether locked or for one letter
            if self.alpha() & 4:
                self.press("Backquote")
        if self.graphing and self.alpha() & 1:
            self.press("Tab")
        self.press(*clear)

    def lcd(self):
        return self.page.evaluate(LCD)


def same(failures, label, calculator, clear, typed, expected):
    """typed and expected are lists of PC keys; both start from a cleared state."""
    calculator.reset(clear)
    blank = calculator.lcd()
    calculator.press(*expected)
    want = calculator.lcd()
    calculator.reset(clear)
    calculator.press(*typed)
    got = calculator.lcd()
    if want == blank:
        failures.append(f"{label}: the reference keys changed nothing")
        calculator.page.screenshot(path=Path(gettempdir()) / f"blank {label.replace(chr(92), 'backslash')}.png")
    elif got != want:
        failures.append(f"{label}: the LCD differs from the calculator keys")
        calculator.page.screenshot(path=Path(gettempdir()) / f"keyboard {label.replace('\\', 'backslash')}.png")


def clamshell(calculator, model, cases):
    failures = []
    clear = ["Escape"]
    if model == "19bii":
        calculator.press("F6", "F5")  # ENG, then SOLVE: type an equation
        clear = ["Tab", "Backspace"]
    for symbol, (key, expected) in cases.items():
        same(failures, f"{model} {symbol}", calculator, clear, [key], expected)
        # With the calculator's shift already on, the result is the same.
        same(failures, f"{model} {symbol} after shift", calculator, clear, ["Tab", key], expected)
    # Nothing stays down: each of two presses types its character.
    same(failures, f"{model} twice", calculator, clear, [cases["<"][0]] * 2, cases["<"][1] * 2)
    return failures


def scientific(calculator, model):
    """A to F are printed on the top row of the 20S and 21S. The PC keys press these six keys in every mode.
    Shift+E enters an exponent."""
    failures = []
    page = calculator.page
    fresh = page.url

    def restart():
        page.goto("about:blank")
        page.goto(fresh, wait_until="commit")
        page.wait_for_function(READY, timeout=120_000)
        calculator.settle()
        page.locator("#screen").focus()
        calculator.press("Escape")

    def result(*keys):
        """The LCD on a new calculator: a sum adds up and a power waits, so nothing may be left over."""
        restart()
        calculator.press(*keys)
        return calculator.lcd()

    def caps(code, key_code):
        """2, a letter with Caps Lock on, 3 =: the keyboard of the test has no lock state, so the page gets the events."""
        restart()
        calculator.press("2")
        for kind in ("keydown", "keyup"):
            page.evaluate("""([kind, code, keyCode]) => { const e = new KeyboardEvent(kind, { key: code.slice(3), code, keyCode,
              which: keyCode, bubbles: true, cancelable: true, modifierCapsLock: true }); document.activeElement.dispatchEvent(e); }""",
                          [kind, code, key_code])
            page.wait_for_timeout(120)
        calculator.settle()
        calculator.press("3", "Equal")
        return calculator.lcd()

    names = page.evaluate("async () => { const s = kbdParse(await kbdScriptLines(Mod.UTF8ToString(Mod._getCurrentKml())));"
                          " return [...kbdButtonNames(s)] }")
    names = dict((button, labels) for button, labels in names)
    for button, letter in enumerate("ABCDEF", 11):
        if letter not in names.get(button, []):
            failures.append(f"{model} label of key {button}: {names.get(button)}, not {letter}")
        # In a power, 3 = shows that the key arrived, also where it waits for a second number.
        rest = result("2", "3", "Equal")
        for typed in (letter.lower(), *([f"Shift+Key{letter}"] if letter != "E" else [])):
            want, got = result("2", button, "3", "Equal"), result("2", typed, "3", "Equal")
            if want == rest:
                failures.append(f"{model} key {button}: the reference key changed nothing")
            if got != want:
                failures.append(f"{model} {typed}: the LCD differs from key {button}")
        # Shifted with the calculator's own shift key.
        if result(51, button) != result(51, letter.lower()):
            failures.append(f"{model} shift {letter}: the LCD differs from shift and key {button}")
    # 2 Shift+E 3 = is 2000, also when the calculator's own shift is already on.
    want = result(*"2000", "Equal")
    for keys in (["Shift+KeyE"], [51, "Shift+KeyE"], [51, 32]):
        if result("2", *keys, "3", "Equal") != want:
            failures.append(f"{model} 2 {keys} 3: not 2000")
    # Caps Lock alone changes nothing. A browser reports E for the key, without Shift.
    if caps("KeyE", 69) != result("2", 15, "3", "Equal"):
        failures.append(f"{model} Caps Lock and e: the LCD differs from key 15")
    # Shift comes or goes while E is down: E does what it did when it went down, and nothing stays pressed.
    for order, keys in ((("+KeyE", "+Shift", "-KeyE", "-Shift"), [15]), (("+KeyE", "+Shift", "-Shift", "-KeyE"), [15]),
                        (("+Shift", "+KeyE", "-Shift", "-KeyE"), [51, 32])):
        want = result("2", *keys, "3", "Equal")
        restart()
        calculator.press("2")
        for event in order:
            (page.keyboard.down if event[0] == "+" else page.keyboard.up)(event[1:])
            page.wait_for_timeout(200)
        calculator.settle()
        calculator.press("3", "Equal")
        if calculator.lcd() != want:
            failures.append(f"{model} {' '.join(order)}: the LCD differs from the calculator keys {keys}")
    # The key stays down as long as the PC key.
    face = """button => { const [x, y] = new Map(__emuwebButtonRects()).get(button), c = document.createElement('canvas');
      c.width = c.height = 40; c.getContext('2d').drawImage(canvas, x - 20, y - 20, 40, 40, 0, 0, 40, 40);
      return c.toDataURL(); }"""
    restart()
    for button, letter in enumerate("abcdef", 11):
        up = page.evaluate(face, button)
        page.keyboard.down(letter)
        page.wait_for_timeout(800)
        down = page.evaluate(face, button)
        page.keyboard.up(letter)
        page.wait_for_timeout(400)
        if down == up or page.evaluate(face, button) != up:
            failures.append(f"{model} {letter}: key {button} is not held with the PC key")
    if model == "20s":
        restart()
        calculator.press(51, 52)  # blue shift, 4
        assert int(calculator.page.evaluate("cc('emuMemRead', 'string', ['number','number'], [0xa022,1])"), 16) & 8, "HEX is off"
        for i, letter in enumerate("abcdef", 1):
            same(failures, f"{model} HEX {letter}", calculator, ["Escape"], [letter], [10 + i])
            same(failures, f"{model} HEX F{i}", calculator, ["Escape"], [f"F{i}"], [10 + i])
    return failures


# The 48 series and the 49G family: the calculator keys for each character,
# and whether it is one of the Alpha characters.
LEFT_48, RIGHT_48, ALPHA_48 = 71, 81, 61
CASES_48 = {
    '"': ("Shift+Quote", [RIGHT_48, 85], False), "#": ("Shift+Digit3", [RIGHT_48, 65], False),
    ":": ("Shift+Semicolon", [RIGHT_48, 95], False), "_": ("Shift+Minus", [RIGHT_48, 75], False),
    "=": ("Equal", [LEFT_48, 92], False), "-": ("Minus", [85], False), "+": ("Shift+Equal", [95], False),
    "!": ("Shift+Digit1", [LEFT_48, 54], True), "<": ("Shift+Comma", [LEFT_48, 83], True),
    ">": ("Shift+Period", [RIGHT_48, 83], True), "?": ("Shift+Slash", [LEFT_48, 55], True)}
LEFT_49, RIGHT_49, ALPHA_49 = 81, 91, 71
CASES_49 = {
    ":": ("Shift+Semicolon", [LEFT_49, 103], False), "_": ("Shift+Minus", [RIGHT_49, 85], False),
    '"': ("Shift+Quote", [RIGHT_49, 75], False), "=": ("Equal", [RIGHT_49, 62], False),
    ";": ("Semicolon", [("held", "Tab", 104)], False),
    "-": ("Minus", [85], False), "+": ("Shift+Equal", [95], False),
    "!": ("Shift+Digit1", [RIGHT_49, 93], True), "<": ("Shift+Comma", [RIGHT_49, 63], True),
    ">": ("Shift+Period", [RIGHT_49, 64], True), "?": ("Shift+Slash", [RIGHT_49, 94], True),
    "#": ("Shift+Digit3", [LEFT_49, 94], False)}
# Hosted page address, and the face where it differs from that model's default.
SERIES = {"48s": ("48sx", "real48s-adaptive.kml"), "48sx": ("48sx", None), "48g": ("48g", None),
          "48gplus": ("48gx", "real48gp-adaptive.kml"), "48gx": ("48gx", None), "48gii": ("48gii", None),
          "49g": ("49g", None), "49gplus": ("49gplus", None), "50g": ("50g", None)}


def series(calculator, model):
    """Characters typed on the stack's command line, with Alpha off and locked."""
    failures = []
    old = model in ("48s", "48sx", "48g", "48gplus", "48gx")
    cases, alpha, right = (CASES_48, ALPHA_48, RIGHT_48) if old else (CASES_49, ALPHA_49, RIGHT_49)
    calculator.press("F6")
    clear = ["Escape"] * 3
    for symbol, (key, buttons, is_alpha) in cases.items():
        expected = [alpha, *buttons] if is_alpha else buttons
        same(failures, f"{model} {symbol}", calculator, clear, [key], expected)
        locked = [alpha, alpha, *buttons]
        same(failures, f"{model} {symbol} with Alpha locked", calculator, clear, [alpha, alpha, key], locked)
    # Ctrl+Z is UNDO, here of a dropped number. DEL with Right Shift clears.
    undo = 33 if old else 41
    # CLEAR is Left Shift DEL on the 48, Right Shift backspace on the 49G.
    dropped = [*clear, LEFT_48 if old else right, 54 if old else 45, "5", "Enter", "Backspace"]
    same(failures, f"{model} Ctrl+Z", calculator, dropped, ["Control+z"], [right, undo])
    return failures


def under_alpha(failures, calculator, model, clear, cases, symbols):
    """With Alpha on, these keys would type letters: it is turned off first."""
    for symbol in symbols:
        key, expected = cases[symbol]
        for state, prefix in (("after Alpha", ["Backquote"]), ("with Alpha locked", ["F5"]),
                              ("with Alpha locked, shifted", ["F5", "Tab"])):
            # Alpha lock stays on for what follows, and shows.
            after = ["F5"] if prefix[0] == "F5" else []
            same(failures, f"{model} {symbol} {state}", calculator, clear, [*prefix, key],
                 [*expected, *after])
            if prefix[0] == "F5" and not calculator.alpha() & 4:
                failures.append(f"{model} {symbol}: Alpha lock was lost {state}")


def graphing(calculator, model):
    """Typing into a NOTE, where the printed characters show."""
    failures = []
    aplet_note = ["Tab", "End"]  # Shift APLET on the 39G family, Shift VAR on the 38G
    calculator.press("F6", *aplet_note)  # OK on Memory Clear
    clear = ["Tab", "Backspace", "F6"]  # Shift DEL, then YES
    if model == "38g":
        for symbol, (key, expected) in CASES_38.items():
            same(failures, f"{model} {symbol}", calculator, clear, [key], expected)
            if expected[0] == "Tab":
                same(failures, f"{model} {symbol} after shift", calculator, clear, ["Tab", key], expected)
        under_alpha(failures, calculator, model, clear, CASES_38, ";:{}[]\\")
        return failures
    for symbol, (key, expected) in CASES_39.items():
        same(failures, f"{model} {symbol}", calculator, clear, [key], expected)
        if symbol in "{}[]!;:":
            same(failures, f"{model} {symbol} after shift", calculator, clear, ["Tab", key], expected)
    under_alpha(failures, calculator, model, clear, CASES_39, "{}[]!\\")
    # Alpha is sent only while it is off.
    for symbol, key, under_lock in ((";", "Semicolon", MINUS_SIGN), (":", "Shift+Semicolon", "Period")):
        same(failures, f"{model} {symbol} after Alpha", calculator, clear,
             ["Backquote", key], ["Backquote", under_lock])
        for state, prefix in (("locked", ["F5"]), ("locked, shifted", ["F5", "Tab"])):
            same(failures, f"{model} {symbol} with Alpha {state}", calculator, clear,
                 [*prefix, key, key], ["F5", under_lock, under_lock])
            if calculator.alpha() != 4:
                failures.append(f"{model} {symbol}: Alpha lock was lost when {state}")
        # Typed faster than the calculator redraws, each still prints.
        same(failures, f"{model} {symbol} three times", calculator, clear,
             ["burst:" + symbol * 3], ["Backquote", under_lock] * 3)
    return failures


def business(calculator, model):
    failures = []
    calculator.press("F2")  # ENGL
    home = ["Escape", "F12", "F12"]  # CLR, then EXIT to the main menu
    for symbol, (key, lead, expected) in CASES_17B.items():
        same(failures, f"{model} {symbol}", calculator, [*home, *lead], [key], [expected])
    calculator.press(*home, "F5", "F4")  # SOLVE, NEW: type an equation
    alphabet = string.ascii_uppercase
    for part in (alphabet[:9], alphabet[9:18], alphabet[18:]):
        same(failures, f"{model} letters {part}", calculator, ["Escape"],
             [letter.lower() for letter in part], letters(part))
    return failures


def rpn42(calculator, model):
    """The 42S types letters through its ALPHA menus, as the 17BII does; its E key is on the backquote."""
    failures = []
    calculator.press("Escape")  # leave the memory-cleared message
    # CLEAR (shift, backspace) and CLA empty the ALPHA register; CLST empties the stack.
    clear_alpha = ["Escape", "Tab", "Backspace", "F5", "Escape"]
    clear_stack = ["Escape", "Tab", "Backspace", "F4", "Escape"]
    alpha = ["Tab", "Enter"]
    alphabet = string.ascii_uppercase
    for part in (alphabet[:9], alphabet[9:18], alphabet[18:]):
        same(failures, f"{model} letters {part}", calculator, clear_alpha,
             alpha + [letter.lower() for letter in part], alpha + letters(part))
    # Shift changes nothing: the letter is still typed.
    same(failures, f"{model} shifted letters", calculator, clear_alpha,
         alpha + ["Shift+KeyH", "Shift+KeyP"], alpha + letters("HP"))
    # The E key (EEX) is on the backquote.
    same(failures, f"{model} E key", calculator, clear_stack, ["1", "Backquote", "2"], ["1", EEX_42S, "2"])
    return failures


MODELS = ("28s", "28c", "19bii", "17b", "17bii", "20s", "21s", "42s", "38g", "39g", "39gplus", "39gs", "40g", "40gs", *SERIES)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", choices=("chromium", "firefox"), action="append")
    parser.add_argument("--model", choices=MODELS, action="append")
    args = parser.parse_args()
    failures = []
    with sync_playwright() as playwright:
        for name in args.browser or ("chromium", "firefox"):
            browser = getattr(playwright, name).launch()
            for model in args.model or MODELS:
                calculator = Calculator(browser, args.base, model)
                if model == "19bii":
                    found = clamshell(calculator, model, CASES_19BII)
                elif model in SERIES:
                    found = series(calculator, model)
                elif model == "42s":
                    found = rpn42(calculator, model)
                elif model in ("20s", "21s"):
                    found = scientific(calculator, model)
                elif model[0] in "34":
                    found = graphing(calculator, model)
                elif model.startswith("28"):
                    found = clamshell(calculator, model, CASES_28)
                else:
                    found = business(calculator, model)
                print("FAIL" if found else "ok  ", name, model, flush=True)
                failures += [f"{name} {failure}" for failure in found]
                calculator.page.close()
            browser.close()
    for failure in failures:
        print(failure)
    print(f"{len(failures)} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
