#!/usr/bin/env python3
"""Emu Web regressions. Run against tools/serve.py or an unpacked release."""
import os
import sys
import unittest

from playwright.sync_api import sync_playwright

import topbar_controls

from browser_helpers import stack, stack_x


# The base URL: the first argument, else EMUWEB_AUDIT_URL.
BASE = (sys.argv.pop(1) if len(sys.argv) > 1 and sys.argv[1].startswith("http")
        else os.environ.get("EMUWEB_AUDIT_URL", "http://127.0.0.1:8421")).rstrip("/")
BUILD = os.environ.get("EMUWEB_AUDIT_BUILD", "threads")
from browser_helpers import finish_memory_recovery

READY = "globalThis.__emuwebReady && C.docAvail()"


class BrowserReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.ctx = self.browser.new_context()
        self.addCleanup(self.ctx.close)

    def open(self, model, query="", context=None):
        page = (context or self.ctx).new_page()
        page.goto(f"{BASE}/?build={BUILD}{query}#{model.lower()}")
        page.wait_for_function(READY)
        self.assertEqual(page.evaluate("currentModel.modelId"), model)
        return page

    def pick(self, page, model):
        page.select_option("#calc", f"emu42/{model}")
        page.wait_for_function("m => currentModel?.modelId === m", arg=model)

    def test_sleeping_face_repaints_on_input(self):
        page = self.open("42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        page.evaluate("""() => {
            const put = ctx.putImageData.bind(ctx);
            window.facePaints = 0;
            ctx.putImageData = (...args) => { facePaints++; return put(...args); };
        }""")
        page.wait_for_function("Mod._emuIsAsleep()")
        page.wait_for_timeout(150)
        before = page.evaluate("facePaints")
        page.wait_for_timeout(300)
        settled = page.evaluate("facePaints")
        self.assertLessEqual(settled - before, 2)
        self.assertEqual(float(stack(page, ["8", "Enter"])), 8)
        page.wait_for_function("count => facePaints > count", arg=settled)

    def test_cold_face_and_keys_before_input_ready(self):
        page = self.ctx.new_page()

        def hold_startup(route):
            response = route.fetch()
            body = response.text() + """
                const completeColdScreen = waitForColdScreen;
                waitForColdScreen = async (...args) => {
                  const atScreen = await completeColdScreen(...args);
                  await new Promise(resolve => { window.allowColdKeys = resolve; });
                  return atScreen;
                };
            """
            route.fulfill(response=response, body=body)

        page.route("**/app.js*", hold_startup)
        page.goto(f"{BASE}/?build={BUILD}#42s")
        page.wait_for_function("faceLoading.hidden && !!window.allowColdKeys && !!startupInput")
        self.assertFalse(page.evaluate("C.docAvail()"))
        self.assertTrue(page.evaluate("screenImg && performance.getEntriesByName('emu-web-lcd-live').length === 1"))
        page.locator("#screen").focus()
        page.keyboard.press("Escape")
        page.keyboard.press("7")
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate("startupInput.events.length"), 6)
        page.evaluate("allowColdKeys()")
        page.wait_for_function(f"{READY} && !startupInput")
        self.assertEqual(float(stack(page, [])), 7)

    def test_two_tabs_save_independent_calculators(self):
        first = self.open("42S")
        second = self.open("14B")
        self.assertTrue(first.evaluate("saveSession()"))
        # Read through IndexedDB, not either tab's in-memory filesystem.
        keys = """async () => {
            const db = await new Promise(resolve => {
                const req = indexedDB.open('/persist');
                req.onsuccess = () => resolve(req.result);
            });
            try {
                return await new Promise(resolve => {
                    const keys = db.transaction('FILE_DATA').objectStore('FILE_DATA').getAllKeys();
                    keys.onsuccess = () => resolve(keys.result.filter(k => k.endsWith('.e42')).sort());
                });
            } finally { db.close(); }
        }"""
        first_path = "/persist/sessions/emu42-42S.e42"
        self.assertIn(first_path, first.evaluate(keys))
        self.assertTrue(second.evaluate("saveSession()"))
        self.assertEqual(second.evaluate(keys), ["/persist/sessions/emu42-14B.e42", first_path])

    def test_slow_restore_keeps_prior_stack(self):
        saved = self.open("42S")
        self.assertEqual(float(stack(saved, ["7", "Enter"])), 7)
        self.assertTrue(saved.evaluate("saveSession()"))
        # A competing read/write transaction delays the real IDBFS populate.
        # Release it after the production three-second boot timeout.
        saved.evaluate("""async () => {
            const db = await new Promise(resolve => {
                const req = indexedDB.open('/persist');
                req.onsuccess = () => resolve(req.result);
            });
            const tx = db.transaction('FILE_DATA', 'readwrite');
            const files = tx.objectStore('FILE_DATA');
            tx.oncomplete = () => db.close();
            let release = false;
            window.releaseStorage = () => { release = true; };
            function hold() { if (!release) files.get('hold').onsuccess = hold; }
            hold();
        }""")
        page = self.ctx.new_page()
        page.goto(f"{BASE}/?build={BUILD}#42s")
        page.wait_for_function("typeof Mod !== 'undefined' && Mod?.FS?.analyzePath('/persist').exists")
        # Allow slow storage to finish even if a fixed app waits for it.
        page.wait_for_timeout(4500)
        saved.evaluate("releaseStorage()")
        page.wait_for_function(f"{READY} && storageReady")
        self.assertTrue(page.evaluate("Mod.FS.analyzePath(sessionPath('42S')).exists"))
        self.assertEqual(float(stack(page, [])), 7, "the previous stack must resume after a slow restore")

    def test_fresh_preserves_first_recovery_copy(self):
        saved = self.open("42S")
        self.assertEqual(float(stack(saved, ["7", "Enter"])), 7)
        self.assertTrue(saved.evaluate("saveSession()"))
        page = self.open("42S", "&fresh")
        backup = """async () => sha256Hex(Mod.FS.readFile('/persist/sessions/emu42-42S.set-aside.e42'))"""
        original = page.evaluate(backup)
        self.assertEqual(float(stack(page, ["9", "Enter"])), 9)
        self.pick(page, "14B")
        self.pick(page, "42S")
        self.assertTrue(page.evaluate(backup) == original, "revisiting the model replaced the recovery copy")

    def test_open_other_model_preserves_running_session(self):
        page = self.open("14B")
        self.assertEqual(page.evaluate("C.fileSaveAs('/tmp/other.e42')"), 1)
        self.pick(page, "42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        self.assertTrue(page.evaluate("openStatePath('/tmp/other.e42', 'other.e42')"))
        self.assertEqual(page.evaluate("currentModel.modelId"), "14B")
        self.assertTrue(page.evaluate("Mod.FS.analyzePath(sessionPath('42S')).exists"),
                        "Open state discarded the running 42S without saving its stack")

    def test_failed_session_write_does_not_discard_running_model(self):
        page = self.open("42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        # Fail the storage completion at the same boundary as an IDB quota error.
        page.evaluate("""() => {
            const sync = Mod.FS.syncfs.bind(Mod.FS);
            Mod.FS.syncfs = (populate, cb) => {
                if (populate) return sync(populate, cb);
                cb(new DOMException('Storage quota reached', 'QuotaExceededError'));
            };
        }""")
        page.evaluate("""async () => {
            const picker = document.getElementById('calc');
            picker.value = 'emu42/14B';
            await picker.onchange();
        }""")
        self.assertEqual(page.evaluate("currentModel.modelId"), "42S",
                         "failed save replaced the running calculator without confirmation")

    def test_calculator_survives_reload_and_close_right_after_typing(self):
        page = self.open("42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        page.keyboard.press("8", delay=100)
        page.keyboard.press("Enter", delay=100)
        page.reload()
        page.wait_for_function(READY)
        self.assertEqual(float(stack(page, [])), 8, "a reload lost the calculator")
        self.assertEqual(float(stack(page, ["9", "Enter"])), 9)
        with page.expect_event("close"):       # as a user closes a tab
            page.close(run_before_unload=True)
        page = self.open("42S")
        self.assertEqual(float(stack(page, [])), 9, "closing the tab lost the calculator")
        # IndexedDB has it now: the copy is gone.
        page.wait_for_function("readPref(checkpointKey(EMU, '42S')) === null")

    def test_copy_of_a_left_calculator_is_used_only_when_newer(self):
        page = self.open("42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        self.assertTrue(page.evaluate("saveSession()"))
        older = page.evaluate("""() => {
            const path = sessionPath("42S"), key = checkpointKey(EMU, "42S");
            writeCheckpoint(key, Mod.FS.readFile(path), Mod.FS.stat(path).mtime.getTime());
            return [`${PREF}:${key}`, readPref(key)];
        }""")
        self.assertEqual(float(stack(page, ["8", "Enter"])), 8)
        self.assertTrue(page.evaluate("saveSession()"))
        page.close()
        page = self.ctx.new_page()
        page.goto(f"{BASE}/no-such-page")      # the same storage, and no calculator running
        page.evaluate("([key, value]) => localStorage.setItem(key, value)", older)
        page = self.open("42S")
        self.assertEqual(float(stack(page, [])), 8, "an older copy replaced the saved calculator")
        self.assertIsNone(page.evaluate("readPref(checkpointKey(EMU, '42S'))"))

    def test_unavailable_storage_is_reported(self):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        context.add_init_script("IDBFactory.prototype.open = () => { throw new DOMException('denied', 'SecurityError'); };")
        page = self.open("42S", context=context)
        self.assertFalse(page.evaluate("storageReady"))
        page.wait_for_function("/running — browser storage is unavailable/.test(document.getElementById('status').textContent)")
        self.assertTrue(page.evaluate("document.getElementById('status').hasAttribute('data-error')"))
        # With storage, a running calculator is not news.
        kept = self.open("42S")
        kept.wait_for_function("/ (running|resumed)/.test(document.getElementById('status').textContent)")
        self.assertNotIn("storage", kept.evaluate("document.getElementById('status').textContent"))

    def test_failed_save_while_hidden_is_reported_on_return(self):
        page = self.open("42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        page.evaluate("""() => {
            const sync = Mod.FS.syncfs.bind(Mod.FS);
            Mod.FS.syncfs = (populate, cb) => {
                if (populate) return sync(populate, cb);
                cb(new DOMException('Storage quota reached', 'QuotaExceededError'));
            };
            window.dispatchEvent(new Event('pagehide'));
        }""")
        page.wait_for_timeout(300)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_function("/could not save this calculator/.test(document.getElementById('status').textContent)")
        # Said once: a later return to the page does not repeat it.
        page.evaluate("status(''); document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(page.evaluate("document.getElementById('status').textContent"), "")

    def test_dropped_state_file_with_a_windows_name_opens(self):
        # Emu42 for Windows names an HP-14B state .e14, Emu48 an HP 49G state .e49.
        page = self.open("14B")
        self.assertEqual(page.evaluate("C.fileSaveAs('/tmp/other.e42')"), 1)
        self.pick(page, "42S")
        page.evaluate("""async () => {
            const transfer = new DataTransfer();
            transfer.items.add(new File([Mod.FS.readFile('/tmp/other.e42')], 'Pocket.E14'));
            document.getElementById('face-frame').dispatchEvent(
                new DragEvent('drop', { dataTransfer: transfer, bubbles: true, cancelable: true }));
        }""")
        # Switching to the 42S saved the 14B. A drop must ask before replacing it.
        page.locator("#confirmdlg[open]").wait_for()
        self.assertEqual(page.locator("#confirm-title").inner_text(), "Replace the saved HP-14B?")
        self.assertIn("Pocket.E14", page.locator("#confirm-text").inner_text())
        self.assertEqual(page.evaluate("currentModel.modelId"), "42S")
        self.assertTrue(page.locator("#confirm-save").is_visible())
        self.assertEqual(page.locator("#confirm-ok").inner_text(), "Open without saving")
        page.locator("#confirm-ok").click()
        page.wait_for_function("/^opened Pocket.E14|rejected/.test(document.getElementById('status').textContent)")
        self.assertEqual(page.evaluate("[currentModel.modelId, document.getElementById('status').textContent]"),
                         ["14B", "opened Pocket.E14"])

    def test_debugger_shows_hardware_status_bits_under_their_names(self):
        # XM is bit 0 of HST and MP bit 3; the line printed them in the opposite order.
        page = self.open("42S")
        text = page.evaluate("""() => {
            const regs = Mod._emuDbgRegs;
            Mod._emuDbgRegs = () => { const at = regs(); new Uint32Array(Mod.HEAPU8.buffer, at, 178)[160] = 1; return at; };
            try { refreshDebugger(); } finally { Mod._emuDbgRegs = regs; }
            return document.getElementById("registers").textContent;
        }""")
        self.assertIn("HST=1000 (XM SB SR MP)", text)
        self.assertEqual(text.count("(XM SB SR MP)"), 1)      # not on the line of the ST bits too

    def test_debugger_lists_a_full_breakpoint_table(self):
        # 256 breakpoints fit the table; their list did not fit its buffer after about 90.
        page = self.open("42S")
        listed = page.evaluate("""() => {
            for (let at = 0; at < 256; at++) cc("emuDbgBpAdd", "number", ["number", "number"], [1, 0x1000 + at]);
            try { return JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).bps.length; }
            catch (err) { return String(err); }
            finally { cc("emuDbgBpClear", null, [], []); }
        }""")
        self.assertEqual(listed, 256)

    def test_saved_calculator_keeps_all_256_breakpoints(self):
        page = self.open("42S")
        page.evaluate("""() => {
            for (let at = 0; at < 256; at++) cc("emuDbgBpAdd", "number", ["number", "number"], [1, 0x1000 + at]);
        }""")
        addresses = "JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).bps.map(b => b.addr)"
        expected = [f"{at:05X}" for at in range(0x1000, 0x1100)]
        self.assertEqual(page.evaluate(addresses), expected)
        self.assertEqual(page.evaluate("C.fileSaveAs('/tmp/full.e42')"), 1)
        page.evaluate("cc('emuDbgBpClear', null, [], [])")
        self.assertEqual(page.evaluate(addresses), [])
        self.assertEqual(page.evaluate("C.fileOpen('/tmp/full.e42', '')"), 1)
        self.assertEqual(page.evaluate(addresses), expected)

    def test_long_text_is_pasted_whole(self):
        # Emu48 for Windows pastes text of any length; the page cut it after 4000 bytes.
        page = self.open("48GX")
        finish_memory_recovery(page)
        text = "LONG TEXT " * 600 + "THE END"
        for _ in range(2):        # a second paste: the first must leave the heap intact
            page.evaluate("""text => { cc("emuSetPasteText", null, ["string"], [text]);
                                       cc("emuStackPaste", null, [], []); }""", text)
            page.wait_for_function("Mod._emuIsAsleep()")
            got = stack_x(page)
            self.assertEqual((len(got), got[-17:]), (len(text), "LONG TEXT THE END"))

    def test_failed_family_start_reopens_previous_calculator(self):
        page = self.open("42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        page.route("**/calculators/emu28/*.kml*", lambda route: route.abort())
        page.evaluate("switchEmulator('emu28', '28C')")
        self.assertEqual(page.evaluate("[EMU, currentModel?.modelId, C.docAvail()]"), ["emu42", "42S", True])
        self.assertEqual(float(stack(page, [])), 7)

    def test_latest_picker_selection_wins(self):
        page = self.open("42S")
        # Hold just the requested skin, then select the original model again.
        page.evaluate("""() => {
            const picker = document.querySelector('#calc');
            const change = picker.onchange.bind(picker);
            window.selections = [];
            picker.onchange = e => selections.push(change(e));
        }""")
        pending = []
        page.route("**/calculators/emu42/real14b-*.kml*", lambda route: pending.append(route))
        page.select_option("#calc", "emu42/14B")
        for _ in range(100):
            if pending:
                break
            page.wait_for_timeout(50)
        self.assertTrue(pending, "14B load did not reach its KML request")
        page.select_option("#calc", "emu42/42S")
        with page.expect_response(lambda r: "/real14b-" in r.url and ".kml" in r.url):
            pending[0].continue_()
        page.evaluate("Promise.all(selections)")
        self.assertEqual(page.evaluate("currentModel.modelId"), "42S")

    def test_switch_resaves_after_pending_autosave(self):
        page = self.open("42S")
        self.assertEqual(float(stack(page, ["7", "Enter"])), 7)
        # Keep a completed IDB write's callback pending. The calculator
        # remains interactive until the storage operation reports completion.
        page.evaluate("""() => {
            const sync = Mod.FS.syncfs.bind(Mod.FS);
            Mod.FS.syncfs = (populate, cb) => {
                Mod.FS.syncfs = sync;
                sync(populate, error => { window.finishSave = () => cb(error); });
            };
            saveSession();
        }""")
        page.wait_for_function("typeof finishSave === 'function'")
        self.assertEqual(float(stack(page, ["9", "Enter"])), 9)
        page.select_option("#calc", "emu42/14B")
        page.evaluate("finishSave()")
        page.wait_for_function("currentModel.modelId === '14B'")
        self.pick(page, "42S")
        page.wait_for_function("Mod._emuIsAsleep()")
        self.assertEqual(float(stack(page, [])), 9, "switch saved the earlier stack")

    def test_superseded_upload_keeps_newer_open_in_progress(self):
        with self.browser.new_context() as donor:
            source = self.open("14B", "&sessions=off", donor)
            state = bytes(source.evaluate("""() => {
                if (!C.fileSaveAs('/tmp/example.e42')) throw Error('save failed');
                return Array.from(Mod.FS.readFile('/tmp/example.e42'));
            }"""))
        page = self.open("42S")
        # Finish the older file read while the current file is waiting for
        # its uncached faceplate. Only the current transfer needs a real file.
        page.evaluate("""() => {
            window.older = uploadState({name: 'older.e42', size: 1,
                arrayBuffer: () => new Promise(resolve => {
                    window.finishOlder = () => resolve(new Uint8Array([0]).buffer);
                })});
        }""")
        pending = []
        page.route("**/calculators/emu42/real14b-*.kml*", lambda route: pending.append(route))
        page.locator("#f-state").set_input_files(
            {"name": "newer.e42", "mimeType": "application/octet-stream", "buffer": state})
        for _ in range(100):
            if pending:
                break
            page.wait_for_timeout(50)
        self.assertTrue(pending, "state file did not request its skin")
        page.evaluate("finishOlder(); older")
        pending[0].continue_()
        page.wait_for_function("/opened newer|state .*failed/i.test(document.querySelector('#status').textContent)")
        self.assertEqual(page.evaluate("currentModel.modelId"), "14B", page.locator("#status").inner_text())

    def test_photo_shows_last_character(self):
        page = self.open("42S")
        # The photo printer draws #printer-paper; Adaptive faces draw their own.
        topbar_controls.select(page, "#skin", 
            page.locator('#skin optgroup[label="Photo"] option').first.get_attribute("value"))
        page.wait_for_function("!adaptiveFace && C.docAvail()")
        page.get_by_role("button", name="Printer", exact=True).click()
        actual = page.evaluate("""() => {
            printer.writeBytes(new TextEncoder().encode(' '.repeat(23) + 'A'));
            renderPaper();
            const photo = document.querySelector('#printer-paper');
            const pixels = photo.getContext('2d').getImageData(0, 0, photo.width, photo.height).data;
            const black = data => data.some((n, i) => i % 4 === 0 && n === 0 && data[i+3] === 255);
            return [black(printer.getBitmap().data), black(pixels)];
        }""")
        self.assertEqual(actual, [True, True], "ink on plain tape and photographed tape")

    def test_debugger_register_readback(self):
        page = self.open("42S")
        page.evaluate("__emuwebPane.show('debugger')")
        page.locator("#dbg-run").click()
        page.wait_for_function("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).stopped")
        digits = ["1", "2", "F"]
        displayed = []
        for digit in digits:
            page.locator("#reg-p").fill(digit)
            page.locator("#register-apply").click()
            page.locator("#reg-p").blur()
            page.evaluate("refreshDebugger()")
            displayed.append(page.input_value("#reg-p").upper())
        self.assertEqual(displayed, digits, "halted CPU P register readback")

    def test_memory_size_in_bytes(self):
        page = self.open("48GX")
        page.evaluate("__emuwebPane.show('memory')")
        # Select the ROM first so returning to the 20-bit MMU fires onchange.
        page.select_option("#mem-map", "1")
        page.select_option("#mem-map", "0")
        self.assertEqual(page.locator("#mem-size").inner_text(), "512 KB",
                         "the 20-bit address space holds 2**20 nibbles")

    def test_reopen_unchanged_port2_keeps_name(self):
        page = self.open("48GX")
        # Import a valid empty card through the dialog. Opening the saved
        # state immediately, with no firmware writes, is an identity round trip.
        page.evaluate("__emuwebPane.show('stackfiles')")
        page.locator("#b-cards").click()
        page.locator("#f-card").set_input_files(
            {"name": "field.bin", "mimeType": "application/octet-stream", "buffer": bytes(128 * 2048)})
        page.wait_for_function("document.querySelector('#card2-current').textContent.includes('Apply inserts')")
        page.locator("#cards-apply").click()
        page.wait_for_function("document.querySelector('#cards-status').textContent.includes('inserted')")
        page.locator("#cardsdlg").get_by_role("button", name="Close", exact=True).click()
        page.evaluate("""() => {
            if (!C.fileSaveAs('/tmp/native.e48')) throw Error('save failed');
            Mod.FS.writeFile('/tmp/snapshot.e48', savedStateBytes('/tmp/native.e48'));
        }""")
        self.assertTrue(page.evaluate("openStatePath('/tmp/snapshot.e48', 'snapshot.e48')"))
        self.assertEqual(page.evaluate("cardBase(cardsInfo().port2.file)"), "field.bin",
                         "opening an unchanged snapshot duplicated and renamed the inserted card")

    def test_catalog_recovers_after_transient_failure(self):
        pending = []
        def fail_once(route):
            pending.append(route.request.url)
            route.fulfill(status=503, body="temporarily unavailable")

        page = self.ctx.new_page()
        path = "**/calculators/emu28/catalog.json*"
        page.route(path, fail_once)
        page.goto(f"{BASE}/?build={BUILD}#42s")
        page.wait_for_function(READY)
        self.assertTrue(pending)
        page.unroute(path)
        self.assertEqual(page.request.get(f"{BASE}/calculators/emu28/catalog.json").status, 200)
        page.evaluate("location.hash = '28c'")
        page.wait_for_function("!location.hash.endsWith('28c') || currentModel?.modelId === '28C'")
        page.wait_for_function(READY)
        self.assertEqual(page.evaluate("currentModel.modelId"), "28C",
                         "a live bookmark must retry a recovered catalog")

    def test_pending_object_load_stays_with_original_calculator(self):
        page = self.open("48GX")
        finish_memory_recovery(page)
        # Check that the 48GX could accept the object if it were misdirected.
        self.assertNotEqual(page.evaluate(
            'cc("emuMemRead", "string", ["number", "number"], [0x806f8, 5])'), "00000")
        page.select_option("#calc", "emu48/50g")
        page.wait_for_function("currentModel?.modelId === '50g'")
        page.evaluate("""() => {
            const content = new TextEncoder().encode('50g survey').buffer;
            window.imported = loadObject({name: 'survey.txt', size: content.byteLength,
                arrayBuffer: () => new Promise(resolve => { window.finishRead = () => resolve(content); })});
        }""")
        page.select_option("#calc", "emu48/48GX")
        page.wait_for_function("currentModel?.modelId === '48GX' && Mod._emuIsAsleep()")
        page.evaluate("finishRead()")
        loaded = page.evaluate("imported")
        self.assertFalse(loaded, f"48GX reported: {page.locator('#status').inner_text()}")

    def test_downloaded_state_releases_blob(self):
        page = self.open("42S")
        page.evaluate("__emuwebPane.show('stackfiles')")
        urls = []
        page.on("download", lambda download: urls.append(download.url))
        # The download controls release their Blob URLs after 30 s; the page's
        # 30 s timers run in 0.3 s here so the test need not wait for them.
        page.evaluate("""() => { const real = window.setTimeout;
            window.setTimeout = (f, ms, ...rest) => real(f, ms === 30000 ? 300 : ms, ...rest); }""")
        for _ in range(2):
            with page.expect_download() as event:
                topbar_controls.click(page, "#b-save")
            self.assertIsNone(event.value.failure())
        page.wait_for_timeout(1500)
        sizes = page.evaluate("""urls => Promise.all(urls.map(async url => {
            try { return (await (await fetch(url)).blob()).size; } catch { return 0; }
        }))""", urls)
        self.assertEqual(len(sizes), 2)
        self.assertEqual(sizes, [0, 0], "downloaded state blobs still readable after both transfers")

    def test_invalid_font_preserves_previous_large_screen_font(self):
        page = self.open("71B")
        self.assertTrue(page.evaluate("selectKml('real71b-terminal.kml', {fresh: true})"))
        result = page.evaluate("""async () => {
            const path = "/persist/fonts/custom-font.ttf";
            const upload = data => $("f-font").onchange({
                target: {files: [new File([data], "chosen.ttf")]}
            });
            const bytes = Mod.FS.readFile(ASSET_DIR + "/Inconsolata-Regular.ttf");
            await upload(bytes);
            const accepted = readTerminalState().font === 3;
            await upload("invalid");
            return [accepted, Mod.FS.analyzePath(path).exists &&
                await sha256Hex(Mod.FS.readFile(path)) === await sha256Hex(bytes)];
        }""")
        self.assertEqual(result, [True, True])

    def test_cooperative_disk_creation_finishes_before_storage_sync(self):
        page = self.ctx.new_page()
        page.goto(f"{BASE}/?build=coop#71b")
        page.wait_for_function(READY)
        path = "/persist/hpil/created.DAT"
        created = page.evaluate("""path => {
            Mod.FS.mkdirTree(HPIL_DIR);
            const ok = cc("emuDriveCreate", "number", ["number", "string", "number"], [0, path, 512]);
            return [ok, Mod.FS.analyzePath(path).exists, Mod.FS.analyzePath(path + ".tmp").exists];
        }""", path)
        self.assertEqual(created, [1, True, False])
        self.assertTrue(page.evaluate("path => rememberDrive(path)", path))
        digest = "path => sha256Hex(Mod.FS.readFile(path))"
        before = page.evaluate(digest, path)
        page.reload()
        page.wait_for_function(READY)
        self.assertEqual(page.evaluate(digest, path), before)

    def test_hpil_rejected_replacement_and_cross_drive_delete_keep_mounted_disk(self):
        page = self.open("71B")
        result = page.evaluate("""async () => {
            const path = HPIL_DIR + "/saved.DAT";
            Mod.FS.mkdirTree(HPIL_DIR);
            if (!cc("emuDriveCreate", "number", ["number", "string", "number"], [0, path, 512]))
                throw Error(driveError());
            const before = await sha256Hex(Mod.FS.readFile(path));
            confirmDialog = async () => true;
            driveTarget = {drive: 0, readOnly: false};
            const invalid = new File(["invalid"], "saved.DAT");
            await $("f-drive").onchange({target: {files: [invalid]}});
            const intact = async () => driveStatus(0).path === path && Mod.FS.analyzePath(path).exists &&
                await sha256Hex(Mod.FS.readFile(path)) === before;
            const restored = await intact();
            $("drive-image-1").value = path;
            await $("drive-delete-1").onclick();
            return [restored, await intact()];
        }""")
        self.assertEqual(result, [True, True])

    def test_load_program_reuses_cooperative_workers(self):
        page = self.ctx.new_page()
        page.goto(f"{BASE}/?build=coop#71b")
        page.wait_for_function(READY)
        # A missing file exercises the worker and report without typing a program.
        # Run past the scheduler's 32 slots, with a finite wait for each report.
        completed = page.evaluate("""async () => {
            for (let i = 0; i < 36; i++) {
                if (!cc("emuLoadStart", "number", ["string"], ["/tmp/missing.lif"])) return i;
                const done = await waitUntil(() =>
                    JSON.parse(Mod.UTF8ToString(Mod._emuLoadPoll())).phase === "done", 3000);
                if (!done) throw Error("Load program did not finish");
                Mod._emuLoadDone();
            }
            return 36;
        }""")
        self.assertEqual(completed, 36)

    def test_rom_override_case_matches_catalog(self):
        page = self.open("42S")
        # A valid ROM upload with a common lowercase spelling, using the
        # shipped bytes so this test needs no user-owned ROM fixture.
        result = page.evaluate("""async () => {
            const name = currentModel.rom;
            const bytes = Mod.FS.readFile(ASSET_DIR + '/' + name);
            await addRomFiles([new File([bytes], name.toLowerCase())]);
            return [romSource(name), document.querySelector('#skin').selectedOptions[0].textContent];
        }""")
        self.assertEqual(result[0], "user", f"selected ROM and faceplate after upload: {result}")


if __name__ == "__main__":
    unittest.main()
