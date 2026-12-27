#!/usr/bin/env python3
"""The save of a closing tab does not arrive: the whole calculator is there on the next visit all the same.
GPL-2.0-or-later.

    python3 tools/test_closing_miss.py http://127.0.0.1:8000/ [--browser firefox] [--models 28c 42s 48gx 50g 71b]

A new calculator is saved. Then a value, a program and an angle mode are stored by its keys and numbers are left on the
stack, while the regular save is held back, so that the browser's storage has only the older calculator. The tab closes
as a user closes it, and the save it sends is

held     behind another one that never ends
refused  by the browser, as is every other write to its database

The storage must then still have the older save, or the round shows nothing (VOID). The next visit must have the stack,
the value, the program and the angle mode. It saves; then another model is opened and closed, and after that nothing
older may be back.
"""
import argparse
import shutil
import sys
import tempfile
import time
import traceback

from playwright.sync_api import sync_playwright

from browser_helpers import finish_memory_recovery, wait_condition
from test_back_to_1_0 import REFUSE
from test_closing_save import STORED, close_tab
from test_reset_memory import DEGREES, KEYS_50, MODELS, RADIANS, is_near, number, press, readings
from test_two_tabs import SETTLED, enter

HELD = "() => { persistQueue = new Promise(() => {}); }"
COPY = "() => Object.keys(localStorage).filter(key => /:checkpoint/.test(key)).length"
READY = "id => { try { return globalThis.__emuwebReady && C.docAvail() && currentModel.modelId.toLowerCase() === id; } catch { return false; } }"


class Void(Exception):
    """The round does not show what it is about."""


def open_model(ctx, base, model, errors):
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    page.goto(f"{base}#{model.replace('+', 'plus')}", wait_until="domcontentloaded")
    wait_condition(page, READY, arg=model, timeout=120000)
    page.wait_for_timeout(2500)
    return page


def add_up(page, model):
    """The sum of 111, 222 and 333 on the stack; ENTER leaves the last one twice on the HP-42S."""
    for _ in range(3 if model == "42s" else 2):
        if model in ("28c", "42s"):
            press(page, [75])       # the + key; not every map has it on the PC's
        else:
            page.locator("#screen").focus()
            page.keyboard.press("+", delay=140)
            page.wait_for_timeout(700)
    return number(page)


def leave_numbers(page):
    for typed in ("111", "222", "333"):
        enter(page, typed)


def content(page, model, plan, angle, stack):
    found = {}
    if stack:
        found["last number"] = is_near(number(page), 333)
        total = add_up(page, model)
        found["stack"] = is_near(total, 999 if model == "42s" else 666)
        if not found["stack"]:
            print(f"  the sum of the stack is {total}", flush=True)
    found.update(readings(page, plan, angle))
    return found


def wrong(found):
    return [name for name, good in found.items() if not good]


def round_of(ctx, base, model, how, label):
    plan, errors = MODELS[model], []
    angle = DEGREES if plan is KEYS_50 else RADIANS     # each the one a new calculator does not have
    stack = model != "71b"
    page = open_model(ctx, base, model, errors)
    if model[:2] in ("48", "49", "50"):
        finish_memory_recovery(page, rpn=plan is KEYS_50)
    else:
        page.locator("#screen").focus()
        page.keyboard.press("Escape", delay=200)
        page.wait_for_timeout(2500)
    assert page.evaluate("saveSession()"), "VOID: the new calculator is not saved"
    page.evaluate(SETTLED)
    page.evaluate("() => { regularSave.running = true; }")
    path = page.evaluate("sessionPath(currentModel.modelId)")
    for keys in plan["store"]:
        press(page, keys)
    # Read once without any closing: what the next visit must have can be read this way.
    if stack:
        leave_numbers(page)
    before = content(page, model, plan, angle, stack)
    if wrong(before):
        raise Void(f"not there before the close: {wrong(before)}")
    if stack:
        leave_numbers(page)
        if not is_near(number(page), 333):
            raise Void("the numbers are not on the stack")
    page.evaluate(HELD if how == "held" else REFUSE)
    closing = time.time() * 1000
    close_tab(page)
    time.sleep(2)
    look = ctx.new_page()
    look.goto(base + "style.css")
    stored, copies = look.evaluate(STORED % path), look.evaluate(COPY)
    look.close()
    if not 0 < stored < closing - 5:
        raise Void(f"the closing save arrived: {stored - closing:.0f} ms")
    print(f"  {label}: the stored save is {(closing - stored) / 1000:.0f} s older than the close, {copies} quick copies", flush=True)

    page = open_model(ctx, base, model, errors)
    asked = page.evaluate("$('confirmdlg').open ? $('confirm-title').textContent + ' | ' + $('confirm-text').textContent : ''")
    if asked:
        return f"the next visit asks: {asked[:200]}"
    found = content(page, model, plan, angle, stack)
    if wrong(found):
        return f"the next visit lacks {wrong(found)}"
    try:
        wait_condition(page, "([path, closing]) => +Mod.FS.stat(path).mtime > closing", arg=[path, closing], timeout=30000)
    except Exception:
        return "the next visit does not save"
    if stack:
        enter(page, "777")
    page.wait_for_timeout(2500)
    page.evaluate(SETTLED)
    close_tab(page)
    other = open_model(ctx, base, "42s" if model != "42s" else "28c", errors)
    other.evaluate(SETTLED)
    close_tab(other)
    page = open_model(ctx, base, model, errors)
    found = dict({"new number": is_near(number(page), 777)} if stack else {}, **readings(page, plan, angle))
    page.evaluate("() => { saveSession = async () => false; }")
    page.close()
    if wrong(found):
        return f"after another model an older calculator is back, without {wrong(found)}"
    return f"page errors {errors[:2]}" if errors else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--models", nargs="+", choices=MODELS, default=["28c", "42s", "48gx", "50g", "71b"])
    parser.add_argument("--how", nargs="+", choices=("held", "refused"), default=["held", "refused"])
    args = parser.parse_args()
    passed = failed = void = 0
    with sync_playwright() as playwright:
        for model in args.models:
            for how in args.how:
                label = f"{args.browser} {model} {how}"
                profile = tempfile.mkdtemp(prefix="emu-web-miss-")
                ctx = getattr(playwright, args.browser).launch_persistent_context(profile, viewport=dict(width=1200, height=1100))
                try:
                    fault = round_of(ctx, args.base.rstrip("/") + "/", model, how, label)
                    passed, failed = passed + (not fault), failed + bool(fault)
                    print(f"{'FAIL' if fault else 'PASS'} {label}{': ' + fault if fault else ''}", flush=True)
                except Void as reason:
                    void += 1
                    print(f"VOID {label}: {reason}", flush=True)
                except Exception as error:
                    failed += 1
                    print(f"FAIL {label}: {str(error).splitlines()[0][:250]} ({traceback.extract_tb(error.__traceback__)[-1].lineno})", flush=True)
                finally:
                    ctx.close()
                    shutil.rmtree(profile, ignore_errors=True)
    print(f"{passed} passed, {failed} failed, {void} void, {args.browser}")
    return 1 if failed or void or not passed else 0


if __name__ == "__main__":
    sys.exit(main())
