#!/usr/bin/env python3
"""The save that is sent while the tab closes arrives in the browser's storage.
GPL-2.0-or-later.

    python3 tools/test_closing_save.py http://127.0.0.1:8000/ [--browser firefox] [--rounds 20] [--least N] [--card 4096]

Each round types a number, waits, and closes the tab as a user does. The regular save is held back, so that only the
closing one can bring the number. A page without the calculator then reads the time of the stored session, and the next
visit shows the number, from the session or from the quick copy.

A wrong or older number on the next visit is a failure in every round. Without a card a closing save that does not arrive
in time is only counted, as long as some do: the quick copy has the calculator then (test_closing_miss.py checks all of
it). With a card 19 of 20 must arrive.

--tabs: tab B has a number (and with --card a text in the card of port 2) that it has not saved. Then tab A saves, and B
closes at once. What A stored must stay as it is, session and card. The next visit must also find the text of every
closed tab B in a separate library image.
"""
import argparse
import sys
import time

from playwright.sync_api import sync_playwright

from test_regular_save import Browser, card
from test_two_tabs import SETTLED, enter, value
from test_two_tabs_card import CARDS

STORED = """async () => { const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
    const db = await new Promise(done => { const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const time = await new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").get("%s");
        ask.onsuccess = () => done(ask.result ? +ask.result.timestamp : 0); });
    db.close(); return time; }"""


FILES = """async () => { const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
    const db = await new Promise(done => { const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const files = await new Promise(done => { const out = [], ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").openCursor();
        ask.onsuccess = () => { const at = ask.result; if (!at) return done(out);
            if (/\\/(sessions|cards)\\/./.test(at.key) && at.value.contents) out.push([at.key, +at.value.timestamp, at.value.contents]); at.continue(); }; });
    db.close(); const all = {};
    for (const [key, time, bytes] of files) { let a = 7; for (const byte of bytes) a = Math.imul(a ^ byte, 16777619) >>> 0; all[key.split("/persist/")[1]] = `${time}:${a}`; }
    return all; }"""
HOLD = "() => { try { regularSave.running = true; } catch { /* a version without it */ } }"


def read_card_notice(page):
    """A saved conflict copy can be announced on the next visit.

    Leaving that dialog up sends the next digits to its OK button.
    Never acknowledge an unrelated question on the user's behalf.
    """
    if page.evaluate("$('confirmdlg').open"):
        title = page.locator("#confirm-title").inner_text()
        message = page.locator("#confirm-text").inner_text()
        assert title == "RAM Cards" and "Both are kept." in message, (title, message)
        print("Card notice", message, flush=True)
        page.locator("#confirm-ok").click()


def close_tab(page):
    # run_before_unload returns before the handler and any writes it
    # submits. A new tab can otherwise mount the previous session.
    with page.expect_event("close"):
        page.close(run_before_unload=True)


def two_tabs(browser, args, empty):
    """How often anything of tab A's save was changed by tab B, which closed without knowing it."""
    harmed, shown, seen = 0, 0, set()
    texts, missing = [], 0
    page = browser.tabs.open("48gx")
    if args.card:
        card(page, args.card)
    enter(page, "111")
    assert page.evaluate("saveSession()"), "VOID: the initial tab has not saved"
    page.evaluate(SETTLED)
    close_tab(page)
    for number in range(args.rounds):
        a, b = browser.tabs.open("48gx"), browser.tabs.open("48gx")
        for tab in (a, b):
            read_card_notice(tab)
            tab.evaluate(HOLD)
        initial = [tab.evaluate("+Mod.FS.stat(sessionPath(currentModel.modelId)).mtime") for tab in (a, b)]
        print(f"Round {number + 1}, loaded times {initial}", flush=True)
        assert initial[0] == initial[1], "VOID: the tabs started with different saves"
        if args.card:
            texts.append(f"TEXTOFTABB{number:05d}")
            browser.tabs.store(b, 2, "B", texts[-1])
        enter(b, "333")
        assert value(b) == "333", "VOID: tab B did not take its number"
        a.bring_to_front()
        enter(a, str(2001 + number))
        assert value(a) == str(2001 + number), "VOID: tab A did not take its number"
        assert a.evaluate("saveSession()"), "VOID: tab A has not saved"
        a.evaluate(SETTLED)
        before = a.evaluate(FILES)
        close_tab(b)
        time.sleep(2)
        look = browser.ctx.new_page()
        look.goto(empty)
        after = look.evaluate(FILES)
        look.close()
        changed = sorted(key.split("/")[0] for key in before if before[key] != after.get(key))
        harmed += bool(changed)
        seen.update(changed)
        a.evaluate("() => { saveSession = async () => false; }")
        a.close()
        page = browser.tabs.open("48gx")
        read_card_notice(page)
        shown += value(page) == str(2001 + number)
        if texts:
            stored = page.evaluate(CARDS, texts)
            copies = [found for found in stored.values() if found]
            if sorted(copies) != [[text] for text in texts]:
                missing += 1
                print(f"Round {number + 1}, expected one file per closed tab B, found {stored}", flush=True)
        close_tab(page)
    good = not harmed and not missing and shown == args.rounds
    print(f"{'PASS' if good else 'FAIL'} {args.label} {args.browser}, two tabs, card {args.card} KB: tab A's save was changed in {harmed} "
          f"of {args.rounds} rounds {sorted(seen)}; the next visit showed tab A's number in {shown}"
          + (f", all of B's texts in {args.rounds - missing}" if texts else ""), flush=True)
    return not good


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--least", type=int, help="so many saves of 20 must arrive; 19 with a card, else 1")
    parser.add_argument("--card", type=int, default=0, help="KB in port 2 of the HP-48GX")
    parser.add_argument("--label", default="")
    parser.add_argument("--tabs", action="store_true")
    args = parser.parse_args()
    if args.least is None:
        args.least = 19 if args.card else 1
    arrived = lost = 0
    with sync_playwright() as playwright:
        browser = Browser(getattr(playwright, args.browser), args.base.rstrip("/") + "/")
        empty = args.base.rstrip("/") + "/style.css"
        if args.tabs:
            try:
                return two_tabs(browser, args, empty)
            finally:
                browser.end()
        page = browser.tabs.open("48gx")
        if args.card:
            card(page, args.card)
        path = page.evaluate("sessionPath(currentModel.modelId)")
        for number in range(args.rounds):
            page.evaluate(HOLD)
            typed = str(1001 + number)
            enter(page, typed)
            page.wait_for_timeout(2500)
            assert value(page) == typed, f"VOID: {typed} was missing before the close"
            closing = time.time() * 1000
            close_tab(page)
            time.sleep(2)
            look = browser.ctx.new_page()
            look.goto(empty)
            arrived += look.evaluate(STORED % path) >= closing - 5
            look.close()
            page = browser.tabs.open("48gx")
            lost += value(page) != typed
        browser.end()
    good = not lost and arrived * 20 >= args.least * args.rounds
    print(f"{'PASS' if good else 'FAIL'} {args.label} {args.browser}, card {args.card} KB: the closing save arrived in {arrived} of "
          f"{args.rounds} rounds; the number was lost in {lost}", flush=True)
    return not good


if __name__ == "__main__":
    sys.exit(main())
