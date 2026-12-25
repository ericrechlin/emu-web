#!/usr/bin/env python3
"""A ROM file of the user's own: a wrong one is refused, and there is a way back.
GPL-2.0-or-later.

    python3 tools/test_own_rom.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...]
    python3 tools/test_own_rom.py --lite PACKAGE
"""
import sys

from test_two_tabs import SETTLED, answer, choose, enter, expect, hide, leave, main, question, start, value

ADD = """async ([name, size, kind]) => {
    // noise: as many random bytes; packed, expanded: this model's own ROM
    const own = Mod.FS.readFile(`${ASSET_DIR}/${currentModel.rom}`);
    let bytes = own, seed = 7;
    if (kind === "expanded") bytes = Uint8Array.from({ length: own.length * 2 }, (_, i) => i & 1 ? own[i >> 1] >> 4 : own[i >> 1] & 15);
    if (kind === "noise") bytes = Uint8Array.from({ length: size }, () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) >> 16);
    if (kind === "low") bytes = Uint8Array.from({ length: size }, (_, i) => i * 7 & 15);
    await addRomFiles([new File([bytes], name)]);
    await persistQueue;
    const stored = Mod.FS.analyzePath("/persist/roms").exists ? Mod.FS.readdir("/persist/roms").filter(f => !/^\\.+$/.test(f)) : [];
    return [romSource(currentModel.rom), stored, $("status").textContent];
}"""


def again(tabs, page):
    page.reload()
    tabs.wait(page)


def back(tabs, page, last_saved=None):
    """Use included ROM, as a user finds it; last_saved answers the question about the calculator."""
    assert page.evaluate("!!$('b-rom-included') && !$('b-rom-included').hidden"), "the page has no way back to the included ROM"
    with page.expect_navigation(timeout=30000):
        page.evaluate("$('b-rom-included').click()")
        assert question(page, "included ROM"), "no question"
        answer(page, True)
        if last_saved is not None:
            assert question(page, "as it is now"), "no question about the calculator"
            page.locator("#confirm-ok" if last_saved else "#confirm-cancel").click()
    tabs.wait(page)
    expect(page.evaluate("[romSource(currentModel.rom), $('b-rom-included').hidden]"), ["bundled", True], "after the way back")


def case_sizes(tabs):
    page = tabs.open()
    start(page, "111")
    for size, kind in ((65535, "noise"), (32768, "noise"), (131072, "noise"), (2048, "noise"), (65536, "low"), (262144, "low")):
        source, stored, text = page.evaluate(ADD, ["HP42S.ROM", size, kind])
        expect([source, stored], ["bundled", []], f"{size} bytes, {kind}")
        assert str(size) in text and ("131072" if kind == "low" else "65536") in text, f"the message does not name the sizes: {text}"
    again(tabs, page)
    expect(value(page), "111", "the calculator")


def case_right(tabs):
    """The packed and the expanded ROM are taken, also in lower case, and the calculator goes on."""
    page = tabs.open()
    start(page, "111")
    for kind in ("packed", "expanded"):
        source, stored, text = page.evaluate(ADD, ["hp42s.rom", 0, kind])
        expect([source, stored], ["user", ["HP42S.ROM"]], f"the {kind} ROM ({text})")
        again(tabs, page)
        expect(page.evaluate("romSource(currentModel.rom)"), "user", "after a reload")
        expect(value(page), "111", f"on the {kind} ROM")
    enter(page, "222")
    back(tabs, page, last_saved=False)
    expect(value(page), "222", "the calculator as it was")


def case_noise(tabs):
    """Noise of the right size cannot be told from a ROM: the calculator comes back as last saved."""
    page = tabs.open()
    start(page, "111")
    expect(page.evaluate(ADD, ["HP42S.ROM", 65536, "noise"])[0], "user", "noise of the right size")
    again(tabs, page)
    back(tabs, page, last_saved=True)
    expect(value(page), "111", "the calculator")


def case_name(tabs):
    """The size counts for the name the file gets."""
    page = tabs.open()
    page.evaluate("""([name, size]) => {
        globalThis.adding = addRomFiles([new File([new Uint8Array(size).fill(0x5a)], name)]).then(() => { adding = null; });
    }""", ["HP17B.ROM", 98304])
    assert question(page, "Store this ROM as"), "no question about the name"
    answer(page, True)
    page.wait_for_function("() => adding === null")
    expect(page.evaluate("romSource(currentModel.rom)"), "bundled", "the ROM of another model")
    assert "65536" in page.locator("#status").text_content(), "the message does not name the size"


def stored_before(page, rom, size):
    """What version 1.0 left: a file of any size under the ROM's name."""
    page.evaluate("""async ([rom, size]) => {
        await persistBytes(`roms/${rom}`, Uint8Array.from({ length: size }, (_, i) => i * 151 >> 3));
    }""", [rom, size])
    page.evaluate(SETTLED)


def case_from_10(tabs):
    """A wrong file from version 1.0 goes; the saved calculators, also of other models, stay."""
    page = tabs.open("48gx")
    start(page, "123", "48gx")
    choose(page, "42s")
    page.wait_for_function("() => currentModel?.modelId === '42S' && C.docAvail()")
    page.wait_for_timeout(1500)
    start(page, "456")
    choose(page, "48gx")
    page.wait_for_function("() => currentModel?.modelId === '48GX' && C.docAvail()")
    page.wait_for_timeout(1500)
    stored_before(page, "rom.48g", 2048)
    hide(page)
    page.close()
    page = tabs.ctx.new_page()
    page.goto(f"{tabs.base}#48gx", wait_until="domcontentloaded")
    page.wait_for_function("() => globalThis.__emuwebReady", timeout=120000)
    page.wait_for_timeout(3000)
    running = page.evaluate("!!currentModel?.modelId && !!C.docAvail()")
    print(f"  with 2048 bytes as rom.48g: {'running' if running else 'not started'} | {page.locator('#status').text_content()}")
    back(tabs, page, last_saved=True if running else None)
    expect(value(page), "123", "the calculator")
    choose(page, "42s")
    page.wait_for_function("() => currentModel?.modelId === '42S' && C.docAvail()")
    page.wait_for_timeout(1500)
    expect(value(page), "456", "the other calculator")


def case_flash(tabs):
    """The 50g's ROM file is kept under another name among the included ones."""
    page = tabs.open("50g")
    source, _, text = page.evaluate(ADD, ["rom.49g", 1048576, "noise"])
    expect(source, "bundled", "1 MB as rom.49g")
    assert "2097152" in text, text
    source, _, text = page.evaluate(ADD, ["rom.49g", 0, "packed"])
    expect(source, "user", f"the 50g's own ROM ({text})")


if __name__ == "__main__":
    sys.exit(1 if main({"sizes": case_sizes, "right": case_right, "noise": case_noise},
                       {"name": case_name, "from-1.0": case_from_10, "flash": case_flash}) else 0)
