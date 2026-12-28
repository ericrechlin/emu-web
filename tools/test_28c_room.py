#!/usr/bin/env python3
"""HP-28C: what does not fit into the free memory is refused, and the stack stays.
GPL-2.0-or-later.

    python3 tools/test_28c_room.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...]
    python3 tools/test_28c_room.py --lite PACKAGE

When an object does not fit, the Emu28+ core runs the calculator's own clean-up from outside and
puts only a part of the memory back. Then the stack points to places without an object. The page
must look for the room before, for Paste and for Load object. Numbers 77 and 88 are on the stack
and must be there after everything, by their objects in the memory and by a calculation with them.
"""
import sys

import test_two_tabs
from browser_helpers import stack_x
from test_28c_memory import ask, still
from test_two_tabs import enter, expect, main, value

test_two_tabs.LIMIT = 1200
REFUSED = "There isn’t enough free memory. The stack is unchanged. Run MEM, which makes the calculator free unused memory, then try again."
# The free nibbles and the first objects of the stack.
MEMORY = """() => { const read = (at, n) => cc("emuMemRead", "string", ["number", "number"], [at, n]);
    const pointer = at => parseInt([...read(at, 5)].reverse().join(""), 16), top = pointer(0x4F064);
    const depth = (pointer(0x4F069) - top) / 5 - 1;
    return { free: top - pointer(0x4F05F), depth, used: pointer(0x4F05A), stack: Array.from({ length: Math.min(depth, 4) }, (_, i) => read(pointer(top + 5 * i), 21)) }; }"""
CLIPBOARD = """() => { globalThis.prompt = () => globalThis.words;
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { readText: async () => globalThis.words, writeText: async () => {} } }); }"""


def real(digits):
    """A two-digit number as the HP-28C keeps it."""
    return "33920" + "100" + "0" * 10 + digits[1] + digits[0] + "0"


STACK = [real("88"), real("77")]


def begin(tabs):
    page = tabs.open("28c")
    page.evaluate(CLIPBOARD)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=200)
    page.wait_for_timeout(1500)
    still(page)
    for number in ("77", "88"):
        enter(page, number)
    still(page)
    expect(page.evaluate(MEMORY)["stack"], STACK, "the stack at the beginning")
    return page


def paste(page, words):
    page.evaluate("async words => { globalThis.words = words; $('status').textContent = ''; await $('b-paste').onclick(); }", words)
    still(page)
    return page.evaluate("$('status').textContent")


def load(page, data):
    said = page.evaluate("""async data => { $('status').textContent = ''; await loadObject(new File([new Uint8Array(data)], "object.hp")); return $('status').textContent; }""", list(data))
    still(page)
    return said


def refused(page, said, before, what):
    expect(said, REFUSED, f"{what}: the page's message")
    after = page.evaluate(MEMORY)
    expect(after, before, f"{what}: the memory")


def whole(page, what):
    """Both numbers, by the memory, by Copy, and by the calculator."""
    expect(page.evaluate(MEMORY)["stack"], STACK, f"{what}: the stack")
    expect(value(page), "88", f"{what}: Copy")
    expect(ask(page, "dup2 min"), "77", f"{what}: the smaller one")
    expect(page.evaluate(MEMORY)["stack"], STACK, f"{what}: the stack after the calculation")


def drop(page):
    enter(page, "drop")
    still(page)


def text_there(page, size, what):
    after = page.evaluate(MEMORY)
    length = format(2 * size + 5, "05X")[::-1]
    expect((after["depth"], after["stack"][0][:10], after["stack"][1:3]), (3, "E4A20" + length, STACK), f"{what}: the text and the stack")


def case_too_long(tabs):
    page = begin(tabs)
    for size in (300000, 80000):
        before = page.evaluate(MEMORY)
        said = paste(page, "x" * size)
        if size == 300000:
            expect(said, "The text is too long. Nothing was pasted.", "the page's message")
        else:
            refused(page, said, before, f"{size} characters pasted")
        refused(page, load(page, b"x" * size), before, f"a file of {size} characters")
        whole(page, f"after {size} characters")
    if not tabs.lite:
        # The Debugger shows another memory: the page still looks at the processor's.
        for view in (1, 3):
            page.evaluate("view => Mod._emuMemSetMap(view)", view)
            pasted, loaded = paste(page, "x" * 80000), load(page, b"x" * 80000)
            small = paste(page, "55")
            page.evaluate("Mod._emuMemSetMap(0)")
            expect((pasted, loaded, value(page)), (REFUSED, REFUSED, "55"), f"with memory view {view}")
            drop(page)
            whole(page, f"with memory view {view}, {small!r}")
    # An object file: the header of the HP-28C and a text of 90,000 characters.
    before = page.evaluate(MEMORY)
    nibbles = "E4A20" + format(180005, "05X")[::-1] + "87" * 90000
    refused(page, load(page, b"HPHP28-C" + bytes(int(nibbles[i + 1] + nibbles[i], 16) for i in range(0, len(nibbles), 2))), before, "a large object")
    whole(page, "after a large object")


def case_clean_up(tabs):
    """A text that fits only once the dropped one before it is gone: MEM makes the room."""
    page = begin(tabs)
    size = int(page.evaluate(MEMORY)["free"] * 0.3)
    for put, name in ((lambda c: paste(page, c * size), "Paste"), (lambda c: load(page, c.encode() * size), "Load object")):
        ask(page, "mem")
        said = put("x")
        assert "enough" not in said, f"{name}: {said}"
        text_there(page, size, name)
        drop(page)
        before = page.evaluate(MEMORY)
        assert before["free"] < 2 * size + 10, f"VOID: the calculator tidied up by itself, {before}"
        refused(page, put("y"), before, f"{name} before MEM")
        whole(page, f"{name} before MEM")
        ask(page, "mem")
        said = put("y")
        assert "enough" not in said, f"{name} after MEM: {said}"
        text_there(page, size, f"{name} after MEM")
        drop(page)
        whole(page, f"{name} after MEM")


def case_short(tabs):
    """Texts of 2,000 characters, pasted and dropped, until one has no room, and ten more after MEM.
    Often the calculator tidies up by itself at DROP."""
    page = begin(tabs)
    told = None
    for number in range(80):
        before = page.evaluate(MEMORY)
        said = paste(page, "x" * 2000)
        if said == REFUSED:
            told = number if told is None else told
            expect(page.evaluate(MEMORY), before, f"text {number}: the memory")
            whole(page, f"text {number}")
            ask(page, "mem")
            said = paste(page, "x" * 2000)
        text_there(page, 2000, f"text {number}")
        drop(page)
        expect(page.evaluate(MEMORY)["stack"], STACK, f"after text {number}")
        if told is not None and number >= told + 10:
            break
    print(f"      {number + 1} texts, the first without room was number {told}", flush=True)
    assert told is not None, "VOID: there always was room"


def case_full(tabs):
    """Texts take nearly all memory: then a number is refused too. After DROP and MEM it fits."""
    page = begin(tabs)
    ask(page, "mem")
    texts = []
    while (free := page.evaluate(MEMORY)["free"]) >= 37 + 211:      # the calculator frees a little after each one
        assert len(texts) < 12, f"VOID: still {free} nibbles free"
        size = max(1, (free - 10 - 211) // 2)
        said = paste(page, "x" * size)
        assert "enough" not in said, f"a text of {size} characters that just fits: {said}"
        texts.append(size)
    before = page.evaluate(MEMORY)
    expect(before["depth"], len(texts) + 2, "the texts and the numbers")
    print(f"      texts of {texts} characters, {before['free']} nibbles left", flush=True)
    refused(page, paste(page, "123"), before, "a number without room")
    refused(page, load(page, b"x"), before, "a file without room")
    for _ in texts:
        drop(page)
    ask(page, "mem")
    room = page.evaluate(MEMORY)
    said = paste(page, "123")
    print(f"      after DROP and MEM {room['free']} nibbles, 123: {said!r}", flush=True)
    if "pasted into" in said:
        expect(value(page), "123", f"the number with room, {room}")
        drop(page)
    else:      # the calculator can still be without room: then it must say so and keep the numbers
        expect(said, REFUSED, f"the number, {room}")
    whole(page, "at the end")


def case_busy(tabs):
    """While a program runs nothing is pasted, and the page says why."""
    page = begin(tabs)
    page.locator("#screen").focus()
    enter(page, "1 5000 start next")
    assert page.evaluate("Mod._emuIsAsleep()") == 0, "VOID: no program runs"
    page.evaluate("async () => { globalThis.words = 'abc'; $('status').textContent = ''; await $('b-paste').onclick(); }")
    said = page.evaluate("$('status').textContent")
    assert page.evaluate("Mod._emuIsAsleep()") == 0, "VOID: the program has ended"
    still(page, 200)
    expect(said, "Nothing was pasted because the calculator is busy. Try again when it has finished.", "the page's message")
    whole(page, "after the program")


if __name__ == "__main__":
    sys.exit(1 if main({"too-long": case_too_long, "clean-up": case_clean_up, "short": case_short, "full": case_full, "busy": case_busy}, {}) else 0)
