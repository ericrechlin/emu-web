#!/usr/bin/env python3
"""Run calculator programs through a reload or a hidden renderer's crash."""
import argparse
import base64
from pathlib import Path
from zipfile import ZipFile
from tempfile import TemporaryDirectory

from playwright.sync_api import Error, TimeoutError, sync_playwright

from replay import (check_first_start, copy, face_key, finish_rpl_recovery, keys, load, object_file,
                    open_panel, page_from_file, paste, ready, session_write, wait_copy,
                    wait_session_write)

MODELS = ("48gx", "42s", "50g", "71b")
HELD_KEY_EXTENSIONS = {"28c": "e28", "42s": "e42", "50g": "e48", "71b": "e71"}

# Inspect live calculator memory without suspending the CPU for stack copy.
# The RPL display command leaves the counter on stack while it draws.
COUNTERS = {
    "48gx": r"""() => {
      const read = (a, n) => cc("emuMemRead", "string", ["number", "number"], [a, n]);
      const address = (a) => parseInt([...read(a, 5)].reverse().join(""), 16);
      const x = address(0x806f8);
      for (let i = 0; i < 3; i++) {
        const object = address(x + 5 * i);
        if (address(object) !== 0x02933) continue;
        const data = read(object + 5, 16);
        if (!/^\d{16}$/.test(data)) continue;
        const exponent = Number([...data.slice(0, 3)].reverse().join(""));
        const digits = Number([...data.slice(3, 15)].reverse().join(""));
        const count = Math.round(digits * 10 ** (exponent - 11));
        if (count >= 0 && count < 100000000) return count;
      }
      return null;
    }""",
    "42s": r"""() => {
      const read = (a, n) => cc("emuMemRead", "string", ["number", "number"], [a, n]);
      const word = (a, n = 5) => parseInt([...read(a,n)].reverse().join(""),16);
      const base = word(0x500d1) + 8;
      let address = base + word(base);
      while (address > base && address < 0x60000) {
        if (word(address, 2) === 4 && read(address + 2, 8) === "25547435") {
          const array = address + 12;
          const data = read(array + 20 + 5 * word(array + 15), 16);
          const exponent = Number([...data.slice(0,3)].reverse().join(""));
          return Math.round(Number([...data.slice(3,15)].reverse().join("")) * 10 ** (exponent - 11));
        }
        const link = word(address - 5);
        if (!link) break;
        address -= 5 + link;
      }
      return null;
    }""",
    "71b": r"""() => {
      const data = cc("emuMemRead", "string", ["number", "number"], [0x2f480, 192]);
      const chars = data.match(/../g)?.map(byte =>
        String.fromCharCode(parseInt(byte[1] + byte[0], 16))) || [];
      const display = chars.join("").replace(/\0.*$/, "").trim();
      return /^\d+$/.test(display) ? Number(display) : null;
    }""",
}
COUNTERS["50g"] = COUNTERS["48gx"]


def start_counter(page, model):
    if model in ("48gx", "50g"):
        finish_rpl_recovery(page, model, None)
    else:
        check_first_start(page, model, None)
    open_panel(page)
    if model == "42s":
        # Not a zero: X is zero already, and the page reports a pasted number
        # only when it can see it. The counter is R00 and starts at zero.
        paste(page, "7")
        # PRGM, PGM.FCN → LBL 00, 1, STO+ 00, GTO 00, exit PRGM.
        for key in (61, 74, 61, 64, 11, 72, 72, 62, 21, 75, 72, 72, 61, 16, 72, 72, 61, 74):
            face_key(page, key, scan=True)
    elif model == "71b":
        for line in ("DELAY 0", "10 A=A+1", "20 DISP A", "30 GOTO 10"):
            paste(page, line)
            keys(page, "Enter", scan=True)
        paste(page, "RUN")
        start = "Enter"
    else:
        object_file(page, "counting.txt", b"0.0 DO 1.0 + DUP 1 DISP UNTIL 0 END")
        ready(page)
        # Alpha-lock STR, then right-shift 0 inserts the arrow in STR→.
        sequence = (61, 61, 41, 42, 36, 81, 92) if model == "48gx" else (71, 71, 53, 54, 52, 91, 102)
        for key in sequence:
            face_key(page, key, scan=True)
        start = "Enter"
    page.evaluate("() => saveSession()")
    previous = session_write(page)
    if model == "42s":
        x, y = page.evaluate("""() => {
          const [x, y] = faceButtonRects().get(74);
          const b = canvas.getBoundingClientRect();
          return [b.left + x*b.width/canvas.width, b.top + y*b.height/canvas.height];
        }""")
        page.mouse.click(x, y, delay=160)
    else:
        page.locator("#screen").focus()
        page.keyboard.press(start, delay=160)
    return previous


def read_count(page, model):
    return page.evaluate(COUNTERS[model])


def wait_count(page, model, previous, timeout=10000):
    return page.wait_for_function(f"""previous => {{
      const count = ({COUNTERS[model]})();
      return !Mod._emuIsAsleep() && count > previous ? count : false;
    }}""", arg=previous, timeout=timeout).json_value()


def replay_resume(browser, directory, model, action, record):
    path = directory / (model + ".html")
    context, page, _, _ = page_from_file(browser, path)
    with context:
        checkpoint = start_counter(page, model)
        if not record:
            wait_session_write(page, checkpoint)
            if model == "42s" and action == "reload":
                # Keep the program running in the foreground, without a key or a hide.
                first = session_write(page)
                count = wait_count(page, model, 5)
                wait_session_write(page, first)
                assert read_count(page, model) > count, "The running calculator stopped"
                print("PASS 42s second foreground save without input", flush=True)
        before = wait_count(page, model, wait_count(page, model, 5) + 5)
        if action == "reload":
            page.reload()
        else:
            before_hide = session_write(page)
            # Headless Chromium does not hide a background tab. Deliver the
            # hidden notification and wait for its IndexedDB transaction, then
            # kill the renderer without running its pagehide handler.
            page.evaluate("""() => {
              Object.defineProperty(document, "visibilityState", { value: "hidden" });
              Object.defineProperty(document, "hidden", { value: true });
              document.dispatchEvent(new Event("visibilitychange"));
              return persistQueue;
            }""")
            if not record:
                assert session_write(page) > before_hide, "Hiding did not save the running calculator"
            with page.expect_event("crash", timeout=10000):
                try:
                    page.goto("chrome://crash", wait_until="commit", timeout=5000)
                except Error:
                    # The renderer dies before this navigation can commit.
                    pass
            page = context.new_page()
            page.goto(path.as_uri())
        page.wait_for_function("() => globalThis.__emuwebReady && C.docAvail()", timeout=120000)
        open_panel(page)
        after = read_count(page, model)
        try:
            first = wait_count(page, model, max(5, before - 1))
            later = wait_count(page, model, first + 3)
        except TimeoutError:
            print(f"FAIL {model} {action}: before={before} restored={after} "
                  f"count={read_count(page, model)} idle={page.evaluate('!!Mod._emuIsAsleep()')}", flush=True)
            if not record:
                raise
        else:
            print(f"PASS {model} {action}: before={before} restored={after} "
                  f"count={first}→{later}", flush=True)


def run(directory, models, actions, record):
    with sync_playwright() as p, p.chromium.launch() as browser:
        for model in models:
            if model in MODELS:
                for action in actions:
                    replay_resume(browser, directory, model, action, record)
            if model in HELD_KEY_EXTENSIONS and "reload" in actions and not record:
                held_key_resume(browser, directory, model)
        if "42s" in models and "reload" in actions and not record:
            no_database_resume(browser, directory)
            database_returns(browser, directory)
            checkpoint_full(browser, directory)
            unreadable_saves(browser, directory)


def held_key_resume(browser, directory, model):
    context, page, _, _ = page_from_file(browser, directory / f"{model}.html")
    with context:
        if model == "50g":
            finish_rpl_recovery(page, model, None)
        else:
            check_first_start(page, model, None)
            open_panel(page)
        if model == "71b":
            paste(page, "A=37")
            keys(page, "Enter", scan=True)
        elif model != "50g":
            paste(page, "37")
            if model == "42s":
                for key in (21, 72, 72):  # STO 00
                    face_key(page, key, scan=True)

        name = f"pressed.{HELD_KEY_EXTENSIONS[model]}"
        page.locator("#screen").focus()
        page.keyboard.down("1")
        try:
            saved = page.evaluate("""name => {
              const path = "/tmp/" + name;
              if (C.fileSaveAs(path) !== 1) throw Error("Save with held key failed");
              return Array.from(Mod.FS.readFile(path));
            }""", name)
        finally:
            page.keyboard.up("1")
        load(page, name, bytes(saved))

        if model == "71b":
            keys(page, "Escape", scan=True)
            paste(page, "DISP A+5")
            keys(page, "Enter", scan=True)
            wait_copy(page, lambda value: value.strip() == "42")
        elif model in ("28c", "42s"):
            keys(page, "Escape", scan=True)
            if model == "42s":
                for key in (22, 72, 72):  # RCL 00
                    face_key(page, key, scan=True)
            assert float(copy(page).replace(",", ".")) == 37
            keys(page, "2", "Enter", scan=True)
            assert float(copy(page).replace(",", ".")) == 2
        print(f"PASS {model} snapshot reopened without keeping a browser key held", flush=True)


def no_database_resume(browser, directory, model="42s"):
    """Without IndexedDB the page's checkpoint keeps the calculator: no failure is reported."""
    context = browser.new_context(offline=True, viewport={"width": 1260, "height": 900})
    context.add_init_script(
        "IDBFactory.prototype.open = () => { throw new DOMException('denied', 'SecurityError'); };")
    with context:
        page = context.new_page()
        page.goto((directory / f"{model}.html").as_uri())
        check_first_start(page, model, None)
        open_panel(page)
        paste(page, "37")
        for state in ("hidden", "visible"):
            page.evaluate("""state => {
              Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
              document.dispatchEvent(new Event("visibilitychange"));
              return persistQueue;
            }""", state)
            page.wait_for_timeout(300)
        shown = page.evaluate('() => [$("status").textContent, $("status").hasAttribute("data-error")]')
        assert "could not save" not in shown[0] and not shown[1], f"{model}: a kept calculator was reported lost: {shown}"
        page.reload()
        ready(page)
        open_panel(page)
        assert float(copy(page).replace(",", ".")) == 37, f"{model}: the checkpoint did not bring the calculator back"
    print(f"PASS {model} without IndexedDB: kept by the checkpoint, no failure reported", flush=True)


def database_returns(browser, directory):
    """A visit without IndexedDB must not cost either of two independent saves."""
    for offset in (None, 0, -60000):
        independent_saves(browser, directory, offset)
    for offset in (-60000, 60000):
        independent_saves(browser, directory, offset, legacy=True)


def independent_saves(browser, directory, offset, legacy=False):
    path = directory / "42s.html"
    resumed, other = (37, 12) if legacy and offset > 0 else (12, 37)
    context, page, _, _ = page_from_file(browser, path)
    with context:
        check_first_start(page, "42s", None)
        open_panel(page)
        paste(page, "12")
        assert page.evaluate("() => saveSession()")
        stored = page.evaluate("""() => {
          saveSession = async () => true;  // keep the exact time on close
          return storedTime(sessionPath("42S"));
        }""")
        page.close()

        middle = context.new_page()
        middle.add_init_script(
            "IDBFactory.prototype.open = () => { throw new DOMException('denied', 'SecurityError'); };")
        middle.goto(path.as_uri())
        check_first_start(middle, "42s", None)
        open_panel(middle)
        if offset is not None:
            middle.evaluate("time => { Date.now = () => time; }", stored + offset)
        paste(middle, "37")
        assert middle.evaluate("() => !storageReady && checkpointKept")
        if offset is not None:
            assert middle.evaluate("emuWebLite.storedCheckpoint().timestamp") == stored + offset
        if legacy:
            # Lite 1.0 saved the same bytes and time without a parent note.
            middle.evaluate("""() => {
              saveSession = async () => true;
              localStorage.removeItem(emuWebLite.namespace + ":checkpoint-follows");
            }""")
            assert middle.evaluate("emuWebLite.storedCheckpoint().follows") is None
        middle.close()

        page = context.new_page()
        abort = offset == 0 or (legacy and offset > 0)
        if abort:
            # The database opens but aborts every attempt to back up the
            # independent copy on this visit. Try again on the next reload.
            page.add_init_script("""if (!sessionStorage.retry) {
              const put = IDBObjectStore.prototype.put;
              IDBObjectStore.prototype.put = function(value, key) {
                const result = put.apply(this, arguments);
                if (String(key).includes(".set-aside-local-")) {
                  this.transaction.abort();
                  window.aborted = true;
                }
                return result;
              };
            }""")
        page.goto(path.as_uri())
        ready(page)
        assert page.evaluate("() => storageReady")
        link = page.locator("#set-aside-link")
        if abort:
            assert link.is_visible(), "No download after the backup failed"
            assert page.evaluate("""async () => {
              await persistQueue;
              await saveSession();
              sessionStorage.retry = "1";
              return window.aborted && !!emuWebLite.storedCheckpoint();
            }"""), "The checkpoint was lost after an aborted backup"
            page.reload()
            ready(page)
        assert link.is_visible(), f"No download for the other save: {page.locator('#status').inner_text()!r}"
        with page.expect_download() as download:
            link.click()
        name, data = download.value.suggested_filename, download.value.path().read_bytes()
        open_panel(page)
        assert float(copy(page).replace(",", ".")) == resumed
        page.reload()
        ready(page)
        open_panel(page)
        assert float(copy(page).replace(",", ".")) == resumed
        assert page.evaluate(STORED, f"/persist/sessions/{name}") == base64.b64encode(data).decode("ascii")
        page.locator("#settings-link").click()
        with page.expect_download() as again:
            page.get_by_role("button", name="Download copy from").click()
        assert again.value.path().read_bytes() == data
    context, page, _, _ = page_from_file(browser, path)
    with context:
        load(page, name, data)
        open_panel(page)
        assert float(copy(page).replace(",", ".")) == other
    print(f"PASS 42s IndexedDB returned (clock offset {offset}, legacy {legacy}): "
          f"resumed {resumed}, kept and reopened {other}", flush=True)


def checkpoint_full(browser, directory):
    """A failed replacement must leave the last checkpoint and its history together."""
    context = browser.new_context(offline=True)
    context.add_init_script(
        "IDBFactory.prototype.open = () => { throw new DOMException('denied', 'SecurityError'); };")
    with context:
        page = context.new_page()
        page.goto((directory / "42s.html").as_uri())
        check_first_start(page, "42s", None)
        open_panel(page)
        paste(page, "37")
        saved = page.evaluate("""() => {
          const set = Storage.prototype.setItem;
          document.addEventListener("keyup", () => { window.failed = false; });
          Storage.prototype.setItem = function (key, value) {
            if (key.endsWith(":checkpoint")) {
              window.failed = true;
              throw new DOMException("full", "QuotaExceededError");
            }
            return set.call(this, key, value);
          };
          return emuWebLite.storedCheckpoint();
        }""")
        assert saved and saved["follows"]
        keys(page, "3", "8", "Enter", scan=True)
        page.wait_for_function("() => window.failed")
        assert page.locator('[data-register="X"]').inner_text() == "38"
        shown = page.locator("#status")
        kept = page.evaluate("() => emuWebLite.storedCheckpoint()") == saved
        assert kept and shown.is_visible() and "Save state as" in shown.inner_text(), (
            f"Checkpoint intact: {kept}, status: {shown.inner_text()!r}")
        page.reload()
        ready(page)
        open_panel(page)
        assert float(copy(page).replace(",", ".")) == 37
    print("PASS 42s full storage: warned before leaving, reopened 37", flush=True)


STORED = """path => Mod.FS.analyzePath(path).exists
  ? btoa(Array.from(Mod.FS.readFile(path), byte => String.fromCharCode(byte)).join("")) : null"""


def unreadable_saves(browser, directory, model="42s"):
    """A save the calculator refuses is reported, offered for download and kept, whatever happens later."""
    def stored(name):
        data = page.evaluate(STORED, f"/persist/sessions/{name}")
        return None if data is None else base64.b64decode(data)

    def reload_with(data):
        """Reload with this save in the page's storage and nothing newer beside it."""
        assert page.evaluate("""async data => {
          await persistQueue;
          saveSession = async () => true;  // the page saves itself while it goes
          const bytes = Uint8Array.from(atob(data), char => char.charCodeAt(0));
          const kept = await persistBytes(sessionPath(currentModel.modelId).replace("/persist/", ""), bytes, Date.now());
          emuWebLite.clearCheckpoint();
          return kept;
        }""", base64.b64encode(data).decode("ascii")), f"{model}: the unreadable save was not stored"
        page.reload()
        ready(page)

    def reported(data, name):
        shown = page.locator("#status")
        assert "the saved calculator was set aside" in shown.inner_text(), f"{model}: {shown.inner_text()!r}"
        with page.expect_download(timeout=10000) as download:
            page.locator("#set-aside-link").click()
        assert download.value.suggested_filename == name, download.value.suggested_filename
        assert download.value.path().read_bytes() == data, f"{model}: the download is not the save"
        assert stored(name) == data, f"{model}: {name} is not the save"

    def use(number):
        """Type on the new calculator, save it and come back to it."""
        open_panel(page)
        paste(page, number)
        assert page.evaluate("() => saveSession()"), f"{model}: the new calculator was not saved"
        page.reload()
        ready(page)
        open_panel(page)
        assert float(copy(page).replace(",", ".")) == float(number), f"{model}: the new calculator did not come back"

    context, page, failures, _ = page_from_file(browser, directory / f"{model}.html")
    with context:
        check_first_start(page, model, None)
        assert page.evaluate("() => saveSession()")
        current = page.evaluate("() => sessionPath(currentModel.modelId).split('/').pop()")
        stem, extension = current.rsplit(".", 1)
        first_name, second_name = f"{stem}.set-aside.{extension}", f"{stem}.set-aside-2.{extension}"
        whole = stored(current)
        first, second = b"\0" * 16 + whole[16:], b"This is not a calculator."
        reload_with(first)
        reported(first, first_name)
        use("37")
        assert stored(first_name) == first, f"{model}: the save set aside changed"
        reload_with(second)
        reported(second, second_name)
        assert stored(first_name) == first, f"{model}: a second unreadable save replaced the first"
        use("73")
        assert (stored(first_name), stored(second_name)) == (first, second), f"{model}: a save set aside changed"
        assert not failures, failures
    print(f"PASS {model} unreadable saves: reported, offered for download and kept", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--model", action="append", choices=(*MODELS, "28c"))
    parser.add_argument("--action", action="append", choices=("reload", "kill"))
    parser.add_argument("--record", action="store_true", help="record a historical package's failures")
    args = parser.parse_args()
    actions = args.action or ("reload",)
    check_held_keys = "reload" in actions and not args.record
    if not check_held_keys and args.model and "28c" in args.model:
        parser.error("28c supports the held-key reload check")
    models = args.model or ((*MODELS, "28c") if check_held_keys else MODELS)
    if args.package.is_dir():
        run(args.package.resolve(), models, actions, args.record)
    else:
        with TemporaryDirectory(prefix="emu-lite-running-") as scratch, ZipFile(args.package) as bundle:
            for model in models:
                filename = model + ".html"
                (Path(scratch) / filename).write_bytes(bundle.read(filename))
            run(Path(scratch), models, actions, args.record)


if __name__ == "__main__":
    main()
