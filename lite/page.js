// SPDX-License-Identifier: GPL-2.0-or-later
// The Lite page uses the Nonpareil-Lite shell with emu-web's native engine.
(() => {
  "use strict";
  const body = document.body;
  const $ = id => body.ownerDocument.getElementById(id);
  const payload = JSON.parse($("payload").textContent);
  const numericValues = {
    "10B": 0x08016, "14B": 0x20355, "17B": 0x501f4, "17BII": 0x501f5,
    "20S": 0x08187, "21S": 0x08187, "27S": 0x501f1,
  };
  const copyValue = payload.model in numericValues || ["22S", "19BII"].includes(payload.model);
  const hasRegisterView = payload.family === "emu42" && payload.model !== "28S";
  const namespace = `emu-web-lite:${location.pathname}`;
  const checkpointKey = `${namespace}:checkpoint`;
  const viewport = $("lite-main");
  const toolbar = $("toolbar");
  const theme = $("theme");
  const expandHeader = $("expand-header");
  const pane = $("stack");
  let tabPane = false;   // the panel is open in the tab, whatever the On top window shows
  let parked = false;    // out of sight by moving between the two, but not closed
  const stackLink = $("stack-link");
  const settings = $("settings");
  const compact = $("compact");
  const host = document.createElement("div");
  host.hidden = true;
  host.inert = true;
  host.append($("web-controls").content);
  host.querySelector("#status").remove();
  document.body.append(host);
  $("web-controls").remove();
  document.body.append($("confirmdlg"));
  if (payload.family === "emu71") document.body.append($("loaddlg"), $("lifdlg"));

  const screen = $("screen"), frame = $("face-frame");
  $("face-resize").remove();
  $("zoom").parentElement.remove();
  // A browser may also report :focus-visible on returning to a tab or window.
  function showTabFocus(face) {
    let tab = false;
    const clear = () => { tab = false; face.classList.remove("tab-focus"); };
    body.addEventListener("keydown", e => {
      clear();
      tab = e.isTrusted && e.key === "Tab" && !e.altKey && !e.ctrlKey && !e.metaKey && e.target !== face;
    }, true);
    body.addEventListener("keyup", () => { tab = false; }, true);
    body.addEventListener("pointerdown", clear, true);
    body.addEventListener("focusin", e => {
      if (e.target === face) face.classList.toggle("tab-focus", tab);
      tab = false;
    }, true);
    face.addEventListener("blur", clear);
  }
  showTabFocus(screen);
  const shadow = $("face-shadow");
  const labels = document.createElement("div");
  labels.hidden = true;
  labels.className = "key-labels";
  labels.setAttribute("aria-hidden", "true");
  frame.append(labels);
  const controlBox = $("lite-settings-controls");
  const speed = $("speed").parentElement;
  controlBox.insertBefore(speed, $("compact-row"));
  controlBox.insertBefore($("grid-label"), $("compact-row"));
  const tools = $("lite-tools");
  const sdModel = ["49g+", "50g"].includes(payload.model);
  const objectTools = payload.family === "emu28" || payload.family === "emu48" || payload.model === "28S";
  const ramCards = ["48SX", "48GX"].includes(payload.model);

  function inlineDialog(id) {
    const dialog = $(id), section = document.createElement("section");
    section.id = id;
    section.append(...dialog.childNodes);
    dialog.replaceWith(section);
    const form = section.querySelector('form[method="dialog"]');
    for (const button of form.querySelectorAll("button[id]")) form.before(button);
    form.remove();
    Object.defineProperty(section, "open", { get: () => !pane.hidden || parked });
    tools.append(section);
    return section;
  }

  if (payload.panel) tools.append($("stack-block"));
  $("stack-block").querySelector("h3").hidden = true;
  if (["14B", "17B", "17BII", "19BII", "27S"].includes(payload.model)) $("b-paste").hidden = true;
  if (payload.panel && objectTools) {
    tools.append($("obj-block"));
    $("obj-block").querySelector("h3").hidden = true;
    $("b-cards").style.display = "none";
  }
  if (sdModel) {
    $("b-sd").style.display = "none";
    const sd = inlineDialog("sddlg");
    $("sd-title").hidden = true;
    sd.querySelector(".dialog-note").textContent =
      "FAT16 images up to 64 MiB are saved in this browser. State files include the calculator’s Port 2 flash.";
  } else if (ramCards) {
    const cards = inlineDialog("cardsdlg");
    cards.querySelector("p").textContent =
      "Create or import a card and use Apply. The saved state includes both ports. Blank cards can require initialization. " +
      `Before removing, replacing or write-protecting a merged card, unmerge it with ${payload.model === "48GX" ? "FREE1" : "FREE"}.`;
  }
  if (payload.family === "emu71") {
    tools.append($("lif-block"));
    $("lif-block").querySelector("h3").hidden = true;
    $("b-ports").style.display = "none";
    const ports = inlineDialog("portdlg");
    const notes = ports.querySelectorAll(":scope > p");
    notes[0].textContent = "Apply switches the calculator off and on so it detects the modules. Uploaded ROM files are kept in this browser.";
    notes[1].remove();
    tools.append($("tab-hpil"));
    $("tab-hpil").classList.add("active");
    const loopHint = $("tab-hpil").querySelector("p");
    loopHint.innerHTML = loopHint.innerHTML.replace(" (the Large Screen calculator has it)", "");
  }

  const stateActions = settings.querySelector(".actions");
  for (const [old, placeholder] of [["b-save", "state-save"], ["b-open", "state-open"], ["b-new", "reset"]]) {
    const control = $(old);
    control.textContent = $(placeholder).textContent;
    $(placeholder).replaceWith(control);
  }

  let ready = false, shadowFrame = 0, saveTimer = 0, previousReport = "";
  let checkpointDeadline = 0, checkpointGeneration = -1;
  let keyboardAssets, keyboardFont, keyboardKml;
  const themes = ["auto", "light", "dark"];

  // Nonpareil-Lite preferences and in-file gzip payload.
  let noticeTimer = 0, noticeIsError = false;
  function notice(message, error = false) {
    clearTimeout(noticeTimer);
    noticeIsError = !!message && error;
    const toast = $("status");
    toast.textContent = message;
    toast.title = message;
    toast.toggleAttribute("data-error", noticeIsError);
    $("status-live").textContent = message;
    if (message) noticeTimer = setTimeout(() => notice(""), error ? 15000 : 5000);
  }

  function dismissError(event) {
    if (event.target.closest?.("#set-aside-link") ||
        (event.key === "Tab" && $("set-aside-link"))) return;
    if (noticeIsError) notice("");
  }

  for (const event of ["pointerdown", "click", "change"])
    body.addEventListener(event, dismissError, true);
  body.addEventListener("keydown", event => {
    if (!["Alt", "Control", "Meta", "Shift"].includes(event.key)) dismissError(event);
  }, true);

  function preference(key, fallback) {
    try { return localStorage.getItem(`${namespace}:${key}`) ?? fallback; }
    catch { return fallback; }
  }

  function remember(key, value) {
    try { localStorage.setItem(`${namespace}:${key}`, value); } catch { /* optional preferences */ }
  }

  function applyTheme(choice) {
    for (const root of new Set([document.documentElement, body.ownerDocument.documentElement])) {
      if (choice === "auto") delete root.dataset.theme;
      else root.dataset.theme = choice;
    }
    const label = "Theme: " + choice[0].toUpperCase() + choice.slice(1);
    theme.setAttribute("aria-label", label);
    theme.title = label;
  }

  function bytes(text) {
    if (Uint8Array.fromBase64) return Uint8Array.fromBase64(text);
    const binary = atob(text);
    const data = new Uint8Array(binary.length);
    for (let i = 0; i < data.length; i++) data[i] = binary.charCodeAt(i);
    return data;
  }

  function assetStream(path) {
    const source = payload.files[path];
    if (!source) throw new Error(`File unavailable in this calculator: ${path}`);
    return new Blob([bytes(source)]).stream().pipeThrough(new DecompressionStream("gzip"));
  }

  // The HP-71B's Compact face is stored as its difference from the normal one
  // (difference in lite/pack.py). lite/test_notices.py checks the result.
  async function assetBody(path) {
    if (!Object.hasOwn(payload.differences, path)) return assetStream(path);
    const [base, edits] = await Promise.all([payload.differences[path], path]
      .map(name => new Response(assetStream(name)).text()));
    const lines = base.split("\n");
    for (const [start, count, added] of JSON.parse(edits)) lines.splice(start, count, ...added);
    return lines.join("\n");
  }

  async function readAsset(path) {
    return new Uint8Array(await new Response(await assetBody(path)).arrayBuffer());
  }

  const base = new URL("./", location.href);
  globalThis.fetch = async input => {
    const url = new URL(input instanceof Request ? input.url : input, base);
    if (!url.href.startsWith(base.href)) return new Response(null, { status: 404 });
    const path = decodeURIComponent(url.pathname.slice(base.pathname.length));
    if (!Object.hasOwn(payload.files, path)) return new Response(null, { status: 404 });
    const type = path.endsWith(".wasm") ? "application/wasm" : "application/octet-stream";
    return new Response(await assetBody(path), { headers: { "Content-Type": type } });
  };

  // Reuse only the atlas belonging to this release, layout and raster size.
  // This cache holds artwork. Sessions are still saved independently.
  const facePixels = new Map(), pendingFaceLoads = new Map(), pendingFaceWrites = new Map();
  let faceCacheDb;
  function openFaceCache() {
    return faceCacheDb ??= new Promise((resolve, reject) => {
      const request = indexedDB.open("emu-web-lite-faces", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("faces");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error("Face cache blocked"));
    });
  }
  const faceCacheKey = (kml) => namespace + ":" + kml;
  const faceCacheBytes = 48 * 1024 * 1024;
  const faceCacheEntries = 60;

  function preloadFace(kml) {
    if (!pendingFaceLoads.has(kml) && !facePixels.has(kml) && globalThis.CompressionStream) {
      const record = readCachedFace(kml);
      const pixels = record.then(async saved => {
        if (!saved) return;
        const bytes = new Uint8Array(await new Response(
          saved.blob.stream().pipeThrough(new DecompressionStream("gzip"))
        ).arrayBuffer());
        facePixels.set(kml, { key: saved.key, bytes });
      }).catch(() => {}).finally(() => pendingFaceLoads.delete(kml));
      pendingFaceLoads.set(kml, { record, pixels });
    }
    return pendingFaceLoads.get(kml);
  }

  async function prepareFace(kml) {
    const load = preloadFace(kml);
    if (!load) return;
    const saved = await Promise.race([load.record, new Promise(resolve => setTimeout(resolve, 500))]);
    // A known cache hit takes a little longer to inflate at the authored
    // resolution. This wait only applies after IndexedDB returned the atlas.
    if (saved) await Promise.race([load.pixels, new Promise(resolve => setTimeout(resolve, 1500))]);
  }

  async function readCachedFace(kml) {
    try {
      const db = await openFaceCache();
      const store = db.transaction("faces", "readwrite").objectStore("faces");
      const key = faceCacheKey(kml);
      const request = store.get(key);
      return await new Promise((resolve, reject) => {
        request.onsuccess = () => {
          const record = request.result;
          if (record && record.version !== payload.rasterVersion) {
            store.delete(key);
            resolve(null);
          } else resolve(record);
        };
        request.onerror = () => reject(request.error);
      });
    } catch { /* rendering still works when artwork storage is unavailable */ }
  }

  function loadFacePixels(key, target) {
    const saved = facePixels.get(key.split(":")[0]);
    if (saved?.key !== key || saved.bytes.length !== target.length) return false;
    target.set(saved.bytes);
    performance.mark("emu-web-face-cache-hit");
    facePixels.delete(key.split(":")[0]);  // the core keeps its own in-memory copy
    return true;
  }

  function storeFacePixels(key, source) {
    if (!globalThis.CompressionStream) return;
    const kml = key.split(":")[0];
    if (pendingFaceWrites.get(kml)?.key === key) return;
    const entry = { key, bytes: source.slice() };
    pendingFaceWrites.set(kml, entry);
    const write = async () => {
      try {
        if (pendingFaceWrites.get(kml) !== entry) return;
        const db = await openFaceCache();
        const blob = await new Response(new Blob([entry.bytes]).stream()
          .pipeThrough(new CompressionStream("gzip"))).blob();
        if (pendingFaceWrites.get(kml) !== entry) return;
        if (blob.size > faceCacheBytes) return;
        await new Promise((resolve, reject) => {
          const transaction = db.transaction("faces", "readwrite");
          const store = transaction.objectStore("faces");
          const cacheKey = faceCacheKey(kml);
          const existing = [], entries = store.openCursor();
          entries.onsuccess = () => {
            const cursor = entries.result;
            if (cursor) {
              if (cursor.key !== cacheKey) {
                const { version, blob: old, written = 0 } = cursor.value;
                if (cursor.key.startsWith(namespace + ":/assets/calculators/") &&
                    version !== payload.rasterVersion) cursor.delete();
                else existing.push({ key: cursor.key, bytes: old?.size || 0, written });
              }
              cursor.continue();
              return;
            }
            let bytes = blob.size;
            existing.sort((a, b) => b.written - a.written);
            for (const [i, record] of existing.entries()) {
              bytes += record.bytes;
              if (i >= faceCacheEntries - 1 || bytes > faceCacheBytes) store.delete(record.key);
            }
            try {
              store.put({ version: payload.rasterVersion, key, blob, written: Date.now() }, cacheKey);
            } catch {
              // Some storage failures are reported before an IDB request exists.
              transaction.abort();
            }
          };
          transaction.oncomplete = resolve;
          transaction.onabort = () => reject(transaction.error);
        });
      } catch { /* the pixels are safe to regenerate */ }
      finally { if (pendingFaceWrites.get(kml) === entry) pendingFaceWrites.delete(kml); }
    };
    requestAnimationFrame(() => {
      if (globalThis.requestIdleCallback) requestIdleCallback(write, { timeout: 500 });
      else setTimeout(write);
    });
  }

  function readSlot(key) {
    return readCheckpoint(localStorage.getItem(key), localStorage.getItem(followsKey(key)), key);
  }
  function storedCheckpoint() {
    try { return readSlot(checkpointKey) || readSlot(packedKey(checkpointKey)); }
    catch { return null; }
  }

  let otherSave;
  const pendingCopies = new Set();
  function checkpoint(data, timestamp, follows) {
    if (pendingCopies.size) return;
    return saveQuickCopy(checkpointKey, data, timestamp, follows);
  }

  function clearCheckpoint(saved) {
    try {
      for (const slot of [checkpointKey, packedKey(checkpointKey)]) {
        if (pendingCopies.has(slot) || protectedCopies.has(slot)) continue;
        if (saved === undefined || localStorage.getItem(slot) === saved)
          for (const key of [slot, followsKey(slot)]) localStorage.removeItem(key);
      }
    } catch { /* IDBFS is still available */ }
  }

  function restoreCheckpoint() {
    restoreSlot(packedKey(checkpointKey), true);
    restoreSlot(checkpointKey, false);
  }

  function restoreSlot(key, packed) {
    let saved;
    try {
      saved = localStorage.getItem(key);
      if (saved === null) return;
      const path = sessionPath(payload.model);
      const copy = openQuickCopy(key, saved, payload.model);
      if (!copy) return;
      const fs = Mod.FS;
      // A browser reload can expose an older copy of localStorage even
      // after IndexedDB has committed a newer session, this tab's or another's.
      const other = packed && localStorage.getItem(checkpointKey) !== null;
      const exists = fs.analyzePath(path).exists;
      if (exists || other) {
        const stored = exists ? +fs.stat(path).mtime : 0;
        if (other || !copy.follows || !followsStored(copy, stored)) {
          if (!packed && copy.follows?.[0]) return clearCheckpoint(saved);
          // A visit without IndexedDB could not name the previous session.
          // Lite 1.0 never recorded it. Keep its choice of the later save,
          // but a clock change means either one could be independent.
          const local = copy.bytes, previous = exists && fs.readFile(path);
          if (previous && local.length === previous.length && local.every((byte, i) => byte === previous[i]))
            return clearCheckpoint(saved);
          const useLocal = !packed && !copy.follows && copy.timestamp > stored;
          const data = useLocal ? previous : local;
          const time = useLocal ? stored : copy.timestamp;
          const prefix = path.slice(0, path.lastIndexOf(".")) + ".set-aside-local-" + time;
          let file = prefix + "." + STATE_EXT;
          for (let i = 2; fs.analyzePath(file).exists; ++i) file = prefix + "-" + i + "." + STATE_EXT;
          const name = file.split("/").pop();
          otherSave = { name, data };
          pendingCopies.add(key);
          addOwnTimes(path, copy.timestamp);
          // Commit both files together. An abort leaves the old database
          // session and the original checkpoint in their respective stores.
          fs.mkdirTree(file.slice(0, file.lastIndexOf("/")));
          fs.writeFile(file, data);
          fs.utime(file, time, time);
          if (useLocal) {
            fs.writeFile(path, local);
            fs.utime(path, copy.timestamp, copy.timestamp);
          }
          syncPersist().then(ok => {
            if (!ok || (useLocal && savedElsewhere.has(path))) return;
            pendingCopies.delete(key);
            clearCheckpoint(saved);
          }).catch(error => console.warn("Could not back up the checkpoint", error));
          return;
        }
      }
      fs.mkdirTree(path.slice(0, path.lastIndexOf("/")));
      fs.writeFile(path, copy.bytes);
      // The next save must follow this copy even if the clock went back.
      fs.utime(path, copy.timestamp, copy.timestamp);
      misplacedRestored(copy.timestamp, +fs.stat(path).mtime);
      addOwnTimes(path, ...copy.follows || [], copy.timestamp);
      restoreImages(copy);
      if (HAS_CARDS) keepCardNote(payload.model, path, copy);
    } catch (error) {
      console.warn("Could not restore the local checkpoint", error);
      if (saved != null) {
        pendingCopies.add(key);
        otherSave = { name: "checkpoint.txt", data: new TextEncoder().encode(saved), unread: true };
      }
    }
  }

  // As on the full page, four awake samples distinguish a running program
  // from the brief wakeups of a calculator displaying its clock.
  let awake = 0, nextProgramSave = 0;
  function watchProgram() {
    if (body.ownerDocument.hidden || checkpointDeadline || performance.now() < nextProgramSave ||
        guardedLoad?.running || keptElsewhere() || !C.docAvail() || Mod._emuIsAsleep()) {
      awake = 0;
    } else if (++awake === 4) {
      awake = 0;
      queueCheckpoint();
    }
  }

  function queueCheckpoint() {
    if (!ready || !SESSIONS) return;
    clearTimeout(saveTimer);
    const generation = loadGen;
    const now = performance.now();
    if (!checkpointDeadline || checkpointGeneration !== generation) {
      checkpointDeadline = now + 1000;
      checkpointGeneration = generation;
    }
    const saveWhenIdle = () => {
      if (generation !== loadGen || !C.docAvail()) {
        checkpointDeadline = 0;
        return;
      }
      const remaining = checkpointDeadline - performance.now();
      if (!Mod._emuIsAsleep() && remaining > 0) {
        saveTimer = setTimeout(saveWhenIdle, Math.min(100, remaining));
        return;
      }
      checkpointDeadline = 0;
      nextProgramSave = Infinity;
      const start = performance.now(), saving = saveSession();
      const pause = Math.min(30000, Math.max(3000, 50 * (performance.now() - start)));
      saving.catch(error => console.warn("Could not save the session", error))
        .then(saved => {
          nextProgramSave = performance.now() + pause;
          if (generation !== loadGen || guardedLoad?.running) return;
          if (keptElsewhere()) return checkOtherTabs(false);
          if (!saved && !checkpointKept)
            status(notSaved(), true);
          if (!saved && Mod._emuSaveRefused()) setTimeout(queueCheckpoint, pause);
        });
    };
    saveTimer = setTimeout(saveWhenIdle, Math.max(0, Math.min(250, checkpointDeadline - now)));
  }

  function placeHeaderControl() {
    const area = viewport.getBoundingClientRect();
    const face = frame.getBoundingClientRect();
    const size = 32;
    for (const [x, y] of [[area.left, area.top], [area.right - size, area.top],
                          [area.left, area.bottom - size], [area.right - size, area.bottom - size]]) {
      if (x + size <= face.left || x >= face.right || y + size <= face.top || y >= face.bottom) {
        expandHeader.style.left = `${x}px`;
        expandHeader.style.top = `${y}px`;
        return;
      }
    }
    expandHeader.style.left = `${area.left}px`;
    expandHeader.style.top = `${area.top}px`;
  }

  function cacheFaceShadow() {
    shadowFrame = 0;
    const { width, height } = screen.getBoundingClientRect();
    const margin = 8;
    const bitmap = document.createElement("canvas");
    bitmap.width = Math.ceil(width) + 2 * margin;
    bitmap.height = Math.ceil(height) + 2 * margin;
    const paint = bitmap.getContext("2d");
    paint.shadowColor = "#241c1960";
    paint.shadowBlur = 6;
    paint.shadowOffsetY = 2;
    // Draw the face offscreen, so the cached image contains just its shadow.
    paint.shadowOffsetX = bitmap.width;
    paint.drawImage(screen, margin - bitmap.width, margin, width, height);
    shadow.src = bitmap.toDataURL();
    shadow.hidden = false;
  }

  function fit() {
    if (screen.width <= 4) return;
    const { width, height } = viewport.getBoundingClientRect();
    const view = body.ownerDocument.defaultView;
    const inset = Math.min(view.innerWidth, view.innerHeight) * .007;
    const scale = Math.max(0, Math.min((width - 2 * inset) / screen.width,
      (height - 2 * inset) / screen.height));
    screen.classList.add("smooth");
    screen.style.width = `${screen.width * scale}px`;
    screen.style.height = `${screen.height * scale}px`;
    if (shadowFrame) view.cancelAnimationFrame(shadowFrame);
    shadowFrame = view.requestAnimationFrame(cacheFaceShadow);
    if (!expandHeader.hidden) placeHeaderControl();
  }

  function resize() {
    body.style.setProperty("--header-height", `${toolbar.offsetHeight}px`);
    fit();
  }
  const observer = new ResizeObserver(resize);
  observer.observe(viewport);
  observer.observe(toolbar);

  function collapseHeader(collapsed) {
    toolbar.hidden = collapsed;
    expandHeader.hidden = !collapsed;
    remember("hide-header", collapsed ? "1" : "0");
    fit();
    (collapsed ? expandHeader : $("collapse-header")).focus({ preventScroll: true });
  }

  const shortKeys = { Backspace: "Bksp", Delete: "Del", Insert: "Ins",
    "Page Up": "PgUp", "Page Down": "PgDn", "Caps Lock": "Caps" };
  const arrowAngles = new Map([["↑", 0], ["→", 90], ["↓", 180], ["←", 270]]);
  const shiftedSymbols = { 48: ")", 49: "!", 50: "@", 51: "#", 52: "$", 53: "%",
    54: "^", 55: "&", 56: "*", 57: "(", 186: ":", 187: "+", 188: "<", 189: "_",
    190: ">", 191: "?", 192: "~", 219: "{", 220: "|", 221: "}", 222: '"' };
  const labelFont = 'bold 100px "TeX Gyre Heros"';

  async function showKeyboard(show) {
    $("keyboard").setAttribute("aria-pressed", String(show));
    labels.hidden = !show;
    if (!show || labels.childElementCount) return;
    const kml = currentModel.kml;
    keyboardFont ??= readAsset(payload.labelFont).then(async data => {
      const font = await new FontFace("TeX Gyre Heros", data, { weight: "bold" }).load();
      document.fonts.add(font);
      if (body.ownerDocument !== document) body.ownerDocument.fonts.add(font);
    });
    if (keyboardKml !== kml) {
      keyboardKml = kml;
      keyboardAssets = kbdScriptLines(kml).then(kbdParse);
    }
    const pending = keyboardAssets;
    const [script] = await Promise.all([pending, keyboardFont]);
    if (labels.hidden || pending !== keyboardAssets || currentModel?.kml !== kml) return;
    const geometry = faceButtonRects();
    const names = new Map();
    // Visit ordinary keys first so numpad aliases are only shown when distinct.
    const codes = [...script.scancodes.keys()].sort((a, b) =>
      Number(VK_NAMES[a]?.startsWith("Num ") ?? false) -
      Number(VK_NAMES[b]?.startsWith("Num ") ?? false) || a - b);
    const normalized = name => name.replace(/^Num /, "").replace("−", "-");
    const addBinding = (name, ids) => {
      const id = ids.at(-1);
      if (!name || !geometry.has(id)) return;
      const bindings = names.get(id) || [];
      const label = shortKeys[name] || name;
      if (bindings.length < 2 && !bindings.some(other => normalized(other) === normalized(label)))
        bindings.push(label);
      names.set(id, bindings);
    };
    const tab = kbdRun(script, 9, []);
    const shiftedTab = kbdRun(script, 9, [16]);
    if (shiftedTab.join() !== tab.join()) addBinding("Shift+Tab", shiftedTab);
    addBinding("Tab", tab);
    // Ahead of the typed symbols: the divide key must not lose its own to them.
    addBinding("/", kbdRun(script, 191, []));
    for (const [name, code] of KMI_CHARACTERS) addBinding(name, kbdRun(script, code, []));
    addBinding(VK_NAMES[CTRL_Z], kbdRun(script, CTRL_Z, []));
    if (!script.scancodes.has(KMI_CHARACTERS.get("`"))) addBinding(VK_NAMES[192], kbdRun(script, 192, []));
    for (let code = 112; code <= 123; code++) {
      const plain = kbdRun(script, code, []);
      const shifted = kbdRun(script, code, [16]);
      addBinding(VK_NAMES[code], plain);
      if (shifted.join() !== plain.join()) addBinding(`Shift+${VK_NAMES[code]}`, shifted);
    }
    // Show the typed symbol before legacy aliases fill the two label slots.
    if (script.scancodes.has(16)) {
      for (const code of codes) {
        const symbol = shiftedSymbols[code];
        if (!symbol || script.scancodes.has(KMI_CHARACTERS.get(symbol))) continue;
        const ids = kbdRun(script, code, []);
        const shifted = kbdRun(script, code, [16]);
        const keypad = symbol === "+" ? 107 : symbol === "*" ? 106 : 0;
        const operatorAlias = keypad && shifted.join() === kbdRun(script, keypad, []).join();
        if (operatorAlias || shifted.join() !== ids.join()) addBinding(symbol, shifted);
      }
    }
    for (const code of codes) {
      let name = VK_NAMES[code];
      const ids = kbdRun(script, code, []);
      // Where the typed symbol has its own binding, this PC key is left with
      // what Shift types on it: ":" beside the ";" binding.
      const typed = KMI_CHARACTERS.get(name);
      if (typed !== code && script.scancodes.has(typed))
        name = ids.join() === kbdRun(script, typed, []).join() ? "" : shiftedSymbols[code];
      // A letter typed on the menu keys (HP-17B) presses its group first. Label
      // each group with the first of its letters.
      if (/^[A-Z]$/.test(name) && ids.length > 1 && ids.every(id => id >= 11 && id <= 16)) {
        if (!names.get(ids[0])?.some(label => /^[A-Z]$/.test(label))) addBinding(name, [ids[0]]);
      } else addBinding(name, ids);
    }

    const heights = [...geometry.values()].map(rect => rect[3]).sort((a, b) => a - b);
    const typicalHeight = heights[Math.floor(heights.length / 2)];
    const measure = document.createElement("canvas").getContext("2d");
    measure.font = labelFont;
    const pixels = screen.getContext("2d").getImageData(0, 0, screen.width, screen.height).data;
    labels.replaceChildren(...[...names].map(([id, bindings]) => {
      const [x, y, w, h] = geometry.get(id);
      const key = document.createElement("div");
      key.className = "mapped-key";
      key.dataset.key = id;
      key.style.left = `${100 * (x - w / 2) / screen.width}%`;
      key.style.top = `${100 * (y - h / 2) / screen.height}%`;
      key.style.width = `${100 * w / screen.width}%`;
      key.style.height = `${100 * h / screen.height}%`;
      // Sample both sides of the cap so a bright legend does not color the tint.
      const samples = [[-.31, -.24], [.31, -.24], [-.31, 0], [.31, 0], [-.31, .24], [.31, .24]]
        .map(([dx, dy]) => {
          const pixel = 4 * (Math.round(y + dy * h) * screen.width + Math.round(x + dx * w));
          const [r, g, b] = pixels.subarray(pixel, pixel + 3);
          return { color: `rgb(${r} ${g} ${b} / 69%)`, brightness: r + g + b };
        }).sort((a, b) => a.brightness - b.brightness);
      key.style.setProperty("--key-tint", samples[2].color);
      const widths = bindings.map(name => arrowAngles.has(name) ? 1.5
        : Math.max(1.5, measure.measureText(name).width / 100 + .7));
      const total = widths.reduce((sum, width) => sum + width, .3 * (bindings.length - 1));
      const size = Math.min(.36 * Math.max(typicalHeight, h), .58 * h, .42 * w, .92 * w / total);
      key.style.setProperty("--label-size", `${100 * size / w}cqw`);
      for (const name of bindings) {
        const label = document.createElement("span");
        label.className = "key-legend";
        label.textContent = name;
        if (arrowAngles.has(name)) {
          label.classList.add("key-arrow");
          label.style.setProperty("--arrow-angle", `${arrowAngles.get(name)}deg`);
        }
        key.append(label);
      }
      return key;
    }));
  }

  function openPane(open) {
    const fresh = !parked;
    parked = false;
    pane.hidden = !open;
    stackLink.setAttribute("aria-expanded", String(open));
    if (body.ownerDocument === document) remember("stack", open ? "1" : "0");
    if (open && fresh) refreshTools();
    body.ownerDocument.defaultView.requestAnimationFrame(fit);
  }

  // On top starts with the calculator alone. The tab gets its panel back as it was, and
  // one opened there if a module was chosen in it. A panel that goes out of sight this
  // way goes on with what it does, and is as it was when it is opened again.
  function parkPane(away) {
    const kept = parked || !pane.hidden;
    if (away) tabPane = !pane.hidden;
    else if (!pane.hidden && [...pane.querySelectorAll("[data-port]")].some(list => list.value !== "keep")) tabPane = true;
    const open = !away && tabPane;
    parked = kept;
    openPane(open);
    parked = kept && !open;
  }
  body.addEventListener("keydown", event => {
    // Only where the panel lies over the calculator; elsewhere Escape is the calculator's.
    if (event.key !== "Escape" || pane.hidden || body.ownerDocument === document ||
      body.ownerDocument.defaultView.innerWidth > 719 || body.querySelector("dialog[open]")) return;
    event.preventDefault();
    event.stopPropagation();
    openPane(false);
    screen.focus({ preventScroll: true });
  }, true);

  // HP-42S Davinci object layout, as used by Emu42's RPL and clipboard.
  const read = (address, count) => cc("emuMemRead", "string", ["number", "number"], [address, count]);
  const packed = nibbles => parseInt([...nibbles].reverse().join(""), 16);
  const word = (address, count = 5) => packed(read(address, count));

  function real(nibbles) {
    if (nibbles[15] === "1") {
      const count = Math.min(6, +nibbles[14] || 0);
      return Array.from({ length: count }, (_, i) =>
        String.fromCharCode(packed(nibbles.slice(i * 2, i * 2 + 2)))).join("");
    }
    if (!/^\d{16}$/.test(nibbles)) return "—";
    const digits = [...nibbles.slice(3, 15)].reverse().join("");
    const exponent = +[...nibbles.slice(0, 3)].reverse().join("");
    return displayReal(digits, exponent, nibbles[15] === "9");
  }

  function displayReal(digits, exponent, negative) {
    digits = digits.replace(/0+$/, "");
    if (!digits) return "0";
    const mantissa = digits.length === 1 ? digits : `${digits[0]}.${digits.slice(1)}`;
    const power = exponent > 499 ? exponent - 1000 : exponent;
    const value = `${negative ? "-" : ""}${mantissa}e${power}`;
    // Below 1e-307 a double can lose significant digits even when nonzero.
    if (power < -307) return value;
    const number = Number(value);
    return Number.isFinite(number) && number !== 0 ? String(number) : value;
  }

  function business10Real(address) {
    // The 10B compresses storage and TVM values to a ten-nibble binary
    // significand and a three-nibble word holding sign and decimal exponent.
    const raw = read(address, 13);
    const exponent = packed(raw.slice(0, 3));
    const digits = String(packed(raw.slice(3))).padStart(12, "0");
    if ((exponent & 0x800) || (exponent & 0x3ff) > 999 || digits.length !== 12) return "—";
    return displayReal(digits, exponent & 0x3ff, !!(exponent & 0x400));
  }

  function numeric(type, data) {
    if (type === 0x2933) return real(data);
    if (type === 0x2977) return `(${real(data.slice(0, 16))}, ${real(data.slice(16))})`;
    return "Object";
  }

  function registers() {
    const base = word(0x500d1) + 8; // D_USEROB and the SYSRAMROMPAIR link.
    let address = base + word(base);
    while (address > base && address < 0x60000) {
      const length = word(address, 2);
      if (length === 4 && read(address + 2, 8) === "25547435") {
        const array = address + 12;
        if (word(array) !== 0x29bf) return [];
        const type = word(array + 10), width = type === 0x2977 ? 32 : 16;
        const dimensions = word(array + 15);
        if (dimensions < 1 || dimensions > 2) return [];
        const data = array + 20 + dimensions * 5;
        const count = Math.min(1000, word(array + 20) * (dimensions === 2 ? word(array + 25) : 1));
        if (data + count * width > array + 5 + word(array + 5)) return [];
        const rows = [];
        for (let index = 0; index < count; index += 1024 / width) {
          const batch = Math.min(count - index, 1024 / width);
          const chunk = read(data + index * width, batch * width);
          for (let i = 0; i < batch; i++)
            rows.push([`R${String(index + i).padStart(2, "0")}`, numeric(type, chunk.slice(i * width, (i + 1) * width))]);
        }
        return rows;
      }
      const link = word(address - 5);
      if (!link) break;
      address -= 5 + link;
    }
    return [];
  }

  function stack42s() {
    const stack = ["T", "Z", "Y", "X", "Last X"].map((name, i) => {
      const address = word(0x500e5 + i * 5); // D_StackT through D_StackLastX.
      const type = word(address);
      const value = numeric(type, read(address + 5, type === 0x2977 ? 32 : 16));
      return [name, value];
    });
    return [["Stack", stack], ["Registers", registers()]];
  }

  const packedReal = address => real(read(address, 16));

  function fixedRegisters(base, count, stride = 16, decode = packedReal) {
    return Array.from({ length: count }, (_, i) => [`R${i}`, decode(base + i * stride)]);
  }

  const registerReport = () => cc("emuRegistersText", "string", [], []);

  // The core follows the allocation bits, one per sum on the 32SII but
  // one for the whole block on the 22S and 32S. Only the 32S and 32SII report MEM.
  function scientificRegisters(report) {
    const [, , variables, sums] = report.trim().split(/\r?\n\r?\n/);
    if (!sums) return [];
    const rows = block => block.split(/\r?\n/).map(line => {
      const [label, raw] = line.split(":  ");
      const value = raw.replace(/\.?E/, "e");
      // Use Lite's decimal notation where a double preserves all the digits.
      const n = Number(value);
      return [label.replace("Sum ", "Σ").replace("^2", "²"),
        Number.isFinite(n) && Math.abs(n) >= 1e-307 ? String(n) : value];
    });
    return [["Registers", rows(variables)], ["Statistics", rows(sums)]];
  }

  // The first X in the core's report is the current value. A variable
  // also called X can follow it in the registers section.
  function currentX(text) {
    const value = /^X:  (.+)$/m.exec(text)?.[1];
    return value && value !== "-" ? value.replace(/\.?E/, "e") : null;
  }

  function stack32() {
    const report = registerReport();
    const sii = payload.model === "32SII";
    const offset = sii ? 2 : 0;
    const stack = ["T", "Z", "Y", "X", "Last X"].map((name, i) =>
      [name, packedReal(offset + (i === 4 ? 0x20094 : 0x200a4 + i * 16))]);
    // During fraction entry the denominator is still in CPU register R3.
    if (sii) {
      const entry = currentX(report);
      if (entry?.includes("/")) stack[3][1] = entry;
    }
    return [["Stack", stack], ...scientificRegisters(report)];
  }

  function calculatorValues() {
    if (payload.model === "42S") return stack42s();
    if (payload.model === "32S" || payload.model === "32SII") return stack32();
    // The core follows pending operators to the latest operand. The fixed
    // locations are still useful if the core has no report for this ROM.
    const address = payload.model === "22S" ? 0x20000 - 17 + (word(0x20074) & 0xfff)
      : numericValues[payload.model];
    if (address !== undefined) {
      const rpn = payload.model === "17BII" && word(0x5001f, 1) === 0;
      const report = ["10B", "14B", "20S", "21S", "22S"].includes(payload.model) ? registerReport() : "";
      const groups = rpn
        ? [["Stack", ["T", "Z", "Y", "X"].map((name, i) => [name, packedReal(address + (3 - i) * 16)])]]
        : [["", [["Value", currentX(report) ?? packedReal(address)]]]];
      if (payload.model === "22S") {
        groups.push(...scientificRegisters(report));
      } else if (["20S", "21S"].includes(payload.model)) {
        groups.push(["Registers", fixedRegisters(0x08175, 10, -16)]);
      } else if (payload.model === "10B" || payload.model === "14B") {
        const ten = payload.model === "10B";
        const finance = ["N", "I/YR", "PV", "PMT", "FV"];
        // The HP-14B stores FV before PMT.
        const tvm14 = [0x20103, 0x20113, 0x20123, 0x20143, 0x20133];
        const tvm = finance.map((name, i) => [name, ten ? business10Real(0x08180 + i * 13) : packedReal(tvm14[i])]);
        const storage = ten
          ? [["M", business10Real(0x08092)], ...fixedRegisters(0x080a1, 10, 15, business10Real)]
          : fixedRegisters(0x20093, 4);
        groups.push(["Registers", storage], ["Time value of money", tvm]);
      } else {
        const base = { "17B": 0x50447, "17BII": 0x50448, "27S": 0x5045b }[payload.model];
        if (base) groups.push(["Registers", fixedRegisters(base, 10)]);
      }
      return groups;
    }
    // The bundled HP 19BII ROM stores the operating mode here. The X
    // register is valid in either mode. Y, Z and T belong to RPN mode.
    const rpn = word(0xc4824, 1) === 0;
    const values = rpn
      ? ["T", "Z", "Y", "X"].map((name, i) => [name, real(read(0xc41cd - i * 16, 16))])
      : [["Value", real(read(0xc419d, 16))]];
    return [[rpn ? "Stack" : "", values], ["Registers", fixedRegisters(0xc448a, 10)]];
  }

  function refreshStack() {
    if (pane.hidden || !hasRegisterView || !Mod?._emuIsAsleep()) return;
    const groups = calculatorValues();
    const signature = JSON.stringify(groups);
    if (signature === previousReport) return;
    previousReport = signature;
    const panel = $("stack-values");
    panel.replaceChildren();
    for (const [heading, rows] of groups) {
      const title = document.createElement("h3"), list = document.createElement("dl");
      title.textContent = heading;
      list.dataset.group = heading;
      for (const [name, value] of rows) {
        const label = document.createElement("dt"), data = document.createElement("dd");
        label.textContent = name;
        data.textContent = value;
        data.dataset.register = name;
        list.append(label, data);
      }
      if (heading) panel.append(title);
      panel.append(list);
    }
  }

  function refreshTools() {
    if (!ready || (pane.hidden && !parked)) return;
    if (hasRegisterView) refreshStack();
    if (sdModel) renderSdCards();
    else if (ramCards) renderCards();
    if (payload.family === "emu71") {
      renderPorts();
      renderDrives();
      updateDoslink();
    }
  }

  function finishBoot() {
    ready = true;
    observer.disconnect();
    observeSize(resize, viewport, toolbar);
    bindView(() => () => {
      surface.cancelAnimationFrame(shadowFrame);
      shadowFrame = 0;
    });
    compact.disabled = !C.docAvail();
    if (objectTools) $("b-obj-save").textContent = "Save object…";
    if (payload.family === "emu71") $("b-load").textContent = "Load program…";
    $("b-save").textContent = "Save state as";
    $("b-open").textContent = "Open state";
    $("b-new").textContent = "New calculator";
    stateActions.addEventListener("click", event => {
      if (event.target.id === "b-new") settings.close();
    }, true);
    stackLink.hidden = !payload.panel;
    stackLink.disabled = false;
    openPane(Boolean(payload.panel) && preference("stack", "0") === "1");
    fit();
    viewInterval(watchProgram, 500);
    if (hasRegisterView) viewInterval(refreshStack, 180);
    if (payload.family === "emu71") viewInterval(() => {
      if (!pane.hidden) updateDoslink();
    }, 400);
    if (/ running$|resumed/.test($("status").textContent)) status("");
    if (otherSave)
      offerDownload(otherSave.unread ? "The quick copy could not be opened" : "Two saved calculators were found. The other copy was set aside", otherSave.data, otherSave.name);
    // A message can be missed. The other copy is still available on later visits.
    const dir = "/persist/sessions";
    if (Mod.FS.analyzePath(dir).exists) {
      for (const name of Mod.FS.readdir(dir)) {
        if (!name.includes(".set-aside-local-")) continue;
        const button = document.createElement("button");
        button.type = "button";
        const path = dir + "/" + name;
        button.textContent = "Download copy from " + Mod.FS.stat(path).mtime.toLocaleString();
        button.onclick = () => downloadState(Mod.FS.readFile(path), name);
        stateActions.append(button);
      }
    }
    if (typeof history.state?.liteCompact === "boolean" &&
        history.state.liteCompact === (currentModel?.kml === payload.compactKml))
      void saveLayout(history.state.liteCompact);
  }

  function pendingLayout(value) {
    // Keep a change made in this tab across reload while IndexedDB is writing.
    try { history.replaceState({ ...history.state, liteCompact: value }, ""); }
    catch { /* IndexedDB and localStorage are still available */ }
  }

  async function saveLayout(value) {
    remember("compact", value ? "1" : "0");
    if (await persistBytes("lite-layout", Uint8Array.of(Number(value))) &&
        history.state?.liteCompact === value)
      pendingLayout(null);
  }

  applyTheme(preference("theme", "auto"));
  toolbar.hidden = preference("hide-header", "0") === "1";
  expandHeader.hidden = !toolbar.hidden;
  $("collapse-header").onclick = () => collapseHeader(true);
  expandHeader.onclick = () => collapseHeader(false);
  theme.onclick = () => {
    const choice = themes[(themes.indexOf(preference("theme", "auto")) + 1) % themes.length];
    remember("theme", choice);
    applyTheme(choice);
  };
  stackLink.onclick = () => openPane(pane.hidden);
  $("stack-close").onclick = event => {
    openPane(false);
    if (event.detail) {
      screen.focus({ preventScroll: true });
    } else stackLink.focus({ preventScroll: true });
  };
  $("settings-link").onclick = () => settings.showModal();
  compact.onchange = async () => {
    const requested = compact.checked;
    pendingLayout(requested);
    compact.disabled = true;
    try {
      if (await selectKml(requested ? payload.compactKml : payload.fullKml)) {
        await saveLayout(requested);
        status("");
      } else pendingLayout(null);
    } catch (error) {
      pendingLayout(null);
      status(error.message, true);
    } finally {
      compact.checked = currentModel?.kml === payload.compactKml;
      compact.disabled = !C.docAvail();
    }
  };
  $("about-link").onclick = () => $("about").showModal();
  $("keyboard").onclick = () => showKeyboard(labels.hidden).catch(error => status(error.message, true));
  // After a mouse click on the toolbar, or on closing a window that the mouse
  // opened, typing goes to the calculator again: a focused button takes no keys.
  let pointerOpened = false;
  const focusCalculator = () => {
    screen.focus({ preventScroll: true });
  };
  for (const bar of [toolbar, expandHeader])
    bar.addEventListener("click", event => {
      pointerOpened = Boolean(event.detail);
      if (pointerOpened && !body.querySelector("dialog[open]")) focusCalculator();
    });
  for (const dialog of [settings, $("about")])
    dialog.addEventListener("close", () => {
      if (pointerOpened) focusCalculator();
    });
  screen.addEventListener("pointerup", queueCheckpoint);
  body.addEventListener("keyup", queueCheckpoint);

  // Enter numbers through the HP-21S keyboard so its editor and
  // pending arithmetic see the same input as they would from typing.
  async function paste21s(text, gen) {
    const number = /^([+-]?)(\d{0,12}(?:[.,]\d{0,12})?)(?:[eE]([+-]?)(\d{1,3}))?$/.exec(text.trim());
    if (!number || !/\d/.test(number[2]) || number[2].replace(/[.,]/, "").length > 12) {
      status("Paste a number with up to 12 digits.", true);
      return false;
    }
    const [, sign, mantissa, exponentSign, exponent] = number;
    const digits = [72, 62, 63, 64, 52, 53, 54, 42, 43, 44];
    const entry = chars => Array.from(chars, ch => /[.,]/.test(ch) ? 73 : digits[Number(ch)]);
    const keys = entry(mantissa);
    if (sign === "-") keys.push(32);
    if (exponent) keys.push(61, 32, ...entry(exponent), ...(exponentSign === "-" ? [32] : []));

    const rects = faceButtonRects();
    const positions = keys.map(key => rects.get(key));
    if (positions.some(position => !position)) {
      status("The calculator keys are unavailable.", true);
      return false;
    }
    releaseHeldKeys();
    for (const [x, y] of positions) {
      if (gen !== loadGen || !C.docAvail()) return false;
      const cycles = Mod._emuCycles();
      C.buttonDown(x, y);
      const scanned = await waitUntil(() => gen !== loadGen || ((Mod._emuCycles() - cycles) >>> 0) >= 4096, 1000);
      if (gen !== loadGen) return false;
      C.buttonUp(x, y);
      if (!scanned || !await waitUntil(() => gen !== loadGen || Mod._emuIsAsleep(), 1000)) {
        status("The calculator did not finish typing the clipboard number.", true);
        return false;
      }
    }
    if (gen !== loadGen) return false;
    return true;
  }

  function documentChanged() {
    compact.checked = currentModel?.kml === payload.compactKml;
    if (keyboardKml !== currentModel?.kml) {
      labels.replaceChildren();
      if (!labels.hidden && currentModel)
        showKeyboard(true).catch(error => status(error.message, true));
    }
    if (ramCards) {
      ++cardDialogGeneration;
      cardPending = {};
      clearCardNotice();
    }
    refreshTools();
  }

  function preferredKml() {
    let value = history.state?.liteCompact;
    const path = "/persist/lite-layout";
    const fs = globalThis.Module?.FS;
    if (typeof value !== "boolean")
      value = fs?.analyzePath(path).exists ? fs.readFile(path)[0] === 1
        : preference("compact", "0") === "1";
    return value ? payload.compactKml : payload.fullKml;
  }
  preloadFace(`/assets/calculators/${preferredKml()}`);

  // The tab icon is the face itself, once it has drawn: a tall face cropped to its top square
  // (body edge, display, first key rows), a wide one whole. No icon is stored.
  const drawIcon = () => {
    if (frame.hasAttribute("data-loading") || !screen.width) return;
    const c = document.createElement("canvas").getContext("2d");
    c.canvas.width = c.canvas.height = 64;
    const w = screen.width, h = screen.height;
    c.imageSmoothingQuality = "high";
    if (h > w * 1.15) c.drawImage(screen, 0, 0, w, w, 0, 0, 64, 64);  // tall: the top square
    else {
      const k = Math.min(60 / w, 60 / h);
      c.drawImage(screen, 32 - w * k / 2, 32 - h * k / 2, w * k, h * k);
    }
    document.querySelector("link[rel=icon]").href = c.canvas.toDataURL();
  };
  new MutationObserver(drawIcon).observe(frame, { attributes: true, attributeFilter: ["data-loading"] });

  globalThis.emuWebLite = { ...payload, copyValue, namespace, readAsset, fit, parkPane, notice, ready: finishBoot,
    focusToolbar: () => (toolbar.hidden ? expandHeader : stackLink.hidden ? theme : stackLink).focus({ preventScroll: true }),
    preferredKml,
    storedCheckpoint, checkpoint, clearCheckpoint, restoreCheckpoint, documentChanged,
    prepareFace, loadFacePixels, storeFacePixels,
    pasteDigits: payload.model === "21S" ? paste21s : null };
})();
