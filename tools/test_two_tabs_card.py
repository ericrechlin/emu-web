#!/usr/bin/env python3
"""Two tabs with the same RAM card: neither loses what the other one stored in it.
GPL-2.0-or-later.

    python3 tools/test_two_tabs_card.py http://127.0.0.1:8000/ [--browser firefox] [--only NAME...] [--rounds 30]

Each tab stores a text in the card, by the calculator's own STO. Afterwards the card files in the browser's storage
must hold both texts. When that takes two files, one message names both.
"""
import argparse
import sys
import traceback

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition, click_key, finish_memory_recovery
from test_emu48_flash import download, upload
from test_two_tabs import SETTLED, hide, show, enter, value

CARD = "shared.bin"
FIRST, SECOND = "TEXTOFTHEFIRSTTAB", "TEXTOFTHESECONDTAB"
# Every text that the page shows in its status line or asks in its question.
TOLD = """globalThis.told = []; addEventListener("DOMContentLoaded", () => { const last = {};
    const look = () => { for (const id of ["status", "confirm-text"]) { const text = document.getElementById(id)?.textContent || "";
        if (text !== last[id]) { last[id] = text; if (text) told.push(text); } } };
    new MutationObserver(look).observe(document.body, { subtree: true, childList: true, characterData: true }); });"""
# The card files as stored, each with the texts found in it. A card file has one nibble in each byte.
CARDS = """async texts => { await persistQueue;
    const db = await new Promise(async done => { const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
        const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const files = await new Promise(done => { const out = {}, ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").openCursor();
        ask.onsuccess = () => { const at = ask.result; if (!at) return done(out);
            if (/^\\/persist\\/cards\\/./.test(at.key)) out[at.key.split("/").pop()] = at.value.contents; at.continue(); }; });
    db.close();
    const found = {};
    for (const [name, nibbles] of Object.entries(files)) { let all = "";
        for (const odd of [0, 1]) { const bytes = new Uint8Array((nibbles.length - odd) >> 1);
            for (let i = 0; i < bytes.length; i++) bytes[i] = nibbles[2 * i + odd] | nibbles[2 * i + odd + 1] << 4;
            all += new TextDecoder("latin1").decode(bytes); }
        found[name] = texts.filter(text => all.includes(text)); }
    // The calculator's built-in Port 1 also has an image in the library.
    // Exclude it only if none of the test texts went to that card.
    if (found["port1-128k.bin"]?.length === 0) delete found["port1-128k.bin"];
    return found; }"""


class Void(Exception):
    """The case did not come about."""


def asleep(page):
    page.wait_for_timeout(250)
    wait_condition(page, "() => Mod._emuIsAsleep()", timeout=30000)
    page.wait_for_timeout(250)


def apply_cards(page):
    """Finish a requested change, including the reset question on newer pages."""
    page.evaluate("() => { globalThis.cardApplying = applyCards(); }")
    wait_condition(page, '() => $("confirmdlg").open || !$("cards-apply").disabled')
    if page.evaluate('$("confirmdlg").open'):
        assert page.locator("#confirm-ok").text_content() == "Change Card"
        page.locator("#confirm-ok").click()
    page.evaluate("cardApplying")
    page.evaluate('LITE ? $("stack-link").click() : $("cardsdlg").close()')


# Lite shows the cards inside its side panel. Apply does nothing while that is closed.
OPEN_CARDS = """if (!LITE) $("b-cards").click(); else if (!$("cardsdlg").open) $("stack-link").click();"""


ASKED = """() => { const dialog = document.getElementById("confirmdlg"); return Boolean(dialog?.open && dialog.textContent.includes("did not start last time")); }"""


class Tabs:
    def __init__(self, browser, base):
        self.ctx = browser if hasattr(browser, "new_page") and not hasattr(browser, "new_context") else browser.new_context(viewport=dict(width=1200, height=900))
        self.ctx.add_init_script(TOLD)
        self.base, self.errors, self.naming = base, [], 0
        self.killed, self.asked, self.answer = False, 0, "Resume anyway"

    def open(self, model, soon=False):
        """soon: do not wait for the end of the start."""
        page = self.ctx.new_page()
        page.on("pageerror", lambda error: self.errors.append(str(error)[:200]))
        lite = self.base.startswith("file:")
        page.goto(f"{self.base}/{model}.html" if lite else f"{self.base}#{model}", wait_until="domcontentloaded")
        started = """([id, lite]) => { try { return (lite || globalThis.__emuwebReady) && C.docAvail() && currentModel?.modelId.toLowerCase() === id; }
            catch (e) { return false; } }"""
        wait_condition(page, f"arg => ({started})(arg) || ({ASKED})()", arg=[model, lite], timeout=120000)
        if page.evaluate(ASKED):
            # The page notes a start and takes the note back once the calculator runs. A browser
            # that is killed may not have stored that yet, so the next visit asks.
            assert self.killed, "the page says that the calculator did not start, and the browser was not killed"
            self.asked += 1
            page.locator("#confirmdlg button", has_text=self.answer).click()
            wait_condition(page, started, arg=[model, lite], timeout=120000)
        page.wait_for_timeout(1000)
        if soon:
            return page
        wait_condition(page, "() => typeof resumeGuardTripped !== 'function' || !resumeGuardTripped(currentModel.modelId)", polling=200, timeout=30000)
        self.ready(page)
        return page

    def ready(self, page):
        if page.evaluate("EMU === 'emu48' && !rplStackInitialized(currentModel.model)"):
            finish_memory_recovery(page)
        asleep(page)

    def insert(self, page, port, new=False):
        """By the dialog's own functions: a new card, or the one in the library."""
        page.evaluate("([port, name, fresh]) => { " + OPEN_CARDS + """
            cardPending[port] = fresh ? { name, size: 128, bytes: new Uint8Array(128 * 2048) } : { name, path: cardPath(name), size: 128 };
            renderCards(false); }""", [port, CARD, new])
        apply_cards(page)
        result = page.evaluate('port => [$("cards-status").textContent, cardsInfo()[`port${port}`].file]', port)
        if not result[1].endswith("/" + CARD):
            raise Void(f"the card is not in port {port}: {result}")
        asleep(page)
        page.locator("#screen").focus()
        page.keyboard.press("Escape", delay=120)
        page.wait_for_timeout(1000)
        self.ready(page)

    def remove(self, page, port):
        page.evaluate("port => { " + OPEN_CARDS + """ cardPending[port] = null; renderCards(false); }""", port)
        apply_cards(page)

    def store(self, page, port, name, text):
        """The command line as a text on the stack, then OBJ-> of the PRG TYPE menu runs it."""
        page.evaluate("""t => { cc("emuSetPasteText", null, ["string"], [t]); cc("emuStackPaste", null, [], []); }""", f'"{text}" :{port}:{name} STO')
        page.wait_for_timeout(800)
        asleep(page)
        kml = page.evaluate("currentModel.kml")
        for key in (22, 12 if page.evaluate("currentModel.model") == "S" else 13, 11):
            click_key(page, kml, key)
            asleep(page)
        held = page.evaluate("""async text => { const { port1, port2 } = cardsInfo(); cc("emuCardsFlush", "number", [], []); let n = 0;
            for (const file of [port1.file, port2.file]) if (file) { const nibbles = Mod.FS.readFile(file);
                for (const odd of [0, 1]) { let all = ""; for (let i = odd; i + 1 < nibbles.length; i += 2) all += String.fromCharCode(nibbles[i] | nibbles[i + 1] << 4); n += all.includes(text); } }
            return n; }""", text)
        if not held:
            raise Void(f"the calculator did not store {text} in port {port}")

    def answer(self, page):
        """Stay in this tab, and read what else is said."""
        for _ in range(4):
            page.wait_for_timeout(400)
            if not page.evaluate("$('confirmdlg').open"):
                return
            page.evaluate("$('confirmdlg').close('')")

    def judge(self, both=(FIRST, SECOND)):
        """What a person has in the end: the texts in the files, and what was said, once in all visits."""
        # A persistent browser also starts with an empty tab.
        pages = [page for page in self.ctx.pages if not page.is_closed() and page.url != "about:blank"]
        assert pages, "no calculator page"
        for page in pages:
            page.wait_for_timeout(1500)
            page.evaluate(SETTLED)
            show(page)
            self.answer(page)
            page.evaluate(SETTLED)
        cards = pages[-1].evaluate(CARDS, list(both))
        said = [text for page in pages for text in page.evaluate("told.splice(0)") if any(name in text for name in cards)
                and "inserted" not in text]
        print(f"      files {cards}, said {said}", flush=True)
        lost = [text for text in both if not any(text in texts for texts in cards.values())]
        assert not lost, f"LOST: {lost} in no card file"
        if len(cards) > 1:
            self.naming += sum(all(name in text for name in cards) for text in said)
            assert self.naming, f"two card files {sorted(cards)} without a word"
            assert self.naming == 1, f"said {self.naming} times"
        else:
            assert not said, f"one file, but: {said}"
        assert len(cards) <= 2, f"{len(cards)} files"


def prepare(tabs, model, port):
    page = tabs.open(model)
    tabs.insert(page, port, True)
    hide(page)
    page.close()


def two(port, other=None, later_first=False, together=False, removed=False, soon=False):
    def case(tabs):
        prepare(tabs, "48gx", port)
        a = tabs.open("48gx", soon=soon)
        b = tabs.open(other or "48gx")
        if soon:
            a.bring_to_front()
            tabs.ready(a)
        if other:
            tabs.insert(b, port)
        # Neither regular save may get ahead of the requested order. A
        # warning in the second tab would swallow the keys of its STO.
        hold(a)
        hold(b)
        tabs.store(a, port, "A", FIRST)
        tabs.store(b, port, "B", SECOND)
        if together:
            hide(a, False)
            hide(b, False)
        else:
            first, second = (b, a) if later_first else (a, b)
            hide(first)
            if removed:
                show(first)
                tabs.remove(first, port)
                hide(first)
            hide(second)
        for page in (a, b):         # the next saves say nothing more
            page.evaluate(SETTLED)
            show(page)
            hide(page)
        tabs.judge()
        # The next visit finds what is there and adds nothing.
        for page in (a, b):
            page.close()
        page = tabs.open("48gx")
        hide(page)
        tabs.judge()
    return case


def closing(port):
    """B closes before its queued save can compare the library with A's."""
    def case(tabs):
        prepare(tabs, "48gx", port)
        a, b = tabs.open("48gx"), tabs.open("48gx")
        hold(a)
        hold(b)
        tabs.store(a, port, "A", FIRST)
        tabs.store(b, port, "B", SECOND)
        hide(a)
        assert a.evaluate(CARDS, [FIRST, SECOND]) == {CARD: [FIRST]}
        # Simulate the previous sync still awaiting its callback on exit.
        b.evaluate("() => { persistQueue = new Promise(() => {}); }")
        with b.expect_event("close"):
            b.close(run_before_unload=True)
        a.close()
        for _ in range(2):
            page = tabs.open("48gx")
            tabs.judge()
            saved = page.evaluate(CARDS, [FIRST, SECOND])
            assert saved.get(CARD) == [FIRST] and [SECOND] in saved.values(), saved
            page.close()
    return case


def killed(port):
    """The second tab ends when the browser has stored both cards, before the page can give its calculator the new name."""
    def case(tabs):
        prepare(tabs, "48gx", port)
        a, b = tabs.open("48gx"), tabs.open("48sx")
        tabs.insert(b, port)
        hold(b)
        tabs.store(a, port, "A", FIRST)
        tabs.store(b, port, "B", SECOND)
        hide(a)
        if not b.evaluate("typeof moveCard === 'function'"):
            raise Void("this version has no such moment")
        b.evaluate("() => { moveCard = () => { globalThis.ended = true; saveSession = async () => false; return true; }; }")
        hide(b, False)
        b.wait_for_function("globalThis.ended", timeout=20000)
        b.close()
        a.close()
        page = tabs.open("48sx")
        file = page.evaluate("port => cardsInfo()[`port${port}`].file", port)
        assert not file.endswith("/" + CARD), "the calculator has the other tab's card"
        tabs.judge()
    return case


def doubt(port):
    """A tab whose calculator another tab has saved stores its card, while a second card was changed in both tabs."""
    fill = """async n => { Mod.FS.writeFile(`${CARD_DIR}/other.bin`, new Uint8Array(32 * 2048).fill(n)); return await syncPersist(); }"""
    def case(tabs):
        prepare(tabs, "48gx", port)
        page = tabs.open("48gx")
        assert page.evaluate(fill, 0), "VOID: not stored"
        page.close()
        a, b = tabs.open("48gx"), tabs.open("48gx")
        tabs.store(b, port, "B", SECOND)
        hide(b)
        hide(a)             # it sees that the other tab has saved this calculator
        assert a.evaluate("typeof keptElsewhere === 'function' && keptElsewhere()"), "the tab does not know of the other one"
        show(a)
        tabs.answer(a)
        tabs.store(a, port, "A", FIRST)
        assert b.evaluate(fill, 1), "VOID: not stored"
        assert a.evaluate(fill, 2), "the save is told as failed"
        a.evaluate(SETTLED)
        tabs.answer(a)
        stored = a.evaluate(CARDS, [FIRST, SECOND])
        kept = a.evaluate("""() => Object.fromEntries(Mod.FS.readdir(CARD_DIR).filter(name => name.startsWith("other")).map(name => [name, Mod.FS.readFile(`${CARD_DIR}/${name}`)[0]]))""")
        assert kept == {"other.bin": 1, "other-1.bin": 2}, f"the second card: {kept}"
        assert stored.get(CARD) == [SECOND] and any(FIRST in texts for name, texts in stored.items() if name != CARD), f"the cards: {stored}"
    return case


def hold(page):
    """The regular save waits, so that the case has the moment that it is about."""
    page.evaluate("() => { try { regularSave.running = true; } catch { /* a version without it */ } }")


def alone(port):
    def case(tabs):
        prepare(tabs, "48gx", port)
        page = tabs.open("48gx")
        for name, text in (("A", FIRST), ("B", SECOND)):
            tabs.store(page, port, name, text)
            for _ in range(10):
                hide(page)
                show(page)
        tabs.judge()
    return case


def shortened_names(tabs):
    """Two changed cards can have the same first 48 characters. Store both in one save."""
    stem = "A" * 48
    names = [stem + end for end in ("X.bin", "Y.bin")]
    updates = """async ([names, texts, time]) => {
        Mod.FS.mkdirTree(CARD_DIR);
        for (const [i, name] of names.entries()) {
            const data = new Uint8Array(32 * 2048);
            for (const [at, byte] of new TextEncoder().encode(texts[i]).entries()) {
                data[2 * at] = byte & 15;
                data[2 * at + 1] = byte >> 4;
            }
            Mod.FS.writeFile(cardPath(name), data);
            Mod.FS.utime(cardPath(name), time, time);
        }
        return syncPersist();
    }"""
    a = tabs.open("48gx")
    hold(a)
    assert a.evaluate(updates, [names, ["BEFOREX", "BEFOREY"], 100])
    b = tabs.open("48gx")
    hold(b)
    assert a.evaluate(updates, [names, ["FIRSTX", "FIRSTY"], 200])
    assert b.evaluate(updates, [names, ["SECONDX", "SECONDY"], 200])
    saved = a.evaluate(CARDS, ["FIRSTX", "FIRSTY", "SECONDX", "SECONDY"])
    saved = {name: texts for name, texts in saved.items() if name.startswith(stem)}
    assert saved == {names[0]: ["FIRSTX"], names[1]: ["FIRSTY"],
                     stem + "-1.bin": ["SECONDX"], stem + "-2.bin": ["SECONDY"]}, f"shortened names lost a card: {saved}"


def open_port1(model):
    """Only removable cards go into the library. Capture warnings even if Open replaces them."""
    def case(tabs):
        page = tabs.open(model)
        removable = model in ("48gx", "48sx")
        if removable:
            assert page.evaluate("""() => {
                const file = saveCardFile("first.bin", new Uint8Array(128 * 2048));
                return cc("emuSetPort1", "number", ["number", "number", "string"], [1, 1, file]);
            }""")
            asleep(page)
            page.locator("#screen").focus()
            page.keyboard.press("Escape", delay=120)
            page.wait_for_timeout(1200)
            tabs.ready(page)
            tabs.store(page, 1, "FIRST", FIRST)
        info = page.evaluate("cardsInfo()")
        assert info["cards"] == int(removable) and info["port1"]["plugged"] and info["port1"]["size"], info
        state = download(page)
        page.evaluate("""() => {
            const report = status, call = cc;
            globalThis.cardReads = [];
            globalThis.cardWarnings = [];
            status = (text, ...rest) => {
                if (text === "could not read the port 1 card") cardWarnings.push(text);
                report(text, ...rest);
            };
            cc = (name, type, types, args) => {
                if (name !== "emuPort1Export") return call(name, type, types, args);
                const result = call(name, type, types, globalThis.refuseRead ? ["/missing/card.bin"] : args);
                cardReads.push(result);
                return result;
            };
        }""")
        upload(page, state)
        observed = page.evaluate("[cardReads, cardWarnings]")
        assert observed == [[1] if removable else [], []], observed
        if removable:
            assert page.evaluate("""() => {
                const { file } = cardsInfo().port1;
                const bytes = Mod.FS.readFile(file), card = exportPort1();
                return bytes.length === 128 * 2048 && card.length === bytes.length &&
                       card.some(Boolean) && card.every((b, i) => bytes[i] === b);
            }""")
            page.evaluate("cardReads.length = 0; globalThis.refuseRead = true")
            upload(page, state)
            failure = page.evaluate("[cardReads, cardWarnings]")
            assert failure == [[0], ["could not read the port 1 card"]], failure
    return case


def cards_panel(page):
    if page.url.startswith("file:"):
        if not page.locator("#stack").is_visible():
            page.locator("#stack-link").click()
    else:
        page.evaluate('$("b-cards").click()')


def card_answer(page, answer):
    """Enter must choose Cancel. One Apply needs at most one answer."""
    page.locator("#cards-apply").click()
    wait_condition(page, '() => $("confirmdlg").open || !$("cards-apply").disabled')
    assert page.evaluate('$("confirmdlg").open') == (answer is not None), (answer, page.locator("#cards-status").text_content())
    if answer is not None:
        assert page.evaluate("document.activeElement.id") == "confirm-cancel"
        assert page.locator("#confirm-ok").text_content() == "Change Card"
        assert page.locator("#confirm-cancel").text_content() == "Cancel"
        assert page.locator("#confirm-text").text_content() == (
            "Changing this card restarts the calculator and clears the stack. If the card is merged with the calculator memory, "
            "your variables can be lost too. If you still need them, cancel and save the calculator to a file first.")
        if answer:
            page.locator("#confirm-ok").click()
        else:
            page.keyboard.press("Enter")
    wait_condition(page, '() => !$("cards-apply").disabled', timeout=12000)
    assert not page.evaluate('$("confirmdlg").open')
    return page.locator("#cards-status").text_content()


def card_warning(model, unused=False):
    def case(tabs):
        page = tabs.open(model, soon=unused)
        # Read all real numbers from the stack itself, including lower levels.
        stack = """() => {
            const read = (a,n) => [...Mod.UTF8ToString(Mod._emuMemRead(a,n))].reverse().join("");
            const addr = a => parseInt(read(a,5),16), d = currentModel.model === "S" ? 0x70579 : 0x806f8;
            const result = [];
            for (let a = addr(d); a < addr(d+5)-5 && result.length < 10; a+=5) result.push(read(addr(a),21));
            return result;
        }"""
        snapshot = """() => [cardsInfo(), libraryCards().map(c=>c.name), readPref(cardPrefKey(currentModel))]"""
        if not unused:
            for d in "123":
                enter(page, d)
            asleep(page)
        cards_panel(page)
        before = page.evaluate(snapshot)
        page.evaluate("""fresh => {
            if (!fresh) cardPending[1] = {name:"small.bin", size:32, bytes:new Uint8Array(32*2048)};
            cardPending[2] = {name:"empty.bin", size:128, bytes:new Uint8Array(128*2048)};
            renderCards(false);
        }""", unused)
        if unused:
            assert not page.evaluate("calculatorUsed")
            result = card_answer(page, None)
            assert "Port 2 card inserted." in result, result
            if not page.url.startswith("file:"):
                page.evaluate('$("cardsdlg").close()')
            page.wait_for_timeout(2500)
            page.locator("#screen").focus()
            page.keyboard.press("F6", delay=150)
            asleep(page)
            cards_panel(page)
            page.locator("#card2-remove").click()
            card_answer(page, False)
            assert page.evaluate("cardsInfo().port2.file").endswith("/empty.bin")
            return
        levels = ["0" + d + "0"*14 + "02933" for d in "321"]
        assert page.evaluate(stack) == levels
        card_answer(page, False)
        assert page.evaluate(snapshot) == before and page.evaluate(stack) == levels
        result = card_answer(page, True)
        assert "Port 1 card inserted." in result and "Port 2 card inserted." in result, result
        page.wait_for_timeout(2500)
        asleep(page)
        assert page.evaluate(stack) == []
        # A change of name alone must not cause a second reset or a question.
        page.evaluate("""() => {
            if (!cc("emuCardsFlush","number",[],[])) throw Error("could not read card");
            const bytes = Mod.FS.readFile(cardsInfo().port2.file);
            cardPending[2] = {name:"another.bin", size:128, bytes};
            renderCards(false);
        }""")
        result = card_answer(page, None)
        assert "Port 2 card inserted." in result and page.evaluate("cardsInfo().port2.file").endswith("/another.bin"), result
        page.locator("#card1-write").uncheck()
        card_answer(page, False)
        assert page.evaluate("cardsInfo().port1.write") == 1
    return case


def card_during_apply(tabs, broken=False):
    """Refuse a broken backing file and never switch to a competing tab's image."""
    page = tabs.open("48gx")
    hold(page)
    cards_panel(page)
    page.evaluate("""() => {
        cardPending[2] = {name:"shared.bin", size:128, bytes:new Uint8Array(128*2048)};
        renderCards(false);
    }""")
    assert "Port 2 card inserted." in card_answer(page, True)
    if not page.url.startswith("file:"):
        page.evaluate('$("cardsdlg").close()')
    page.wait_for_timeout(2500)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=120)
    page.wait_for_timeout(1300)
    enter(page, "111")
    asleep(page)
    cards_panel(page)
    page.locator("#card2-write").uncheck()
    # The conflicting save moves our image and writes the other one
    # under its old name while Apply waits for continuous sleep.
    saved = page.evaluate("cardsInfo()")
    for port in (() if broken else (2, 1)):
        page.locator("#cards-apply").click()
        page.locator("#confirm-ok").click()
        saved = page.evaluate("""port => {
            if (!$("cards-apply").disabled) throw Error("missed Apply");
            const path = cardsInfo()[`port${port}`].file, copy = cardPath("mine" + port + ".bin");
            if (!moveCard(path, copy)) throw Error("card was not moved");
            const other = Mod.FS.readFile(copy);
            other[other.length-1] ^= 1;
            Mod.FS.writeFile(path, other);
            return cardsInfo();
        }""", port)
        wait_condition(page, '() => !$("cards-apply").disabled')
        now = page.evaluate("cardsInfo()")
        text = page.locator("#cards-status").text_content()
        assert "renamed" in text and now == saved and now["port2"]["write"], (text, saved, now)
    if broken:
        page.evaluate("""() => {
            const path = cardsInfo().port2.file;
            globalThis.mounted = Mod.FS.readFile(path);
            const bad = mounted.slice();
            bad[bad.length-1] = 16;
            Mod.FS.writeFile(path, bad);
            cardPending[1] = null;
            renderCards(false);
        }""")
        assert "Could not read" in card_answer(page, None)
        page.evaluate('Mod.FS.unlink(cardsInfo().port2.file)')
        assert "Could not read" in card_answer(page, None)
        page.evaluate('Mod.FS.writeFile(cardsInfo().port2.file, mounted)')
    assert page.evaluate("cardsInfo()") == saved
    if not page.url.startswith("file:"):
        page.evaluate('$("cardsdlg").close()')
    assert value(page) == "111"


CASES = {"shortened-names": shortened_names, "unused-card": card_warning("48gx", unused=True),
         "card-during-apply": card_during_apply, "broken-card": lambda tabs: card_during_apply(tabs, True)}
for model in ("48gx", "48sx"):
    CASES[f"warning-{model}"] = card_warning(model)
for model in ("50g", "48gx", "48sx"):
    CASES[f"open-port1-{model}"] = open_port1(model)
for port in (1, 2):
    CASES |= {f"port{port}-same": two(port), f"port{port}-same-later-first": two(port, later_first=True),
              f"port{port}-other-calculator": two(port, "48sx"), f"port{port}-other-calculator-later-first": two(port, "48sx", later_first=True),
              f"port{port}-other-calculator-removed": two(port, "48sx", removed=True), f"port{port}-together": two(port, together=True), f"port{port}-soon": two(port, soon=True),
              f"port{port}-other-calculator-together": two(port, "48sx", together=True), f"port{port}-alone": alone(port), f"port{port}-killed": killed(port),
              f"port{port}-doubt": doubt(port), f"port{port}-closing": closing(port)}


def main():
    parser = argparse.ArgumentParser(description="See the head of this file.")
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--rounds", type=int, default=1, help="of the cases that save at the same moment")
    args = parser.parse_args()
    counts = dict(PASS=0, FAIL=0, VOID=0)
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for name, case in CASES.items():
            if args.only and name not in args.only:
                continue
            for _ in range(args.rounds if name.endswith("together") else 1):
                tabs = Tabs(browser, args.base)
                try:
                    case(tabs)
                    assert not tabs.errors, f"page errors: {tabs.errors}"
                    word, why = "PASS", ""
                except Void as error:
                    word, why = "VOID", f": {error}"
                except Exception as error:
                    word = "FAIL"
                    why = f": {(str(error) or repr(error)).splitlines()[0][:300]} (line {traceback.extract_tb(error.__traceback__)[-1].lineno})"
                counts[word] += 1
                print(f"{word} {name}{why}", flush=True)
                tabs.ctx.close()
    print(f"{counts['PASS']} passed, {counts['FAIL']} failed, {counts['VOID']} void, {args.browser}")
    return 0 if counts["PASS"] and not counts["FAIL"] + counts["VOID"] else 1


if __name__ == "__main__":
    sys.exit(main())
