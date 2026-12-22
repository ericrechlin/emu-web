#!/usr/bin/env python3
"""No typed key is lost on a slow computer.
GPL-2.0-or-later.

    python3 tools/test_slow_computer_keys.py http://127.0.0.1:8000/ [--model 17bii] [--slow 6] [--words 6]

The page is slowed with DevTools CPU throttling (Chromium only), in the
single-thread build, where the calculator gets its time from the page. On the
HP 17BII a letter is two presses of a menu key; for A, G, L, Q and V it is the
same key twice. After each letter the menu must be back at the groups of
letters: when a press was lost it is not.

On the other models one typed character is shift and a key, pressed by the
page faster than anyone types. A line of them is typed at full speed and then
on the slowed page: both must look the same.
"""
import argparse

from playwright.sync_api import sync_playwright

from test_keyboard_symbols import Calculator

WORD = "vaglqtsz"
# Model: what is typed, and how many times slower the page runs.
LINES = {"38g": (["Semicolon"] * 12, 40),
         "28c": (["Shift+Comma", "Shift+Period"] * 8, 48)}
# The menu labels, in the lower part of the LCD, once the page has drawn them.
MENU = """async () => {
  for (let frame = 0; frame < 2; frame++) await new Promise(done => requestAnimationFrame(done));
  const w = Mod._getScreenWidth(), h = Mod._getScreenHeight();
  const top = Mod._getScreenPositionY() + Math.floor(h * 0.56);
  return ctx.getImageData(Mod._getScreenPositionX(), top, w, Math.floor(h * 0.42)).data.join();
}"""


def line(browser, base, model, slow):
    """The LCD after the line of characters, typed on a page that runs slower."""
    calculator = Calculator(browser, base, model)
    calculator.press("Escape", "Escape")
    calculator.page.wait_for_timeout(1000)
    empty = calculator.lcd()
    devtools = calculator.page.context.new_cdp_session(calculator.page)
    devtools.send("Emulation.setCPUThrottlingRate", {"rate": slow})
    calculator.press(*LINES[model][0])
    devtools.send("Emulation.setCPUThrottlingRate", {"rate": 1})
    calculator.settle()
    calculator.page.wait_for_timeout(1000)
    typed = calculator.lcd()
    assert typed != empty, f"{model}: typing changes nothing on the LCD"
    calculator.page.close()
    return typed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--model", choices=("17bii", *LINES), default="17bii")
    parser.add_argument("--slow", type=float, help="how many times slower the page runs")
    parser.add_argument("--words", type=int, default=6)
    args = parser.parse_args()
    if args.model in LINES:
        slow = args.slow or LINES[args.model][1]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            same = line(browser, args.base, args.model, 1) == line(browser, args.base, args.model, slow)
            browser.close()
        print(f"{args.model}: {len(LINES[args.model][0])} characters typed with the page {slow:g} times slower:",
              "the same line as at full speed" if same else "NOT the line typed at full speed")
        return 0 if same else 1
    args.slow = args.slow or 6
    typed, lost = 0, []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        calculator = None
        for word in range(args.words):
            if calculator is None:
                calculator = Calculator(browser, args.base, "17bii")
                calculator.press("F2", "Escape", "F12", "F12", "F5", "F4", "Escape")  # ENGL; SOLVE, NEW
                groups = calculator.page.evaluate(MENU)
                devtools = calculator.page.context.new_cdp_session(calculator.page)
            for letter in WORD:
                devtools.send("Emulation.setCPUThrottlingRate", {"rate": args.slow})
                calculator.press(letter)
                devtools.send("Emulation.setCPUThrottlingRate", {"rate": 1})
                typed += 1
                calculator.settle()
                if calculator.page.evaluate(MENU) != groups:
                    lost.append(letter)
                    calculator.page.close()
                    calculator = None  # what follows would be typed into the wrong menu
                    break
            else:
                calculator.press("Escape")
        browser.close()
    print(f"{typed} letters typed with the page {args.slow:g} times slower, {len(lost)} lost: {' '.join(lost)}")
    return 1 if lost or typed < len(WORD) else 0


if __name__ == "__main__":
    raise SystemExit(main())
