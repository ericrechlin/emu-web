#!/usr/bin/env python3
"""Replay a standalone calculator from disk in offline Chromium."""
import argparse
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from playwright.sync_api import expect, sync_playwright

from pack import MODELS
from browser_helpers import upload_state


def ready(page):
    if page.url.startswith("file:"):
        page.wait_for_function("() => globalThis.__emuwebReady && C.docAvail()", timeout=120000)
    deadline = time.monotonic() + 25
    while not page.evaluate("() => !!(kmiScancodes && Mod._emuIsAsleep())"):
        if time.monotonic() > deadline:
            status = page.locator("#status").text_content()
            raise AssertionError(f"The calculator did not enter its input loop. {status}")
        page.wait_for_timeout(100)


def wait_for_key_scan(page, cycles):
    # A busy host can deliver both events before the firmware scans the key.
    page.wait_for_timeout(100)
    page.wait_for_function("""start => {
      const elapsed = (Mod._emuCycles() - start) >>> 0;
      return elapsed >= 4096 || (elapsed > 0 && Mod._emuIsAsleep());
    }""", arg=cycles, timeout=10000)


def keys(page, *sequence, scan=False):
    page.locator("#screen").focus()
    for key in sequence:
        if scan:
            cycles = page.evaluate("() => Mod._emuCycles()")
            page.keyboard.down(key)
            try:
                wait_for_key_scan(page, cycles)
            finally:
                page.keyboard.up(key)
            ready(page)
        else:
            page.keyboard.press(key, delay=140)
        page.wait_for_timeout(150)


def face_key(page, key, *, button="left", scan=False):
    x, y = page.evaluate("""id => {
      const [x,y] = faceButtonRects().get(id);
      const b = canvas.getBoundingClientRect();
      return [b.left + x*b.width/canvas.width, b.top + y*b.height/canvas.height];
    }""", key)
    if scan:
        cycles = page.evaluate("() => Mod._emuCycles()")
        page.mouse.move(x, y)
        page.mouse.down(button=button)
        try:
            wait_for_key_scan(page, cycles)
        finally:
            page.mouse.up(button=button)
        ready(page)
    else:
        page.mouse.click(x, y, button=button, delay=140)
    page.wait_for_timeout(170)


def open_panel(page):
    if not page.locator("#stack").is_visible():
        page.locator("#stack-link").click()


def save(page):
    page.locator("#settings-link").click()
    with page.expect_download() as download:
        page.get_by_role("button", name="Save State As").click()
    path = download.value.path()
    data = path.read_bytes()
    page.locator("#settings").get_by_role("button", name="Close").click()
    return download.value.suggested_filename, data


def load(page, name, state):
    upload_state(page, name, state)
    expect(page.locator("#status")).to_have_text(f"opened {name}", timeout=10000)
    # The reset instructions belonged to the previous calculator.
    expect(page.locator("#memory-recovery-toast")).to_have_text("")
    ready(page)


def page_from_file(browser, path, color="light", *, phone=False):
    options = dict(offline=True, color_scheme=color, accept_downloads=True,
                   viewport={"width": 390, "height": 844} if phone else {"width": 1260, "height": 900})
    if phone:
        options.update(is_mobile=True, has_touch=True, device_scale_factor=2)
    context = browser.new_context(**options)
    context.add_init_script("""() => {
      document.addEventListener("keyup", () => { globalThis.lastCalculatorInput = Date.now(); }, true);
      document.addEventListener("pointerup", event => {
        if (event.target.id === "screen") globalThis.lastCalculatorInput = Date.now();
      }, true);
    }""")
    page = context.new_page()
    failures, network = [], []
    page.on("pageerror", lambda error: failures.append(str(error)))
    page.on("request", lambda request: network.append(request.url)
            if request.url.startswith(("http:", "https:")) else None)
    page.goto(path.as_uri())
    ready(page)
    assert not page.evaluate("() => Boolean(Mod._emuCanRotate())")
    return context, page, failures, network


def clipboard(page, value):
    # Drive the browser buttons while keeping the test data off the host clipboard.
    page.evaluate("""value => {
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: {
        async writeText(text) { globalThis.liteTestClipboard = text; },
        async readText() { return value; }
      }});
    }""", value)


def copy(page):
    clipboard(page, "")
    page.evaluate('() => { $("status").textContent = ""; }')
    page.locator("#b-copy").click()
    expect(page.locator("#status")).to_contain_text("copied to the clipboard")
    return page.evaluate("() => globalThis.liteTestClipboard")


def paste(page, value):
    clipboard(page, value)
    page.evaluate('() => { $("status").textContent = ""; }')
    page.locator("#b-paste").click()
    expect(page.locator("#status")).to_contain_text("pasted")
    ready(page)


def copy_paste(page, value):
    clipboard(page, value)
    result = copy(page)
    paste(page, value)
    return result


def wait_copy(page, predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        ready(page)
        got = copy(page)
        if predicate(got):
            return got
        page.wait_for_timeout(250)
    raise AssertionError(f"Unexpected calculator display or stack: {got!r}")


def replay_42s(page):
    ready(page)
    keys(page, "1", "Enter", "2", scan=True)
    face_key(page, 75, scan=True)  # +
    open_panel(page)
    expect(page.locator('[data-register="X"]')).to_have_text("3")
    expect(page.locator('[data-register="R00"]')).to_have_text("0")
    name, data = save(page)
    assert name.endswith(".e42") and data.startswith(b"Emu"), name
    assert float(copy_paste(page, "27").replace(",", ".")) == 3
    expect(page.locator('[data-register="X"]')).to_have_text("27")
    page.reload()
    ready(page)
    open_panel(page)
    expect(page.locator('[data-register="X"]')).to_have_text("27")
    load(page, name, data)
    expect(page.locator('[data-register="X"]')).to_have_text("3")
    return name, data


def check_scientific_registers(page, model, output):
    """The cores of this version show a sum or variable without storage as 0, and no free memory."""
    open_panel(page)
    initial = save(page)
    shift = 51 if model == "32sii" else 61
    free, after_sample = {"32s": (390, 342), "32sii": (384, 360), "22s": (None, None)}[model]
    missing = "0"
    names = "ABCDEFGHIJKLMNOPQRSTUVWXYZ" + ("" if model == "22s" else "i")

    def check(stage, memory, sums, variable=missing):
        expect(page.locator('[data-group="Registers"] dd')).to_have_text([variable] * len(names))
        for label, value in zip(("n", "Σx", "Σy", "Σx²", "Σy²", "Σxy"), sums):
            expect(page.locator(f'[data-register="{label}"]')).to_have_text(value)
        mem = page.locator('[data-register="MEM"]')
        expect(mem).to_have_count(0)
        if output:
            page.locator('[data-group="Statistics"] dd').last.scroll_into_view_if_needed()
            page.screenshot(path=output / f"{model}-{stage}.png")

    check("empty", free, [missing] * 6)
    for key in (42, 16):  # 7 Σ+
        face_key(page, key, scan=True)
    zero = missing if model == "32sii" else "0"
    check("sample", after_sample, ["1", "7", zero, "49", zero, zero])
    for key in (shift, 35, 16):  # CLEAR Σ
        face_key(page, key, scan=True)
    check("cleared", free, [missing] * 6)
    if model in ("32s", "32sii"):
        # Fill all 27 variables with 1, then program 96 reciprocals.
        # A nonzero x and y need 48 bytes for all six sums.
        remaining = 30 if model == "32s" else 24
        program = [9 if model == "32s" else 232, 32]
        codes = [key for letter in [*range(65, 91), 190] for key in (49, 71, letter)]
        codes += program + [69] * 96 + program
        page.evaluate("async keys => { for (const key of keys) await pressKeys([key]); }", codes)
        ready(page)
        check("program", remaining, [missing] * 6, "1")
        for key in (63, 31, 64, 16):  # 2 ENTER 3 Σ+
            face_key(page, key, scan=True)
        expect(page.locator('[data-group="Stack"] [data-register="X"]')).to_have_text("3")
        check("full", remaining, [missing] * 6, "1")
    load(page, *initial)


def replay_business_scientific(page, model):
    ready(page)
    open_panel(page)
    value = page.locator('[data-group="Stack"] [data-register="X"]'
                         if model == "32sii" else '[data-register="Value"]')
    if model == "19bii":
        expect(page.locator("#b-paste")).to_be_hidden()
        for key in (63, 42, 22, 72):  # 27 STO 0
            face_key(page, key, scan=True)
        expect(page.locator('[data-register="R0"]')).to_have_text("27")
    else:
        paste(page, "27")
    expect(value).to_have_text("27")
    assert float(copy(page).replace(",", ".")) == 27
    if model == "32sii":
        face_key(page, 21, scan=True)  # STO A
        face_key(page, 11, scan=True)
        expect(page.locator('[data-register="A"]')).to_have_text("27")
        expect(page.locator('[data-register="B"]')).to_have_text("0")
    if model == "19bii":
        for key in (21, 24, 6, 2):  # Shift MODES, MORE, RPN.
            face_key(page, key, scan=True)
        for key in (23, 72):  # RCL 0
            face_key(page, key, scan=True)
        value = page.locator('[data-group="Stack"] [data-register="X"]')
        expect(value).to_have_text("27")
        expect(page.locator('[data-register="Value"]')).to_have_count(0)
    name, state = save(page)
    assert name.endswith(".e42") and state.startswith(b"Emu")
    if model == "19bii":
        for key in (42, 64, 74):  # 73 ENTER
            face_key(page, key, scan=True)
    else:
        if model == "21s":
            face_key(page, 71, scan=True)  # C clears the previous edit.
            expect(value).to_have_text("0")
        paste(page, "73")
    expect(value).to_have_text("73")
    page.reload()
    ready(page)
    open_panel(page)
    expect(value).to_have_text("73")
    load(page, name, state)
    expect(value).to_have_text("27")
    if model in ("32sii", "19bii"):
        stored = "A" if model == "32sii" else "R0"
        expect(page.locator(f'[data-group="Registers"] [data-register="{stored}"]')).to_have_text("27")
    if model == "21s":
        for key in (71, 63, 75, 64):  # C 2 + 3, before equals
            face_key(page, key, scan=True)
        expect(value).to_have_text("3")
        face_key(page, 74, scan=True)
        expect(value).to_have_text("5")
        load(page, name, state)
    if model == "32sii":
        # Store through the physical i key, then accumulate (x=5, y=4).
        for key in (42, 21, 73, 52, 31, 53, 16):
            face_key(page, key, scan=True)
        for label, expected in {"i": 7, "n": 1, "Σx": 5, "Σy": 4,
                                "Σx²": 25, "Σy²": 16, "Σxy": 20}.items():
            expect(page.locator(f'[data-register="{label}"]')).to_have_text(str(expected))
        load(page, name, state)
        for exponent in (-323, -324, -325):
            paste(page, f"3E{exponent}")
            expect(value).to_have_text(f"3e{exponent}")
        load(page, name, state)
        for key in (63, 73, 64, 73, 53):  # 2 . 3 . 5, before ENTER
            face_key(page, key, scan=True)
        expect(value).to_have_text("2 3/5")
        load(page, name, state)
    return name, state


def replay_emu42_value(page, model):
    open_panel(page)
    stack = model == "32s"
    value = page.locator('[data-group="Stack"] [data-register="X"]' if stack else '[data-register="Value"]')
    keys(page, "2", scan=True)
    face_key(page, 31 if stack else 75, scan=True)  # ENTER or +
    keys(page, "3", scan=True)
    face_key(page, 75 if stack else 74, scan=True)  # + or =
    expect(value).to_have_text("5")
    assert float(copy(page).replace(",", ".")) == 5
    name, state = save(page)
    assert name.endswith(".e42") and state.startswith(b"Emu")
    if page.locator("#b-paste").is_visible():
        paste(page, "9")
    else:
        keys(page, "4", scan=True)
        face_key(page, 75, scan=True)  # +
        keys(page, "5", scan=True)
        face_key(page, 74, scan=True)  # =
    expect(value).to_have_text("9")
    page.reload()
    ready(page)
    open_panel(page)
    expect(value).to_have_text("9")
    load(page, name, state)
    expect(value).to_have_text("5")
    if model == "14b":
        for digit, key in (("1", 14), ("2", 15)):  # PMT, FV
            keys(page, digit, scan=True)
            face_key(page, key, scan=True)
        for label, digit, key in (("PMT", "1", 14), ("FV", "2", 15)):
            expect(page.locator(f'[data-register="{label}"]')).to_have_text(digit)
            face_key(page, 22, scan=True)  # RCL
            face_key(page, key, scan=True)
            expect(value).to_have_text(digit)
        load(page, name, state)
    return name, state


GRAPH_LCD = """() => {
  const { x, y, width, height, cols, rows } = lcdMatrix;
  const pixels = ctx.getImageData(x, y, width, height).data;
  const dx = width / cols, dy = height / rows;
  const dots = [];
  // Skip the entry row, where the firmware blinks its cursor.
  for (let row = 0; row < rows - 8; row++) {
    for (let col = 0; col < cols; col++) {
      const i = (Math.floor((row + .5) * dy) * width + Math.floor((col + .5) * dx)) * 4;
      dots.push(pixels[i] < 100 ? "1" : "0");
    }
  }
  return dots.join("");
}"""


def replay_graph(page):
    expect(page.locator("#b-paste")).to_be_hidden()
    before = page.evaluate(GRAPH_LCD)
    keys(page, "1", "2", "NumpadAdd", "3", "Enter", scan=True)
    first = page.evaluate(GRAPH_LCD)
    assert sum(a != b for a, b in zip(first, before)) > 20
    name, state = save(page)
    assert name.endswith(".e48") and state.startswith(b"Emu")
    keys(page, "7", "Enter", scan=True)
    second = page.evaluate(GRAPH_LCD)
    assert sum(a != b for a, b in zip(first, second)) > 20
    page.reload()
    ready(page)
    assert page.evaluate(GRAPH_LCD) == second
    load(page, name, state)
    assert page.evaluate(GRAPH_LCD) == first
    return name, state


def object_file(page, name, data):
    page.locator("#f-object").set_input_files({
        "name": name, "mimeType": "application/octet-stream", "buffer": data,
    })
    expect(page.locator("#status")).to_have_text(f"{name} loaded onto the stack", timeout=12000)


CARDLESS_48_MODELS = {"48s", "48g", "48gplus"}
CLASSIC_48_MODELS = {"48sx", "48gx"} | CARDLESS_48_MODELS
OBJECT_HEADERS = {"28c": b"HPHP28-C", "28s": b"HPHP28-S",
                  **dict.fromkeys(CLASSIC_48_MODELS, b"HPHP48-W")}


def check_cardless(page, model):
    assert not page.locator("#cards-title").is_visible()
    ports = page.evaluate("() => cardsInfo()")
    assert not ports["port1"]["plugged"] and not ports["port2"]["size"], ports
    if model == "48g":
        assert not ports["cards"] and not ports["port1"]["size"], ports


def saved_cpu(page):
    # Native state layout from Emu48's WriteDocument and CHIPSET in types.h.
    return page.evaluate("""() => {
      const bytes = Mod.FS.readFile(sessionPath(currentModel.modelId));
      const state = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
      const chip = 24 + state.getUint32(16, true);
      return [state.getUint32(chip + 32, true), state.getInt32(chip + 240, true)];
    }""")


def repeated_paste(page, model):
    """Check what remains below six Pastes and a reload."""
    is49 = model == "49g"
    if is49:
        assert page.evaluate(RPN_MODE)
    for digit in ((92, 93, 94, 82) if is49 else (82, 83, 84, 72)):  # 1, 2, 3, 4
        face_key(page, digit, scan=True)
        previous = session_write(page)
        face_key(page, 105 if is49 else 51, scan=True)  # ENTER
    wait_session_write(page, previous)
    pauses = [saved_cpu(page)]

    # Paste treats list notation as text. Load a real list {{}} as well.
    header = b"HPHP49-W" if is49 else b"HPHP48-W"
    nested = header + (0x0312B0312B02A7402A74).to_bytes(10, "little")
    object_file(page, "list.hp", nested)
    ready(page)
    values = ("123", "456", "first", "-12.5", "{ 5 9 }", "last")
    for value in values:
        paste(page, value)
        pauses.append(saved_cpu(page))
        if value == "456":
            # The second Paste used to report success before the stack vanished.
            page.wait_for_timeout(2200)
            ready(page)
    got = copy(page)
    assert got == values[-1], (got, values[-1])
    page.reload()
    ready(page)
    open_panel(page)
    for expected in (*reversed(values), nested, "4", "3", "2", "1"):
        if expected == nested:
            with page.expect_download() as download:
                page.locator("#b-obj-save").click()
            got = download.value.path().read_bytes()
        else:
            got = copy(page)
        assert got == expected, (got, expected)
        face_key(page, 45 if is49 else 55, scan=True)  # DROP
    # On these ROMs an idle input loop sleeps just after SHUTDN at 0497C.
    # A scheduled save after a key can catch the CPU still working.
    # A save does not stop the CPU: it can also catch it at work after a Paste.
    # One marked asleep must be asleep there, not in the middle of an operation.
    assert all(not asleep or pc == 0x0497F for pc, asleep in pauses), pauses


def reload_with_checkpoint(page, saved):
    """Reload with this local checkpoint. The page saves itself while it goes, so the next one gets it as it starts."""
    devtools = page.context.new_cdp_session(page)
    devtools.send("Page.enable")
    script = devtools.send("Page.addScriptToEvaluateOnNewDocument", {"source": f"""
      localStorage.setItem(`emu-web-lite:${{location.pathname}}:checkpoint`, {json.dumps(saved)});
      globalThis.checkpointPlanted = true;"""})
    page.reload()
    assert page.evaluate("globalThis.checkpointPlanted === true"), "The checkpoint was not planted"
    devtools.send("Page.removeScriptToEvaluateOnNewDocument", script)
    devtools.detach()


def replay_rpl(page, model):
    ready(page)
    open_panel(page)
    if model in ("48gx", "48sx", "49g"):
        repeated_paste(page, model)
    if model == "48g":
        # Run MEM through the GX firmware on a fresh 32 KB calculator.
        keys(page, "F7", "F7", "m", "e", "m", "Enter", scan=True)
        assert float(copy(page)) == 29667
        keys(page, "Backspace", scan=True)
    paste(page, "37")
    assert float(copy(page)) == 37
    keys(page, "Enter", scan=True)
    object_file(page, "sample.txt", b"Offline object")
    ready(page)
    with page.expect_download() as downloaded:
        page.locator("#b-obj-save").click()
    binary = downloaded.value.path().read_bytes()
    assert binary.startswith(OBJECT_HEADERS.get(model, b"HPHP49-W"))
    object_file(page, "sample.hp", binary)
    ready(page)
    with page.expect_download() as roundtrip:
        page.locator("#b-obj-save").click()
    assert roundtrip.value.path().read_bytes() == binary
    name, data = save(page)
    before_paste = page.evaluate("() => Date.now()")
    paste(page, "73")
    if model == "49g":
        # Simulate a reload that can still see the previous localStorage
        # snapshot after the newer calculator state has committed.
        stale = f"{before_paste}:{base64.b64encode(data).decode('ascii')}"
        reload_with_checkpoint(page, stale)
    else:
        page.reload()
    ready(page)
    open_panel(page)
    restored = copy(page)
    assert float(restored) == 73, f"The pasted value did not survive an immediate reload: {restored!r}"
    if model == "49g":
        # A checkpoint without its time, as another version wrote it, changes nothing.
        reload_with_checkpoint(page, base64.b64encode(data).decode("ascii"))
        ready(page)
        open_panel(page)
        kept = copy(page)
        assert kept == restored, f"A checkpoint of another version was taken: {kept!r}"
    load(page, name, data)
    with page.expect_download() as reopened:
        page.locator("#b-obj-save").click()
    assert reopened.value.path().read_bytes() == binary
    if model in CARDLESS_48_MODELS:
        check_cardless(page, model)
    elif model in CLASSIC_48_MODELS:
        return replay_cards(page)
    if model in ("49g", "49gplus", "50g"):
        return replay_flash_sd(page, model)
    return name, data


def rpl_49(page, command):
    object_file(page, "command.txt", command.encode("ascii"))
    for key in (71, 71, 53, 54, 52, 91, 102, 105):
        face_key(page, key)  # Alpha lock, S T R, right-shift 0 (→), ENTER.
    ready(page)
    return copy(page).strip()


def session_write(page):
    return page.evaluate("""() => {
      const file = Mod.FS.analyzePath(sessionPath(currentModel.modelId));
      return file.exists ? Number(file.object.mtime) : 0;
    }""")


def wait_session_write(page, previous):
    page.wait_for_function("""previous => {
      const file = Mod.FS.analyzePath(sessionPath(currentModel.modelId));
      return file.exists && file.object.mtime > Math.max(previous, globalThis.lastCalculatorInput || 0);
    }""", arg=previous)
    assert page.evaluate("() => persistQueue"), "The autosave did not commit"


def wait_for_completed_command_save(page):
    # PC Shift alone leaves the calculator state intact and requests an
    # ordinary autosave after the firmware command has finished.
    previous = session_write(page)
    page.locator("#screen").focus()
    page.keyboard.press("Shift")
    wait_session_write(page, previous)


def replay_flash_sd(page, model):
    def store(label, value):
        result = rpl_49(page, f"CLEAR {value} :2:{label} STO :2:{label} RCL")
        assert result == str(value), (value, result)

    def recall(label):
        return rpl_49(page, f"CLEAR IFERR :2:{label} RCL THEN 0 END")

    store("WEBFLASH", 123)
    name, first = save(page)
    assert first.endswith(b"EWFLASH1")
    store("WEBALT", 456)
    name, state = save(page)
    assert state.endswith(b"EWFLASH1")
    store("WEBLIVE", 234)
    wait_for_completed_command_save(page)
    page.reload()
    ready(page)
    open_panel(page)
    assert recall("WEBLIVE") == "234"
    load(page, name, first)
    assert recall("WEBFLASH") == "123"
    assert recall("WEBALT") == "0"
    load(page, name, state)
    assert recall("WEBALT") == "456"
    assert recall("WEBLIVE") == "0"
    if model == "49g":
        return name, state

    image_name = f"lite-{model}"
    page.locator("#sd-size").select_option("16")
    page.locator("#sd-create").click()
    page.locator("#confirm-input").fill(image_name)
    page.locator("#confirm-ok").click()
    report = page.locator("#sd-status")
    expect(report).to_contain_text("Image saved", timeout=30000)
    page.locator("#sd-apply").click()
    expect(report).to_have_text(f"Inserted {image_name}.img.")
    face_key(page, 101, button="right")  # ON+C reinitializes the SD driver.
    face_key(page, 13)
    page.wait_for_timeout(1700)
    assert rpl_49(page, "PINIT 17") == "17"
    assert rpl_49(page, "CLEAR 789 :3:WEBSD STO :3:WEBSD RCL") == "789"
    page.wait_for_function("() => (Mod._emuSdCardWrites() >>> 0) === sdPersistedWrites")
    # The SD image can be current while the saved calculator still has
    # right Shift active from STR→. Loading the next object sends ON, which
    # would then switch the calculator off.
    wait_for_completed_command_save(page)
    page.reload()
    ready(page)
    open_panel(page)
    expect(page.locator("#sd-image option:checked")).to_have_text(f"{image_name}.img")
    assert copy(page).strip() == "789", "the calculator did not reopen after the completed command"
    assert rpl_49(page, "CLEAR :3:WEBSD RCL") == "789"
    with page.expect_download() as downloaded:
        page.locator("#sd-download").click()
    image = downloaded.value.path()
    assert image.stat().st_size == 16 * 1024 * 1024
    page.locator("#sd-image").select_option("")
    page.locator("#sd-apply").click()
    expect(report).to_have_text("SD card removed.")
    with TemporaryDirectory() as imports:
        source = Path(imports) / downloaded.value.suggested_filename
        downloaded.value.save_as(source)
        with page.expect_file_chooser() as chooser:
            page.locator("#sd-browse").click()
        chooser.value.set_files(source)
        expect(report).to_contain_text("Image saved", timeout=30000)   # the page reads the file until then
    page.locator("#sd-apply").click()
    expect(report).to_have_text(f"Inserted {image_name}-2.img.")
    assert rpl_49(page, "CLEAR :3:WEBSD RCL") == "789"
    assert recall("WEBALT") == "456"
    return name, state


def replay_cards(page):
    def apply():
        page.locator("#cards-apply").click()
        expect(page.locator("#confirm-ok")).to_have_text("Change card")
        page.locator("#confirm-ok").click()

    for port in (1, 2):
        page.locator(f"#card{port}-size").select_option(label="32 KB" if port == 1 else "128 KB")
        page.locator(f"#card{port}-new").click()
        page.locator("#confirm-input").fill(f"lite-port-{port}")
        page.locator("#confirm-ok").click()
    apply()
    expect(page.locator("#cards-status")).to_contain_text("Port 2 card inserted.")
    for port in (1, 2):
        expect(page.locator(f"#card{port}-current")).to_contain_text(f"lite-port-{port}.bin")
    name, data = save(page)
    assert data.endswith(b"EWCARD01")
    for port in (1, 2):
        page.locator(f"#card{port}-remove").click()
    apply()
    expect(page.locator("#cards-status")).to_contain_text("Port 2 card removed.")
    # Selecting an existing card clears the last operation's report immediately.
    picker = page.locator("#card1-saved")
    picker.select_option("lite-port-1.bin")
    expect(page.locator("#cards-status")).to_have_text("")
    apply()
    expect(page.locator("#cards-status")).to_contain_text("Port 1 card inserted.")
    load(page, name, data)
    expect(page.locator("#cards-status")).to_have_text("")
    for port in (1, 2):
        expect(page.locator(f"#card{port}-current")).to_contain_text(f"lite-port-{port}.bin")
    return name, data


def replay_71b(page):
    ready(page)
    open_panel(page)
    paste(page, "DISP 6*7")
    keys(page, "Enter")
    wait_copy(page, lambda value: value.strip() == "42")
    fixture = Path(__file__).resolve().parents[1] / "tools/fixtures" / "emu71" / "workfile-android.lif"
    page.locator("#drive-upload-0").click()
    page.locator("#f-drive").set_input_files({
        "name": "lite-workfile.lif", "mimeType": "application/octet-stream", "buffer": fixture.read_bytes(),
    })
    expect(page.locator("#drive-status-0")).to_contain_text("LIF volume", timeout=15000)
    port = page.locator('select[data-port="0"]')
    installed = port.locator("option:checked")
    expect(installed).to_have_text("Empty")
    assert page.locator("[data-port-now]").count() == 0
    expect(page.get_by_role("heading", name="HP-IL drives", exact=True)).to_have_css("text-transform", "none")
    port.select_option("hpil")
    page.locator("#port-apply").click()
    expect(port).to_have_value("keep", timeout=20000)
    expect(installed).to_contain_text("HP-IL Interface", timeout=20000)
    for _ in range(4):
        keys(page, "Escape")
        if page.evaluate("() => !!Mod._emuIsAsleep()"):
            break
    ready(page)

    page.locator("#f-load").set_input_files(fixture)
    page.locator("#load-ok:not([hidden]), #load-yes:not([hidden])").first.wait_for(timeout=20000)
    if page.locator("#load-yes").is_visible():
        page.locator("#load-yes").click()
    expect(page.locator("#load-ok")).to_be_visible(timeout=20000)
    assert "WORKFILE" in page.locator("#load-report").inner_text()
    page.locator("#load-ok").click()
    paste(page, "RUN WORKFILE")
    keys(page, "Enter")
    wait_copy(page, lambda value: value.strip() == "1")
    page.locator("#b-lif-out").click()
    page.get_by_role("checkbox", name="WORKFILE (E214)", exact=True).check()
    with page.expect_download() as exported:
        page.locator("#lif-ok").click()
    lif = exported.value.path().read_bytes()
    assert lif[:2] == b"\x80\x00"
    name, data = save(page)
    page.reload()
    ready(page)
    open_panel(page)
    expect(installed).to_contain_text("HP-IL Interface")
    expect(page.locator("#drive-status-0")).to_contain_text("lite-workfile")
    load(page, name, data)
    expect(installed).to_contain_text("HP-IL Interface")
    page.locator("#b-lif-out").click()
    expect(page.get_by_role("checkbox", name="WORKFILE (E214)", exact=True)).to_be_visible()
    page.locator("#lifdlg").get_by_role("button", name="Cancel").click()
    return name, data


def check_focus(page):
    screen = page.locator("#screen")
    expect(screen).to_be_focused()
    expect(screen).to_have_css("outline-style", "none")
    page.keyboard.press("Tab")
    expect(screen).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(screen).to_be_focused()
    page.keyboard.press("Control+Shift+ArrowLeft")
    # Only some browsers can keep the calculator on top.
    on_top = ("on-top",) if page.evaluate("'documentPictureInPicture' in window") else ()
    expect(page.locator("#on-top")).to_be_visible(visible=bool(on_top))
    buttons = ("theme", "keyboard", *on_top, "settings-link", "about-link", "screen")
    if page.locator("#stack-link").is_visible():
        buttons = ("stack-link", *buttons)
    expect(page.locator(f"#{buttons[0]}")).to_be_focused()
    for button in buttons[1:]:
        page.keyboard.press("Tab")
        expect(page.locator(f"#{button}")).to_be_focused()
    expect(screen).to_have_css("outline-style", "solid")
    # A mouse click on a toolbar button leaves the keyboard with the calculator.
    for _ in range(3):  # back to the theme the page had
        page.locator("#theme").click()
        expect(screen).to_be_focused()
    expect(screen).to_have_css("outline-style", "none")
    for button, window in (("settings-link", "settings"), ("about-link", "about")):
        page.locator(f"#{button}").click()
        dialog = page.locator(f"#{window}")
        expect(dialog).to_be_visible()
        # The browser can return focus to the screen before the queued close
        # event. Let the toolbar's focus handler finish before the next test.
        dialog.evaluate("""d => {
          d.closeSeen = false;
          d.addEventListener("close", () => { d.closeSeen = true; }, {once: true});
        }""")
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(dialog).to_have_js_property("closeSeen", True)
        expect(screen).to_be_focused()
    # Opened from the keyboard, a window gives the focus back to its button.
    page.locator("#about-link").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#about")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#about-link")).to_be_focused()
    page.locator("#screen").evaluate("el => el.blur()")


def check_fit(page):
    expect(page.locator("#toolbar")).to_have_css("border-bottom-width", "0px")
    assert page.locator("#face-resize, #zoom").count() == 0
    assert page.evaluate("""() => {
      const area = $("lite-main").getBoundingClientRect();
      const face = canvas.getBoundingClientRect();
      const inset = Math.min(innerWidth, innerHeight) * .007;
      const width = Math.min(area.width - 2 * inset, (area.height - 2 * inset) * canvas.width / canvas.height);
      return Math.abs(face.width - width) < .03 &&
        Math.abs(face.left + face.width / 2 - area.left - area.width / 2) < .03 &&
        Math.abs(face.top + face.height / 2 - area.top - area.height / 2) < .03;
    }""")
    shadow = page.locator("#face-shadow")
    assert shadow.evaluate("""async image => {
      await image.decode();
      const { width, height } = canvas.getBoundingClientRect();
      const expected = document.createElement("canvas");
      expected.width = Math.ceil(width) + 16;
      expected.height = Math.ceil(height) + 16;
      const paint = expected.getContext("2d");
      paint.shadowColor = "#241c1960";
      paint.shadowBlur = 6;
      paint.shadowOffsetY = 2;
      paint.shadowOffsetX = expected.width;
      paint.drawImage(canvas, 8 - expected.width, 8, width, height);
      return expected.toDataURL() === image.src;
    }""")


def check_labels(page, model):
    # Polled here: wait_for_function accepts the promise of an async predicate
    # as true, whatever it resolves to.
    predicate = """async model => {
      const script = kbdParse(await kbdScriptLines(currentModel.kml));
      const keys = faceButtonRects();
      const face = canvas.getBoundingClientRect();
      const mapped = [...document.querySelectorAll(".mapped-key")];
      const direct = new Set([...script.scancodes.keys()].flatMap(code => {
        const ids = kbdRun(script, code, []);
        return VK_NAMES[code] && ids.length === 1 && keys.has(ids[0]) ? ids : [];
      }));
      const shifted = new Set([9,48,49,50,51,52,53,54,55,56,57,112,113,114,115,116,117,118,119,120,121,122,123,
                               186,187,188,189,190,191,192,219,221]
        .flatMap(code => {
          const ids = kbdRun(script, code, [16]);
          return ids.length === 1 && keys.has(ids[0]) ? ids : [];
        }));
      if (!mapped.length || new Set(mapped.map(key => key.dataset.key)).size !== mapped.length) return false;
      for (const key of mapped) {
        const id = Number(key.dataset.key);
        if (!direct.delete(id) && !shifted.has(id)) return false;
        const [x, y, w, h] = keys.get(id);
        const left = face.left + (x - w / 2) * face.width / canvas.width;
        const top = face.top + (y - h / 2) * face.height / canvas.height;
        const right = left + w * face.width / canvas.width;
        const bottom = top + h * face.height / canvas.height;
        const caps = [...key.children];
        if (caps.length < 1 || caps.length > 2 ||
            new Set(caps.map(cap => cap.textContent.replace(/^Num /, ""))).size !== caps.length) return false;
        if (getComputedStyle(key, "::before").backgroundColor === "rgba(0, 0, 0, 0)") return false;
        for (const box of caps) {
          const b = box.getBoundingClientRect();
          const style = getComputedStyle(box);
          if (b.left < left - .05 || b.right > right + .05 || b.top < top - .05 || b.bottom > bottom + .05 ||
              style.backgroundColor !== "rgb(255, 255, 254)" ||
              !style.boxShadow.includes("rgb(16, 16, 16)") || !style.fontFamily.includes("TeX Gyre Heros")) return false;
        }
      }
      if (direct.size) return false;
      const text = mapped.flatMap(key => [...key.children].map(cap => cap.textContent));
      if (text.includes("Backspace") || text.includes("Delete")) return false;
      if (["42s", "28c", "48gx"].includes(model) && !text.includes("Bksp")) return false;
      if (["28c", "48gx"].includes(model) && !text.includes("Del")) return false;
      if (["48gx", "71b"].includes(model) && (!text.includes("/") || text.includes("Num /"))) return false;
      // The marks are small ones, not the large shapes of a faceplate font.
      const pen = document.createElement("canvas").getContext("2d");
      pen.font = 'bold 100px "TeX Gyre Heros"';
      const tall = mark => {
        const box = pen.measureText(mark);
        return box.actualBoundingBoxAscent + box.actualBoundingBoxDescent;
      };
      if (tall("'") > 40 || tall(".") > 30 || tall(",") > 45) return false;
      return [...document.fonts].some(font => font.family === "TeX Gyre Heros" && font.status === "loaded");
    }"""
    deadline = time.monotonic() + 5
    while not page.evaluate(predicate, model):
        assert time.monotonic() < deadline, f"{model}: the key hints are wrong"
        page.wait_for_timeout(100)


def review_views(page, model, color, output):
    if page.locator("#stack").is_visible():
        page.locator("#stack-link").click()
    page.locator("#keyboard").click()
    expect(page.locator(".key-legend").first).to_be_visible()
    check_labels(page, model)
    if output:
        page.screenshot(path=output / f"{model}-keyboard-{color}.png")

    if color == "light":
        # Reflow at a small size with labels already displayed.
        original = page.viewport_size
        page.set_viewport_size({"width": 310, "height": 145})
        page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        check_fit(page)
        check_labels(page, model)
        page.set_viewport_size(original)
    page.locator("#keyboard").click()
    expect(page.locator(".key-labels")).to_be_hidden()

    page.locator("#about-link").click()
    about = page.locator("#about")
    expect(about).to_be_visible()
    family = MODELS[model][0]
    engine = f"Emu{family[3:]}"
    for credit in (engine + "+", "Sébastien Carlier", "Christoph Gießelink", "Régis Cosnier", "Eric Rechlin"):
        expect(about).to_contain_text(credit)
    for other in ("Emu28", "Emu42", "Emu48", "Emu71"):
        if other != engine:
            expect(about.locator(":scope > p").nth(1)).not_to_contain_text(other)
    if model == "71b":
        for credit in ("Sylvain Côté", "Jean-François Garnier", "Joe Horn", "Scott Adams", "hpcalc.org"):
            expect(about).to_contain_text(credit)
    # lite/test_notices.py compares every license text of every page.
    folds = about.locator("details")
    assert folds.locator("pre").count() == 0
    folds.first.locator("summary").click()
    expect(folds.first.locator("pre")).to_be_visible()
    folds.first.locator("summary").click()
    if output:
        page.screenshot(path=output / f"{model}-about-{color}.png")
    about.get_by_role("button", name="Close").click()

    page.locator("#settings-link").click()
    settings = page.locator("#settings")
    expect(settings.get_by_role("combobox", name="Speed", exact=True)).to_have_value("1")
    expect(settings.get_by_role("checkbox", name="Compact", exact=True)).not_to_be_checked()
    sound = settings.get_by_role("checkbox", name="Play calculator beeps", exact=True)
    if model in {"10b", "14b", "20s", "21s", "22s", "32s", "32sii"}:
        expect(sound).to_be_hidden()
    else:
        expect(sound).to_be_checked()
        sound.uncheck()
        assert page.evaluate('() => readPref("sound", "")') == "0"
        sound.check()
        assert page.evaluate('() => readPref("sound", "")') == "1"
    if output:
        page.screenshot(path=output / f"{model}-settings-{color}.png")
    settings.get_by_role("button", name="Close").click()


def compact_layout(page, enabled, settings_picture=None):
    page.locator("#settings-link").click()
    settings = page.locator("#settings")
    compact = settings.get_by_role("checkbox", name="Compact", exact=True)
    compact.set_checked(enabled)
    expect(compact).to_be_enabled()
    assert compact.is_checked() == enabled
    assert page.evaluate("() => currentModel.kml === emuWebLite.compactKml") == enabled
    if settings_picture:
        page.screenshot(path=settings_picture)
    settings.get_by_role("button", name="Close").click()


def review_compact(page, model, appearance, output, saved=None):
    size = page.evaluate("() => canvas.width * canvas.height")
    page.locator("#keyboard").click()
    expect(page.locator(".key-legend").first).to_be_visible()
    compact_layout(page, True, output and output / f"{model}-compact-settings-{appearance}.png")
    expect(page.locator(".key-legend").first).to_be_visible()
    check_labels(page, model)
    assert page.evaluate("() => canvas.width * canvas.height") < size
    page.locator("#keyboard").click()
    if output:
        page.evaluate('() => status("")')
        page.screenshot(path=output / f"{model}-compact-{appearance}.png")

    if saved is None:
        return
    name, full_state = saved
    compact_name, compact_state = save(page)
    page.reload()
    ready(page)
    assert page.evaluate("() => currentModel.kml === emuWebLite.compactKml")
    load(page, name, full_state)
    assert page.evaluate("() => currentModel.kml === emuWebLite.compactKml")
    compact_layout(page, False)
    load(page, compact_name, compact_state)
    assert page.evaluate("() => currentModel.kml === emuWebLite.fullKml")
    assert page.evaluate("() => canvas.width * canvas.height") == size


def review_layout_during_reload(page):
    # Reload with the new face active and its IndexedDB write still pending.
    page.evaluate("""() => {
      const write = persistBytes;
      persistBytes = (path, data) => path === "lite-layout"
        ? new Promise(() => {}) : write(path, data);
    }""")
    page.locator("#settings-link").click()
    compact = page.get_by_role("checkbox", name="Compact", exact=True)
    compact.check()
    expect(compact).to_be_disabled()
    page.wait_for_function("() => currentModel.kml === emuWebLite.compactKml")
    page.reload()
    ready(page)
    assert page.evaluate("() => currentModel.kml === emuWebLite.compactKml")
    page.wait_for_function("() => history.state?.liteCompact === null")
    # With the history fallback consumed, force restoration from IndexedDB.
    page.evaluate('() => localStorage.removeItem(emuWebLite.namespace + ":compact")')
    page.reload()
    ready(page)
    assert page.evaluate("() => currentModel.kml === emuWebLite.compactKml")


def choose_19bii_language(page, key, output, suffix):
    # The first LCD paint can follow the firmware entering its key loop.
    page.wait_for_function(f'() => ({GRAPH_LCD})().replaceAll("0", "").length > 150')
    if output:
        page.locator("#screen").screenshot(path=output / f"19bii-language-menu-{suffix}.png")
    menu = page.evaluate(GRAPH_LCD)
    keys(page, key, scan=True)
    page.wait_for_function(f"before => ({GRAPH_LCD})() !== before", arg=menu)
    selected = page.evaluate(GRAPH_LCD)
    assert selected != menu
    page.wait_for_timeout(900)
    page.reload()
    ready(page)
    page.wait_for_function(f"expected => ({GRAPH_LCD})() === expected", arg=selected)
    if output:
        page.locator("#screen").screenshot(path=output / f"19bii-language-reload-{suffix}.png")


RPL_RECOVERY_MODELS = CLASSIC_48_MODELS | {"48gii", "49g", "49gplus", "50g"}
# On the HP 50g, system flag -95 is clear in RPN mode.
RPN_MODE = '() => !(parseInt(cc("emuMemRead", "string", ["number", "number"], [0x80f19, 1]), 16) & 4)'


def finish_rpl_recovery(page, model, output):
    toast = page.locator("#memory-recovery-toast")
    expect(toast).to_have_text("Calculator reset. Press No to start a fresh calculator.")
    assert page.evaluate("Mod._emuGetSpeed()") == 1
    assert not page.evaluate("rplStackInitialized(currentModel.model)")
    if output:
        page.screenshot(path=output / f"{model}-memory-recovery.png")
    ready(page)
    assert not page.evaluate("rplStackInitialized(currentModel.model)")
    keys(page, "F6", scan=True)
    assert page.evaluate("rplStackInitialized(currentModel.model)")
    if model in CLASSIC_48_MODELS:
        keys(page, "Escape", scan=True)
    else:
        keys(page, "F6", scan=True)  # Dismiss Memory Clear.
        for key in ((22, 62, 16) if model == "49g" else (22, 12, 111, 16, 16)):
            if model == "50g":
                before = page.evaluate(GRAPH_LCD)
            face_key(page, key, scan=True)  # MODE → +/- or CHOOS → RPN → OK.
            if model == "50g":
                page.wait_for_function(f"before => ({GRAPH_LCD})() !== before", arg=before)
        if model == "50g":
            page.wait_for_function(RPN_MODE)


def check_first_start(page, model, output):
    ready(page)
    if model == "22s":
        expect(page.locator("#memory-recovery-toast")).to_have_text("Memory cleared. Press C to continue.")
    if output:
        page.screenshot(path=output / f"{model}-first-start.png")
    if model in RPL_RECOVERY_MODELS:
        if model in CARDLESS_48_MODELS:
            check_cardless(page, model)
        finish_rpl_recovery(page, model, output)
    elif model == "19bii":
        choose_19bii_language(page, "F6", output, "english")
        # Enter and commit zero after dismissing the first memory-loss notice.
        for key in (21, 72, 74, 72, 74):
            face_key(page, key, scan=True)
    elif model in ("17b", "17bii"):
        keys(page, "F2", scan=True)  # ENGL
        for key in (72, 74, 72, 74):
            face_key(page, key, scan=True)
    elif MODELS[model][2] is None:
        keys(page, "F6", scan=True)  # OK on Memory Clear
    else:
        keys(page, "Escape", scan=True)  # Model's physical clear or ON key.
    if model not in ("19bii", "50g"):
        return
    wait_for_completed_command_save(page)
    page.reload()
    ready(page)
    if output:
        page.screenshot(path=output / f"{model}-first-reload.png")
    if model == "50g":
        page.wait_for_function(RPN_MODE)
        for key in (92, 93, 105, 94, 95):  # 12 ENTER 3 +
            face_key(page, key, scan=True)
    else:
        for key in (62, 63, 75, 64, 74):
            face_key(page, key, scan=True)
    open_panel(page)
    assert float(copy(page).replace(",", ".")) == 15
    wait_for_completed_command_save(page)
    page.reload()
    ready(page)
    open_panel(page)
    assert float(copy(page).replace(",", ".")) == 15


def replay(browser, path, output):
    context, page, failures, network = page_from_file(browser, path)
    with context:
        check_first_start(page, path.stem, output)
        check_fit(page)
        if path.stem in ("22s", "32s", "32sii"):
            check_scientific_registers(page, path.stem, output)
        if path.stem == "42s":
            name, state = replay_42s(page)
        elif path.stem in ("32sii", "21s", "19bii"):
            name, state = replay_business_scientific(page, path.stem)
        elif path.stem == "28s":
            name, state = replay_rpl(page, path.stem)
        elif MODELS[path.stem][0] == "emu42":
            name, state = replay_emu42_value(page, path.stem)
        elif path.stem == "71b":
            name, state = replay_71b(page)
        elif MODELS[path.stem][2] is None:
            name, state = replay_graph(page)
        else:
            name, state = replay_rpl(page, path.stem)
        capture_calculator(page, path.stem, "light", output)
        review_views(page, path.stem, "light", output)
        review_compact(page, path.stem, "light", output, (name, state))
        if path.stem == "49g":
            review_layout_during_reload(page)
        assert not failures and not network, (failures, network)
    if path.stem == "19bii":
        context, page, failures, network = page_from_file(browser, path)
        with context:
            choose_19bii_language(page, "F2", output, "spanish")
            assert not failures and not network, (failures, network)
    for suffix, color, phone in [("dark", "dark", False), ("phone", "light", True)]:
        context, page, failures, network = page_from_file(browser, path, color, phone=phone)
        with context:
            if not phone:
                # Test focus in the context that replaces its state before use.
                check_focus(page)
            load(page, name, state)
            capture_calculator(page, path.stem, suffix, output)
            if not phone:
                expect(page.locator("#face-shadow")).to_have_css("display", "none")
            review_views(page, path.stem, suffix, output)
            review_compact(page, path.stem, suffix, output)
            assert not failures and not network, (failures, network)
    detail = {
        "42s": "registers",
        "28c": "objects",
        "48gx": "objects and both RAM cards",
        "71b": "plug-in module, LIF and HP-IL drive",
        "32sii": "RPN stack and lettered registers",
        "21s": "algebraic current value",
        "19bii": "algebraic value, RPN stack and numbered registers",
        "50g": "objects, flash Port 2 and SD card",
    }.get(path.stem, MODELS[path.stem][2] or "HOME arithmetic")
    print(f"PASS {path.stem}: offline keys, reload, native state, {detail}, "
          "compact layout, labels, focus, fit, shadow, Settings and complete notices", flush=True)


def capture_calculator(page, model, appearance, output):
    if output:
        if page.locator("#stack-link").is_visible():
            open_panel(page)
            page.evaluate('() => status("")')
            page.screenshot(path=output / f"{model}-pane-{appearance}.png")
            page.locator("#stack-link").click()
        page.screenshot(path=output / f"{model}-display-{appearance}.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--model", action="append", choices=MODELS)
    args = parser.parse_args()
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=True)
    models = args.model or MODELS
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        with browser.new_context(offline=True) as context:
            page = context.new_page()
            page.goto((args.files / "index.html").resolve().as_uri())
            links = page.get_by_role("link").evaluate_all("links => links.map(link => link.getAttribute('href'))")
            assert {f"{model}.html" for model in models}.issubset(links), links
            assert all((args.files / link).is_file() for link in links), links
        for model in models:
            replay(browser, (args.files / f"{model}.html").resolve(), args.evidence)


if __name__ == "__main__":
    main()
