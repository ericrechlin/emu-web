#!/usr/bin/env python3
"""After a calculator was replaced, the keyboard goes to the calculator without a click.
GPL-2.0-or-later.

    python3 tools/test_replacement_focus.py URL [--browser firefox]
    python3 tools/test_replacement_focus.py --lite FOLDER [--browser firefox]

The website locks the calculator while it is being replaced, so the dialog that
closes meanwhile cannot give it the focus. Factory reset is held after the old
save is deleted, long after that dialog has closed; the other ways are held just
before they end. Then 12 is typed without a click, must be
in the display, in a newer save, and still be there after a reload. The same
holds when the replacement fails. A control that got the focus meanwhile, and an
open dialog, keep it. Nothing here focuses the calculator itself after it began.
"""
import argparse
import re
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import open_page, wait_condition

READY = "() => globalThis.__emuwebReady && C.docAvail() && faceLoading.hidden && Mod._emuIsAsleep()"
FOCUS = """() => { const e = document.activeElement;
    return e?.id || (e ? e.tagName + ' ' + (e.closest('dialog')?.id || '') : 'nothing'); }"""
COPY = """async () => {
    lastCopied = null;
    cc("emuStackCopy", null, [], []);
    for (let i = 0; i < 100 && lastCopied === null; ++i) await new Promise(resolve => setTimeout(resolve, 20));
    return (lastCopied || "").trim();
}"""
SAVED = """() => { const path = sessionPath(currentModel.modelId);
    return Mod.FS.analyzePath(path).exists ? +Mod.FS.stat(path).mtime : 0; }"""
# The first storage write after the old save is gone waits for finishHeld().
HOLD_DELETE = """() => {
    const write = window.syncPersist, path = sessionPath(currentModel.modelId);
    window.syncPersist = async (...how) => {
        const done = await write(...how);
        if (!Mod.FS.analyzePath(path).exists) {
            window.syncPersist = write;
            await new Promise(resolve => { window.finishHeld = resolve; });
        }
        return done;
    };
}"""
# A function of the page waits for finishHeld(), and gives `result` if there is one.
HOLD = """([name, result]) => {
    const real = window[name];
    window[name] = async (...how) => {
        window[name] = real;
        const done = await real(...how);
        await new Promise(resolve => { window.finishHeld = resolve; });
        return result === null ? done : result;
    };
}"""
failures = passed = 0


def check(ok, text):
    global failures, passed
    passed, failures = passed + bool(ok), failures + (not ok)
    print(("PASS " if ok else "FAIL ") + text, flush=True)


def finish(page):
    page.wait_for_timeout(300)   # the dialog's close event has come by now
    page.evaluate("() => { finishHeld(); delete window.finishHeld; }")
    wait_condition(page, "() => !document.querySelector('main').inert && !stackStartup && C.docAvail()", timeout=90000)
    page.wait_for_timeout(300)


def number(page, value):
    """Type a number. The HP-71B would take a line that begins with one for a program line: no Enter there."""
    for key in value:
        page.keyboard.press(key, delay=120)
        page.wait_for_timeout(120)
    if page.evaluate("currentModel.modelId") != "71B":
        page.keyboard.press("Enter", delay=120)
    page.wait_for_timeout(600)


def held(page):
    wait_condition(page, "() => !!window.finishHeld", timeout=60000)


def typed(page, name, since, value="12"):
    """Type a number without any click; it must be in the display, in a newer save and there after a reload."""
    focus = page.evaluate(FOCUS)
    check(focus == "screen", f"{name}: the calculator has the focus ({focus})")
    wait_condition(page, READY, timeout=90000)
    page.keyboard.press("Escape", delay=120)   # past the first screen of a new calculator
    page.wait_for_timeout(500)
    number(page, value)
    got = page.evaluate(COPY)
    check(re.match(">?" + value + r"\b", got), f"{name}: {value} typed without a click ({got!r})")
    try:
        wait_condition(page, "since => { const path = sessionPath(currentModel.modelId);"
                             " return Mod.FS.analyzePath(path).exists && +Mod.FS.stat(path).mtime > since; }", arg=since, timeout=20000)
    except Exception:
        pass
    now = page.evaluate(SAVED)
    check(now > since, f"{name}: a newer save ({now - since:.0f} ms)")
    page.wait_for_timeout(1500)
    page.reload(wait_until="domcontentloaded")
    wait_condition(page, READY, timeout=120000)
    got = page.evaluate(COPY)
    check(re.match(">?" + value + r"\b", got), f"{name}: {value} after a reload ({got!r})")


def begin(page, value):
    """What a user has before: a number, and its save."""
    wait_condition(page, READY, timeout=120000)
    page.locator("#screen").focus()
    page.keyboard.press("Escape", delay=120)
    page.wait_for_timeout(500)
    since = page.evaluate("Date.now()")
    number(page, value)
    wait_condition(page, "since => { const path = sessionPath(currentModel.modelId);"
                         " return Mod.FS.analyzePath(path).exists && +Mod.FS.stat(path).mtime > since; }", arg=since, timeout=20000)
    return page.evaluate(SAVED)


def confirm(page):
    wait_condition(page, "() => $('confirmdlg').open", timeout=60000)
    page.click("#confirm-ok")


def give_state(page, state):
    with page.expect_file_chooser() as chooser:
        page.click("#b-open")
    chooser.value.set_files(dict(name=f"saved.{state[0]}", mimeType="application/octet-stream", buffer=state[1]))


def state_of(page):
    with page.expect_download() as download:
        page.click("#b-save")
    return download.value.suggested_filename.rsplit(".", 1)[-1], download.value.path().read_bytes()


def website(context, base, name, model, other):
    page = open_page(context, f"{base}/#{model}")
    switch = "selectKml" if model == "42s" else "switchEmulator"
    kept = begin(page, "34")

    def reset():
        page.click("#b-reset")
        page.click("#b-new")
        confirm(page)

    page.evaluate(HOLD_DELETE)
    reset()
    held(page)
    finish(page)
    typed(page, f"{name} Factory reset", kept)

    begin(page, "34")
    page.click("#b-reset")
    page.click("#b-soft-reset")
    confirm(page)
    page.wait_for_timeout(1500)
    focus = page.evaluate(FOCUS)
    check(focus == "screen", f"{name} Reset: the calculator has the focus ({focus})")

    # The page takes the replacement for failed.
    wait_condition(page, READY, timeout=90000)
    page.evaluate(HOLD, ["newCalculator", False])
    reset()
    held(page)
    finish(page)
    focus = page.evaluate(FOCUS)
    check(focus == "screen", f"{name} Factory reset that fails: the calculator has the focus ({focus})")
    page.reload(wait_until="domcontentloaded")

    # The user went to a control, or opened a dialog, before it was over.
    for what in ("a control", "a dialog"):
        begin(page, "34")
        page.evaluate(HOLD_DELETE)
        reset()
        held(page)
        if what == "a control":
            page.focus("#zoom")
        else:
            page.click("#b-appearance")
        finish(page)
        focus = page.evaluate(FOCUS)
        good = focus == "zoom" if what == "a control" else page.evaluate("!!document.activeElement.closest('#appearancedlg[open]')")
        check(good, f"{name} Factory reset: {what} chosen meanwhile keeps the focus ({focus})")
        page.reload(wait_until="domcontentloaded")

    # Each of these buttons closes the Settings panel.
    begin(page, "34")
    page.click("#b-settings")
    state = state_of(page)
    for action in ("Open state", "Resume state"):
        kept = begin(page, "56")
        page.evaluate(HOLD, ["openStatePath", None])
        page.click("#b-settings")
        if action == "Open state":
            give_state(page, state)
        else:
            page.click("#b-resume")
        confirm(page)
        held(page)
        finish(page)
        typed(page, f"{name} {action}", kept)

    begin(page, "34")
    page.evaluate(HOLD, [switch, None])
    page.focus("#calc")
    page.select_option("#calc", other)
    held(page)
    finish(page)
    wait_condition(page, "id => currentModel.modelId === id", arg=other.split("/")[1], timeout=60000)
    typed(page, f"{name} change of model", 0)

    check(not page.errors, f"{name}: no page errors {page.errors[:2]}")
    page.close()


def failed_download(context, base, name, model, other):
    """The new model's faceplate does not come, then Try again. The browser must not have it yet."""
    switch = "selectKml" if model == "42s" else "switchEmulator"
    page = open_page(context, f"{base}/#{model}")
    begin(page, "34")
    broken = re.compile(rf"/real{other.split('/')[1].lower()}[^/]*\.face(\?|$)")
    page.route(broken, lambda route: route.abort())
    page.focus("#calc")
    page.select_option("#calc", other)
    wait_condition(page, "() => !$('face-failed').hidden", timeout=60000)
    page.wait_for_timeout(300)
    focus = page.evaluate(FOCUS)
    check(focus == "screen", f"{name} change of model that fails: the calculator has the focus ({focus})")
    page.unroute(broken)
    page.evaluate(HOLD, [switch, None])
    page.click("#face-failed button:has-text('Try again')")
    held(page)
    finish(page)
    wait_condition(page, "id => currentModel.modelId === id", arg=other.split("/")[1], timeout=60000)
    typed(page, f"{name} Try again", 0)
    check(not page.errors, f"{name}: no page errors {page.errors[:2]}")
    page.close()


def lite(context, folder, name, model):
    page = open_page(context, (folder / f"{model}.html").resolve().as_uri())
    kept = begin(page, "34")
    page.evaluate(HOLD_DELETE)
    page.click("#settings-link")
    page.click("#b-new")
    confirm(page)
    held(page)
    finish(page)
    if page.evaluate("$('settings').open"):
        page.locator("#settings").get_by_role("button", name="Close").click()
    typed(page, f"{name} New Calculator", kept)
    begin(page, "34")
    page.click("#settings-link")
    state = state_of(page)
    page.locator("#settings").get_by_role("button", name="Close").click()
    kept = begin(page, "56")
    page.click("#settings-link")
    give_state(page, state)
    confirm(page)
    wait_condition(page, "() => /^opened /.test($('status').textContent)", timeout=60000)
    page.wait_for_timeout(500)
    if page.evaluate("$('settings').open"):
        page.locator("#settings").get_by_role("button", name="Close").click()
    typed(page, f"{name} Open state", kept)
    check(not page.errors, f"{name}: no page errors {page.errors[:2]}")
    page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    args = parser.parse_args()
    if bool(args.base) == bool(args.lite):
        parser.error("give the website's URL or --lite FOLDER")
    with sync_playwright() as playwright:
        browser = getattr(playwright, args.browser).launch()
        # The HP-71B starts through its cold screen, the HP-42S does not.
        for model, other in (("71b", "emu42/42S"), ("42s", "emu42/27S")):
            name = f"{args.browser} {'Lite ' if args.lite else ''}{model}"
            for run in (lite,) if args.lite else (website, failed_download):
                context = browser.new_context(viewport={"width": 1500, "height": 1000}, accept_downloads=True,
                                              service_workers="block")
                context.set_default_timeout(60000)
                try:
                    if args.lite:
                        run(context, args.lite, name, model)
                    else:
                        run(context, args.base.rstrip("/"), name, model, other)
                except Exception as error:   # the next part still runs
                    line = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == __file__][-1]
                    check(False, f"{name}: {type(error).__name__} {str(error).splitlines()[0]} (line {line})")
                context.close()
        browser.close()
    print(f"{passed} passed, {failures} failed, {args.browser}{', Lite' if args.lite else ''}")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
