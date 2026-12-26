#!/usr/bin/env python3
"""Reset leaves in the calculator what its question says.
GPL-2.0-or-later.

    python3 tools/test_reset_memory.py http://127.0.0.1:8000/ [--model 71b]

A value, a small program and an angle mode are stored by the calculator's keys
and read back through Copy, before Reset and after it. The page's question must
name what is gone and promise only what is still there. At the end a Factory
reset must lose all of it: a reading that survives that shows nothing.
"""
import argparse
import sys

from playwright.sync_api import sync_playwright

from browser_helpers import finish_memory_recovery

READY = "() => globalThis.__emuwebReady && C.docAvail()"
POINT = """id => {
    const [x, y] = faceButtonRects().get(id), box = canvas.getBoundingClientRect();
    return [box.left + x * box.width / canvas.width, box.top + y * box.height / canvas.height];
}"""
COPY = """async () => {
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    lastCopied = null;
    cc("emuStackCopy", null, [], []);
    for (let i = 0; i < 50 && lastCopied === null; ++i) await wait(20);
    return (lastCopied || "").trim();
}"""

# The keys, by the faceplate's numbers; a text is a line typed into the HP-71B.
# Stored: A = 5, a program that gives 7 x 8, and an angle mode that is not the
# first one. Read: the value, the program's result, and the sine of 1.
KEYS_28 = dict(store=([53, 31, 41, 111, 51], [162, 42, 161, 43, 161, 55, 31, 41, 134, 51], [136, 111, 114, 31]),
               value=[111, 31], program=[134, 31], setting=[62, 161, 141, 123, 132, 31])
KEYS_48 = dict(store=([73, 51, 31, 61, 11, 32], [71, 85, 62, 94, 63, 75, 51, 31, 61, 34, 32], [61, 61, 36, 11, 14, 51]),
               value=[61, 11, 51], program=[61, 34, 51], setting=[82, 51, 41])
KEYS_50 = dict(store=([83, 105, 43, 71, 11, 32], [91, 95, 72, 104, 73, 75, 105, 43, 71, 44, 32], [71, 71, 14, 15, 21, 105]),
               value=[71, 11, 105], program=[71, 44, 105], setting=[92, 103, 105, 53])
MODELS = {
    "28c": KEYS_28, "28s": KEYS_28,
    "42s": dict(store=([53, 21, 72, 72], [61, 33, 12], [71, 61, 74], [42, 31, 43, 55], [71]),
                value=[22, 72, 72], program=[61, 16, 73, 72, 72, 72, 72, 74], setting=[62, 24]),
    "20s": dict(store=([53, 21, 62], [61, 24], [51, 26, 61, 41, 11], [42, 55, 43, 74, 61, 26], [51, 26]),
                value=[71, 22, 62], program=[41, 11], setting=[71, 62, 23]),
    "48gx": KEYS_48, "48sx": KEYS_48, "48g": KEYS_48,
    "50g": KEYS_50, "49g+": KEYS_50, "48gii": KEYS_50,
    "71b": dict(store=("EDIT T", "10 DISP 7*8", "A=5", "RADIANS"), value="A", program="RUN T", setting="SIN(1)"),
}
RADIANS, DEGREES = 0.8414709848, 0.0174524064


def press(page, keys):
    if isinstance(keys, str):
        page.evaluate("text => { cc('emuSetPasteText', null, ['string'], [text]); cc('emuStackPaste', null, [], []); }", keys)
        page.wait_for_timeout(500)
        page.locator("#screen").focus()
        page.keyboard.press("Enter", delay=150)
    else:
        for key in keys:
            x, y = page.evaluate(POINT, key)
            page.mouse.click(x, y, delay=140)
            page.wait_for_timeout(230)
    page.wait_for_timeout(700)


def number(page):
    """What Copy gives, as a number; None if it is none."""
    text = page.evaluate(COPY)
    try:
        return float(text)
    except ValueError:
        return None


def is_near(actual, wanted):
    return actual is not None and abs(actual - wanted) < 5e-4


def readings(page, plan, angle):
    kept = {}
    for name, wanted in (("value", 5), ("program", 56), ("setting", angle)):
        press(page, plan[name])
        kept[name] = is_near(number(page), wanted)
    return kept


def reset(page, button):
    page.mouse.move(2, 2)
    page.click("#b-reset")
    page.click(button)
    question = page.inner_text("#confirm-text")
    assert page.evaluate("document.activeElement.id") == "confirm-cancel", "Cancel has the focus"
    page.click("#confirm-ok")
    page.wait_for_timeout(4500)
    return question


def promised(question):
    """What the question says is kept."""
    if "clears everything" in question:
        assert "Choose Save state as first" in question, question
        return dict(value=False, program=False, setting=False, stack=False)
    if "It clears the stack. Programs, variables and settings are kept." in question:
        return dict(value=True, program=True, setting=True, stack=False)
    if "Its memory is kept." in question:
        return dict(value=True, program=True, setting=True, stack=True)
    return {}


def wake(page, model, fresh):
    """Switch the calculator on; a new one asks its question first."""
    if fresh and model[:2] in ("48", "49", "50"):
        finish_memory_recovery(page, rpn=model in ("50g", "49g+", "48gii"))
        return
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=200)
    page.wait_for_timeout(2500)


def check(browser, base, model):
    plan = MODELS[model]
    angle = DEGREES if plan is KEYS_50 else RADIANS     # each the one a new calculator does not have
    page = browser.new_page(viewport={"width": 900, "height": 1100})
    slug = model.replace("+", "plus")
    page.goto(f"{base.rstrip('/')}/?build=coop&sessions=off#{slug}")
    page.wait_for_function(READY, timeout=120_000)
    page.wait_for_timeout(4000)
    assert page.evaluate("currentModel.modelId").lower() == model
    wake(page, model, True)
    for keys in plan["store"]:
        press(page, keys)
    before = readings(page, plan, angle)
    assert all(before.values()), f"{model}: not stored: {before}"
    question = reset(page, "#b-soft-reset")
    wake(page, model, False)
    left = is_near(number(page), angle)     # the sine that was shown before
    after = dict(readings(page, plan, angle), stack=left)
    reset(page, "#b-new")
    wake(page, model, True)
    control = readings(page, plan, angle)
    page.close()
    good = after == promised(question) and not any(control.values())
    print(f"{'PASS' if good else 'FAIL'} {model}: {question!r}; kept {after}; after Factory reset {control}", flush=True)
    return good


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", help="address of the site")
    parser.add_argument("--model", choices=MODELS, action="append")
    args = parser.parse_args()
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        results = [check(browser, args.base, model) for model in args.model or ("20s", "28c", "42s", "48gx", "50g", "71b")]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
