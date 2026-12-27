#!/usr/bin/env python3
"""What a user saved with version 1.0 opens in this version.
GPL-2.0-or-later.

    python3 tools/test_saved_by_1_0.py --old OLD --new NEW [--browser firefox] [--models emu42 emu48/50g ...]
    python3 tools/test_saved_by_1_0.py --lite --old OLD --new NEW [--browser firefox] [--models 42s ...]

OLD is the unpacked package of version 1.0 (or the folder with its Lite pages),
NEW the one under test. A browser profile is used with OLD: every calculator is
started, typed on and left; settings, a card, an SD card, a module, a ROM file
of the user's own and state files are added. Then the same address serves NEW to
the same profile. Every calculator must show the display it was left with, every
file and setting must still be there, and every state file must open. A saved
calculator that is damaged is set aside with all its bytes, not written over.
"""
import base64
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import lcd_hash, upload_state, wait_condition
from test_28c_memory import fill, total
from test_two_tabs import enter, hide, show, value

READY = """() => globalThis.__emuwebReady && C.docAvail() && currentModel && kmiScancodes &&
    !emulatorSwitchPending && Mod._getState() === 0"""
FILES = """async () => {
    const out = {}, fs = Mod.FS;
    const walk = (dir) => { for (const name of fs.readdir(dir)) {
        if (name === "." || name === "..") continue;
        const path = `${dir}/${name}`, stat = fs.stat(path);
        if (fs.isDir(stat.mode)) walk(path); else out[path] = fs.readFile(path);
    } };
    await persistQueue;
    if (fs.analyzePath("/persist").exists) walk("/persist");
    for (const path in out) out[path] = [out[path].length,
        [...new Uint8Array(await crypto.subtle.digest("SHA-256", out[path]))].map(b => b.toString(16).padStart(2, "0")).join("")];
    return out;
}"""
PREFS = """() => Object.fromEntries(Object.keys(localStorage).filter(key => !/:(checkpoint|resuming|session)\\b/.test(key))
    .map(key => [key, localStorage.getItem(key)]))"""
MODELS = {"emu42": "10B 14B 17B 17BII 19BII 20S 21S 22S 27S 28S 32S 32SII 42S", "emu28": "28C", "emu71": "71B",
          "emu48": "38G 39G 39g+ 39gs 40G 40gs 48G 48GX 48SX 48gII 49G 49g+ 50g"}


# 1.0 is looked at longer than the new version. A phase of the cursor that is missed in 1.0
# would count as a display that only the new version shows.
OLD_LOOK = 12


def displays(page, seconds):
    """Every display that stands in that time; a cursor may blink. A display
    counts when three looks in a row show it: none of them can be half drawn."""
    seen, last, count, end = set(), None, 0, time.monotonic() + seconds
    while time.monotonic() < end:
        now = lcd_hash(page)
        count = count + 1 if now == last else 1
        if count == 3:
            seen.add(now)
        last = now
        page.wait_for_timeout(50)
    assert seen, "the display never stands still"
    return seen


def go_on(page, seconds=4):
    """One more digit: the displays after it show that the number typed is there and a key works."""
    page.locator("#screen").focus()
    page.keyboard.press("7", delay=160)
    page.wait_for_timeout(900)
    return displays(page, seconds)


def open_state(page, state):
    upload_state(page, "saved.bin", state)
    page.wait_for_function("() => $('status').textContent === 'opened saved.bin'", timeout=60000)
    ready(page)
    page.wait_for_timeout(1500)


def check(page, was, report, what):
    """The display 1.0 left, and after one more digit the one that 1.0 shows."""
    for now, old, text in ((displays(page, 4), was["shown"], what), (go_on(page), was["next"], f"{what}, one more digit")):
        if now - old:
            print(f"  {text}: displays {sorted(now)}, in 1.0 {sorted(old)}", flush=True)
        report(not now - old, text, len(now - old))


def use(page):
    """Past the first screen, then 4 and 2; False if they do not show."""
    page.locator("#screen").focus()
    first = [("F6",)] if page.evaluate("currentModel.modelId") == "19BII" else [
        (), ("Escape",), ("Enter",), ("F6",), ("F1",), ("Escape", "Enter"), ("F6", "Escape"), ("F6", "Enter")]
    for keys in first:
        for key in keys:
            page.keyboard.press(key, delay=160)
            page.wait_for_timeout(1500)
        before = displays(page, 3)
        for key in "42":
            page.keyboard.press(key, delay=160)
            page.wait_for_timeout(250)
        page.wait_for_timeout(700)
        if not before & displays(page, 3):
            return True
    return False


def ready(page, model=None):
    page.wait_for_function(READY, timeout=120000)
    if model:
        page.wait_for_function("id => currentModel.modelId === id", arg=model, timeout=60000)


def runs(page, folder):
    """This version, and no other, is in the browser: one address serves both here, and a server
    answers "not changed" for files that are older than the browser's copy."""
    meant = re.search(r'emu-web-build" content="(\w+)"', (folder / "index.html").read_text(encoding="utf-8"))[1]
    build = page.evaluate("BUILD")
    print(f"  runs {build[:8]}", flush=True)
    assert build == meant, f"the wrong version runs: {build[:8]}, not {meant[:8]}"


class Site:
    """The package at an address that stays the same."""

    def __init__(self, folder, port):
        self.address = f"http://127.0.0.1:{port}/"
        self.run = subprocess.Popen([sys.executable, "serve.py", str(port), "--no-browser"], cwd=folder,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        assert self.run.poll() is None, f"{folder} is not served"

    def stop(self):
        self.run.terminate()
        self.run.wait()


def choose(page, value):
    page.locator("#calc").select_option(value)
    ready(page, value.split("/")[1])
    page.wait_for_timeout(2000)


def add_things(page, family):
    """Settings and files of the user's own, made by the page itself."""
    page.evaluate("""() => { for (const [id, value] of [["expand-keys", false], ["snap-zoom", false]]) {
        $(id).checked = value; $(id).dispatchEvent(new Event("change", { bubbles: true })); }
        $("speed").value = "2"; $("speed").dispatchEvent(new Event("change", { bubbles: true })); }""")
    if family == "emu42":
        choose(page, "emu42/27S")
        page.evaluate("async () => addRomFiles([new File([Mod.FS.readFile(`${ASSET_DIR}/HP27S.ROM`)], 'HP27S.ROM')])")
    if family == "emu48":
        choose(page, "emu48/48GX")
        page.evaluate("""async () => {
            const image = saveCardFile("from-1.0.bin", new Uint8Array(128 * 2048).fill(5));
            if (cc("emuSetPort2", "number", ["string", "number"], [image, 1]) !== 1) throw new Error("no card in port 2");
            writePref(cardPrefKey(currentModel), JSON.stringify({ name: cardBase(image), write: true }));
            await syncPersist();
        }""")
        choose(page, "emu48/50g")
        page.evaluate("""async () => {
            Mod.FS.mkdirTree(SD_DIR);
            const path = `${SD_DIR}/from-1.0.img`;
            if (!cc("emuSdCardCreate", "number", ["string", "number"], [path, 16])) throw new Error("no SD card");
            if (!cc("emuSdCardSelect", "number", ["string", "number"], [path, 1])) throw new Error("SD card not inserted");
            await syncPersist();
        }""")
    if family == "emu71":
        page.evaluate("async () => persistBytes('modules/FROM10.BIN', new Uint8Array(16384).fill(7))")


CARDS = """() => HAS_CARDS ? { sd: isSdModel() ? sdImage() : "", port2: isCardModel() ? cardsInfo().port2.file : "" } : null"""


def hosted(playwright, args, family, port, report):
    models = [f"{family}/{model}" for model in MODELS[family].split()
              if not args.models or family in args.models or f"{family}/{model}" in args.models]
    if not models:
        return
    profile = tempfile.mkdtemp(prefix="emu-web-profile-")
    options = dict(viewport=dict(width=1500, height=1050), accept_downloads=True)
    kind = getattr(playwright, args.browser)
    old, site = {}, Site(args.old, port)
    ctx = kind.launch_persistent_context(profile, **options)
    try:
        page = ctx.new_page()
        page.goto(site.address + "#" + models[0].split("/")[1].lower().replace("+", "plus"), wait_until="domcontentloaded")
        ready(page)
        runs(page, args.old)
        add_things(page, family)
        for value in models:
            choose(page, value)
            typed = use(page)
            assert typed, f"{value}: nothing typed"
            assert page.evaluate("saveSession()"), f"{value}: not saved"
            with page.expect_download() as download:
                page.evaluate("$('b-save').click()")
            state = Path(download.value.path()).read_bytes()
            old[value] = dict(shown=displays(page, OLD_LOOK), kml=page.evaluate("currentModel.kml"), state=state,
                              cards=page.evaluate(CARDS))
        page.wait_for_timeout(500)
        files, prefs = page.evaluate(FILES), page.evaluate(PREFS)
        page.close(run_before_unload=True)
        ctx.close()
        with kind.launch() as browser:
            page = browser.new_page(viewport=options["viewport"])
            page.goto(site.address + "#" + models[0].split("/")[1].lower().replace("+", "plus"), wait_until="domcontentloaded")
            ready(page)
            for value in models:
                open_state(page, old[value]["state"])
                ready(page, value.split("/")[1])
                old[value]["next"] = go_on(page, OLD_LOOK)
                assert not old[value]["next"] & old[value]["shown"], f"{value}: the digit changes nothing in 1.0"
        site.stop()

        site = Site(args.new, port)
        ctx = kind.launch_persistent_context(profile, **options)
        page = ctx.new_page()
        page.goto(site.address + "#" + models[-1].split("/")[1].lower().replace("+", "plus"), wait_until="domcontentloaded")
        ready(page)
        runs(page, args.new)
        version = page.evaluate("BUILD")
        now, kept = page.evaluate(FILES), page.evaluate(PREFS)
        lost = [path for path in files if "/sessions/" not in path and now.get(path) != files[path]]
        gone = [path for path in files if path not in now]
        changed = [key for key in prefs if kept.get(key) != prefs[key]
                   and not key.endswith((":emulator", ":model")) and ":kml:" not in key]
        report(not lost and not gone and not changed,
               f"{family}: {len(files)} files, {len(prefs)} settings of 1.0 in {version}", lost or gone or changed)
        for value in models:
            try:
                choose(page, value)
                was = old[value]
                got = [page.evaluate("currentModel.kml"), page.evaluate(CARDS)]
                report(got == [was["kml"], was["cards"]], f"{value}: its faceplate and cards", got)
                check(page, was, report, f"{value}: the calculator in the browser")
            except Exception as error:
                report(False, f"{value}: the calculator in the browser", str(error).splitlines()[0][:200])
        ctx.close()

        # State files, in a profile that knows nothing.
        with kind.launch() as browser:
            page = browser.new_page(viewport=options["viewport"])
            page.goto(site.address + "#" + models[0].split("/")[1].lower().replace("+", "plus"), wait_until="domcontentloaded")
            ready(page)
            for value in models:
                try:
                    open_state(page, old[value]["state"])
                    ready(page, value.split("/")[1])
                    check(page, old[value], report, f"{value}: the state file")
                except Exception as error:
                    report(False, f"{value}: the state file", str(error).splitlines()[0][:200])

            # A damaged one: set aside with all its bytes, and offered as a file.
            page.close()
            page = browser.new_page()
            page.goto(site.address + "#" + models[0].split("/")[1].lower().replace("+", "plus"), wait_until="domcontentloaded")
            ready(page)
            model = page.evaluate("currentModel.modelId")
            page.evaluate("async () => { globalThis.saveSession = null; emulatorSwitchPending = true; "
                          "await persistBytes(sessionPath(currentModel.modelId).slice(9), new Uint8Array(3000).fill(0x33)); }")
            page.reload()
            page.wait_for_function("() => globalThis.__emuwebReady && C.docAvail()", timeout=60000)
            page.wait_for_timeout(2500)
            found = page.evaluate("""() => ["/persist/sessions"].flatMap(d => Mod.FS.readdir(d).filter(f => f.includes("set-aside"))
                .map(f => { const b = Mod.FS.readFile(`${d}/${f}`); return [b.length, b.every(x => x === 0x33)]; }))""")
            link = page.evaluate("!!$('set-aside-link')")
            report(found == [[3000, True]] and link, f"{model}: a damaged calculator is set aside and offered as a file", [found, link])
    finally:
        try:
            ctx.close()
        except Exception:
            pass
        site.stop()
        shutil.rmtree(profile, ignore_errors=True)


ORIGINALS = """() => { const d = "/persist/originals"; return !Mod.FS.analyzePath(d).exists ? []
    : Mod.FS.readdir(d).filter(f => f[0] !== ".").sort().map(f => [f, [...Mod.FS.readFile(`${d}/${f}`)]]); }"""
# The same, as the browser has stored it: Lite and the page keep it in IndexedDB, each under a name of its own.
STORED = """async () => { await persistQueue; const name = (await indexedDB.databases()).map(db => db.name).find(name => name.endsWith("/persist"));
    const db = await new Promise(done => { const open = indexedDB.open(name); open.onsuccess = () => done(open.result); });
    const files = await new Promise(done => { const out = [], ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").openCursor();
        ask.onsuccess = () => { const at = ask.result; if (!at) return done(out);
            if (/^\\/persist\\/originals\\/./.test(at.key)) out.push([at.key.split("/").pop(), [...at.value.contents]]); at.continue(); }; });
    db.close(); return files; }"""
# The saved calculator as the browser has stored it, whatever the page has changed in its own copy.
SESSION = """async () => { const db = await new Promise(done => Mod.IDBFS.getDB(PERSIST, (error, db) => done(db)));
    return new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").get(sessionPath("28C"));
        ask.onsuccess = () => done([...ask.result.contents]); }); }"""
COPIES = "Object.entries(localStorage).filter(([key]) => /:checkpoint(:|$)/.test(key)).map(([, text]) => text.split(':').pop())"
# Everything of a calculator that the browser has stored: the saved one and those set aside.
ALL = """async () => { const db = await new Promise(done => Mod.IDBFS.getDB(PERSIST, (error, db) => done(db)));
    return new Promise(done => { const ask = db.transaction("FILE_DATA").objectStore("FILE_DATA").getAll();
        ask.onsuccess = () => done(ask.result.map(entry => entry.contents || entry.state).filter(Boolean).filter(bytes => bytes.length < 1e6).map(bytes => [...bytes])); }); }"""
REFUSE = """() => { IDBObjectStore.prototype.put = () => { throw new DOMException("refused", "QuotaExceededError"); }; }"""


class Folder:
    """A Lite page in a folder of its own, replaced at the same place."""

    def __init__(self, folder, place):
        shutil.copy(folder / "28c.html", place / "28c.html")
        self.address = (place / "28c.html").as_uri()

    def stop(self):
        pass


def kept_28c(page, before, report, what, pictures=None):
    """The state as 1.0 saved it is kept, and said once."""
    page.wait_for_function("() => $('confirmdlg').open", timeout=30000)
    said = page.evaluate("$('confirm-text').textContent")
    print(f"  the message, {what}: {said}", flush=True)
    if pictures:
        pictures.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(pictures / f"28c-message-{what.replace(' ', '-').replace(chr(39), '')}.png"))
    page.locator("#confirm-ok").click()
    names = [name for name, data in page.evaluate(STORED) if bytes(data) == before]
    report(len(names) == 1 and f"kept in this browser as {names[0]}." in said, f"28C, the original is stored as it was and named: {what}", [names, said])


def damaged(page):
    """A state that 1.0 saved in its first pause, and the same for the browser's own copy."""
    fill(page)
    with page.expect_download() as download:     # its first pause
        page.evaluate("$('b-save').click()")
    state = Path(download.value.path()).read_bytes()
    page.wait_for_timeout(1000)
    page.reload()                                # a new one for the browser's own copy
    ready(page, "28C")
    page.evaluate("$('b-new').click()")
    page.locator("#confirm-ok").click()
    page.wait_for_timeout(5500)
    fill(page)
    hide(page)
    return state


def stack_28c(playwright, args, port, report):
    """HP-28C: 1.0 saved a new calculator with the data of both modules in one."""
    profile, place = tempfile.mkdtemp(prefix="emu-web-profile-"), Path(tempfile.mkdtemp(prefix="emu-lite-place-"))
    options = dict(viewport=dict(width=1100, height=800), accept_downloads=True)
    kind = getattr(playwright, args.browser)
    serve = (lambda folder: Folder(folder, place)) if args.lite else (lambda folder: Site(folder, port))
    say = report
    report = lambda good, what, detail=None: say(good, ("Lite, " if args.lite else "") + what, detail)
    site = serve(args.old)
    ctx = kind.launch_persistent_context(profile, **options)

    def visit(folder, refuse=False, query=""):
        page = ctx.new_page()
        if refuse:
            page.add_init_script(f"globalThis.closingCopies = {COPIES};")
            page.add_init_script(f"({REFUSE})()")
        page.goto(site.address + query + ("" if args.lite else "#28c"), wait_until="domcontentloaded")
        ready(page, "28C")
        if not args.lite:
            runs(page, folder)
        page.wait_for_timeout(1500)
        return page

    def opened(page, name, state):
        upload_state(page, name, state)
        page.wait_for_function("name => $('status').textContent === `opened ${name}`", arg=name, timeout=60000)
        ready(page, "28C")
        page.wait_for_timeout(2500)

    try:
        page = visit(args.old)
        if not args.lite:
            state = damaged(page)
            if args.state:
                args.state.write_bytes(state)
        else:
            # Lite 1.0 did not save it so by itself: the page's file is put in the place of its saved calculator.
            state = args.state.read_bytes()
            page.evaluate("""async bytes => { saveSession = async () => false; await persistQueue; Mod.FS.mkdirTree(`${PERSIST}/sessions`);
                Mod.FS.writeFile(sessionPath("28C"), Uint8Array.from(bytes)); if (!await syncPersist()) throw new Error("not stored");
                for (const key of Object.keys(localStorage)) if (/:checkpoint/.test(key)) localStorage.removeItem(key); }""", list(state))
        page.close(run_before_unload=True)
        ctx.close()
        site.stop()
        site = serve(args.new)
        ctx = kind.launch_persistent_context(profile, **options)

        # The browser refuses to store anything: the original stays what is stored.
        page = visit(args.new, True)
        stored = bytes(page.evaluate(SESSION))       # not saved again yet
        # 1.0 can leave a later copy of the calculator beside it, made as its tab closed. This page cannot
        # store both, so it opens one of them and leaves both. The next visit opens the later one.
        copies_1_0 = [base64.b64decode(text) for text in page.evaluate("closingCopies")]
        page.wait_for_function("() => $('confirmdlg').open", timeout=30000)
        said = page.evaluate("$('confirm-text').textContent")
        with page.expect_download() as download:
            page.locator("#confirm-save").click()
        file = Path(download.value.path()).read_bytes()
        hide(page)
        copies = [base64.b64decode(text) for text in page.evaluate(COPIES)]
        report("could not store" in said and file in [stored, *copies_1_0] and copies == copies_1_0, "28C, storage refused: the original is offered as a file, and no quick copy takes its place",
               [said, file == stored, len(copies_1_0), len(copies)])
        print(f"      1.0 left {1 + len({*copies_1_0} - {stored})} different saves", flush=True)
        report(bytes(page.evaluate(SESSION)) == stored, "28C, storage refused: the original is still what is stored")
        page.close()
        page = visit(args.new)
        everything = list(map(bytes, page.evaluate(ALL)))
        report(all(old in everything for old in (stored, *copies_1_0)), "28C, the next visit has each save that 1.0 left", [len(copies_1_0), [old in everything for old in (stored, *copies_1_0)]])
        kept = [bytes(data) for _, data in page.evaluate(STORED)]
        session = next((old for old in (*copies_1_0, stored) if old in kept), stored)

        at = 20 + int.from_bytes(state[16:20], "little") + 4        # the window's place, the first field of the calculator
        # Another file than the calculator in the browser: what is kept already is not told again.
        other = state[:at] + bytes([100]) + state[at + 1:]
        assert other != session
        for what, old in (("the calculator in the browser", session), ("the state file", other)):
            try:
                if what == "the state file":
                    opened(page, "saved.bin", other)
                kept_28c(page, old, report, what, args.pictures)
                # Closed and opened again without a key, then after a key: the original stays, and nothing is said twice.
                for step in ("at once", "after a key"):
                    if step == "after a key":
                        enter(page, "97")
                    page.close(run_before_unload=True)
                    page = visit(args.new)
                    kept = [bytes(data) for _, data in page.evaluate(STORED)]
                    told = page.evaluate("$('confirmdlg').open")
                    report(kept.count(old) == 1 and len(kept) == (1 if old == session else 2) and not told,
                           f"28C, closed {step} and opened again: the original is there once, no second message: {what}", [len(kept), kept.count(old), told])
                offered = page.evaluate("[...document.querySelectorAll('button')].filter(b => b.id.startsWith('28C-original-')).length")
                report(offered == len(kept), f"28C, Settings offers the original: {what}", [offered, len(kept)])
                # The same file again: no second copy and no second message.
                count = len(page.evaluate(STORED))
                opened(page, "again.bin", old)
                told, now = page.evaluate("$('confirmdlg').open"), len(page.evaluate(STORED))
                report(not told and now == count, f"28C, opened again without a word: {what}", [told, count, now])
            except Exception as error:
                report(False, f"28C, {what}", str(error).splitlines()[0][:200])

        # Two tabs, each with another file, and neither knows what the other one keeps.
        files = [state[:at] + bytes([number]) + state[at + 1:] for number in (101, 102)]
        page.close()
        pages = [visit(args.new, query="?sessions=off") for _ in range(2)]
        if args.same_names:
            for tab in pages:
                tab.evaluate("() => { originalSum = () => 'same'; }")
        for tab, file in zip(pages, files):
            opened(tab, "tab.bin", file)
            tab.wait_for_function("() => $('confirmdlg').open", timeout=30000)
            tab.evaluate("persistQueue")
        stored = [bytes(data) for _, data in pages[1].evaluate(STORED)]
        report(all(file in stored for file in files), "28C, two tabs keep two originals", [file in stored for file in files])
        for tab in pages:
            tab.evaluate("$('confirmdlg').close('')")

        # Without storage nothing is written over, and the original is offered as a file.
        page = pages[0]
        pages[1].close()
        page.evaluate("storageReady = false")
        last = state[:at] + bytes([103]) + state[at + 1:]
        opened(page, "unkept.bin", last)
        page.wait_for_function("() => $('confirmdlg').open", timeout=30000)
        said = page.evaluate("$('confirm-text').textContent")
        with page.expect_download() as download:
            page.locator("#confirm-save").click()
        report("could not store" in said and Path(download.value.path()).read_bytes() == last, "28C, no storage: the original is offered as a file", said)
    finally:
        try:
            ctx.close()
        except Exception:
            pass
        site.stop()
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(place, ignore_errors=True)


def lite(playwright, args, name, report):
    """A Lite page replaced by the new one at the same place."""
    place = Path(tempfile.mkdtemp(prefix="emu-lite-place-"))
    kind = getattr(playwright, args.browser)
    options = dict(viewport=dict(width=1260, height=900), accept_downloads=True)
    try:
        shutil.copy(args.old / name, place / name)
        ctx = kind.launch_persistent_context(str(place / "profile"), **options)
        page = ctx.new_page()
        page.goto((place / name).as_uri())
        ready(page)
        page.wait_for_timeout(2000)
        assert use(page), "nothing typed"
        page.evaluate("saveSession()")
        with page.expect_download() as download:
            page.evaluate("$('b-save').click()")
        state = Path(download.value.path()).read_bytes()
        was = dict(shown=displays(page, OLD_LOOK))
        page.close(run_before_unload=True)
        ctx.close()
        with kind.launch() as browser:
            page = browser.new_page(viewport=options["viewport"])
            page.goto((place / name).as_uri())
            ready(page)
            page.wait_for_timeout(2000)
            open_state(page, state)
            was["next"] = go_on(page, OLD_LOOK)
            assert not was["next"] & was["shown"], "the digit changes nothing in 1.0"
        shutil.copy(args.new / name, place / name)
        ctx = kind.launch_persistent_context(str(place / "profile"), **options)
        page = ctx.new_page()
        page.goto((place / name).as_uri())
        ready(page)
        page.wait_for_timeout(2000)
        check(page, was, report, f"Lite {name}: the calculator in the browser")
        open_state(page, state)
        check(page, was, report, f"Lite {name}: the state file")
        ctx.close()
    finally:
        shutil.rmtree(place, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="See the head of this file.")
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--models", nargs="+")
    parser.add_argument("--port", type=int, default=8460)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--lite", action="store_true")
    parser.add_argument("--pictures", type=Path, help="a folder for pictures of the HP-28C's message")
    parser.add_argument("--state", type=Path, help="28c-stack: the page writes the state of 1.0 there, Lite reads it and needs it")
    parser.add_argument("--same-names", action="store_true", help="control: the originals of two tabs have one name, and one is lost")
    args = parser.parse_args()
    results = []

    def report(good, what, detail=None):
        results.append(good)
        print(f"{'PASS' if good else 'FAIL'} {what}{'' if good else f': {detail}'}", flush=True)

    def job(item):
        number, name = item
        try:
            with sync_playwright() as playwright:
                if name == "28c-stack":
                    stack_28c(playwright, args, args.port + number, report)
                elif args.lite:
                    lite(playwright, args, name, report)
                else:
                    hosted(playwright, args, name, args.port + number, report)
        except Exception as error:
            report(False, name, f"{str(error).splitlines()[0][:250]} ({traceback.extract_tb(error.__traceback__)[-1].lineno})")

    names = [page.name for page in sorted(args.old.glob("*.html")) if page.name != "index.html"
             and (not args.models or page.stem in args.models)] + ["28c-stack"] * (args.state is not None and (not args.models or "28c-stack" in args.models)) if args.lite else [
        name for name in [*MODELS, "28c-stack"] if not args.models or name in args.models
        or any(model.startswith(name + "/") for model in args.models or [])]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(job, enumerate(names)))
    print(f"{sum(results)} passed, {len(results) - sum(results)} failed, {args.browser}{', Lite' if args.lite else ''}")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
