#!/usr/bin/env python3
"""An opened state never replaces a calculator without a question.
GPL-2.0-or-later.

    python3 tools/test_open_state.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...]
    python3 tools/test_open_state.py --lite PACKAGE
"""
import sys
from pathlib import Path

from test_two_tabs import Tabs, answer, choose, enter, expect, hide, leave, main, question, show, start, told, value

BYTES = """() => {
    if (C.fileSaveAs("/tmp/for-the-test") !== 1) throw new Error("not saved");
    return Array.from(savedStateBytes("/tmp/for-the-test"));
}"""
DROP = """([name, bytes]) => {
    const data = new DataTransfer();
    data.items.add(new File([Uint8Array.from(bytes)], name));
    $("face-frame").dispatchEvent(new DragEvent("drop", { dataTransfer: data, bubbles: true, cancelable: true }));
}"""


def give(page, state, name="given.e42"):
    page.evaluate("status('')")
    if not state:
        # Firefox can stall on an empty Playwright upload. Give the same
        # change handler an actual zero-length browser File.
        page.evaluate("""name => {
            const input = $("f-state"), data = new DataTransfer();
            data.items.add(new File([], name));
            input.files = data.files;
            if (input.files[0].size !== 0) throw new Error("expected an empty file");
            input.dispatchEvent(new Event("change", { bubbles: true }));
        }""", name)
        return
    page.locator("#f-state").set_input_files(dict(name=name, mimeType="application/octet-stream", buffer=bytes(state)))


def opened(page, name="given.e42"):
    page.wait_for_function("name => $('status').textContent === `opened ${name}`", arg=name, timeout=30000)
    page.wait_for_function("() => C.docAvail()")
    page.wait_for_timeout(1200)


def asked(page, model):
    text = question(page, "Replace")
    assert text, f"no question before the {model} is replaced"
    assert model in text.split("|")[0], f"the question does not name the {model}: {text}"
    return text


def check_download(page):
    assert question(page, "Check that the file is in your downloads"), "no chance to check the download"
    expect(page.locator("#confirm-ok").text_content(), "Open the other file", "explicit open")
    expect(page.evaluate("document.activeElement.id"), "confirm-cancel", "the default after saving")


def save_as_file(page):
    with page.expect_download() as download:
        page.locator("#confirm-save").click()
    data = Path(download.value.path()).read_bytes()
    check_download(page)
    answer(page, True)
    return data


def donor(tabs, number, model="42s"):
    """The state file of a calculator from another browser."""
    other = Tabs(tabs.ctx.browser, tabs.base, tabs.lite)
    page = other.open(model)
    start(page, number, model)
    state = page.evaluate(BYTES)
    other.ctx.close()
    return state


def new_model(page, model, number=None):
    choose(page, model)
    page.wait_for_function("model => currentModel?.modelId.toLowerCase() === model && C.docAvail()", arg=model)
    page.wait_for_timeout(1500)
    if number:
        start(page, number, model)


def case_same(tabs):
    """The calculator on the screen: Cancel, Escape, the file, and the file opened again."""
    state = donor(tabs, "321")
    page = tabs.open()
    start(page, "222")
    give(page, state)
    asked(page, "42S")
    answer(page, False)
    expect(value(page), "222", "after Cancel")
    give(page, state)
    asked(page, "42S")
    page.keyboard.press("Escape")
    page.wait_for_timeout(600)
    expect(value(page), "222", "after Escape")
    enter(page, "223")
    give(page, state)
    asked(page, "42S")
    file = save_as_file(page)
    opened(page)
    expect(value(page), "321", "the opened state")
    give(page, file)
    asked(page, "42S")
    answer(page, True)
    opened(page)
    expect(value(page), "223", "the file of the replaced calculator")
    leave(page)
    expect(value(tabs.open()), "223", "the next visit")


def case_refused_download(tabs):
    """Starting a download that the browser refuses never authorizes Open."""
    state = donor(tabs, "321")
    refused = Tabs(tabs.ctx.browser, tabs.base, tabs.lite, downloads=False)
    try:
        page = refused.open()
        start(page, "223")
        give(page, state)
        asked(page, "42S")
        with page.expect_download():
            page.locator("#confirm-save").click()
        page.wait_for_timeout(1500)
        before = value(page)
        waiting = page.locator("#confirmdlg").is_visible()
        if waiting:
            check_download(page)
            page.keyboard.press("Enter")
            page.locator("#confirmdlg").wait_for(state="hidden")
        leave(page)
        expect([before, value(refused.open())], ["223", "223"], "refused download and next visit")
        assert waiting, "no decision after the refused download"
        assert not refused.errors, refused.errors
    finally:
        refused.ctx.close()


def case_untouched(tabs):
    """Nothing is lost with a new calculator that nobody has used."""
    state = donor(tabs, "321")
    page = tabs.open()
    give(page, state)
    opened(page)
    expect(value(page), "321", "the opened state")


def case_one_key(tabs):
    """Not saved yet, but used."""
    state = donor(tabs, "321")
    page = tabs.open()
    page.locator("#screen").focus()
    page.keyboard.press("7", delay=90)
    give(page, state)
    asked(page, "42S")


def case_drop(tabs):
    state = donor(tabs, "321")
    page = tabs.open()
    start(page, "222")
    page.evaluate(DROP, ["given.e42", state])
    asked(page, "42S")
    answer(page, False)
    expect(value(page), "222", "after Cancel")
    page.evaluate(DROP, ["given.e42", state])
    asked(page, "42S")
    answer(page, True)
    opened(page)
    expect(value(page), "321", "the dropped state")


def case_refused(tabs):
    """A file that is no state of this family, or is cut in its head, is refused without a question."""
    state = donor(tabs, "321")
    page = tabs.open()
    start(page, "222")
    for name, wrong in (("noise", [7] * 5000), ("no signature", [0] * 16 + state[16:]), ("cut", state[:40]), ("empty", [])):
        give(page, wrong)
        page.wait_for_function("() => /fail/.test($('status').textContent)")
        assert not page.evaluate("$('confirmdlg').open"), f"a question for a file that cannot be opened: {name}"
    expect(value(page), "222", "after the refused files")
    # Cut further on: only the core sees that. The calculator stays.
    give(page, state[:len(state) // 2])
    asked(page, "42S")
    answer(page, True)
    page.wait_for_function("() => /fail/.test($('status').textContent)")
    expect(value(page), "222", "after a cut file")


def case_no_memory(tabs):
    """A 48 state whose main memory has the size 0 is damaged: refused, and the calculator stays."""
    state = donor(tabs, "321", "48gx")
    at = 24 + int.from_bytes(bytes(state[16:20]), "little")
    assert int.from_bytes(bytes(state[at + 8:at + 12]), "little") == 128, "not the size of port 0"
    page = tabs.open("48gx")
    start(page, "222", "48gx")
    give(page, state[:at + 8] + [0] * 4 + state[at + 12:], "given.e48")
    page.wait_for_function("() => /fail/.test($('status').textContent)")
    assert not page.evaluate("$('confirmdlg').open"), "a question for a file that cannot be opened"
    expect(value(page), "222", "after the damaged file")
    # The same as the calculator the browser holds: set aside and offered, not run and saved over.
    bad = state[:at + 8] + [0] * 4 + state[at + 12:]
    page.evaluate("""async bytes => { await saveSession(); saveSession = async () => false; saveWhenIdle = () => {}; await persistQueue;
        Mod.FS.writeFile(sessionPath("48GX"), Uint8Array.from(bytes)); if (!await syncPersist()) throw new Error("not stored");
        for (const key of Object.keys(localStorage)) if (/checkpoint/.test(key)) localStorage.removeItem(key); }""", bad)
    page.close()
    page = tabs.open("48gx")
    page.wait_for_function("() => /set aside/.test($('status').textContent)", timeout=30000)
    kept = page.evaluate("""() => Mod.FS.readdir(`${PERSIST}/sessions`).filter(f => /set-aside/.test(f)).map(f => [...Mod.FS.readFile(`${PERSIST}/sessions/${f}`)])""")
    assert kept == [bad], "the damaged calculator was not kept as it was"


def case_closed(tabs):
    """The tab is closed while the question stands."""
    state = donor(tabs, "321")
    page = tabs.open()
    start(page, "222")
    give(page, state)
    asked(page, "42S")
    leave(page)
    expect(value(tabs.open()), "222", "the next visit")


def case_closed_after_save(tabs):
    """Closing the tab while checking a download leaves the original saved."""
    state = donor(tabs, "321")
    page = tabs.open()
    start(page, "223")
    give(page, state)
    asked(page, "42S")
    with page.expect_download():
        page.locator("#confirm-save").click()
    check_download(page)
    leave(page)
    expect(value(tabs.open()), "223", "closed after Save as a file")


def case_small(tabs):
    """360 px wide, with the keyboard alone."""
    state = donor(tabs, "321")
    page = tabs.open()
    page.set_viewport_size(dict(width=360, height=640))
    start(page, "222")
    give(page, state)
    asked(page, "42S")
    for button in ("#confirm-save", "#confirm-ok", "#confirm-cancel"):
        box = page.locator(button).bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= 360 and box["y"] + box["height"] <= 640, (button, box)
        fits = page.evaluate("s => document.querySelector(s).scrollWidth <= document.querySelector(s).clientWidth + 1", button)
        assert fits, f"{button} is cut"
    expect(page.evaluate("document.activeElement.id"), "confirm-cancel", "the button that Enter presses")
    page.keyboard.press("Shift+Tab")
    expect(page.evaluate("document.activeElement.id"), "confirm-ok", "one back")
    page.keyboard.press("Shift+Tab")
    expect(page.evaluate("document.activeElement.id"), "confirm-save", "two back")
    with page.expect_download():
        page.keyboard.press("Enter")
    check_download(page)
    expect(value(page), "222", "while checking the file")
    page.keyboard.press("Tab")
    expect(page.evaluate("document.activeElement.id"), "confirm-ok", "the next button")
    page.keyboard.press("Enter")
    opened(page)
    expect(value(page), "321", "the opened state")


def case_storage_full(tabs):
    """The browser stores nothing: the file comes from the calculator itself."""
    state = donor(tabs, "321")
    page = tabs.open()
    start(page, "222")
    page.evaluate("""() => {
        IDBObjectStore.prototype.put = () => { throw new DOMException("refused", "QuotaExceededError"); };
        Storage.prototype.setItem = () => { throw new DOMException("refused", "QuotaExceededError"); };
    }""")
    enter(page, "223")
    give(page, state)
    asked(page, "42S")
    file = save_as_file(page)
    opened(page)
    give(page, file)
    asked(page, "42S")
    answer(page, True)
    opened(page)
    expect(value(page), "223", "the file")


def case_resume(tabs):
    page = tabs.open()
    start(page, "111")
    with page.expect_download():
        page.evaluate("$('b-save').click()")
    page.wait_for_function("() => /saved for Resume state/.test($('status').textContent)")
    enter(page, "222")
    page.evaluate("$('b-resume').click()")
    asked(page, "42S")
    answer(page, False)
    expect(value(page), "222", "after Cancel")
    page.evaluate("$('b-resume').click()")
    asked(page, "42S")
    file = save_as_file(page)
    opened(page, "saved state")
    expect(value(page), "111", "the resumed state")
    give(page, file)
    asked(page, "42S")
    answer(page, True)
    opened(page)
    expect(value(page), "222", "the file of the replaced calculator")


def case_other_model(tabs):
    """The state of a 48SX while a 48GX runs: the saved 48SX is the one that goes, and the one in the file."""
    state = donor(tabs, "321", "48sx")
    page = tabs.open("48sx")
    start(page, "555", "48sx")
    new_model(page, "48gx", "777")
    give(page, state, "given.e48")
    text = asked(page, "48SX")
    assert "48GX on the screen stays saved" in text, f"wrong saved calculator: {text}"
    answer(page, False)
    expect([page.evaluate("currentModel.modelId"), value(page)], ["48GX", "777"], "after Cancel")
    # A skin that is not here: the type in the file names the model.
    length = int.from_bytes(bytes(state[16:20]), "little")
    unknown = state[:20] + list(b"x" * (length - 4) + b".kml") + state[20 + length:]
    give(page, unknown, "given.e48")
    asked(page, "48SX")
    answer(page, False)
    give(page, state, "given.e48")
    asked(page, "48SX")
    file = save_as_file(page)
    opened(page, "given.e48")
    expect([page.evaluate("currentModel.modelId"), value(page)], ["48SX", "321"], "the opened state")
    give(page, file, "given.e48")
    asked(page, "48SX")
    answer(page, True)
    opened(page, "given.e48")
    expect(value(page), "555", "the file has the calculator that was replaced")
    new_model(page, "48gx")
    expect(value(page), "777", "the calculator that was on the screen")


def case_other_model_new(tabs):
    """No saved calculator of that model: no question."""
    state = donor(tabs, "321", "48sx")
    page = tabs.open("48gx")
    start(page, "777", "48gx")
    give(page, state, "given.e48")
    opened(page, "given.e48")
    expect(value(page), "321", "the opened state")
    new_model(page, "48gx")
    expect(value(page), "777", "the calculator that was on the screen")


def case_two_tabs(tabs):
    """Tab A saved the 42S last; tab B, loaded before, opens a state: A's stays stored."""
    state = donor(tabs, "321")
    b = tabs.open()
    start(b, "111")
    hide(b)
    a = tabs.open()
    enter(a, "222")
    leave(a)
    # Both editions can warn on an idle save. Return to the tab and answer
    # its question before typing or opening the file.
    show(b)
    told(b)
    answer(b, False)
    enter(b, "333")
    expect(value(b), "333", "the 42S still running in tab B")
    give(b, state)
    assert question(b, "without saving"), "tab B does not say that another tab has saved"
    answer(b, True)
    assert not question(b, "Replace", 1), "two questions for one loss"
    opened(b)
    expect(value(b), "321", "the opened state")
    enter(b, "444")
    leave(b)
    expect(value(tabs.open()), "222", "the calculator that tab A saved")


def case_two_tabs_leave(tabs):
    """After Stay here, only the other tab's 48GX stays saved when we open a 48SX."""
    state = donor(tabs, "321", "48sx")
    b = tabs.open("48sx")
    start(b, "555", "48sx")
    new_model(b, "48gx", "111")
    hide(b)
    a = tabs.open("48gx")
    enter(a, "222")
    leave(a)
    show(b)
    told(b)
    answer(b, False)
    enter(b, "333")
    expect(value(b), "333", "the 48GX on the screen")
    give(b, state, "given.e48")
    assert question(b, "without saving"), "no warning about leaving the 48GX"
    answer(b, True)
    text = asked(b, "48SX")
    assert "other tab’s" in text and "48GX stays saved" in text and "on the screen stays saved" not in text, text
    answer(b, True)
    opened(b, "given.e48")
    expect(value(b), "321", "the opened 48SX")
    new_model(b, "48gx")
    expect(value(b), "222", "the other tab's 48GX")


def case_two_tabs_other(tabs):
    """Tab A saves the 48SX while tab B, on a 48GX, has the question open: the file has the newest one."""
    state = donor(tabs, "321", "48sx")
    b = tabs.open("48sx")
    start(b, "111", "48sx")
    new_model(b, "48gx", "777")
    give(b, state, "given.e48")
    asked(b, "48SX")
    a = tabs.open("48sx")
    enter(a, "222")
    leave(a)
    b.bring_to_front()
    file = save_as_file(b)
    opened(b, "given.e48")
    enter(b, "444")
    leave(b)
    page = tabs.open("48sx")
    expect(value(page), "222", "the calculator that tab A saved")
    enter(page, "9")
    give(page, file, "given.e48")
    asked(page, "48SX")
    answer(page, True)
    opened(page, "given.e48")
    expect(value(page), "222", "the file")


BOTH = {"same": case_same, "refused-download": case_refused_download,
        "untouched": case_untouched, "one-key": case_one_key, "drop": case_drop, "refused": case_refused, "no-memory": case_no_memory,
        "closed": case_closed, "closed-after-save": case_closed_after_save, "small": case_small,
        "storage-full": case_storage_full, "two-tabs": case_two_tabs}
HOSTED = {"resume": case_resume, "other-model": case_other_model, "other-model-new": case_other_model_new,
          "two-tabs-leave": case_two_tabs_leave, "two-tabs-other": case_two_tabs_other}

if __name__ == "__main__":
    sys.exit(1 if main(BOTH, HOSTED) else 0)
