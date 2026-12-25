#!/usr/bin/env python3
"""The HP-28C keeps its stack when the emulation pauses for the first time.
GPL-2.0-or-later.

    python3 tools/test_28c_memory.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...]
    python3 tools/test_28c_memory.py --lite PACKAGE

The faceplates have two 32 KB memory modules. 24 numbers are on the stack
before the page saves for the first time; their sum afterwards tells whether
all of them are still there. The display alone does not: it shows the old
numbers until the next key.
"""
import sys

from test_two_tabs import choose, enter, expect, hide, main, show, value

POINT = """id => {
    const [x, y] = faceButtonRects().get(id), box = canvas.getBoundingClientRect();
    return [box.left + x * box.width / canvas.width, box.top + y * box.height / canvas.height];
}"""


def fill(page):
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=200)
    page.wait_for_timeout(1500)
    for number in range(1, 25):
        enter(page, str(number * 11))


def total(page, where):
    enter(page, "7")
    for _ in range(24):
        x, y = page.evaluate(POINT, 75)     # the + key; the PC keyboard's does not reach it
        page.mouse.click(x, y, delay=140)
        page.wait_for_timeout(300)
    page.wait_for_timeout(600)
    expect(value(page), str(11 * 300 + 7), f"the sum of the stack {where}")


def reset(page, button):
    page.evaluate("button => $(button).click()", button)
    page.locator("#confirm-ok").click()
    page.wait_for_timeout(5500)


def case_new(tabs):
    page = tabs.open("28c")
    fill(page)
    hide(page)
    show(page)
    total(page, "after the tab was hidden")


def case_reload(tabs):
    page = tabs.open("28c")
    fill(page)
    page.reload()
    tabs.wait(page)
    total(page, "after a reload")


def case_switch(tabs):
    page = tabs.open("28c")
    fill(page)
    for model in ("42s", "28c"):
        choose(page, model)
        page.wait_for_function("id => currentModel?.modelId.toLowerCase() === id && C.docAvail()", arg=model, timeout=60000)
        page.wait_for_timeout(2500)
    total(page, "after another calculator and back")


def case_factory_reset(tabs):
    page = tabs.open("28c")
    reset(page, "b-new")
    fill(page)
    hide(page)
    show(page)
    total(page, "after Factory reset and a hidden tab")


def case_reset(tabs):
    page = tabs.open("28c")
    reset(page, "b-soft-reset")
    fill(page)
    hide(page)
    show(page)
    total(page, "after Reset and a hidden tab")


if __name__ == "__main__":
    sys.exit(1 if main({"new": case_new, "reload": case_reload, "factory-reset": case_factory_reset},
                       {"reset": case_reset, "switch": case_switch}) else 0)
