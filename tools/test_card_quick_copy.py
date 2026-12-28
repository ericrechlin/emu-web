#!/usr/bin/env python3
"""A page that closes before the browser has stored its last save: the RAM card stays one card.
GPL-2.0-or-later.

    python3 tools/test_card_quick_copy.py --base http://127.0.0.1:8000/ [--browser firefox] [--only NAME...] [--rounds 30]
    python3 tools/test_card_quick_copy.py --lite FOLDER [--browser firefox]

One text is stored in the card and saved, then a second one, and the page goes. The next visit takes the calculator
from the page's own quick copy, while the library's image of the card can still be the older one.

close    closed as a person does it, at normal speed (--rounds)
cut      the browser refuses the last save: one card with both texts
later    the same, and another model is opened before
arrived  the save arrived, but the page did not see it: nothing to do
both     another calculator changed the library's card meanwhile: both are kept, and one message names them
no-note  a quick copy as version 1.0 wrote it: both are kept, and said
full     no room for a quick copy: the older calculator with its card
large    a 2 or 4 MB card, with the last save refused: both the stack and the card come back
damaged  a truncated quick copy stays downloadable as text and the next number still saves
order    start an idle database write before packing, never wait for a busy writer to make the copy
"""
import argparse
import json
import sys
import tempfile
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_back_to_1_0 import REFUSE
from test_regular_save import card
from test_two_tabs import SETTLED, enter, hide, value
from test_two_tabs_card import CARD, CARDS, FIRST, SECOND, Tabs, Void, hold

COPY = """() => Object.keys(localStorage).filter(key => /:checkpoint(-follows)?(:|$)/.test(key)).map(key => [key, localStorage.getItem(key)])"""
THIRD = "TEXTOFTHEOTHERCALCULATOR"


NO_ROOM = """() => { const set = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key) { if (/:checkpoint/.test(key)) throw new DOMException("full", "QuotaExceededError"); return set.apply(this, arguments); }; }"""


def last_save(tabs, port, refuse=True, room=True):
    """The card with the first text saved, the second one only in the page that closes.

    Lite also saves by itself a moment after a key. So the browser refuses
    before the second text is typed.
    """
    page = tabs.open("48gx")
    tabs.insert(page, port, True)
    tabs.store(page, port, "A", FIRST)
    hide(page)
    page.evaluate(SETTLED)
    page.close()
    page = tabs.open("48gx")
    hold(page)
    if refuse:
        page.evaluate(REFUSE)
    if not room:
        # A save of the first text can be under way: its copy would then stay.
        page.evaluate(NO_ROOM)
        page.evaluate("() => { for (const key of Object.keys(localStorage)) if (/:checkpoint/.test(key)) localStorage.removeItem(key); }")
    tabs.store(page, port, "B", SECOND)
    return page


def library(tabs, page):
    page.wait_for_timeout(1000)
    hide(page)
    page.evaluate(SETTLED)
    return page.evaluate(CARDS, [FIRST, SECOND, THIRD])


def one(tabs, texts=(FIRST, SECOND)):
    page = tabs.open("48gx")
    cards = library(tabs, page)
    assert {name: sorted(found) for name, found in cards.items()} == {CARD: sorted(texts)}, f"the library has {cards}"
    said = [text for text in page.evaluate("told") if CARD in text and "inserted" not in text]
    assert not said, f"said: {said}"


def two(tabs):
    page = tabs.open("48gx")
    tabs.judge()
    page.close()
    page = tabs.open("48gx")            # and the next visit adds nothing
    tabs.judge()


def close(tabs, port):
    page = last_save(tabs, port, False)
    page.close(run_before_unload=True)
    one(tabs)


def cut(tabs, port):
    page = last_save(tabs, port)
    hide(page, False)
    page.wait_for_timeout(1000)
    if not page.evaluate(COPY):
        raise Void("no quick copy")
    page.close()
    one(tabs)
    page = tabs.ctx.pages[-1]
    page.close()
    one(tabs)


def later(tabs, port):
    last_and_gone(tabs, port)
    page = tabs.open("48sx")
    hide(page)
    page.close()
    one(tabs)


def last_and_gone(tabs, port):
    page = last_save(tabs, port)
    hide(page, False)
    page.wait_for_timeout(1000)
    copy = page.evaluate(COPY)
    if not copy:
        raise Void("no quick copy")
    page.close()
    return copy


def put_copy(tabs, copy):
    """The quick copy as given, in the browser before the calculator's page starts."""
    done = "/* copy */ if (location.protocol !== 'about:' && !sessionStorage.copied) { sessionStorage.copied = 1; for (const [key, value] of %s) localStorage.setItem(key, value); }"
    tabs.ctx.add_init_script(done % json.dumps(copy))


def arrived(tabs, port):
    page = last_save(tabs, port, False)
    page.evaluate("""() => { const set = Storage.prototype.setItem; globalThis.copies = {};
        Storage.prototype.setItem = function (key, value) { if (/:checkpoint/.test(key)) copies[key] = value; return set.apply(this, arguments); }; }""")
    hide(page)
    page.evaluate(SETTLED)
    copy = page.evaluate("Object.entries(copies)")
    if not copy:
        raise Void("no quick copy")
    # A moment newer than the stored session, so that it is used although the card has arrived.
    old = next(value.split(":")[0] for key, value in copy if "follows" not in key)
    new = str(int(old) + 1)
    copy = [[key, value.replace(old, new, 1) if "follows" not in key else f"{new}:{old},{value.split(':', 1)[1]}"] for key, value in copy]
    page.close()
    put_copy(tabs, copy)
    one(tabs)


def both(tabs, port):
    last_and_gone(tabs, port)
    page = tabs.open("48sx")
    tabs.insert(page, port)
    tabs.store(page, port, "C", THIRD)
    hide(page)
    page.evaluate(SETTLED)
    page.close()
    page = tabs.open("48gx")
    tabs.judge((FIRST, SECOND, THIRD))
    page.close()
    tabs.open("48gx")
    tabs.judge((FIRST, SECOND, THIRD))


def no_note(tabs, port):
    copy = last_and_gone(tabs, port)
    page = tabs.ctx.new_page()          # an empty page of the same place takes the note away
    page.goto(tabs.base + "COPYING.GPL-2-PLUS.TXT" if not tabs.base.startswith("file:") else f"{tabs.base}/48gx.html", wait_until="commit")
    page.evaluate("""() => { for (const key of Object.keys(localStorage)) if (/:checkpoint-follows/.test(key)) localStorage.removeItem(key); }""")
    page.close()
    two(tabs)


def full(tabs, port):
    page = last_save(tabs, port, room=False)
    hide(page, False)
    page.wait_for_timeout(1000)
    assert not [key for key, _ in page.evaluate(COPY) if "follows" not in key], "there is a quick copy"
    page.close()
    one(tabs, (FIRST,))


def large(tabs, number):
    page = tabs.open("48gx")
    size = 2048 * number
    card(page, size, CARD)
    # Mixed header bytes, full and empty nibble blocks and a partial tail.
    page.evaluate("""() => {
        const input = new Uint8Array(4 * 1024 * 1024 + 13);
        for (let i = 4096; i < input.length; i++) input[i] = i & (i < 8192 ? 255 : 15);
        const encoded = checkpointData(input), decoded = checkpointBytes(encoded);
        if (encoded.length > 4 * 1024 * 1024 || input.length !== decoded.length || !input.every((v,i) => v === decoded[i]))
            throw new Error("large quick copy did not round trip");
        try { checkpointBytes(encoded.slice(0, -4)); } catch { return; }
        throw new Error("accepted a truncated quick copy");
    }""")
    enter(page, "111")
    assert page.evaluate("saveSession()")
    hold(page)
    page.evaluate(REFUSE)
    tabs.store(page, 2, "B", SECOND)
    enter(page, "333")
    assert value(page) == "333", "entry failed before closing"
    hide(page)
    page.close()
    page = tabs.open("48gx")
    assert value(page) == "333", f"{size} KB: reopened with {value(page)!r}"
    assert library(tabs, page) == {CARD: [SECOND]}, "the card did not follow its calculator"


def order(tabs, number):
    page = tabs.open("48gx")
    card(page, 2048, CARD)
    enter(page, "111")
    assert page.evaluate("saveSession()")
    hold(page)
    enter(page, "333")
    assert value(page) == "333"
    busy = number == 2
    events = page.evaluate("""async busy => {
        await persistQueue;
        const events = [], path = sessionPath("48GX");
        const slot = packedKey(PREF + ":" + checkpointKey(EMU, "48GX"));
        const put = IDBObjectStore.prototype.put, pack = checkpointData;
        IDBObjectStore.prototype.put = function (value, key) {
            if (key === path) events.push("put");
            return put.apply(this, arguments);
        };
        checkpointData = data => { events.push("pack"); return pack(data); };
        let release;
        if (busy) persistQueue = new Promise(done => { release = done; });
        const saving = saveSession(true, {});
        if (localStorage.getItem(slot)?.includes(":!")) events.push("copy");
        events.push("returned");
        if (busy) release();
        if (!await saving) throw new Error("the save failed");
        return events;
    }""", busy)
    wanted = ["pack", "copy", "returned", "put"] if busy else ["put", "pack", "copy", "returned"]
    assert events == wanted, f"busy={busy}: {events}"


def damaged(tabs, number):
    page = tabs.open("48gx")
    card(page, 2048, CARD)
    enter(page, "111")
    assert page.evaluate("saveSession()")
    hold(page)
    page.evaluate(REFUSE)
    enter(page, "333")
    assert value(page) == "333"
    hide(page)
    damaged_text = page.evaluate("""() => {
        const key = packedKey(PREF + (LITE ? ":checkpoint" : ":" + checkpointKey(EMU, "48GX")));
        const text = localStorage.getItem(key);
        if (!text?.includes(":!")) throw new Error("missing packed copy");
        localStorage.setItem(key, text.slice(0, -8));
        emulatorSwitchPending = true;   // leave the truncated copy in place
        return localStorage.getItem(key);
    }""")
    page.close()
    page = tabs.open("48gx")
    assert value(page) == "111", "the last working calculator was lost"
    warning = page.locator("#status").text_content()
    with page.expect_download() as first:
        page.locator("#set-aside-link").evaluate("link => link.click()")
    filename = first.value.suggested_filename
    assert first.value.path().read_bytes() == damaged_text.encode()
    hold(page)
    if number == 2:
        page.evaluate(REFUSE)
    enter(page, "444")
    assert value(page) == "444"
    hide(page)
    page.close()
    page = tabs.open("48gx")
    got = value(page)
    assert got == "444", f"reopened with {got!r} after offering {filename}: {warning}"
    assert filename.endswith(".txt") and "could not be opened" in warning, (filename, warning)
    with page.expect_download() as again:
        page.locator("button").filter(has_text=filename).evaluate("button => button.click()")
    assert again.value.suggested_filename == filename
    assert again.value.path().read_bytes() == damaged_text.encode()


CASES = {"close": close, "cut": cut, "later": later, "arrived": arrived, "both": both, "no-note": no_note, "full": full,
         "large": large, "damaged": damaged, "order": order}
HOSTED = ("later", "both", "no-note", "order")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--only", nargs="+", choices=CASES)
    parser.add_argument("--rounds", type=int, default=2, help="of the case 'close'")
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("give --lite FOLDER or --base URL")
    base = args.lite.resolve().as_uri() if args.lite else args.base
    counts = dict(PASS=0, FAIL=0, VOID=0)
    with sync_playwright() as playwright:
        for name, case in CASES.items():
            if (args.only and name not in args.only) or (args.lite and name in HOSTED):
                continue
            for number in range(args.rounds if name == "close" else 2):
                port = number % 2 + 1
                with tempfile.TemporaryDirectory() as profile:
                    ctx = getattr(playwright, args.browser).launch_persistent_context(profile, viewport=dict(width=1200, height=900))
                    tabs = Tabs(ctx, base)
                    try:
                        case(tabs, port)
                        assert not tabs.errors, f"page errors: {tabs.errors}"
                        word, why = "PASS", ""
                        if name == "cut" and port == 2 and ctx.pages[-1].evaluate("typeof cardSum === 'function'"):
                            why = " (the sum of a 4 MB card takes %d ms)" % ctx.pages[-1].evaluate("""() => { const card = new Uint8Array(8 << 20);
                                const from = performance.now(); cardSum(card); return performance.now() - from; }""")
                    except Void as error:
                        word, why = "VOID", f": {error}"
                    except Exception as error:
                        word = "FAIL"
                        where = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__) if Path(f.filename).parent == Path(__file__).parent]
                        why = f": {(str(error) or repr(error)).splitlines()[0][:400]} ({' > '.join(where)})"
                    counts[word] += 1
                    print(f"{word} {name}, port {port}{why}", flush=True)
                    ctx.close()
    print(f"{counts['PASS']} passed, {counts['FAIL']} failed, {counts['VOID']} void, {args.browser}, {'Lite' if args.lite else 'page'}")
    return 0 if counts["PASS"] and not counts["FAIL"] + counts["VOID"] else 1


if __name__ == "__main__":
    sys.exit(main())
