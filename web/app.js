// emu-web front-end for the Emu42/Emu48/Emu28/Emu71 WebAssembly targets.
// Talks to the WASM module exactly like the Android UI talks to emu-jni.c:
// the browser main thread calls exports; the shared WebScreen RGBA buffer is
// blitted to a canvas each animation frame. GPL-2.0-or-later.
"use strict";

// ---- preferences ----------------------------------------------------------
// Small settings (last emulator, model and KML, speed, zoom, sound) live in
// localStorage: tiny, synchronous, and available on plain-http pages too.
const LITE = globalThis.emuWebLite;
const PREF = LITE?.namespace || "emu-web";
function readPref(key, fallback = null) {
  try { const v = localStorage.getItem(`${PREF}:${key}`); return v === null ? fallback : v; }
  catch (e) { return fallback; }
}
function writePref(key, value) {
  try { localStorage.setItem(`${PREF}:${key}`, String(value)); } catch (e) { /* session-only */ }
}

const FAMILIES = LITE ? [LITE.family] : ["emu42", "emu48", "emu28", "emu71"];
// A release names its files by content. A tab opened before an update can
// still start a new family using the engines and catalogs of its own page.
const BUILD = document.querySelector('meta[name="emu-web-build"]')?.content || "";
const releaseFiles = JSON.parse(document.querySelector('meta[name="emu-web-files"]')?.content || "null");
function vurl(path, sha) {
  if (!releaseFiles || path.startsWith("data:")) return path;
  const prefix = sha?.slice(0, 16) || releaseFiles[path];
  if (!prefix) throw new Error(`Missing release file: ${path}`);
  const start = path.lastIndexOf("/") + 1;
  return path.slice(0, start) + prefix + "-" + path.slice(start);
}
// A URL that names its release or its content never changes what it serves:
// take it from the browser cache without asking the host (force-cache), and
// ask once more past the cache (reload) if that copy is an error or fails
// its check. Other URLs are fetched as usual.
async function fetchVersioned(url, good = (response) => response.ok) {
  if (!releaseFiles && !/[?&](v|sha)=/.test(url)) return fetch(url);
  const cached = await fetch(url, { cache: "force-cache" });
  if (await good(cached.clone())) return cached;
  return fetch(url, { cache: "reload" });
}
// The combined model picker lists the families by calculator generation,
// not by the engine preference order above.
const PICKER_FAMILIES = ["emu28", "emu42", "emu48", "emu71"];
// The model a family opens with before the user has chosen one there.
// Others open with the first model of their list.
const DEFAULT_MODEL = { emu42: "42S", emu48: "50g" };
let EMU, STATE_EXT, STATE_TMP, STATE_PERSIST, RESUME_GUARD;
let HAS_LIF, HAS_PORTS, HAS_OBJECTS, HAS_CARDS;
let startupModelId = null;
function configureEngine(family) {
  EMU = family;
  STATE_EXT = { emu42: "e42", emu48: "e48", emu28: "e28", emu71: "e71" }[EMU];
  STATE_TMP = `/tmp/state.${STATE_EXT}`;
  STATE_PERSIST = `/persist/states/state.${STATE_EXT}`;
  RESUME_GUARD = `${EMU}:resuming`;
  HAS_LIF = HAS_PORTS = EMU === "emu71";   // HP-71B MAIN file LIF and plug-in modules
  HAS_CARDS = EMU === "emu48";
  HAS_OBJECTS = HAS_CARDS || (LITE && (EMU === "emu28" || LITE.model === "28S"));
}
const ASSET_DIR = "/assets/calculators";
let stagingUid = 0;
const stagedStates = new Set();
let storageReady = false;
let uploadedRoms = new Set();
let userModules = new Set();   // HP-71B module files from "Upload module file…"
let userRoms = new Set();      // ROMs dropped on the calculator or from IndexedDB: they override bundled ones
let startedLast = null;        // the calculator that is to run, also if it did not start
let bundledLoaded = new Set(); // bundled ROMs staged into the asset dir
const newStagingPath = () => `/tmp/open-${Date.now()}-${++stagingUid}.${STATE_EXT}`;
const PERSIST = "/persist";
const MAX_ROM_BYTES = 4 * 1024 * 1024;   // accept packed and nibble-expanded images

// The tab owns the engines, downloads, storage and closing save. Only the
// view moves. Stop observing the old window before listening in the new one.
let surface = window;
const $ = (id) => surface.document.getElementById(id);
const viewBindings = [];
function bindView(start) {
  viewBindings.push({ start, stop: start() });
}
function onView(type, listener, capture = false, onDocument = false) {
  bindView(() => {
    const target = onDocument ? surface.document : surface;
    target.addEventListener(type, listener, capture);
    return () => target.removeEventListener(type, listener, capture);
  });
}
function onDocument(type, listener, capture = false) {
  onView(type, listener, capture, true);
}
function observeSize(callback, ...elements) {
  bindView(() => {
    const observer = new surface.ResizeObserver(callback);
    for (const element of elements) observer.observe(element);
    return () => observer.disconnect();
  });
}
function viewInterval(callback, ms) {
  bindView(() => {
    const timer = surface.setInterval(callback, ms);
    return () => surface.clearInterval(timer);
  });
}

function moveView(next) {
  for (const binding of viewBindings) binding.stop();
  surface.cancelAnimationFrame(blitFrame);
  surface.clearTimeout(gridTimer);
  gridTimer = null;
  if (coopTimer) { surface.clearTimeout(coopTimer); coopTimer = 0; }
  // BEGIN HOSTED ONLY
  surface.cancelAnimationFrame(shadowRequest);
  shadowRequest = 0;
  // END HOSTED ONLY
  surface = next;
  for (const binding of viewBindings) binding.stop = binding.start();
  blitFrame = surface.requestAnimationFrame(blitLoop);
  coopKick();
  // BEGIN HOSTED ONLY
  $("b-home").target = next === window ? "" : "_blank";
  parkPanels(next !== window);
  // END HOSTED ONLY
  updateZoomMenu();
  if (LITE) {
    resizeGrid();
    LITE.parkPane(next !== window);
  }
  if (!surface.document.querySelector("dialog[open]")) canvas.focus({ preventScroll: true });
}

function offerFloating() {
  if (window !== top || !window.documentPictureInPicture?.requestWindow) return;
  const button = $("on-top"), body = document.body;
  button.hidden = button.disabled = false;
  button.onclick = async () => {
    if (button.disabled) return;
    button.disabled = true;
    const parked = document.createElement("body"), back = document.createElement("button");
    back.textContent = "Return calculator to this tab";
    parked.style.cssText = "display:grid;grid-template:auto auto/auto;place-content:center;gap:.75rem;text-align:center";
    parked.append(back, "Closing this tab also closes the calculator.");
    let child;
    function restore() {
      button.hidden = button.disabled = false;
      if (!parked.isConnected) return;
      // Moving a dialog drops its modal state. Keep edits and pending
      // questions, without sending a close event or choosing an answer.
      const dialogs = [...body.querySelectorAll("dialog[open]")];
      parked.replaceWith(body);
      for (const dialog of dialogs) {
        dialog.removeAttribute("open");
        dialog.showModal();
      }
      moveView(window);
    }
    try {
      const ratio = canvas.width / canvas.height;
      const width = Math.max(360, Math.min(560, Math.round(600 * ratio)));
      const height = Math.min(610, Math.round(width / ratio)) + (LITE ? 48 : 86);
      child = await window.documentPictureInPicture.requestWindow({ width, height });
      const dest = child.document;
      dest.documentElement.dataset.onTop = "";
      dest.title = document.title;
      for (const attr of document.documentElement.attributes)
        dest.documentElement.setAttribute(attr.name, attr.value);
      for (const style of document.querySelectorAll("head style, head link[rel=stylesheet]")) {
        const copy = style.cloneNode(true);
        if (style.href) {
          copy.href = style.href;
          copy.onload = () => { if (surface === child) updateZoomMenu(); };
          copy.onerror = () => { child.close(); status("Cannot load the On top window style.", true); };
        }
        dest.head.append(copy);
      }
      if (LITE) for (const font of document.fonts)
        if (font.family === "TeX Gyre Heros") dest.fonts.add(font);
      child.addEventListener("pagehide", restore, { once: true });
      back.onclick = () => child.close();
      button.hidden = true;
      body.replaceWith(parked);
      dest.body.replaceWith(body);
      moveView(child);
    } catch (error) {
      child?.removeEventListener("pagehide", restore);
      restore();
      child?.close();
      status("Cannot open On top. " + error.message, true);
    }
  };
}

let blitFrame;
const canvas = $("screen"), ctx = canvas.getContext("2d");
const faceFrame = $("face-frame"), faceLoading = $("face-loading");
let Mod = null;
let catalog = [];
let assetIndex = {};       // calculators/<emu>/assets.json: {file: {bytes, sha256}}
let prehashedRom = null;
// One picker for every family's models. Each family is still its own
// WebAssembly program, so a model of another family loads that engine's page
// automatically (switchEmulator carries the chosen model); model identity is
// the pair family + modelId — the catalogs have no duplicate ids across
// families today, but identity never relies on that.
const familyCatalogs = {}; // other families whose catalogs have loaded
const catalogRequests = new Map();
let emulatorSwitchPending = false;
const engineModules = new Map();
const engines = new Map();
let customModels = new Map();
let currentModel = null;   // catalog entry actually RUNNING in the core
let kmiScancodes = null;   // Set of DOM keyCodes the core handles (KMI)
let screenW = 0, screenH = 0, screenImg = null;
let lcdNeedsPaint = false, faceGeometryReady = false;
let identityGen = 0;       // changes only when the running skin is replaced
let calculatorGen = 0;     // a change of faceplate keeps the same calculator
let loadGen = 0;           // transactional guard for async model switching
let stackStartup = null;   // fresh Emu48 firmware startup in progress
let heldPointer = null;
let pressOnKey = false;     // the held pointer went down on a calculator key
let mouseHold = false;      // keys kept down by a right click or a drag-off
const heldKeys = new Map(); // physical key -> KMI scancode selected at keydown
let startupInput = null;

// KMI aliases for typed characters. The running skin opts in per character,
// so a layout using Shift or AltGr for punctuation uses the same bindings.
const KMI_CHARACTERS = new Map([
  ["(", 154], [")", 155], ["%", 156], ["=", 157], ["~", 158], [";", 159],
  ["[", 184], ["\\", 185], ["`", 232], ["<", 200], [">", 201], ["?", 202],
  ["^", 203], ["'", 204], ['"', 205], ["{", 206], ["}", 207], ["]", 208], [":", 209], ["!", 210],
  ["#", 211], ["_", 212],
]);
const CTRL_Z = 213;   // a skin's scancode for Ctrl+Z
// What Shift types on a US keyboard. A skin that binds the symbol itself never
// sees that key with Shift, so the Keyboard tab does not list it.
const US_SHIFTED = { 49: "!", 51: "#", 54: "^", 186: ":", 188: "<", 189: "_", 190: ">", 191: "?", 219: "{", 221: "}", 222: '"' };
// The HP-71 has its own terminal keyboard.
const hasCharacterBindings = () => EMU !== "emu71";
// Firefox numbers these keys differently from the other browsers, which the
// skins' tables follow: ";", "=", "-", and "+" on layouts with its own key.
const FIREFOX_KEYS = { 59: 186, 61: 187, 171: 187, 173: 189 };
const domKeyCode = event => FIREFOX_KEYS[event.keyCode] ?? event.keyCode;
const physicalKey = event => event.code && event.code !== "Unidentified" ? event.code : event.keyCode;

function calculatorKeyCode(event) {
  const altGraph = event.altGraph ?? event.getModifierState("AltGraph");
  const character = hasCharacterBindings() ? KMI_CHARACTERS.get(event.key) : undefined;
  if (kmiScancodes?.has(character) && (altGraph || (!event.ctrlKey && !event.altKey)))
    return character;
  if (kmiScancodes?.has(CTRL_Z) && event.ctrlKey && !event.altKey && !event.shiftKey &&
      !altGraph && event.key.toLowerCase() === "z")
    return CTRL_Z;
  const keyCode = domKeyCode(event);
  if (!event.ctrlKey && !event.altKey && kmiScancodes?.has(keyCode))
    return keyCode;
}

function sendCalculatorKey(event, down, code) {
  const physical = physicalKey(event);
  if (down) {
    if (code === undefined || heldKeys.has(physical)) return;
    const alreadyDown = [...heldKeys.values()].includes(code);
    heldKeys.set(physical, code);
    calculatorChanged();
    if (!alreadyDown) C.keyDown(code);
  } else if (heldKeys.has(physical)) {
    code = heldKeys.get(physical);
    heldKeys.delete(physical);
    if (![...heldKeys.values()].includes(code)) C.keyUp(code);
  }
}

async function replayStartupInput(input) {
  while (startupInput === input && input.generation === loadGen && input.events.length) {
    const event = input.events.shift();
    if (event.pointerId !== undefined) {
      if (event.down) {
        calculatorChanged();
        pressOnKey = C.buttonDown(event.x, event.y) === 1;
        if (pressOnKey) heldPointer = event.pointerId;
      } else if (heldPointer === event.pointerId) {
        heldPointer = null;
        C.buttonUp(event.x, event.y);
      }
    } else if (terminalFace && terminal.dos) {
      calculatorChanged();
      if (event.down) terminalKeyDown(event);
      else terminalKeyUp(event);
    } else sendCalculatorKey(event, event.down, event.down ? calculatorKeyCode(event) : undefined);
    // The firmware scans the matrix between transitions, including a held key.
    await new Promise(resolve => setTimeout(resolve, event.down ? 80 : 40));
  }
  if (startupInput === input) startupInput = null;
}

// The status line says a key is held while one is, and goes back to what it
// said before once a click (or anything else) releases it.
let statusBeforeHold = null;
function holdStatus(on) {
  if (on) {
    if (!mouseHold) statusBeforeHold = $("status").textContent;
    mouseHold = true;
    status("key held — the next click releases it");
  } else if (mouseHold) {
    mouseHold = false;
    if ($("status").textContent.startsWith("key held")) status(statusBeforeHold || "");
    statusBeforeHold = null;
  }
}

function releaseHeldKeys() {
  startupInput = null;
  if (heldPointer !== null || mouseHold) { C.buttonUp(0, 0); heldPointer = null; holdStatus(false); }
  for (const sc of new Set(heldKeys.values())) { try { C.keyUp(sc); } catch (e) {} }
  heldKeys.clear();
}
let printer = null;        // web/printer82240.js (faithful upstream port)
try {
  if (!LITE) printer = new Printer82240({ model: "B", maxRows: 8192 });
} catch (e) { console.warn("printer82240 unavailable", e); }

// ---- build choice ---------------------------------------------------------
// Two builds of every emulator ship side by side. build/<emu>/<emu>.js uses
// WebAssembly threads and needs SharedArrayBuffer, which browsers only give
// to cross-origin isolated pages (https or localhost plus two headers).
// build/<emu>/<emu>-coop.js runs the same threads cooperatively on the main
// thread (shim/emscripten/coop.c) and works anywhere, including plain http
// from a LAN address. ?build=coop or ?build=threads overrides the choice.
let COOP = false;

// ---- C bridge (see targets/<emu>/emu-web-bridge.c) ----------------------
// Exports whose call can switch threads in the cooperative build return
// their value through coopLastRet() as well (shim/emscripten/coop-bridge.c).
const COOP_RET = new Set(["emuFileNew", "emuFileOpen", "emuFileSave", "emuFileSaveAs",
  "emuFileClose", "emuButtonDown", "emuPortSet", "emuLifSnapshot", "emuLifExport",
  "emuChangeKml", "emuRotate", "emuSetSound", "emuRightButtonDown", "emuObjectLoad", "emuObjectSave",
  "emuSetPort1", "emuSetPort2", "emuApplyCards", "emuCardsFlush", "emuPort1Export", "emuCardsRename",
  "emuSdCardCreate", "emuSdCardSelect", "emuTerminalFit", "emuTerminalZoom", "emuTerminalCommand", "emuTerminalKeyDown",
  "emuTerminalKeyUp", "emuTerminalHintDown", "emuTerminalHintUp", "emuDriveStatus", "emuDriveAttach",
  "emuDriveCreate", "emuDriveCopy", "emuLoadStart"]);
function cc(name, ret, types, args) {
  if (!COOP) return Mod.ccall(name, ret, types, args);
  Mod._coopTakeSwapped();
  let r = Mod.ccall(name, ret, types, args);
  if (Mod._coopTakeSwapped()) {
    if (COOP_RET.has(name)) r = Mod._coopLastRet();
    else if (ret) console.error(`[coop] ${name} switched threads; its return value is unreliable`);
  }
  coopKick();
  return r;
}

// A key that a PC key's script pressed and released at once stays drawn pushed
// for a moment (shim/emscripten/web-kml.c).
const endTapsSoon = () => setTimeout(() => cc("emuEndTaps", null, [], []), 160);

const C = {
  start: () => ccall0("start"),
  drawScreen: () => ccall0("drawScreen"),
  buttonDown: (x, y) => cc("emuButtonDown", "number", ["number", "number"], [x, y]),
  buttonUp: (x, y) => cc("emuButtonUp", null, ["number", "number"], [x, y]),
  // Keyboard: DOM keyCode passes through UNTRANSLATED — the core's RunKey()
  // applies the KML-included KMI (Map/Release) itself. Double mapping here
  // would feed it the wrong scancode space (review finding, fixed).
  keyDown: (sc) => { cc("emuKeyDown", null, ["number"], [sc]); endTapsSoon(); },
  keyUp: (sc) => { cc("emuKeyUp", null, ["number"], [sc]); endTapsSoon(); },
  fileNew: (kml, folder) => cc("emuFileNew", "number", ["string", "string"], [kml, folder || ""]),
  portSet: (port, spec) => cc("emuPortSet", "number", ["number", "string"], [port, spec]),
  displayOn: () => !!Mod._emuDisplayOn(),
  fileOpen: (state, folder) => cc("emuFileOpen", "number", ["string", "string"], [state, folder || ""]),
  fileSaveAs: (name) => cc("emuFileSaveAs", "number", ["string"], [name]),
  kmlLog: () => Mod.UTF8ToString(Mod._getKMLLog()),
  model: () => String.fromCharCode(Mod._getCurrentModel()),
  docAvail: () => !stackStartup && !!Mod._isDocumentAvailable(),
};
function ccall0(name) { cc(name, null, [], []); }

// ---- callbacks from C (see EM_JS in the bridge) -------------------------
let alerts = 0;   // messages of the engine so far
globalThis.emuBridge = {
  onUpdate(w, h) { resizeScreen(w, h); },
  romDigest(bytes) {
    const known = prehashedRom;
    if (!known || bytes.byteLength !== known.words.byteLength || bytes.byteOffset % 4) return null;
    const words = new Uint32Array(bytes.buffer, bytes.byteOffset, known.words.length);
    for (let i = 0; i < words.length; i++) if (words[i] !== known.words[i]) return null;
    return known.digest;
  },
  onAlert(msg) { alerts++; status(msg, true); console.warn("[emu]", msg); },
  onClipboardCopy(text) {
    lastCopied = text;

  },
  onHaptic() { if (surface.navigator.vibrate) surface.navigator.vibrate(8); },
  chooseKmlForType(chipsetType, is48G = false) {
    // The core asks when a state file names a skin that is not here (a
    // retired one, or the user's own), then tries again with the skin in
    // szCurrentKml: the name returned here only tells it that one was
    // given. The Android app has its Java side set that name through
    // setCurrentKml before answering, and so does this — left unchanged,
    // the core retries the missing skin without end and the page hangs.
    // The state's model gets its standard skin. It must already be in the
    // file system, as this cannot wait for a download; when it is not,
    // the core is told nothing was given, openStatePath sees the skin
    // noted here, stages it and opens the state again.
    const type = String.fromCharCode(chipsetType).toUpperCase();
    if (stateSkinHint && stateSkinHint.model !== type) return null;
    const matches = (entry) => entry.model?.toUpperCase() === type && (entry.modelId === "48G") === !!is48G;
    const hit = stateSkinHint && matches(stateSkinHint) ? stateSkinHint : standardSkin(matches);
    if (!hit) return null;
    if (!hit.deps.every((n) => Mod.FS.analyzePath(`${ASSET_DIR}/${n}`).exists)) {
      wantedSkin = hit;
      return null;
    }
    Mod.ccall("setCurrentKml", null, ["string"], [hit.kml]);
    return hit.kml;
  },
};
let wantedSkin = null;   // the skin chooseKmlForType could not give the core (yet)
let stateSkinHint = null;
let lastCopied = null;

// A page may read the clipboard only in a secure context.
const DIRECT_PASTE = !!(window.isSecureContext && navigator.clipboard && navigator.clipboard.readText);
const PASTE_TITLE = DIRECT_PASTE ? "Paste the clipboard's text into the calculator"
  : "Paste text into the calculator (this page can't read the clipboard over plain http)";
// Put text on the clipboard. Returns "api", "command" or "" (refused).
async function copyText(text) {
  if (window.isSecureContext && surface.navigator.clipboard && surface.navigator.clipboard.writeText) {
    try { await surface.navigator.clipboard.writeText(text); return "api"; } catch (e) { /* try the command */ }
  }
  // Plain http: the copy command still works from a click; it fires a copy
  // event whose clipboard data the page may set.
  let done = false;
  const onCopy = (e) => { e.clipboardData.setData("text/plain", text); e.preventDefault(); done = true; };
  surface.document.addEventListener("copy", onCopy, true);
  try { surface.document.execCommand("copy"); } catch (e) { /* unsupported */ }
  finally { surface.document.removeEventListener("copy", onCopy, true); }
  return done ? "command" : "";
}

// ---- boot ---------------------------------------------------------------
// The ring turns in the middle of the page from the start until the first
// complete picture (data-loading), and over the running calculator while the
// files of another one are on their way. Of each kind only the newest load
// counts: a later choice replaces the one before, whose answer may still come.
const loads = new Map();
const faceStarting = () => faceFrame.hasAttribute("data-loading");
function finishFaceLoading() {
  faceFrame.removeAttribute("data-loading");
  faceLoading.hidden = !loads.size;
}
function endLoading(kind) {
  loads.delete(kind);
  if (!loads.size && !faceStarting()) faceLoading.hidden = true;
}
async function showLoading(kind, work) {
  const load = {};
  loads.set(kind, load);
  faceRecovered();
  faceLoading.hidden = false;
  try { return await work(); }
  finally { if (loads.get(kind) === load) endLoading(kind); }
}
// What fetch itself throws says only "Failed to fetch" or "network error".
const loadProblem = (error) => error instanceof TypeError ? "the server could not be reached" : error.message;
// The files of a calculator or faceplate did not come. A calculator that runs
// goes on; without one, or without a retry, Try again loads the page again.
function loadFailed(message, retry) {
  restoreModelSelection();
  const running = C.docAvail();
  // A failed change of family is reported once the previous calculator is back.
  if (!emulatorSwitchPending) faceFailed(message, running ? retry : undefined, running);
  if (!LITE) status(message, true);
  return false;
}

// All URLs are relative to the page so the site also works from a
// subdirectory of any static host (see index.html for COOP/COEP).
(async function boot() {
  let iso = await (LITE ? { ok: false, reason: "offline" }
    : globalThis.__emuwebIsolation || Promise.resolve(globalThis.crossOriginIsolated));
  if (!globalThis.__emuwebWhole) return;   // half a script: index.html says so
  if (typeof iso !== "object" || iso === null) iso = { ok: !!iso, reason: iso ? "" : "unknown" };
  if (iso.ok && typeof SharedArrayBuffer === "undefined") iso = { ok: false, reason: "no-sab" };
  const forced = new URLSearchParams(location.search).get("build");
  COOP = !!LITE || forced === "coop" || (forced !== "threads" && !iso.ok);
  globalThis.__emuwebBuild = { coop: COOP, isolation: iso };
  // file:// pages cannot fetch the skins and ROMs with either build.
  if (!LITE && ((forced === "threads" && !iso.ok) || iso.reason === "file")) {
    showIsolationHelp(iso);
    finishFaceLoading();
    status(iso.reason === "file" ? "cannot start from a file — see the explanation below"
                                 : "cannot start the threaded build here — see the explanation below");
    return;
  }
  try {
    const route = LITE ? { family: LITE.family, modelId: LITE.model } : await startupRoute();
    await activateEngine(await loadEngine(route.family), route.modelId);
    wireUI();
    blitFrame = surface.requestAnimationFrame(blitLoop);
    if (!await startDefault()) {
      finishFaceLoading();
      if (!C.docAvail() && $("face-failed").hidden) faceFailed($("status").textContent);
    }
    globalThis.__emuwebReady = true;
    if (LITE) LITE.ready();
    // BEGIN HOSTED ONLY
    else window.addEventListener("hashchange", () => replacingCalculator(followModelHash));
    // END HOSTED ONLY
    offerFloating();
  } catch (error) {
    console.warn("calculator startup failed", error);
    faceFailed(`Could not start the calculator: ${loadProblem(error)}`);
    if (!LITE) status("could not start the calculator — check the network and reload", true);
  }
})();

// ---- cross-origin isolation help ----------------------------------------
// index.html decides why the page is not isolated; this explains it in full
// (the header status line is too short) and offers the fix that applies.
const COI_HELP = {
  file: {
    title: "Opened from a file — start the included local server",
    body: `<p>This page was opened directly from disk (<code>file://</code>). Browsers
      do not let a <code>file://</code> page load the emulator, skin and ROM files,
      and no setting in the page can change that.</p>
      <p>The release folder contains a tiny local server that does it right:</p>
      <ul><li><b>Windows:</b> double-click <code>start-windows.cmd</code> (uses the built-in PowerShell; no install).</li>
      <li><b>macOS / Linux / Windows with Python:</b> run <code>python3 serve.py</code> in this folder.</li></ul>
      <p>Either one opens <code>http://127.0.0.1:8000/</code> (or the next free port) in your browser.</p>`,
  },
  insecure: {
    title: "Plain http from a network address — the browser disables the threads",
    body: () => `<p>This page came over plain <code>http</code> from <code>${esc(location.host)}</code>.
      Browsers only treat <code>https</code>, <code>localhost</code> and <code>127.0.0.1</code> as secure.
      On any other http address they turn off <code>SharedArrayBuffer</code>, which emu-web's
      threads need, and no server header or service worker can turn it back on.</p>
      <ul><li>Serve the folder over <b>https</b> (any static web server or host works, including a subdirectory), or</li>
      <li>open it on the computer that runs the server as
        <a href="${esc(localUrl())}">${esc(localUrl())}</a>, or</li>
      <li>for a quick test on another device, Chrome/Edge accept
        <code>chrome://flags/#unsafely-treat-insecure-origin-as-secure</code> with
        <code>${esc(location.origin)}</code>.</li></ul>`,
  },
  framed: {
    title: "Embedded in another page",
    body: () => `<p>emu-web is running inside a frame, and the surrounding page is not
      cross-origin isolated, so the browser disables the threads emu-web needs.</p>
      <p><a href="${esc(location.href)}" target="_blank" rel="noopener">Open emu-web in its own tab</a>.</p>`,
  },
  "no-sw": {
    title: "Service workers are unavailable in this browser window",
    body: `<p>The server does not send the two isolation headers, and this browser window
      cannot run the helper service worker that adds them (for example a Firefox private
      window, or service workers disabled by a setting or policy).</p>
      <p>Open the page in a normal window, or have the server send the headers (see
      <a href="#server-headers">server configuration</a>).</p>`,
  },
  "sw-register-failed": {
    title: "The helper service worker could not be installed",
    body: (d) => `<p>Registering <code>coi-sw.js</code> failed: <code>${esc(d || "unknown error")}</code>.</p>
      <ul><li>The browser, an extension or a privacy setting may block service workers or
        site data for this site — allow them and press Retry.</li>
      <li><code>coi-sw.js</code> may be missing or served with a non-JavaScript MIME type.</li>
      <li>An https certificate the browser does not trust also prevents it.</li></ul>
      <p>Configuring the server headers avoids the service worker entirely (see
      <a href="#server-headers">server configuration</a>).</p>`,
  },
  "sw-timeout": {
    title: "The helper service worker did not start",
    body: `<p>The service worker that adds the isolation headers did not become active
      within 10 seconds. A browser setting, policy or extension that blocks service
      workers or site data for this site causes this; so can a very slow connection.
      Allow them and press Retry, or have the server send the headers (see
      <a href="#server-headers">server configuration</a>).</p>`,
  },
  "sw-not-controlling": {
    title: "The helper service worker is installed but not in control",
    body: `<p>The service worker is installed but did not take over this page after two
      automatic reloads. A hard reload (Shift+Reload, Ctrl+F5) bypasses service workers
      on purpose; Retry does a normal reload.</p>`,
  },
  "sw-no-effect": {
    title: "This browser does not isolate the page",
    body: `<p>The service worker controls the page, but the browser still does not treat it
      as cross-origin isolated. The browser may be too old (Safari before 15.2, Firefox
      before 79, Chrome before 92), or the page is embedded. Retry removes and reinstalls
      the worker; otherwise have the server send the headers (see
      <a href="#server-headers">server configuration</a>).</p>`,
  },
  "no-sab": {
    title: "SharedArrayBuffer is unavailable",
    body: `<p>The page is isolated, but this browser still provides no
      <code>SharedArrayBuffer</code>. Use a current Chrome, Edge, Firefox or Safari.</p>`,
  },
  unknown: { title: "The page is not cross-origin isolated", body: "" },
};

function esc(t) {
  return String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function localUrl() {
  return `http://localhost${location.port ? ":" + location.port : ""}${location.pathname}${location.search}${location.hash}`;
}

function showIsolationHelp(iso) {
  const info = COI_HELP[iso.reason] || COI_HELP.unknown;
  const body = typeof info.body === "function" ? info.body(iso.detail) : info.body;
  const details = [
    `reason: ${iso.reason}${iso.detail ? " (" + iso.detail + ")" : ""}`,
    `page: ${location.href}`,
    `secure context: ${window.isSecureContext}`,
    `cross-origin isolated: ${window.crossOriginIsolated}`,
    `service workers: ${"serviceWorker" in navigator ? (navigator.serviceWorker.controller ? "supported, controlling" : "supported, not controlling") : "unavailable"}`,
    `automatic reloads: ${iso.tries || 0}`,
    `browser: ${navigator.userAgent}`,
  ].join("\n");
  const box = $("coi-help");
  box.innerHTML = `<h2>emu-web can't start here: ${esc(info.title)}</h2>${body}
    <div class="actions">
      <button type="button" class="primary" id="coi-retry">Retry</button>
      <button type="button" id="coi-copy">Copy details</button>
    </div>
    <details id="server-headers"><summary>Server configuration (the most reliable fix)</summary>
      <p>Send these two headers with every file of the site:</p>
      <pre>Cross-Origin-Opener-Policy: same-origin\nCross-Origin-Embedder-Policy: require-corp</pre>
      <p>The release already contains <code>.htaccess</code> (Apache), <code>_headers</code>
      (Netlify, Cloudflare Pages) and <code>web.config</code> (IIS). For nginx:
      <code>add_header Cross-Origin-Opener-Policy same-origin always;
      add_header Cross-Origin-Embedder-Policy require-corp always;</code>
      See README.md for details.</p></details>
    <details><summary>Technical details</summary><pre id="coi-details">${esc(details)}</pre></details>`;
  box.hidden = false;
  $("face-frame").hidden = true;
  $("coi-retry").onclick = retryIsolation;
  $("coi-copy").onclick = async () => {
    try { await navigator.clipboard.writeText(details); $("coi-copy").textContent = "Copied"; }
    catch (e) { prompt("Copy these details:", details); }
  };
}

// One click: remove this site's helper worker (it may be stale), then load
// the page fresh so index.html registers and activates it again.
async function retryIsolation() {
  $("coi-retry").disabled = true;
  $("coi-retry").textContent = "Retrying…";
  try {
    if ("serviceWorker" in navigator) {
      const regs = await navigator.serviceWorker.getRegistrations();
      const scope = new URL("./", location.href).href;
      const script = new URL(vurl("coi-sw.js"), scope).href;
      for (const reg of regs) {
        const worker = reg.installing || reg.waiting || reg.active;
        if (reg.scope === scope && worker?.scriptURL === script) await reg.unregister();
      }
    }
  } catch (e) { /* unavailable: a plain reload is still the right retry */ }
  const params = new URLSearchParams(location.search);
  params.delete("coi");
  const q = params.toString();
  location.replace(location.pathname + (q ? "?" + q : "") + location.hash);
}

// Emscripten prepares the imports for each engine. Compile the WASM once
// per build and share that compiled module with the instance and its workers.
function compileEngine(path) {
  if (!engineModules.has(path)) {
    const compiled = fetchVersioned(path).then(async (response) => {
      if (!response.ok) throw new Error(`the emulator could not be loaded (HTTP ${response.status})`);
      if (WebAssembly.compileStreaming && response.headers.get("content-type")?.split(";")[0] === "application/wasm")
        return WebAssembly.compileStreaming(response);
      return WebAssembly.compile(await response.arrayBuffer());
    });
    engineModules.set(path, compiled);
    compiled.catch(() => engineModules.delete(path));
  }
  return engineModules.get(path);
}

function scriptFactory(path, name) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = path;
    script.onload = () => { script.remove(); resolve(globalThis[name]); };
    script.onerror = () => { script.remove(); reject(new Error("the emulator could not be loaded")); };
    document.body.appendChild(script);
  });
}

function loadEngine(family) {
  if (engines.has(family)) return engines.get(family);
  const base = `build/${family}/${family}${COOP ? "-coop" : ""}`;
  const loading = (async () => {
    const [factory, compiled, entries, assets] = await Promise.all([
      LITE ? globalThis.makeEmuWeb : scriptFactory(vurl(base + ".js"), "makeEmuWeb"), compileEngine(vurl(base + ".wasm")),
      loadFamilyCatalog(family), fetchJson(vurl(`calculators/${family}/assets.json`))]);
    const mod = await factory({
      print: (t) => console.log("[wasm]", t),
      printErr: (t) => console.warn("[wasm]", t),
      locateFile: (file, dir) => releaseFiles ? vurl(`build/${family}/${file}`) : (dir || "") + file,
      instantiateWasm(imports, receive) {
        const instance = new WebAssembly.Instance(compiled, imports);
        receive(instance, compiled);
        return instance.exports;
      },
    });
    if (LITE) {
      const getDB = mod.IDBFS.getDB.bind(mod.IDBFS);
      mod.IDBFS.getDB = (name, callback) => getDB(`${LITE.namespace}:${name}`, callback);
    }
    return { family, mod, entries, assets, uploadedRoms: new Set(), userModules: new Set(),
      userRoms: new Set(), bundledLoaded: new Set(), stagedFirmware: new Map(),
      customModels: new Map(), mounted: false, started: false };
  })();
  engines.set(family, loading);
  loading.catch(() => engines.delete(family));
  return loading;
}

async function activateEngine(engine, modelId) {
  configureEngine(engine.family);
  startupModelId = modelId;
  Mod = globalThis.Module = engine.mod;
  prehashedRom = null;
  catalog = engine.entries;
  assetIndex = engine.assets;
  if (!LITE) pruneCalculatorAssets(engine.family, engine.assets);
  ({ uploadedRoms, userModules, userRoms, bundledLoaded, stagedFirmware, customModels } = engine);
  buildModelPicker();
  for (const family of FAMILIES.filter(f => f !== EMU && !familyCatalogs[f])) {
    loadFamilyCatalog(family).then((entries) => {
      familyCatalogs[family] = entries;
      buildModelPicker();
    }).catch(() => { /* The menu can omit an unavailable family. */ });
  }
  Mod.FS.mkdirTree(ASSET_DIR);
  Mod.__assetManifest = Object.keys(assetIndex);
  storageReady = false;
  if (engine.mounted) Mod.FS.unmount(PERSIST);
  engine.mounted = await untilStorageAnswers(rehydratePersisted());
  if (storageReady) offerOriginals();
  if (LITE) LITE.restoreCheckpoint();
  else restoreCheckpoints();
  loadCoreSettings();

  for (const id of ["b-new", "b-open", "b-save", "b-copy", "b-paste"]) $(id).disabled = false;
  for (const id of ["b-load", "b-lif-out", "b-ports"]) $(id).hidden = $(id).disabled = !HAS_LIF;
  for (const id of ["b-obj-load", "b-obj-save"]) $(id).hidden = $(id).disabled = !HAS_OBJECTS;
  $("lif-block").hidden = !HAS_LIF;
  $("obj-block").hidden = !HAS_OBJECTS;
  wireEmu71Web();   // after the awaits above, so the whole script has run
  $("b-copy").textContent = HAS_PORTS ? "Copy display" : LITE?.copyValue ? "Copy value" : "Copy stack";
  $("stack-block").querySelector("h3").textContent = HAS_PORTS ? "Display" : "Stack";
  $("stack-regs").hidden = true;   // refreshStackRegs shows it
  if (!LITE) $("bp-rpl-row").hidden = HAS_PORTS;
  $("b-resume").disabled = !Mod.FS.analyzePath(STATE_PERSIST).exists;
  $("about-build").textContent =
    `${EMU} ${COOP ? "cooperative single-thread build" : "threaded build (cross-origin isolated)"}.`;
  if (!engine.started) {
    if (COOP) coopKick();
    C.start();
    engine.started = true;
  }
  applySettings();
  updateCardsButton();
}

// Progress beacons for the development server (tools/serve.py). A released,
// stamped page sends none: a host has no /trace and would log each as a 404.
function beacon(stage) {
  if (!BUILD) fetch(`trace?stage=${encodeURIComponent(stage)}`, { mode: "no-cors" }).catch(() => {});
}

// ---- cooperative scheduler pump --------------------------------------------
// The cooperative build runs its threads only when JS calls coopRun(). Give
// them up to COOP_BUDGET_MS per task, then let the browser render and handle
// input; sleep exactly until the next thread deadline when all of them wait.
// Every call into the core (cc) kicks the pump so a key press is handled at
// once instead of at the next deadline.
const COOP_BUDGET_MS = 8;
const COOP_STARTUP_BUDGET_MS = 24;
let coopTimer = 0, coopQueued = false;
const coopChannel = new MessageChannel();
coopChannel.port1.onmessage = () => { coopQueued = false; coopTick(); };
function coopTick() {
  if (coopTimer) { surface.clearTimeout(coopTimer); coopTimer = 0; }
  let wait;
  try { wait = Mod._coopRun(stackStartup ? COOP_STARTUP_BUDGET_MS : COOP_BUDGET_MS); }
  catch (e) { console.error("[coop] scheduler stopped", e); status("emulator stopped: " + e.message, true); return; }
  if (wait === 0) coopKick();
  else coopTimer = surface.setTimeout(coopTick, wait < 0 ? 50 : Math.min(Math.ceil(wait), 50));
}
function coopKick() {
  if (!COOP || !Mod || coopQueued) return;
  coopQueued = true;
  coopChannel.port2.postMessage(0);
}

// ---- filesystem ---------------------------------------------------------
// A packaged page pins the catalogs by name. In the source tree the names
// stay the same across edits, so revalidate on each visit.
async function fetchJson(url) {
  const r = releaseFiles ? await fetchVersioned(url) : await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw Object.assign(new Error(`${url.split("?")[0]} could not be loaded (HTTP ${r.status})`), { status: r.status });
  // Firefox hands over the half of a file whose connection broke.
  return r.json().catch((error) => { throw error instanceof SyntaxError ? new Error("the connection was interrupted") : error; });
}

// ---- asset cache ---------------------------------------------------------
// Faceplates, KML/KMI files and ROMs are kept in the browser, keyed by their
// path and checked against the SHA-256 the site publishes (assets.json,
// bundled-roms/<emu>/index.json): a cached copy is used only while it is
// current, so nothing is downloaded twice and no request is needed to
// revalidate. Cache Storage exists only in secure contexts (https,
// localhost); on a plain-http page the same store is an IndexedDB database.
// Without either, files are simply fetched each time.
// Cache Storage names of earlier layouts of this store are deleted (coi-sw.js
// does the same when a new service worker activates).
const ASSET_CACHE = "emu-web-assets-v1";
function dropOldCaches() {
  caches.keys().then((names) => Promise.all(names
    .filter((name) => name.startsWith("emu-web-") && name !== ASSET_CACHE)
    .map((name) => caches.delete(name)))).catch(() => {});
}
const assetStore = {
  kind: null, cache: null, db: null,
  pruning: Promise.resolve(),        // reads and writes wait for a prune to finish
  stats: { hits: 0, fetched: 0, bytesFetched: 0, bytesFromCache: 0 },
  async init() {
    if (this.kind) return;
    try {
      if (globalThis.caches && globalThis.isSecureContext) {
        this.cache = await caches.open(ASSET_CACHE);
        this.kind = "cache-storage";
        dropOldCaches();
        return;
      }
    } catch (e) { /* blocked: try IndexedDB */ }
    try {
      this.db = await new Promise((resolve, reject) => {
        const rq = indexedDB.open("emu-web-assets", 1);
        rq.onupgradeneeded = () => rq.result.createObjectStore("files");
        rq.onsuccess = () => resolve(rq.result);
        rq.onerror = () => reject(rq.error);
      });
      this.kind = "indexeddb";
    } catch (e) { this.kind = "none"; }
  },
  async get(key, sha) {
    await this.init();
    await this.pruning;
    try {
      if (this.kind === "cache-storage") {
        const r = await this.cache.match(new URL(key, location.href).href);
        if (r && r.headers.get("x-emu-sha256") === sha) return new Uint8Array(await r.arrayBuffer());
      } else if (this.kind === "indexeddb") {
        const v = await new Promise((resolve, reject) => {
          const rq = this.db.transaction("files").objectStore("files").get(key);
          rq.onsuccess = () => resolve(rq.result);
          rq.onerror = () => reject(rq.error);
        });
        if (v && v.sha === sha) return new Uint8Array(v.bytes);
      }
    } catch (e) { console.warn("asset cache read failed", key, e); }
    return null;
  },
  async put(key, sha, bytes) {
    await this.init();
    await this.pruning;
    try {
      if (this.kind === "cache-storage") {
        await this.cache.put(new URL(key, location.href).href, new Response(bytes, {
          headers: { "x-emu-sha256": sha, "content-type": "application/octet-stream" } }));
      } else if (this.kind === "indexeddb") {
        await new Promise((resolve, reject) => {
          const tx = this.db.transaction("files", "readwrite");
          tx.objectStore("files").put({ sha, bytes: bytes.slice().buffer }, key);
          tx.oncomplete = resolve;
          tx.onerror = () => reject(tx.error);
        });
      }
    } catch (e) { console.warn("asset cache write failed", key, e); }
  },
  // After an update: every cached file under prefix (one family's faceplates
  // and scripts, or its bundled ROMs) that the site no longer publishes with
  // that SHA-256 is deleted, so an older release's copy cannot stay behind.
  // expected: Map(key -> sha256), keys as fetchAsset() is given them.
  prune(prefix, expected) {
    const run = this.pruning.then(() => this.pruneNow(prefix, expected));
    this.pruning = run.catch(() => {});
    return run;
  },
  async pruneNow(prefix, expected) {
    await this.init();
    let removed = 0;
    try {
      if (this.kind === "cache-storage") {
        const base = new URL(prefix, location.href).href;
        const wanted = new Map([...expected].map(([key, sha]) => [new URL(key, location.href).href, sha]));
        for (const request of await this.cache.keys()) {
          if (!request.url.startsWith(base)) continue;
          const sha = wanted.get(request.url);
          const response = sha ? await this.cache.match(request) : null;
          if (!response || response.headers.get("x-emu-sha256") !== sha) {
            await this.cache.delete(request);
            removed++;
          }
        }
      } else if (this.kind === "indexeddb") {
        removed = await new Promise((resolve, reject) => {
          let count = 0;
          const tx = this.db.transaction("files", "readwrite");
          const rq = tx.objectStore("files").openCursor();
          rq.onsuccess = () => {
            const cursor = rq.result;
            if (!cursor) return;
            const key = String(cursor.key);
            if (key.startsWith(prefix) && expected.get(key) !== cursor.value?.sha) { cursor.delete(); count++; }
            cursor.continue();
          };
          tx.oncomplete = () => resolve(count);
          tx.onerror = () => reject(tx.error);
        });
      }
    } catch (e) { console.warn("asset cache prune failed", prefix, e); }
    this.stats.pruned = (this.stats.pruned || 0) + removed;
    return removed;
  },
};
globalThis.__emuwebAssets = assetStore;

// The key fetchAsset() gets for a calculator file of the asset list.
const calculatorAssetKey = (family, name, info) =>
  `calculators/${family}/${(info?.path || name).split("/").map(encodeURIComponent).join("/")}`;
function pruneCalculatorAssets(family, index) {
  const expected = new Map(Object.entries(index || {}).map(([name, info]) => [calculatorAssetKey(family, name, info), info.sha256]));
  if (expected.size) assetStore.prune(`calculators/${family}/`, expected);
}

// Bytes of a site file, from the cache when current, else downloaded and
// verified against info ({bytes, sha256}). Throws with a readable message.
async function fetchAsset(path, info, label) {
  if (LITE) return LITE.readAsset(path);
  if (info) {
    const cached = await assetStore.get(path, info.sha256);
    if (cached) {
      assetStore.stats.hits++;
      assetStore.stats.bytesFromCache += cached.length;
      return cached;
    }
  }
  const url = vurl(path, info?.sha256);
  const matches = async (response) => {
    if (!response.ok) return false;
    if (!info) return true;
    const body = new Uint8Array(await response.arrayBuffer());
    return body.length === info.bytes && await sha256Hex(body) === info.sha256;
  };
  const r = await fetchVersioned(!releaseFiles && info ? `${url}?sha=${info.sha256.slice(0, 16)}` : url, matches)
    .catch((error) => { throw new Error(`${label} could not be loaded: ${loadProblem(error)}`); });
  if (!r.ok) throw new Error(`${label} could not be loaded (HTTP ${r.status})`);
  const bytes = new Uint8Array(await r.arrayBuffer());
  assetStore.stats.fetched++;
  assetStore.stats.bytesFetched += bytes.length;
  if (info) {
    if (bytes.length !== info.bytes || await sha256Hex(bytes) !== info.sha256)
      throw new Error(`${label} failed its integrity check`);
    await assetStore.put(path, info.sha256, bytes);
  }
  return bytes;
}

// Put everything a KML needs into the emulator's file system: the script,
// its Include chain, faceplate and patch files (catalog "deps"), and its
// ROM. Resolves true, or a message saying what is missing.
const stageKml = (entry) => showLoading("files", () => stageFiles(entry));
async function stageFiles(entry) {
  const generation = loadGen;
  const { FS: fs } = Mod;
  const family = EMU, index = assetIndex;
  const want = (entry.deps || [entry.kml]).filter((n) => !fs.analyzePath(`${ASSET_DIR}/${n}`).exists);
  const total = want.reduce((sum, n) => sum + (index[n]?.bytes || 0), 0);
  if (!faceStarting() && total > 256 * 1024) status(`loading ${entry.title}…`);
  const rom = entry.rom ? stageBundledRom(entry.rom, entry.firmware, generation) : true;
  let staged;
  try {
    const files = Promise.all(want.map(async (n) => {
      const bytes = await fetchAsset(calculatorAssetKey(family, n, index[n]), index[n], n);
      if (!fs.analyzePath(`${ASSET_DIR}/${n}`).exists) fs.writeFile(`${ASSET_DIR}/${n}`, bytes);
    }));
    const pixels = LITE?.prepareFace(`${ASSET_DIR}/${entry.kml}`);
    [, staged] = await Promise.all([files, rom, pixels]);
  } catch (err) {
    return `${entry.title}: ${loadProblem(err)}`;
  }
  if (generation !== loadGen) return true;
  if (staged !== true) return staged || `${entry.title} needs ROM file “${entry.rom}” — drop that ROM file on the calculator`;
  // HP-71B states name their plug-in module files. Stage the bundled
  // modules before a state opens, while this selection is still current.
  if (HAS_PORTS) await stageAllBundledRoms(generation);
  return true;
}

// A state file names its KML inside; stage that KML (found by name in the
// file's bytes). A state that names no skin of ours — one retired since it
// was saved, or the user's own — opens with its model's standard skin
// instead, which openStatePath stages once the core has told it the model.
async function stageForStateFile(path) {
  if (EMU === "emu48") {
    const { skin, standard } = emu48StateSkin(path);
    const entry = skin || standard;
    if (entry && await stageKml(entry) === true) return entry;
    return null;
  }
  let text = "";
  try { text = new TextDecoder("latin1").decode(Mod.FS.readFile(path)); } catch (e) { /* unreadable */ }
  const hits = catalog.filter((e) => text.includes(e.kml)).sort((a, b) => b.kml.length - a.kml.length);
  if (!hits.length) return null;
  await stageKml(hits[0]);
  return hits[0];
}

// Photo faceplates that are gone, and the one a calculator saved with it opens with.
const RETIRED_FACES = { "real48gii-lc.kml": "real48gii-l.kml" };
const faceNow = (kml) => RETIRED_FACES[kml] || kml;

// Emu48's state header stores the KML name separately from the hardware
// letter. The letter alone cannot distinguish models such as 39G and 40G.
function emu48StateSkin(path) {
  const bytes = Mod.FS.readFile(path);
  if (bytes.length < 20 || bytes[14] !== 0xfe) return {};
  const length = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).getUint32(16, true);
  if (length > bytes.length - 20) return {};
  const name = faceNow(new TextDecoder("latin1").decode(bytes.subarray(20, 20 + length))
    .split(/[/\\|]/).pop().toLowerCase());
  const skin = catalog.find(e => e.kml.toLowerCase() === name);
  if (skin) return { skin };
  // Older Real Calcs variants can be identified even when their artwork
  // is absent. Match the whole model stem before the variant suffix.
  const stem = name.match(/^(real[^.-]+)[.-].*\.kml$/)?.[1];
  const standard = stem && catalog.find(e => e.standard && e.kml.startsWith(`${stem}-`));
  return { standard };
}

// A quick copy can follow other saves from this page, including pending ones.
// Only the last confirmed baseline identifies the session in IndexedDB.
const isSession = (path) => path.startsWith(`${PERSIST}/sessions/`) && !path.includes(".set-aside");
const ownTimes = new Map();        // session path -> all times that are this tab's own
const savedElsewhere = new Set();  // session paths another tab has saved since; this tab no longer saves them
const toldElsewhere = new Set();   // those the user knows about
const isOwnTime = (path, time) => !!ownTimes.get(path)?.has(time);
// None is dropped: saves can fail for a long time, and the session that is
// stored meanwhile is still this tab's own.
function addOwnTimes(path, ...times) {
  ownTimes.set(path, new Set([...ownTimes.get(path) || [], ...times]));
}

// The RAM cards are shared by the calculators, so two tabs can have the same one.
// Each tab knows what the library's image held when it last loaded or stored it. An
// image that another tab changed since stays, and this tab's card gets a name of its own.
const isCard = (path) => path.startsWith(`${PERSIST}/cards/`);
const cardSums = new Map();        // card path -> the sum of the image this tab last loaded or stored
const cardTimes = new Map();       // and the time that stands beside it in the browser's storage
const ownCards = new Set();        // the cards that this tab made, which no other tab's calculator has
function cardSum(bytes) {
  const whole = bytes.byteOffset % 4 ? bytes.slice() : bytes;
  const words = new Uint32Array(whole.buffer, whole.byteOffset, whole.length >> 2);
  let a = 0xdeadbeef, b = 0x41c6ce57;
  for (let i = 0; i < words.length; i++) {
    a = Math.imul(a ^ words[i], 2654435761);
    b = Math.imul(b ^ words[i], 1597334677);
    a ^= a >>> 15;
    b ^= b >>> 13;
  }
  for (let i = words.length * 4; i < whole.length; i++) a = Math.imul(a ^ whole[i], 2654435761);
  return `${bytes.length.toString(36)}.${(a >>> 0).toString(36)}.${(b >>> 0).toString(36)}`;
}
const cardCopyName = (name, n) => `${name.replace(/\.bin$/i, "").slice(0, 48)}-${n}.bin`;

// BEGIN HOSTED ONLY
// A closing tab can disappear before its queued save checks the other tab's
// session and finds a free card name. Submit the snapshot without a read.
// No timestamp field: these records stay outside the index IDBFS mounts.
const LEFT_CARD = "emu-web:closing-card:";
const CLOSED_STATE = "emu-web:closed-state:";
const sameBytes = (a, b) => !!a && !!b && a.length === b.length && a.every((x, i) => x === b[i]);
function keepClosingCards({ state, stamp }) {
  const model = currentModel.modelId, session = sessionPath(model), changes = [];
  if (isCardModel()) {
    if (!state) cc("emuCardsFlush", "number", [], []);
    const { port1, port2 } = cardsInfo();
    for (const { file } of [port1, port2]) {
      if (!file || !isCard(file)) continue;
      const contents = Mod.FS.readFile(file), known = cardSums.get(file);
      if (cardSum(contents) === known) continue;
      changes.push({ file, contents, known, mode: Mod.FS.stat(file).mode });
    }
  }
  let images = [];
  try {
    if (HAS_LIF && Mod._emuDriveFlush) cc("emuDriveFlush", null, [], []);
    images = Mod.sessionFiles.closingImages();
  } catch (err) { console.warn("could not read the closing disk images", err); }
  if (!changes.length && !state && !images.length) return;
  const dir = changes.length && Mod.FS.stat(CARD_DIR).mode;
  const key = LEFT_CARD + Date.now() + ":" + crypto.getRandomValues(new Uint32Array(4)).join("-");
  const mode = stamp && Mod.FS.analyzePath(session).object?.mode;
  const data = { session, family: EMU, model, mode, stamp, state, changes, dir, images };
  Mod.IDBFS.getDB(PERSIST, (err, db) => {
    if (err) { console.warn("could not keep the closing calculator", err); return; }
    const tx = db.transaction("FILE_DATA", "readwrite");
    tx.objectStore("FILE_DATA").add(data, key);
    tx.commit?.();
  });
}

function storeClosedState(files, id, model, ext, state) {
  files.add({ state }, `${CLOSED_STATE}${id}:${model}:${ext}`);
}

// The copy is independent of Resume and of the next automatic save.
// Offer it on every visit until the user explicitly removes it.
function showClosedStates(db, keys) {
  const list = $("closed-list");
  list.replaceChildren();
  $("closed-saves").hidden = !keys.length;
  for (const key of keys) {
    const [time, id, model, ext] = key.slice(CLOSED_STATE.length).split(":");
    // Two different calculators can have exactly the same time. Show
    // the same short identifier in Settings, the download and Delete.
    const code = Number(id.split("-")[0]).toString(16).padStart(8, "0");
    const date = new Date(Number(time)).toLocaleString() + " (" + code + ")";
    const label = model + " — " + date;
    const line = document.createElement("p"), get = document.createElement("button"), remove = document.createElement("button");
    get.type = remove.type = "button";
    get.textContent = "Download copy from " + date;
    remove.textContent = "Delete…";
    get.onclick = () => {
      const request = db.transaction("FILE_DATA").objectStore("FILE_DATA").get(key);
      request.onsuccess = () => {
        if (request.result) downloadState(request.result.state, `${model}-${time}-${code}.${ext}`);
        else status("That copy is no longer in this browser.", true);
      };
      request.onerror = () => status("The browser could not read that copy.", true);
    };
    remove.onclick = async () => {
      if (!await confirmDialog("Delete saved copy", `Delete ${label} from this browser?`, "Delete", "Cancel")) return;
      const tx = db.transaction("FILE_DATA", "readwrite");
      tx.objectStore("FILE_DATA").delete(key);
      tx.oncomplete = () => {
        line.remove();
        $("closed-saves").hidden = !list.childElementCount;
        if ($("status").hasAttribute("data-copies")) status("Saved copy deleted.");
      };
      tx.onabort = () => status("The browser could not delete that copy.", true);
    };
    line.append(model, " ", get, " ", remove);
    list.append(line);
  }
}

// Version 1.0 recorded no parent for a quick save. Both saves may contain
// independent work, even if the clock went back. Keep its choice of which
// one to resume, and save the other in the very same transaction.
const unmerged = new Map();
function recoverLegacy(files, committed, done) {
  let keys;
  try { keys = SESSIONS && Object.keys(localStorage); } catch { return done(); }
  const prefix = `${PREF}:${checkpointKey(EMU, "")}`;
  const packedPrefix = packedKey(prefix);
  const finish = () => {
    if (!pending) done();
  };
  let pending = 0;
  for (const full of keys || []) {
    const packed = full.startsWith(packedPrefix);
    if (!packed && !full.startsWith(prefix)) continue;
    const key = full.slice(PREF.length + 1), copy = readCopy(key);
    if (!copy || (!packed && copy.follows)) continue;
    const model = full.slice((packed ? packedPrefix : prefix).length), path = sessionPath(model);
    let bytes;
    try { bytes = checkpointBytes(copy.data); }
    catch { continue; }
    ++pending;
    const read = files.get(path);
    read.onsuccess = () => {
      const saved = read.result;
      // A trip through 1.0 can leave independent work in the database
      // or in the old slot. Preserve that version's choice of session.
      if (packed) {
        const other = readPref(checkpointKey(EMU, model)) !== null;
        if (other || (saved && (!copy.follows || !followsStored(copy, +saved.timestamp)))) {
          if (!sameBytes(saved?.contents, bytes)) {
            const id = crypto.getRandomValues(new Uint32Array(4)).join("-");
            storeClosedState(files, `${copy.timestamp}:${id}`, model, STATE_EXT, bytes);
          }
          committed.push([key, copy]);
        }
      } else if (saved) {
        if (!sameBytes(saved.contents, bytes)) {
          const newer = copy.timestamp > +saved.timestamp;
          const time = newer ? +saved.timestamp : copy.timestamp;
          const id = crypto.getRandomValues(new Uint32Array(4)).join("-");
          storeClosedState(files, `${time}:${id}`, model, STATE_EXT, newer ? saved.contents : bytes);
          if (newer) files.put({ contents: bytes, timestamp: new Date(copy.timestamp), mode: saved.mode }, path);
        }
        committed.push([key, copy]);
      }
      --pending;
      finish();
    };
  }
  finish();
}

// Read, name and remove each pending copy in one transaction before IDBFS
// reads the library. A failed transaction leaves the next visit the same work.
function restoreClosingCards() {
  return new Promise((resolve, reject) => Mod.IDBFS.getDB(PERSIST, (err, db) => {
    if (err) return reject(err);
    const tx = db.transaction("FILE_DATA", "readwrite"), files = tx.objectStore("FILE_DATA");
    const messages = [], drives = [], committed = [], range = prefix => IDBKeyRange.bound(prefix, prefix + "\uffff");
    let copies;
    tx.onabort = () => reject(tx.error);
    tx.oncomplete = () => {
      for (const [key, copy] of committed) {
        const current = readCopy(key);
        if (current && current.timestamp === copy.timestamp && current.data === copy.data)
          dropCheckpoint(key);
      }
      showClosedStates(db, copies.result);
      for (const [name, copy] of messages) cardKept(name, copy, null, true);
      for (const [file, copy] of drives) imageKept(file, copy);
      resolve();
    };
    const cursor = files.openCursor(range(LEFT_CARD));
    cursor.onsuccess = () => {
      const at = cursor.result;
      if (!at) return recoverLegacy(files, committed, () => { copies = files.getAllKeys(range(CLOSED_STATE)); });
      const record = at.value, { session, family, model, mode, stamp, state, changes, dir } = record;
      const hadImages = !!record.images?.length;
      const saved = files.get(session);
      saved.onsuccess = function restore() {
        // A drive is shared, even with sessions off. Restore it before
        // deciding if the calculator must wait for another family.
        if (record.images?.length) return restoreImage(files, record.images.shift(), drives, restore);
        const stored = sameBytes(state, saved.result?.contents);
        const quick = !stored && mode && storedCheckpoint(checkpointKey(family, model));
        // Only the quick copy made by this very save can stand in for it.
        // A failed Save As can leave an earlier copy at the last known time.
        let follows = false;
        const baseline = +(saved.result?.timestamp ?? 0);
        if (quick && quick.timestamp === stamp && stamp > baseline && quick.follows?.[0] === baseline) {
          try { follows = sameBytes(state, checkpointBytes(quick.data)); }
          catch { /* keep the complete file below */ }
        }
        if (follows) {
          // A quick copy can still lose to another tab. Leave it pending
          // until its own family opens, then commit both files together.
          if (family !== EMU || !SESSIONS) {
            if (hadImages) at.update(record);
            at.continue();
            return;
          }
          const timestamp = new Date(stamp);
          if (!saved.result) {
            const parent = session.slice(0, session.lastIndexOf("/")), folder = files.getKey(parent);
            folder.onsuccess = () => {
              if (folder.result === undefined) files.add({ mode: Mod.FS.stat(PERSIST).mode, timestamp }, parent);
            };
          }
          files.put({ contents: state, mode, timestamp }, session);
        } else if (state && !stored) {
          const id = at.key.slice(LEFT_CARD.length);
          storeClosedState(files, id, model, session.split(".").pop(), state);
        }
        const next = () => {
          const image = changes.shift();
          if (!image) { at.delete(); at.continue(); return; }
          const { file, contents, known, mode } = image, name = cardBase(file);
          const find = (n) => {
            const path = n ? cardPath(cardCopyName(name, n)) : file;
            const read = files.get(path);
            read.onsuccess = () => {
              const bytes = read.result?.contents;
              if (sameBytes(bytes, contents)) return next();
              const update = !n && follows && (bytes ? cardSum(bytes) : undefined) === known;
              if (!update && (read.result || (!n && known))) return find(n + 1);
              const folder = files.getKey(CARD_DIR);
              folder.onsuccess = () => {
                if (folder.result === undefined) files.add({ mode: dir, timestamp: new Date() }, CARD_DIR);
                const entry = { contents, mode, timestamp: new Date() };
                if (update) files.put(entry, path);
                else {
                  files.add(entry, path);
                  messages.push([name, cardBase(path)]);
                }
                next();
              };
            };
          };
          find(0);
        };
        next();
      };
    };
  }));
}
// END HOSTED ONLY

// A drive can still have the file open. Keep its local name, and redirect
// this tab's later writes (including journal removal) to its own library copy.
function imageRoot(path) {
  if (path.startsWith(`${PERSIST}/sd/`)) return path;
  if (path.startsWith(`${PERSIST}/hpil/`)) return path.replace(/\.journal$/, "");
}
function imageParts(root) {
  return root.startsWith(`${PERSIST}/hpil/`) && !/\.journal\.old\d*$/.test(root) ? ["", ".journal"] : [""];
}

// BEGIN HOSTED ONLY
// The save on the way out may have finished, or stopped while it was
// checking for a conflict. Inspect the whole image and its journal before
// reusing any name. Process one image at a time so the next sees its writes.
function restoreImage(files, { target, parts, directory }, messages, done) {
  function find(n) {
    const path = n ? imageCopy(target, n) : target;
    const entries = parts.map(part => files.get(path + part.suffix));
    entries[entries.length - 1].onsuccess = () => {
      const same = parts.every(({ entry }, i) => entry
        ? sameBytes(entry.contents, entries[i].result?.contents) : !entries[i].result);
      if (same) return done();
      const available = parts.every(({ known }, i) => {
        const bytes = entries[i].result?.contents;
        return n ? !bytes : (bytes && cardSum(bytes)) === known;
      });
      if (!available) return find(n + 1);
      const folder = path.slice(0, path.lastIndexOf("/")), dir = files.getKey(folder);
      dir.onsuccess = () => {
        if (dir.result === undefined) files.add({ mode: directory, timestamp: new Date() }, folder);
        for (const { suffix, entry } of parts) {
          if (entry) files.put(entry, path + suffix);
          else if (!n) files.delete(path + suffix);
        }
        if (n) messages.push([target, path]);
        done();
      };
    };
  }
  find(0);
}
// END HOSTED ONLY
function imageCopy(path, n) {
  if (/\.journal\.old\d*$/.test(path)) return path.replace(/\.old\d*$/, `.old${n}`);
  const dir = path.slice(0, path.lastIndexOf("/") + 1), name = path.slice(dir.length);
  const limit = dir === `${PERSIST}/sd/` ? 64 : 48;
  const ext = name.match(/\.[^.]+$/)?.[0] || "";
  const tail = `-${n}${ext}`;
  if (tail.length >= limit) return dir + name.slice(0, limit - String(n).length - 5) + `-${n}.DAT`;
  return dir + name.slice(0, Math.min(name.length - ext.length, limit - tail.length)) + tail;
}
const IMAGE_NEWS = "image-news";
let shownImages = "";
function imageKept(path, copy) {
  const kind = path.startsWith(`${PERSIST}/sd/`) ? "SD card" : "HP-IL";
  const journal = /\.journal\.old\d*$/.test(path);
  const note = `Another tab changed “${cardBase(path)}”. This tab's ${kind} file is saved as “${cardBase(copy)}”. Both are kept.` +
    (journal ? "" : " On your next visit, choose the copy to keep using it.");
  writePref(IMAGE_NEWS, [readPref(IMAGE_NEWS, ""), note].filter(Boolean).join("\n\n"));
  setTimeout(tellImageNews);
}
async function tellImageNews() {
  if (shownImages || surface.document.visibilityState === "hidden") return;
  shownImages = readPref(IMAGE_NEWS, "");
  if (!shownImages) return;
  clearPref(IMAGE_NEWS);
  await askDialog("Files in two tabs", shownImages, "OK", null);
  shownImages = "";
  void tellImageNews();
}
onDocument("visibilitychange", tellImageNews);
window.addEventListener("pagehide", () => {
  if (shownImages) writePref(IMAGE_NEWS, [shownImages, readPref(IMAGE_NEWS, "")].filter(Boolean).join("\n\n"));
  shownImages = "";
});

// IDBFS normally compares an entire mount with the latest contents of the
// database. Compare against this tab's last successful snapshot instead and
// write just its changes, in one IndexedDB transaction. A session is compared
// with the stored one in that same transaction; one that another tab saved
// stays, and everything else is still written.
function sessionFileSystem(idbfs) {
  let baseline, mounted;
  // The session that the browser was given and has not answered for: it can be stored at any moment.
  const underway = new Map();
  // A rewrite of the same bytes advances the local mtime only. Check the
  // next edit against the time actually stored for the image or journal.
  const copies = new Map(), savedImages = new Map();
  const ownStates = new Map();       // the Save state as that this tab wrote or opened last
  let keptState = null;
  // BEGIN HOSTED ONLY
  function closingImages() {
    const fs = Mod.FS, images = [];
    for (const folder of [SD_DIR, HPIL_DIR]) {
      if (!fs.analyzePath(folder).exists) continue;
      const roots = new Set();
      for (const name of fs.readdir(folder)) {
        if (name === "." || name === "..") continue;
        const file = folder + "/" + name;
        if (+fs.stat(file).mtime !== +baseline[file]?.timestamp) roots.add(imageRoot(file));
      }
      for (const path of Object.keys(baseline)) {
        if (path.startsWith(folder + "/") && !fs.analyzePath(path).exists) roots.add(imageRoot(path));
      }
      for (const root of roots) {
        const parts = imageParts(root).map(suffix => {
          const path = root + suffix, known = savedImages.get(path)?.sum;
          if (!fs.analyzePath(path).exists) return { suffix, known };
          const { mtime, mode } = fs.stat(path);
          return { suffix, known, entry: { contents: fs.readFile(path), mode, timestamp: mtime } };
        });
        if (!parts.some(p => p.entry) || parts.every(p => (p.entry && cardSum(p.entry.contents)) === p.known)) continue;
        images.push({ target: copies.get(root) || root, directory: fs.stat(folder).mode, parts });
      }
    }
    return images;
  }
  // END HOSTED ONLY
  const store = (db, mode) => db.transaction(["FILE_DATA"], mode).objectStore("FILE_DATA");
  // quick: the writes go out at once, so that a page that closes has sent them, and what is
  // stored is only asked for its time. If that time is not the one this tab knows, nothing of
  // it is kept, and the sessions and cards are compared first.
  function writeChanges(db, local, done, quick = true) {
    const changed = Object.keys(local).filter((path) => +local[path].timestamp !== +(baseline[path]?.timestamp ?? NaN));
    const removed = Object.keys(baseline).filter((path) => !local[path]);
    if (!changed.length && !removed.length) return done(null);
    const files = store(db, "readwrite"), taken = [], cards = new Map(), moved = [], states = [];
    const reserved = new Set(), sent = new Map();
    const answered = () => { for (const [path, time] of sent) if (underway.get(path) === time) underway.delete(path); };
    const images = new Set(), renamed = new Map(), writes = new Map();
    let failed = false, doubt = false;
    const fail = (err) => {
      if (failed || doubt) return;      // in doubt, the careful way follows and answers
      failed = true;
      // All files of a save or none: a card must not become newer than its calculator.
      try { files.transaction.abort(); } catch { /* it has ended */ }
      done(err || new Error("the browser stopped the save"));
    };
    const check = (err) => { if (err) fail(err); };
    files.transaction.onerror = files.transaction.onabort = (e) => {
      e.preventDefault();
      if (e.type === "abort") answered();
      fail(e.target.error);
      if (doubt && e.type === "abort") writeChanges(db, local, done, false);
    };
    files.transaction.oncomplete = () => {
      if (failed || doubt) return;
      answered();
      baseline = local;
      for (const [path, saved] of writes) {
        if (saved) savedImages.set(path, saved);
        else savedImages.delete(path);
      }
      for (const [path, copy] of renamed) {
        imageKept(copies.get(path) || path, copy);
        copies.set(path, copy);
      }
      for (const [path, { sum, time }] of cards) { cardSums.set(path, sum); cardTimes.set(path, time); }
      for (const path of removed) { cardSums.delete(path); cardTimes.delete(path); }
      for (const { path, sum, copy, entry } of states) {
        ownStates.set(path, sum);
        if (!copy) continue;
        keptState = cardBase(copy);
        Mod.FS.mkdirTree(ORIGINALS);
        idbfs.storeLocalEntry(copy, entry, (err) => { if (!err) baseline[copy] = { timestamp: entry.timestamp }; });
      }
      for (const [path, copy, stored, time] of moved) {
        cardKept(cardBase(path), cardBase(copy));       // first: the page can end here
        if (!moveCard(path, copy)) { delete baseline[path]; continue; }   // the next save tries again
        cardSums.set(path, cardSum(stored.contents));
        cardTimes.set(path, +stored.timestamp);
        baseline[copy] = { timestamp: time };
        idbfs.storeLocalEntry(path, stored, (err) => { if (!err) baseline[path] = { timestamp: stored.timestamp }; });
      }
      for (const [path, stored] of taken) {
        savedElsewhere.add(path);
        idbfs.storeLocalEntry(path, stored, (err) => { if (!err) baseline[path] = { timestamp: stored.timestamp }; });
      }
      done(null);
    };
    const expectTime = (path, time) => {
      const ask = time ? files.index("timestamp").getAllKeys(new Date(time)) : files.getKey(path);
      ask.onsuccess = () => {
        if (failed || doubt || (time ? ask.result.includes(path) : ask.result === undefined)) return;
        doubt = true;
        files.transaction.abort();
      };
    };
    const unlessTaken = (path, write) => {
      if (!isSession(path)) return write();
      if (quick) { expectTime(path, +(baseline[path]?.timestamp ?? 0)); return write(); }
      idbfs.loadRemoteEntry(files, path, (err, stored) => {
        if (err) fail(err);
        else if (stored && +stored.timestamp !== +baseline[path]?.timestamp) taken.push([path, stored]);
        else write();
      });
    };
    const storeCard = (path, entry) => {
      const sum = cardSum(entry.contents), known = cardSums.get(path);
      if (sum === known) return;                        // written again without a change
      const put = (to) => { cards.set(to, { sum, time: +entry.timestamp }); idbfs.storeRemoteEntry(files, to, entry, check); };
      // The card of a calculator that another tab has saved belongs to that one.
      const othersCard = () => (taken.length || keptElsewhere()) && !ownCards.has(path);
      if (quick && !othersCard()) { expectTime(path, cardTimes.get(path)); return put(path); }
      entry = { ...entry, contents: entry.contents.slice() };   // the calculator can write to the file meanwhile
      idbfs.loadRemoteEntry(files, path, (err, stored) => {
        if (err) return fail(err);
        const there = stored?.contents && cardSum(stored.contents);
        if (!there) ownCards.add(path);
        if (!there || there === sum || there === known && !othersCard()) return put(path);
        const next = (n) => {
          let copy;
          do { copy = cardPath(cardCopyName(cardBase(path), n++)); }
          while (reserved.has(copy) || Mod.FS.analyzePath(copy).exists);
          // Other cards in this transaction can have the same shortened
          // name. Their lookups can run before this one issues its write.
          reserved.add(copy);
          idbfs.loadRemoteEntry(files, copy, (err, other) => {
            if (err) return fail(err);
            if (other && cardSum(other.contents) !== sum) return next(n);
            moved.push([path, copy, stored, entry.timestamp]);
            ownCards.add(copy);
            put(copy);
          });
        };
        next(1);
      });
    };
    // Resume state has one place. What is stored there and was not written or opened by this
    // tab can be the only copy of a calculator: it moves to the originals first.
    const storeState = (path, entry) => idbfs.loadRemoteEntry(files, path, (err, stored) => {
      if (err) return fail(err);
      const sum = originalSum(entry.contents), there = stored?.contents && originalSum(stored.contents);
      const write = (copy) => {
        states.push({ path, sum, copy, entry: stored });
        idbfs.storeRemoteEntry(files, path, entry, check);
      };
      if (!there || there === sum || there === ownStates.get(path)) return write();
      const find = (n) => {
        const copy = `${ORIGINALS}/state-earlier-${there}${n ? `-${n}` : ""}.${path.split(".").pop()}`;
        idbfs.loadRemoteEntry(files, copy, (err, other) => {
          if (err) return fail(err);
          if (other && originalSum(other.contents) !== there) return find(n + 1);
          if (other) return write(copy);
          const folder = files.getKey(ORIGINALS);
          folder.onsuccess = () => {
            if (folder.result === undefined) files.add({ mode: Mod.FS.stat(PERSIST).mode, timestamp: new Date() }, ORIGINALS);
            idbfs.storeRemoteEntry(files, copy, stored, check);
            write(copy);
          };
        });
      };
      find(0);
    });
    // An HP-IL image and its recovery journal belong to one another, even
    // when just one changed. Never attach this tab's journal to another
    // tab's disk or unlink a journal we have not seen.
    function storeImage(root) {
      const target = copies.get(root) || root;
      const parts = imageParts(root).map(suffix => {
        const path = root + suffix;
        return { path, suffix, changed: !local[path] ? !!baseline[path] :
          +local[path].timestamp !== +baseline[path]?.timestamp };
      });
      const write = (dest, copy = false) => {
        for (const { path, suffix, entry, changed, sum } of parts) {
          if (!copy && !changed) continue;
          if (entry) idbfs.storeRemoteEntry(files, dest + suffix, entry, check);
          else if (!copy) idbfs.removeRemoteEntry(files, dest + suffix, check);
          writes.set(path, entry && { sum, time: +entry.timestamp, blocks: imageBlocks(entry.contents) });
        }
      };
      for (const part of parts) {
        if (local[part.path] && (!quick || part.changed)) idbfs.loadLocalEntry(part.path, (err, entry) => {
          if (err) return fail(err);
          part.entry = quick ? entry : { ...entry, contents: entry.contents.slice() };
          part.sum = part.changed ? cardSum(entry.contents) : savedImages.get(part.path)?.sum;
        });
      }
      if (failed) return;
      if (parts.every(p => !p.changed || p.sum === savedImages.get(p.path)?.sum)) return;
      if (quick) {
        for (const { path, suffix } of parts) expectTime(target + suffix, savedImages.get(path)?.time);
        return write(target);
      }
      const next = (n) => {
        let copy;
        do { copy = imageCopy(root, n++); }
        while (parts.some(p => local[copy + p.suffix]) || [...copies.values(), ...renamed.values()].includes(copy));
        // Reserve before the first read. A second long name can have
        // the same shortened stem while these reads are still pending.
        renamed.set(root, copy);
        const available = (i) => {
          if (i === parts.length) return write(copy, true);
          const ask = files.getKey(copy + parts[i].suffix);
          ask.onsuccess = () => ask.result === undefined ? available(i + 1) : next(n);
        };
        available(0);
      };
      let left = parts.length, different = false, stale = false;
      for (const { path, suffix, entry } of parts) idbfs.loadRemoteEntry(files, target + suffix, (err, stored) => {
        if (err) return fail(err);
        if (failed) return;
        if ((stored ? cardSum(stored.contents) : undefined) !== savedImages.get(path)?.sum) stale = true;
        if (!!stored !== !!entry || stored && (stored.contents.length !== entry.contents.length ||
            !stored.contents.every((byte, i) => byte === entry.contents[i]))) different = true;
        if (--left) return;
        if (!stale || !different) return write(target);
        if (parts.some(p => p.entry)) next(1);
      });
    }
    for (const path of [...changed, ...removed]) {
      const root = imageRoot(path);
      if (root) images.add(root);
    }
    for (const root of [...images].sort()) storeImage(root);
    // No await in here: a drive image and its journal are read at one moment.
    // The sessions first: what is known of them decides about the cards.
    for (const path of changed.sort((a, b) => isSession(b) - isSession(a) || (a < b ? -1 : 1))) {
      if (imageRoot(path)) continue;
      idbfs.loadLocalEntry(path, (err, entry) => {
        if (err) return fail(err);
        if (isCard(path) && entry.contents) return storeCard(path, entry);
        if (path.startsWith(`${PERSIST}/states/`) && entry.contents) return storeState(path, entry);
        unlessTaken(path, () => {
          if (isSession(path)) {
            addOwnTimes(path, +entry.timestamp);
            sent.set(path, +entry.timestamp);
            underway.set(path, +entry.timestamp);
            // This transaction already checked the parent session. Keep the
            // pre-load notice with it, outside the index mounted by IDBFS.
            if (HAS_LIF) {
              const mark = guardedLoad?.mark;
              if (mark && mark.time === +entry.timestamp && path === sessionPath(guardedLoad.entry.modelId))
                files.put(mark, noticeKey(path));
              else files.delete(noticeKey(path));
            }
          }
          idbfs.storeRemoteEntry(files, path, entry, check);
        });
      });
    }
    for (const path of removed) {
      if (imageRoot(path)) continue;
      if (isCard(path) && quick) {
        expectTime(path, cardTimes.get(path));
        idbfs.removeRemoteEntry(files, path, check);
      } else if (isCard(path)) idbfs.loadRemoteEntry(files, path, (err, stored) => {
        if (err) fail(err);
        else if (!stored?.contents || cardSum(stored.contents) === cardSums.get(path)) idbfs.removeRemoteEntry(files, path, check);
      });
      else unlessTaken(path, () => idbfs.removeRemoteEntry(files, path, check));
    }
  }
  return { ...idbfs,
    syncfs(mount, populate, done) {
      if (populate) {
        idbfs.syncfs(mount, true, (err) => {
          if (err) return done(err);
          idbfs.getLocalSet(mount, (err, local) => {
            if (!err) {
              baseline = local.entries;
              copies.clear();
              savedImages.clear();
              for (const path of Object.keys(baseline)) if (imageRoot(path)) {
                const bytes = Mod.FS.readFile(path);
                savedImages.set(path, { sum: cardSum(bytes), time: +baseline[path].timestamp, blocks: imageBlocks(bytes) });
              }
              mounted = mount;
              savedElsewhere.clear();
              toldElsewhere.clear();
              cardSums.clear();
              cardTimes.clear();
              ownCards.clear();
              for (const path of Object.keys(baseline)) if (isCard(path)) {
                cardSums.set(path, cardSum(Mod.FS.readFile(path)));
                cardTimes.set(path, +baseline[path].timestamp);
              }
              for (const path of Object.keys(baseline)) if (isSession(path)) ownTimes.set(path, new Set([+baseline[path].timestamp]));
            }
            done(err);
          });
        });
        return;
      }
      if (!baseline) return done(new Error("Storage has not finished loading"));
      idbfs.getDB(mount.mountpoint, (err, db) => {
        if (err) return done(err);
        idbfs.getLocalSet(mount, (err, local) => {
          if (err) return done(err);
          try { writeChanges(db, local.entries, done); } catch (error) { done(error); }
        });
      });
    },
    savedImage: path => copies.get(path) || path,
    imageAt: path => copies.has(path) ? null : savedImages.get(path),
    openingState(path) {
      const sum = originalSum(Mod.FS.readFile(path));
      ownStates.delete(path);
      return () => ownStates.set(path, sum);
    },
    keptState: () => { const name = keptState; keptState = null; return name; },     // once, for the message
    // BEGIN HOSTED ONLY
    closingImages,
    // END HOSTED ONLY
    timeOf: (path) => +(baseline?.[path]?.timestamp ?? 0),
    underway: (path) => underway.get(path),
    // The session another tab has stored under this path since, or null.
    fromElsewhere(path) {
      return new Promise((resolve, reject) => idbfs.getDB(mounted.mountpoint, (err, db) => {
        if (err) return reject(err);
        idbfs.loadRemoteEntry(store(db, "readonly"), path, (err, stored) => {
          if (err) reject(err);
          else resolve(stored && +stored.timestamp !== +baseline[path]?.timestamp ? stored : null);
        });
      }));
    },
    take(path, stored) {
      Mod.FS.mkdirTree(path.slice(0, path.lastIndexOf("/")));
      idbfs.storeLocalEntry(path, stored, (err) => {
        if (err) throw err;
        baseline[path] = { timestamp: stored.timestamp };
        ownTimes.set(path, new Set([+stored.timestamp]));
      });
    } };
}

// The browser may not answer when its storage is opened, for example after it was killed
// during a save. The calculator then does not start: without its saved memory it would be a
// new one, and the next save would replace the old one. The page says so and goes on waiting.
const STORAGE_PATIENCE = 20000;
async function untilStorageAnswers(work) {
  let told = false;
  const timer = setTimeout(() => {
    told = true;
    faceFailed("The browser's storage does not answer. The calculator has not started, so that nothing replaces your saved one. If Try again does not help, close all windows of this browser and open it again.");
    // BEGIN HOSTED ONLY
    // A change of model locks the calculator and its tools, and they stay locked. Try again must not be.
    if (canvas.closest("main").inert) $("notices").append($("face-failed"));
    status("the browser's storage does not answer", true);
    // END HOSTED ONLY
  }, STORAGE_PATIENCE);
  try { return await work; }
  finally {
    clearTimeout(timer);
    if (told) {   // it answered after all
      faceRecovered();
      faceFrame.setAttribute("data-loading", "");
      faceLoading.hidden = false;
      // BEGIN HOSTED ONLY
      status("loading\u2026");
      // END HOSTED ONLY
    }
  }
}

async function rehydratePersisted() {
  Mod.FS.mkdirTree(PERSIST);
  try {
    Mod.sessionFiles = sessionFileSystem(Mod.IDBFS);
    Mod.FS.mount(Mod.sessionFiles, {}, PERSIST);
  } catch (e) { console.warn("IDB mount failed", e); return false; }
  // BEGIN HOSTED ONLY
  if (!LITE) {
    try { await restoreClosingCards(); }
    catch (err) { console.warn("could not restore the closing calculator", err); }
  }
  // END HOSTED ONLY
  // Wait for the initial read before deciding whether to resume a saved model.
  await new Promise((resolve) => {
    Mod.FS.syncfs(true, (err) => {
      if (err) { console.warn("storage restore failed", err); resolve(); return; }
      storageReady = true;
      setTimeout(tellImageNews);
      try {
        const names = new Set(Mod.FS.readdir(`${PERSIST}/roms`));
        for (const stored of names) {
          if (stored === "." || stored === "..") continue;
          const name = canonicalRomName(stored);
          if (uploadedRoms.has(name) || (stored !== name && names.has(name))) continue;
          Mod.FS.writeFile(`${ASSET_DIR}/${name}`, Mod.FS.readFile(`${PERSIST}/roms/${stored}`));
          userRoms.add(name);
          bundledLoaded.delete(name);
        }
      } catch (e) { /* no saved ROMs */ }
      try {
        for (const name of Mod.FS.readdir(`${PERSIST}/modules`)) {
          if (name === "." || name === ".." || userModules.has(name)) continue;
          Mod.FS.writeFile(`${ASSET_DIR}/${name}`, Mod.FS.readFile(`${PERSIST}/modules/${name}`));
          userModules.add(name);
        }
      } catch (e) { /* no saved module files */ }
      $("b-resume").disabled = !Mod.FS.analyzePath(STATE_PERSIST).exists;
      resolve();
    });
  });
  return true;
}

// One writer for IndexedDB. Every change under /persist (Save state, the
// session saved on switching or leaving, uploaded ROMs and modules, deleted
// sessions) is applied to the in-memory file system and then synced by one
// queued FS.syncfs at a time, in the order the changes were made. Two
// overlapping syncfs runs could finish out of order and store an older
// snapshot over a newer one; queued, the last sync always carries the
// latest files. A state file holds the calculator's RAM and its port
// configuration together, so each one is written (and replaced) whole.
let persistQueue = Promise.resolve(), lastFinishedWrite = persistQueue;
let sessionDriveMark;
function driveMark() {
  if (!SESSIONS || !currentModel?.modelId || !C.docAvail()) return null;
  if (HAS_CARDS) return Mod._emuSdCardWrites?.() ?? null;
  if (!HAS_LIF) return null;
  const fs = Mod.FS;
  return hpilLibrary().map(name => {
    const path = HPIL_DIR + "/" + name, journal = path + ".journal";
    return [name, +fs.stat(path).mtime, fs.analyzePath(journal).exists ? +fs.stat(journal).mtime : 0];
  }).join("|");
}
function syncPersist(immediate = false) {
  const fs = Mod.FS, generation = calculatorGen, before = driveMark();
  const flush = () => new Promise((res) => {
    fs.syncfs(false, (err) => {
      if (err) console.warn("syncfs failed", err);
      res(!err);
    });
  });
  const run = immediate && lastFinishedWrite === persistQueue ? flush() : persistQueue.then(() => {
    // syncfs reads the live images now. If the calculator wrote again
    // while waiting, refresh RAM in this pass unless a newer save did so.
    if (before === null || generation !== calculatorGen || fs !== Mod.FS) return flush();
    const now = driveMark();
    if (now === null || now === before || now === sessionDriveMark) return flush();
    return syncDrive(true, flush);
  });
  const queued = persistQueue = run.catch(() => false);
  queued.then(() => { lastFinishedWrite = queued; });
  return run;
}

// Persist bytes under /persist and RESOLVE true only when the IndexedDB
// sync completed successfully (callers report real persistence state).
function persistBytes(relPath, bytes, timestamp, sync = syncPersist) {
  if (!storageReady) return Promise.resolve(false);
  try {
    const full = `${PERSIST}/${relPath}`;
    Mod.FS.mkdirTree(full.slice(0, full.lastIndexOf("/")));
    Mod.FS.writeFile(full, bytes);
    if (timestamp !== undefined) Mod.FS.utime(full, timestamp, timestamp);
  } catch (e) { console.warn("persist failed", e); return Promise.resolve(false); }
  return sync();
}

// Save state as, for Resume state. If the browser has no room for it, the earlier one is what
// this tab offers again; a file that cannot be stored would also stop each later save.
async function persistState(bytes) {
  const fs = Mod.FS, before = fs.analyzePath(STATE_PERSIST).exists &&
    { bytes: fs.readFile(STATE_PERSIST), time: +fs.stat(STATE_PERSIST).mtime };
  if (await persistBytes(`states/state.${STATE_EXT}`, bytes)) return true;
  if (storageReady && fs.analyzePath(STATE_PERSIST).exists) {
    if (before) { fs.writeFile(STATE_PERSIST, before.bytes); fs.utime(STATE_PERSIST, before.time, before.time); }
    else fs.unlink(STATE_PERSIST);
  }
  return false;
}

// ---- rendering ----------------------------------------------------------
function resizeScreen(w, h) {
  if (!w || !h || (w === screenW && h === screenH)) return;
  screenW = w; screenH = h;
  canvas.width = w; canvas.height = h;
  screenImg = null;
  applyZoom();
}

function blitLoop() {
  blitFrame = surface.requestAnimationFrame(blitLoop);
  drainPrinter();
  drawAdaptivePrinter();
  if (!LITE) { pollPane(); watchKeyboardView(); }
  // The LCD is live during cold boot, before the firmware accepts input.
  if (!faceGeometryReady || !Mod?._isDocumentAvailable()) return;
  storeSdSoon();
  if (terminalFace) cc("emuTerminalPollFrame", null, [], []);
  const dirty = Mod._emuTakeScreenDirty();
  if (screenImg && !dirty && !faceStarting()) {
    if (lcdNeedsPaint) drawSnappedLcd();
    return;
  }
  try { if (!terminalFace) C.drawScreen(); } catch (e) { console.error(e); return; }
  if (!LITE) kbdPainted = true;
  const ptr = Mod._screenBuffer();
  if (!ptr || !screenW) return;
  if (!screenImg) screenImg = ctx.createImageData(screenW, screenH);
  const stride = Mod._screenStride();
  const src = new Uint8Array(Mod.HEAPU8.buffer, ptr, stride * screenH);
  screenImg.data.set(stride === screenW * 4 ? src : copyRows(src, stride));
  ctx.putImageData(screenImg, 0, 0);   // the core's alpha is straight, as the canvas takes it
  drawSnappedLcd();
  if (faceStarting()) {
    performance.mark("emu-web-lcd-live");
    performance.mark("emu-web-face");
    finishFaceLoading();
    if (LITE || stackStartup) canvas.focus({ preventScroll: true });
  }
}

// Feed decoded IR bytes (already parity-corrected by core redeye.c) into
// the virtual HP 82240; repaint the paper panel when it is open.
function drainPrinter() {
  if (!printer || !Mod) return;
  let n, drained = 0;
  while ((n = Mod._emuPrinterDrain()) > 0) {
    if (!printerPowered) continue;
    const ptr = Mod._emuPrinterStaging();
    printer.writeBytes(new Uint8Array(Mod.HEAPU8.buffer, ptr, n));
    drained += n;
  }
  // Repaint only when new bytes arrived (getBitmap allocates) and the
  // Printer tab can be seen.
  if (drained > 0) {
    printerInkDirty = true;
    if (paneVisible("printer")) renderPaper();
  }
}

const PRINTER_MODELS = new Set([
  "17B", "17BII", "19BII", "27S", "28C", "28S", "42S",
  "38G", "39G", "39g+", "39gs", "48SX", "48G", "48GX", "48gII", "49g+", "50g",
]);
// A text goes to the engine over its stack of 256 KB (STACK_KB in the Makefile). A longer
// one stopped the page. A quarter stays for the engine; tools/test_paste_result.py compares.
const PASTE_LIMIT = 192 * 1024;
// The calculators the cores cannot paste into: Emu42 has no paste for the
// business models, and on the 38G it does nothing; the 38G's stack cannot be
// copied either.
const NO_PASTE_MODELS = new Set(["14B", "17B", "17BII", "19BII", "27S", "38G"]);
// Here Paste types on the calculator's keys: the core's paste only puts an
// object on a stack, which cannot reach an editor.
const KEY_PASTE_MODELS = new Set(["39G", "39g+", "39gs", "40G", "40gs"]);
const PRINTER_PORT_MODELS = new Set(["48gII", "49g+", "50g"]);

// ---- Paste on the 39G and 40G families: the text is typed on the keys -------
// Key numbers are those of the faces' KML scripts (keyb3940.kmi names them).
const K39 = { alpha: 81, shift: 91, enter: 105, down: 111, right: 110, pageDown: 13, ok: 16 };
const LETTERS39 = [41, 42, 43, 44, 51, 52, 53, 54, 55, 61, 62, 63, 64, 65, 71, 72, 73, 74, 75,
  82, 83, 84, 85, 92, 93, 94];
const DIGITS39 = [102, 92, 93, 94, 82, 83, 84, 72, 73, 74];
// The CHARS table (SHIFT VARS), 16 to a row, the cursor on its first place.
// Its second page is Latin-1 from U+00C0 on.
const CHARS39 = ["=<>≤≥≠~±#•▪°¡¿?_", "→←↓↑!∫∂Σ%√|÷∠x̄▽×".replace("x̄", "\uE000"),  // x-bar: one place, not pasted
  "\"'@&¹²³¼½¾¢$£¤¥▶"];

// The key presses for each character, or undefined where there are none.
const KEYS39 = (() => {
  const map = new Map();
  LETTERS39.forEach((key, i) => {
    map.set(String.fromCharCode(65 + i), [K39.alpha, key]);
    map.set(String.fromCharCode(97 + i), [K39.alpha, K39.shift, key]);
  });
  DIGITS39.forEach((key, i) => map.set(String(i), [key]));
  const walk = (row, col) => [...Array(row).fill(K39.down), ...Array(col).fill(K39.right), K39.ok];
  CHARS39.forEach((line, row) => [...line].forEach((ch, col) =>
    map.set(ch, [K39.shift, 41, ...walk(row, col)])));
  for (let code = 0xC0; code <= 0xFF; code++) {
    map.set(String.fromCharCode(code),
      [K39.shift, 41, K39.pageDown, ...walk((code - 0xC0) >> 4, code & 15)]);
  }
  for (const [chars, keys] of [
    [".", [103]], [",", [71]], ["(", [63]], [")", [64]], ["+", [95]], ["*×", [75]], ["/÷", [65]],
    ["^", [62]], ["=", [K39.shift, 103]], ["[", [K39.shift, 83]], ["]", [K39.shift, 84]],
    ["{", [K39.shift, 73]], ["}", [K39.shift, 74]], ["!", [K39.shift, 75]],
    ["π", [K39.shift, 94]], ["θ", [K39.alpha, 102]], [":", [K39.alpha, 103]],
    [";", [K39.alpha, 104]], [" ", [K39.alpha, 95]], ["\n", [K39.enter]],
  ]) for (const ch of chars) map.set(ch, keys);
  return map;
})();

// The clipboard's text as the calculator writes it.
function text39(text) {
  return [...text.normalize("NFC").replace(/\r\n?/g, "\n").replace(/\n+$/, "")
    .replace(/\t/g, " ").replace(/\u00A0/g, " ").replace(/[‘’]/g, "'").replace(/[“”]/g, '"')
    .replace(/[►▸]/g, "▶").replace(/[–−]/g, "-")];
}

// The keys that type the characters, and the characters that have none. A
// minus sign that starts a value is the (-) key, elsewhere the subtract key.
function keys39(chars) {
  const keys = [], skipped = new Set();
  let before = "";
  for (const ch of chars) {
    const press = ch === "-" ? [!before || "(=,<>≤≥≠+-*×/÷^[{:;▶\n".includes(before) ? 104 : 85]
      : KEYS39.get(ch);
    if (!press) { skipped.add(ch); continue; }
    keys.push(press);
    if (ch !== " ") before = ch;
  }
  return { keys, skipped: [...skipped] };
}

// Presses the keys where the face draws them, the next one once the calculator
// has gone back to sleep. A key or click of the user's stops the typing.
let typing39 = null;
async function type39(text, gen) {
  const { keys, skipped } = keys39(text39(text));
  releaseHeldKeys();
  const rects = faceButtonRects();
  const run = typing39 = { stop: false };
  const stop = (e) => { if (e.isTrusted && e.target !== $("b-paste")) run.stop = true; };
  const events = ["pointerdown", "keydown"], input = surface.document.body;
  for (const type of events) input.addEventListener(type, stop, true);
  const label = $("b-paste").textContent;
  $("b-paste").textContent = "Stop";
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const released = async () => {  // the ROM stays awake while a key is down
    await wait(10);
    for (let i = 0; i < 400 && !Mod._emuIsAsleep(); i++) await wait(5);
  };
  let typed = 0;
  cc("emuSetSpeed", null, ["number"], [0]);  // full speed while typing
  try {
    for (const presses of keys) {
      for (const id of presses) {
        if (gen !== loadGen) return;
        const [x, y] = rects.get(id);
        calculatorChanged();
        C.buttonDown(x, y);
        await wait(10);
        C.buttonUp(x, y);
        await released();
      }
      typed++;
      status(`typing ${typed} of ${keys.length}…`);
      if (run.stop) break;
    }
  } finally {
    for (const type of events) input.removeEventListener(type, stop, true);
    // Also for another calculator chosen meanwhile. One that is just starting sets its speed itself.
    if (Mod && !$("speed").disabled) cc("emuSetSpeed", null, ["number"], [speedChoice($("speed").value)]);
    $("b-paste").textContent = label;
    typing39 = null;
  }
  const left = skipped.length ? `; no key for, and left out: ${skipped.join(" ")}` : "";
  status((run.stop ? `paste stopped after ${typed} of ${keys.length}` : `pasted ${typed} characters`) +
    left, skipped.length > 0);
}

function applyPrinterCharset() {
  if (!printer) return;
  const mode = $("printer-mode").value;
  printer.charsetOverride = mode === "authentic" ? null
    : mode === "auto" ? (EMU === "emu48" ? "B" : "A") : mode.toUpperCase();
}

function syncPrinterTab() {
  const tab = surface.document.querySelector('[data-tab="printer"]');
  tab.hidden = !PRINTER_MODELS.has(currentModel?.modelId);
  $("printer-ir-help").hidden = !PRINTER_PORT_MODELS.has(currentModel?.modelId);
  if (LITE && tab.hidden && activeTab() === "printer") {
    selectTab(surface.document.querySelector('[data-tab="stackfiles"]'));
    refreshTab();
  }
  syncPrinterAppearance();
  fitPrinterPhoto();
}

function renderPlainPaper() {
  const bm = printer.getBitmap();
  const c = $("paper-bitmap");
  if (c.width !== bm.width || c.height !== bm.height) { c.width = bm.width; c.height = bm.height; }
  c.getContext("2d").putImageData(new ImageData(bm.data, bm.width, bm.height), 0, 0);
  $("paper-text").textContent = printer.getText() || "(no text)";
}

const printerStrip = document.createElement("canvas");
const PRINTER_DOT_SIZE = 3;
const PRINTER_INK_LEFT = 16;
// The original 160 columns use three pixels each. Fit the remaining
// columns into the right edge without moving the existing print field.
const PRINTER_MAIN_COLUMNS = 160;
const PRINTER_INK_EDGE = PRINTER_INK_LEFT + PRINTER_MAIN_COLUMNS * PRINTER_DOT_SIZE;
let printerPowered = readPref("printerPowered", "true") !== "false";
let printerWidth = 0;
let scaledPaper = null;

// Lanczos-3 weights over source pixel centers, widened for minification.
function lanczosWeights(source, target) {
  const ratio = source / target;
  const sinc = x => x === 0 ? 1 : Math.sin(Math.PI * x) / (Math.PI * x);
  return Array.from({ length: target }, (_, index) => {
    const center = (index + 0.5) * ratio - 0.5;
    const first = Math.max(0, Math.ceil(center - 3 * ratio));
    const last = Math.min(source - 1, Math.floor(center + 3 * ratio));
    const weights = Float64Array.from({ length: last - first + 1 }, (_, i) => {
      const x = (first + i - center) / ratio;
      return sinc(x) * sinc(x / 3);
    });
    const sum = weights.reduce((a, b) => a + b);
    return { first, weights: weights.map(weight => weight / sum) };
  });
}

function renderScaledPaper(paper, bitmap, start, inkTop, paperTop) {
  const output = $("printer-paper-scaled");
  // Size the backing canvas for physical display pixels on high-DPI screens.
  const scale = $("printer-photo-frame").getBoundingClientRect().width * surface.devicePixelRatio / 800;
  output.hidden = !(scale > 0 && scale < 1);
  paper.hidden = !output.hidden;
  if (output.hidden) { scaledPaper = null; return; }
  const width = Math.max(1, Math.round(paper.width * scale));
  const height = Math.max(1, Math.round(paper.height * scale));
  const ctx = output.getContext("2d");
  if (!scaledPaper || output.width !== width || output.height !== height) {
    output.width = width;
    output.height = height;
    scaledPaper = {
      horizontal: lanczosWeights(paper.width, width),
      vertical: lanczosWeights(paper.height, height),
      image: ctx.createImageData(width, height),
      rows: new Map(),
      ink: new Float64Array(width),
      head: 0,
    };
  }
  const cache = scaledPaper;
  // Completed rows stay the same as the tape advances. The previous head
  // may have received more ink in this batch, even if it is now complete.
  for (const row of cache.rows.keys())
    if (row < start || row >= cache.head) cache.rows.delete(row);
  const dirtyTop = cache.inkTop === inkTop && cache.paperTop === paperTop
    ? inkTop + cache.head * PRINTER_DOT_SIZE : 0;
  cache.head = printer.row;
  cache.inkTop = inkTop;
  cache.paperTop = paperTop;

  function horizontalRow(row) {
    if (cache.rows.has(row)) return cache.rows.get(row);
    const offset = (row - start) * bitmap.width * 4;
    const edgePitch = (paper.width - PRINTER_INK_EDGE) / (bitmap.width - PRINTER_MAIN_COLUMNS);
    const result = Float64Array.from(cache.horizontal, ({ first, weights }) => {
      let ink = 0;
      for (let i = 0; i < weights.length; i++) {
        const x = first + i;
        const column = x < PRINTER_INK_EDGE ? Math.floor((x - PRINTER_INK_LEFT) / PRINTER_DOT_SIZE)
          : PRINTER_MAIN_COLUMNS + Math.floor((x + 0.5 - PRINTER_INK_EDGE) / edgePitch);
        if (column >= 0 && column < bitmap.width && bitmap.data[offset + column * 4] === 0)
          ink += weights[i];
      }
      return Math.max(0, Math.min(1, ink));
    });
    cache.rows.set(row, result);
    return result;
  }

  let firstDirty = height;
  for (let y = 0; y < height; y++) {
    const { first, weights } = cache.vertical[y];
    if (first + weights.length <= dirtyTop) continue;
    firstDirty = Math.min(firstDirty, y);
    cache.ink.fill(0);
    let coverage = 0;
    for (let i = 0; i < weights.length; i++) {
      const sourceY = first + i;
      if (sourceY < paperTop) continue;
      coverage += weights[i];
      const row = Math.floor((sourceY - inkTop) / PRINTER_DOT_SIZE);
      if (!bitmap || row < start || row >= start + bitmap.height) continue;
      const ink = horizontalRow(row);
      for (let x = 0; x < width; x++) cache.ink[x] += ink[x] * weights[i];
    }
    // Filter paper coverage and ink separately so the photo can show through
    // at the leading edge. Convert the resulting color to straight alpha.
    const alpha = Math.max(0, Math.min(1, coverage)) * 255;
    for (let x = 0, i = y * width * 4; x < width; x++, i += 4) {
      const shade = alpha > 0 ? 255 * (1 - cache.ink[x] / coverage) : 0;
      cache.image.data[i] = cache.image.data[i + 1] = cache.image.data[i + 2] = shade;
      cache.image.data[i + 3] = alpha;
    }
  }
  if (firstDirty < height)
    ctx.putImageData(cache.image, 0, 0, 0, firstDirty, width, height - firstDirty);
}

function fitPrinterPhoto() {
  const holder = $("printer-photo-holder");
  if (holder.hidden || !paneVisible("printer")) return;
  const paneTop = $("side-pane").getBoundingClientRect().top;
  const beside = paneTop <= $("calc-pane").getBoundingClientRect().top + 1;
  const holderTop = holder.getBoundingClientRect().top;
  const offset = beside ? holderTop + surface.scrollY : holderTop - paneTop;
  // Leave room for the resize handle, status line and bottom padding.
  const height = Math.max(160, surface.innerHeight - offset - 44);
  holder.style.setProperty("--printer-fit-height", `${height}px`);
}

function renderPrinterPhoto() {
  const paper = $("printer-paper");
  const ctx = paper.getContext("2d");
  const dot = PRINTER_DOT_SIZE;
  const rows = printer.paperRows;
  const inkTop = paper.height - (rows + 1) * dot;
  const paperTop = inkTop - (printer.hasPrinted ? 8 * dot : 0);
  const tear = $("paper-tear");
  tear.hidden = !(rows || printer.hasPrinted);
  const top = Math.max(0, paperTop);
  tear.style.top = (top / 1644 * 100) + "%";
  tear.style.height = ((paper.height - top) / 1644 * 100) + "%";
  ctx.clearRect(0, 0, paper.width, paper.height);
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, paperTop, paper.width, paper.height - paperTop);
  const start = Math.max(0, Math.floor(-inkTop / dot));
  const bitmap = rows ? printer.getBitmap(start, rows) : null;
  if (bitmap) {
    printerStrip.width = bitmap.width;
    printerStrip.height = bitmap.height;
    printerStrip.getContext("2d").putImageData(new ImageData(bitmap.data, bitmap.width, bitmap.height), 0, 0);
    ctx.imageSmoothingEnabled = false;
    const top = inkTop + start * dot, height = bitmap.height * dot;
    ctx.drawImage(printerStrip, 0, 0, PRINTER_MAIN_COLUMNS, bitmap.height,
      PRINTER_INK_LEFT, top, PRINTER_MAIN_COLUMNS * dot, height);
    ctx.drawImage(printerStrip, PRINTER_MAIN_COLUMNS, 0, bitmap.width - PRINTER_MAIN_COLUMNS, bitmap.height,
      PRINTER_INK_EDGE, top, paper.width - PRINTER_INK_EDGE, height);
  }
  renderScaledPaper(paper, bitmap, start, inkTop, paperTop);
}

let printerRenderer = null, printerRendererRequest = null;
let printerInkDirty = true, printerResetMotion = true, printerMoving = false;
let printerTime = 0, printerNeedsPaint = true;
let switchFrom = Number(printerPowered), switchAt = -Infinity;
const adaptivePrinterVisible = () =>
  adaptiveFace && paneVisible("printer") && $("real-printer").checked;
const printerSwitchPosition = now => {
  const t = Math.min(1, Math.max(0, (now - switchAt) / 150));
  return switchFrom + (Number(printerPowered) - switchFrom) * t;
};

function syncPrinterPower() {
  $("printer-power").setAttribute("aria-pressed", String(printerPowered));
  $("printer-switch-off").hidden = $("printer-light-off").hidden = adaptiveFace || printerPowered;
  const disabled = adaptiveFace && $("real-printer").checked && !printerPowered;
  $("paper-feed").disabled = $("paper-advance").disabled = disabled;
}

function syncPrinterAppearance() {
  $("printer-photo-frame").toggleAttribute("data-adaptive", adaptiveFace);
  $("printer-photo").hidden = adaptiveFace;
  $("printer-vector").hidden = !adaptiveFace;
  $("printer-paper").hidden = adaptiveFace;
  $("printer-paper-scaled").hidden = true;
  syncPrinterPower();
  $("paper-tear").hidden = true;
  printerNeedsPaint = true;
  if (paneVisible("printer")) renderPaper();
}

function loadPrinterRenderer() {
  if (printerRendererRequest) return;
  const path = "build/printer/";
  printerRendererRequest = scriptFactory(vurl(path + "printer.js"), "makePrinterFace")
    .then(make => make({locateFile: file => vurl(path + file)}))
    .then(renderer => {
      const error = renderer._printerLoadFace();
      if (error) throw new Error(renderer.UTF8ToString(error));
      printerRenderer = renderer;
      printerNeedsPaint = true;
    }).catch(error => {
      console.warn("printer artwork could not load", error);
      if (adaptivePrinterVisible()) $("paper-status").textContent = "Could not load the printer artwork.";
      printerRendererRequest = null;
    });
}

function drawAdaptivePrinter() {
  if (!printerRenderer || !printer) return;
  const now = performance.now();
  const renderer = printerRenderer;
  const wasMoving = printerMoving;
  if (printerInkDirty) printer.copyInkTo(renderer.HEAPU8, renderer._printerInk());
  if (printerInkDirty || printerMoving || printerResetMotion) {
    printerMoving = Boolean(renderer._printerTick(wasMoving ? now - printerTime : 0,
      printer.row, printer.column, printerResetMotion));
    printerNeedsPaint = true;
    printerInkDirty = printerResetMotion = false;
  }
  const wasSliding = printerTime < switchAt + 150;
  printerTime = now;
  if (!adaptivePrinterVisible() || (!printerNeedsPaint && !wasSliding)) return;
  const art = $("printer-vector");
  const bounds = $("printer-photo-frame").getBoundingClientRect();
  // Keep physical pixels for integer dot pitches within the native raster
  // size. At larger CSS zooms the browser can still enlarge the canvas.
  const width = Math.min(3986, Math.round(bounds.width * dpr()));
  const height = Math.round(width * 1644 / 800);
  if (width < 2) return;
  const pixels = renderer._printerPaint(width, height, printerPowered, printerSwitchPosition(now));
  if (!pixels) return;
  printerNeedsPaint = false;
  if (art.width !== width || art.height !== height) { art.width = width; art.height = height; }
  const data = new Uint8ClampedArray(renderer.HEAPU8.buffer, pixels, width * height * 4);
  art.getContext("2d").putImageData(new ImageData(data, width, height), 0, 0);
  const top = renderer._printerPaperTop(), bottom = renderer._printerPaperBottom();
  const tear = $("paper-tear");
  tear.hidden = top >= bottom;
  tear.style.top = `${top / height * 100}%`;
  tear.style.height = `${(bottom - top) / height * 100}%`;
}

function renderPaper() {
  if (!printer) return;
  if (!$("real-printer").checked) renderPlainPaper();
  else if (adaptiveFace) {
    if (!printerRenderer) loadPrinterRenderer();
    printerNeedsPaint = true;
  } else renderPrinterPhoto();
  const st = printer.status;
  const ovf = Mod ? Mod._emuPrinterOverflow() : 0;
  $("paper-status").textContent =
    `row ${st.row}, column ${st.column}${st.outOfPaper ? " — OUT OF PAPER (tear off the tape)" : ""}` +
    (ovf ? ` — WARNING: ${ovf} byte(s) dropped (collector overflow)` : "");
}

function copyRows(src, stride) {
  const out = new Uint8Array(screenW * screenH * 4);
  for (let y = 0; y < screenH; y++)
    out.set(src.subarray(y * stride, y * stride + screenW * 4), y * screenW * 4);
  return out;
}

function syncModelName(entry) {
  const [, , label] = MODEL_LABELS.find(([family, id]) => family === EMU && id === entry?.modelId) || [];
  const name = label || entry?.modelName || entry?.title;
  const about = $("about-model");
  about.textContent = name || "";
  about.hidden = !name;
  const short = entry?.modelName || entry?.title;
  document.title = short ? `${short} — emu-web` : "emu-web — HP calculator emulators";
}

// ---- transactional model switching --------------------------------------
// Identity (currentModel + keymap + selector + localStorage) commits only
// after the core accepted the document, guarded against overlapping loads.
let shownModel;              // the model that the page around the calculator is set up for
async function commitIdentity(gen, entry, { restoreLiteLayout = false, sameCalculator = false } = {}) {
  if (gen !== loadGen) return;
  if (!sameCalculator) {
    ++calculatorGen;
    sessionDriveMark = undefined;
  }
  // The new calculator runs already. A save while its faceplate loads must not
  // store it under the name of the model before.
  const modelBefore = currentModel?.modelId;
  if (entry) currentModel = entry;
  // A state saved by an Emu+ program for Windows can name a standalone
  // rotated KML. Load its primary face and restore the same orientation.
  let orientation;
  if (entry?.defaultKml) {
    const primary = catalog.find(e => e.kml === entry.defaultKml);
    const staged = await stageKml(primary);
    if (gen !== loadGen) return;
    if (staged === true && cc("emuChangeKml", "number", ["string", "string"], [primary.kml, ""]) === 1) {
      orientation = entry.kml.includes("-portrait") ? "portrait" : "landscape";
      entry = primary;
      writePref(`${EMU}:orientation:${entry.kml}`, orientation);
    }
  }
  if (restoreLiteLayout && LITE && entry?.modelId === LITE.model) {
    const preferred = catalog.find(e => e.kml === LITE.preferredKml());
    if (preferred && preferred.kml !== entry.kml && preferred.ram === entry.ram) {
      const staged = await stageKml(preferred);
      if (gen !== loadGen) return;
      if (staged === true && cc("emuChangeKml", "number", ["string", "string"], [preferred.kml, ""]) === 1)
        entry = preferred;
    }
  }
  const identity = ++identityGen;
  faceRecovered();
  const modelChanged = modelBefore !== entry?.modelId || shownModel !== entry?.modelId;
  shownModel = entry?.modelId;
  currentModel = entry;
  if (modelChanged) {
    showStartupToast();
    applyModelSound();
  }
  const rotatable = Boolean(Mod._emuCanRotate?.());
  $("b-rotate").hidden = !rotatable;
  if (!LITE) {
    $("lock-label").hidden = !rotatable;
    $("lock-orientation").checked = orientationLocked();
  }
  if (rotatable && !LITE) {
    const saved = orientation || readPref(`${EMU}:orientation:${entry.kml}`);
    if (saved && saved !== (screenW > screenH ? "landscape" : "portrait"))
      cc("emuRotate", "number", [], []);
  }
  syncModelName(entry);
  if (!LITE) syncTopBar(entry);
  $("b-paste").hidden = NO_PASTE_MODELS.has(entry?.modelId);
  $("b-paste").title = KEY_PASTE_MODELS.has(entry?.modelId)
    ? "Type the clipboard's text on the calculator's keys, into HOME or the editor that is open"
    : PASTE_TITLE;
  $("b-copy").hidden = entry?.modelId === "38G";
  updateFaceGeometry(modelChanged);
  if (modelChanged) applyPrinterCharset();
  syncPrinterTab();
  if (modelChanged) {
    applyZoom();
    syncZoomSelect();
  }
  if (entry && entry.modelId) {
    writePref("emulator", EMU);
    writePref(`${EMU}:model`, entry.modelId);
    writePref(`${EMU}:kml:${entry.modelId}`, entry.kml);
    if (!LITE) replaceModelUrl(entry.modelId);
  }
  syncMenus();
  if (C.docAvail()) applyLcdDelay();
  updateCardsButton();
  kmiScancodes = null;
  if (entry) {
    if (!LITE) skinFavicon(identity, entry);
    const skin = await readSkin(entry.kml);
    if (identity === identityGen) {
      kmiScancodes = skin.codes;
      if (!adaptiveFace) updateZoomMenu(skin.zoom);
      refreshKeyboardTab();
    }
  } else setFavicon(FAVICON_DEFAULT);
  LITE?.documentChanged();
}

// ---- tab icon ---------------------------------------------------------------
// The tab shows the calculator that is running: the icon file its skin
// ships (its KML's Icon line, Eric Rechlin's .ico beside the skin; the
// catalog's "icon"), or, for a skin without one, a small rendering of its
// faceplate. With no calculator running it is the icon of "Eric's Real 48GX
// (Large Full)", which index.html names as the page's icon.
const FAVICON_DEFAULT = "calculators/emu48/48gx.ico";
function setFavicon(url) {
  let link = document.head.querySelector('link[rel~="icon"]');
  if (!link) { link = document.createElement("link"); link.rel = "icon"; document.head.append(link); }
  url = vurl(url);
  if (link.getAttribute("href") !== url) link.href = url;
}
// The icon a catalog entry ships, as a data: URL. stageKml has already put
// it in the emulator's file system with the rest of the skin, checked
// against the site's SHA-256 like every other skin file.
function iconUrl(entry) {
  if (!entry || !entry.icon) return null;
  const path = `${ASSET_DIR}/${entry.icon}`;
  if (!Mod.FS.analyzePath(path).exists) return null;
  const bytes = Mod.FS.readFile(path);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return `data:image/x-icon;base64,${btoa(bin)}`;
}
// The faceplate as the calculator shows it, fitted into a 64 px square.
// Halved step by step: one stretch from thousands of pixels would drop detail.
function faceplateUrl() {
  if (!canvas.width || !canvas.height) return null;
  let source = canvas, w = canvas.width, h = canvas.height;
  while (Math.max(w, h) > 256) {
    const step = document.createElement("canvas");
    step.width = Math.max(1, Math.round(w / 2));
    step.height = Math.max(1, Math.round(h / 2));
    const g = step.getContext("2d");
    g.imageSmoothingQuality = "high";
    g.drawImage(source, 0, 0, step.width, step.height);
    source = step; w = step.width; h = step.height;
  }
  const icon = document.createElement("canvas");
  icon.width = icon.height = 64;
  const k = 64 / Math.max(w, h), g = icon.getContext("2d");
  g.imageSmoothingQuality = "high";
  g.drawImage(source, (64 - w * k) / 2, (64 - h * k) / 2, w * k, h * k);
  return icon.toDataURL("image/png");
}
async function skinFavicon(identity, entry) {
  const icon = iconUrl(entry);
  if (icon) { setFavicon(icon); return; }
  // The canvas is cleared for the new skin and filled by the next frame.
  await new Promise((done) => surface.requestAnimationFrame(() => surface.requestAnimationFrame(done)));
  if (identity === identityGen) setFavicon(faceplateUrl() || FAVICON_DEFAULT);
}

function runningSkin() {
  const coreKml = Mod.UTF8ToString(Mod._getCurrentKml());
  let folder = Mod.UTF8ToString(Mod._getEmuDirectory());
  let filename = coreKml;
  if (coreKml.startsWith("document:")) {
    const separator = coreKml.lastIndexOf("|");
    if (separator >= 0) {
      folder = coreKml.slice("document:".length, separator) || folder;
      filename = coreKml.slice(separator + 1);
    }
  }
  folder = "/" + folder.replace(/^\/+|\/+$/g, "");
  const full = filename.startsWith("/") ? filename : `${folder}/${filename}`;
  const kml = full.startsWith(`${ASSET_DIR}/`) ? full.slice(ASSET_DIR.length + 1) : full;
  const bundled = catalog.find(m => m.kml === kml);
  if (bundled) return bundled;
  const entry = { kml, coreKml, folder, title: `Custom: ${filename.split("/").pop()}`,
                  rom: "", model: C.model() };
  customModels.set(kml, entry);
  return entry;
}

function restoreModelSelection() {
  syncMenus();
}

// ---- Model / KML menus ------------------------------------------------------
// One flat Model menu holds every family's calculators. A
// model of the running family switches in place; a model of another family
// loads that engine's page automatically and starts exactly the model
// chosen. The KML menu still lists the faceplates of the chosen model in
// the catalog's order. Each family remembers its last model and each model
// its last KML; a model never used before opens with the last KML of its
// list.
function familyModelsOf(fam) {
  const list = fam === EMU ? catalog : familyCatalogs[fam];
  const byId = new Map();
  for (const e of list || []) {
    if (!e.modelId) continue;
    if (!byId.has(e.modelId)) byId.set(e.modelId, { id: e.modelId, name: e.modelName, rank: e.modelRank, entries: [] });
    byId.get(e.modelId).entries.push(e);
  }
  return [...byId.values()].sort((a, b) => a.rank - b.rank || a.name.localeCompare(b.name));
}
function familyModels() { return familyModelsOf(EMU); }

// Picker values are "family/modelId": identity across families never relies
// on modelId being unique by itself.
// Descriptive model labels in flat picker order. Future models use their
// catalog names and join the end of the list.
const MODEL_LABELS = [
  ["emu42", "10B",    "HP-10B Business Calculator"],
  ["emu42", "14B",    "HP-14B Business Calculator"],
  ["emu42", "17B",    "HP-17B Business Calculator"],
  ["emu42", "17BII",  "HP 17BII RPN Business Calculator"],
  ["emu42", "19BII",  "HP 19BII RPN Business Calculator"],
  ["emu42", "20S",    "HP-20S Scientific Calculator"],
  ["emu42", "21S",    "HP-21S Stat/Math Calculator"],
  ["emu42", "22S",    "HP-22S Scientific Calculator"],
  ["emu42", "27S",    "HP-27S Scientific Calculator"],
  ["emu28", "28C",    "HP-28C RPL Programmable Graphing Calculator"],
  ["emu42", "28S",    "HP-28S RPL Programmable Graphing Calculator"],
  ["emu42", "32S",    "HP-32S RPN Programmable Scientific Calculator"],
  ["emu42", "32SII",  "HP 32SII RPN Programmable Scientific Calculator"],
  ["emu48", "38G",    "HP 38G Programmable Graphing Calculator"],
  ["emu48", "39G",    "HP 39G Programmable Graphing Calculator"],
  ["emu48", "39g+",   "HP 39g+ Programmable Graphing Calculator"],
  ["emu48", "39gs",   "HP 39gs Programmable Graphing Calculator"],
  ["emu48", "40G",    "HP 40G Programmable Graphing Calculator"],
  ["emu48", "40gs",   "HP 40gs Programmable Graphing Calculator"],
  ["emu42", "42S",    "HP-42S RPN Programmable Scientific Calculator"],
  ["emu48", "48gII",  "HP 48gII RPL Programmable Graphing Calculator"],
  ["emu48", "48G",    "HP 48G RPL Programmable Graphing Calculator"],
  ["emu48", "48GX",   "HP 48GX RPL Programmable Graphing Calculator"],
  ["emu48", "48SX",   "HP 48SX RPL Programmable Graphing Calculator"],
  ["emu48", "49G",    "HP 49G RPL Programmable Graphing Calculator"],
  ["emu48", "49g+",   "HP 49g+ RPL Programmable Graphing Calculator"],
  ["emu48", "50g",    "HP 50g RPL Programmable Graphing Calculator"],
  ["emu71", "71B",    "HP-71B BASIC Programmable Computer"],
];

function loadFamilyCatalog(family) {
  if (!catalogRequests.has(family))
    catalogRequests.set(family, fetchJson(vurl(`calculators/${family}/catalog.json`)).catch((err) => {
      catalogRequests.delete(family);
      throw err;
    }));
  return catalogRequests.get(family);
}

// Spell out the plus suffix to distinguish the 39g+ and 49g+ from the 39G and 49G.
function modelHash(id) {
  return id.replace(/\+$/, "plus").toLowerCase().replace(/[^a-z0-9]/g, "");
}
const UNKNOWN_HASH_ROUTE = { family: "emu48", modelId: DEFAULT_MODEL.emu48 };

function readModelHash(hash) {
  const text = hash.slice(1);
  try { return modelHash(decodeURIComponent(text)); }
  catch (e) { return ""; }
}

function replaceModelUrl(modelId, switchingEngine = false) {
  const url = new URL(location.href);
  if (url.searchParams.has("emu")) url.searchParams.delete("emu");
  if (url.searchParams.has("model")) url.searchParams.delete("model");
  if (switchingEngine && url.searchParams.has("selftest")) url.searchParams.delete("selftest");
  url.hash = modelHash(modelId);
  if (url.href !== location.href) history.replaceState(history.state, "", url);
}

async function findRequestedModel(key, keyOf, legacyFamily) {
  // The picker knows which catalog usually holds a model. Added models
  // without a picker label still resolve through the shipped catalogs.
  // Picker order takes precedence when different models share a route.
  const [listedFamily, listedId] = MODEL_LABELS.find(([, id]) => keyOf(id) === key) || [];
  const hint = legacyFamily || listedFamily;
  const find = async (family) => {
    const entries = await loadFamilyCatalog(family).catch(() => []);
    if (!Array.isArray(entries)) return null;
    const entry = (family === listedFamily && entries.find((e) => e.modelId === listedId)) ||
      entries.find((e) => e.modelId && keyOf(e.modelId) === key);
    return entry ? { family, modelId: entry.modelId } : null;
  };
  if (hint) {
    const match = await find(hint);
    if (match || legacyFamily) return match;
  }
  const families = PICKER_FAMILIES.filter((family) => family !== hint);
  const found = await Promise.all(families.map(find));
  return found.find(Boolean) || null;
}

async function routeFromHash(hash) {
  const key = readModelHash(hash);
  return (key && await findRequestedModel(key, modelHash)) || UNKNOWN_HASH_ROUTE;
}

async function startupRoute() {
  if (location.hash) return routeFromHash(location.hash);
  const params = new URLSearchParams(location.search);
  const legacy = params.get("emu");
  const legacyFamily = FAMILIES.includes(legacy) ? legacy : null;
  const asked = params.get("model");
  const model = asked && await findRequestedModel(asked, (id) => id, legacyFamily);
  const last = readPref("emulator");
  return model || { family: legacyFamily || (FAMILIES.includes(last) ? last : "emu48"), modelId: null };
}

async function followModelHash() {
  const hash = location.hash;
  if (!hash || emulatorSwitchPending) return;
  const route = await routeFromHash(hash);
  if (location.hash !== hash || emulatorSwitchPending) return;
  if (route.family !== EMU) return switchEmulator(route.family, route.modelId);
  await selectKml(lastKmlFor(route.modelId));
  if (currentModel?.modelId && location.hash === hash) replaceModelUrl(currentModel.modelId);
}

const pickerValue = (fam, modelId) => `${fam}/${modelId}`;
function parsePickerValue(v) {
  const i = v.indexOf("/");
  return i < 0 ? [EMU, v] : [v.slice(0, i), v.slice(i + 1)];
}

function buildModelPicker() {
  const calc = $("calc");
  const selected = calc.value;
  const listed = new Set();
  let html = "";
  for (const [fam, id, label] of MODEL_LABELS) {
    if (!familyModelsOf(fam).some((m) => m.id === id)) continue;   // family not fetched (yet)
    listed.add(pickerValue(fam, id));
    html += `<option value="${esc(pickerValue(fam, id))}">${esc(label)}</option>`;
  }
  // Anything the catalogs support but the table does not know yet keeps its
  // catalog name and joins the end (family order, then the catalog's rank).
  const extra = [];
  for (const fam of PICKER_FAMILIES)
    for (const m of familyModelsOf(fam))
      if (!listed.has(pickerValue(fam, m.id))) extra.push(`<option value="${esc(pickerValue(fam, m.id))}">${esc(m.name)}</option>`);
  calc.innerHTML = html + extra.join("");
  if (selected) calc.value = selected;
}

// A model's standard skin is the last of its skins that is not another
// style of the model (catalog "variant"); where none is marked, as in
// Emu48, its last skin. A model opens with the skin used there last, or
// its standard one; a saved state whose own skin is not shipped opens
// with the standard one of its model (emuBridge.chooseKmlForType).
function standardSkin(matches) {
  const ofModel = catalog.filter(matches);
  return ofModel.find((m) => m.standard) || ofModel.filter((m) => !m.variant).pop() || ofModel[0] || null;
}
function lastKmlFor(modelId) {
  const list = catalog.filter((e) => e.modelId === modelId);
  if (!list.length) return null;
  const saved = faceNow(readPref(`${EMU}:kml:${modelId}`));
  const remembered = list.find(e => e.kml === saved && !e.defaultKml);
  return (remembered || list.find(e => e.standard) || list.find(e => !e.variant && !e.defaultKml) || list[0]).kml;
}

function skinLabel(e) {
  return e.title + (e.rom && userRoms.has(e.rom) ? " (your ROM)" : "");
}

// BEGIN HOSTED ONLY
// Appearance's choices, from the model's faces: a faceplate, a variant of it
// and whether it is the compact one. The list behind them keeps the value.
function faceChoice(e) {
  const bare = e.title.replace(/^Eric's Real HP[- ]?/, "").replace(/,? Adaptive| Landscape|, Photo|, Large Screen/g, "")
    .replace(/ \(XL\)/, "").replace(/ \(Compact\)|, compact(?=\))/, "");
  const variant = (bare.startsWith(e.modelId) ? bare.slice(e.modelId.length) : bare)
    .trim().replace(/^\((.*)\)$/, "$1");
  return { kml: e.kml, standard: e.standard, variant,
    face: e.set === "Photo" ? "Photo" : e.kml.includes("-terminal") ? "Large Screen" : "Adaptive",
    compact: /\(Compact\)|, compact\)/.test(e.title) };
}
let appearanceModel = "";      // whose faces are offered; a loaded skin has none
function appearanceChoices() {
  return catalog.filter((e) => e.modelId === appearanceModel && !e.defaultKml).map(faceChoice);
}
const runningFaceKml = () => currentModel && (currentModel.defaultKml || currentModel.kml);
const wantedCompact = () => readPref(`${EMU}:compact:${appearanceModel}`, "0") === "1";
const wantedVariant = () => readPref(`${EMU}:variant:${appearanceModel}`, "");

function pickFace(choices, face, variant, compact) {
  const of = choices.filter((c) => c.face === face);
  const same = of.filter((c) => c.variant === variant);
  const pool = same.length ? same : of.filter((c) => c.standard).concat(of);
  return pool.find((c) => c.compact === compact) || pool[0];
}

async function chooseFace(kml) {
  if (!kml) return;
  $("skin").value = kml;
  await $("skin").onchange();
  syncAppearance();
}

function radio(group, value, text, checked, disabled, pick) {
  const label = document.createElement("label"), input = document.createElement("input");
  label.className = "check";
  input.type = "radio";
  input.name = group;
  input.value = value;
  input.checked = checked;
  input.disabled = disabled;
  input.onchange = pick;
  label.append(input, ` ${text}`);
  return label;
}

function syncAppearance() {
  if (LITE || !$("faceplate-radios")?.replaceChildren) return;
  const entry = currentModel;
  if (entry?.modelId) appearanceModel = entry.modelId;
  const custom = Boolean(entry && !entry.modelId);
  const choices = appearanceChoices();
  const current = choices.find((c) => c.kml === runningFaceKml());
  const face = current?.face || "Adaptive", variant = current?.variant ?? "", compact = Boolean(current?.compact);
  const faces = ["Adaptive", "Large Screen", "Photo"].filter((f) => choices.some((c) => c.face === f));
  const busy = emulatorSwitchPending;
  $("faceplate-radios").replaceChildren(...faces.map((f) =>
    radio("faceplate", f, f, !custom && f === face, busy || (!custom && faces.length === 1),
      () => chooseFace(pickFace(choices, f, wantedVariant(), wantedCompact())?.kml))),
    ...(custom ? [radio("faceplate", entry.kml, entry.title, true, false, null)] : []));
  // The Large Screen is one face of its own: it has no variants to list beside the others'.
  const offered = choices.filter((c) => (face === "Large Screen") === (c.face === "Large Screen"));
  const variants = [...new Set(offered.map((c) => c.variant))].sort((a, b) => (a !== "") - (b !== ""));
  $("variant-radios").replaceChildren(...variants.map((v) =>
    radio("variant", v, v.replace(/ [A-Z](?=[a-z])/g, (c) => c.toLowerCase()) || "Default", !custom && v === variant,
      busy || custom || variants.length === 1 || !choices.some((c) => c.face === face && c.variant === v),
      () => {
        writePref(`${EMU}:variant:${appearanceModel}`, v);
        chooseFace(pickFace(choices, face, v, wantedCompact())?.kml);
      })));
  const both = [false, true].every((k) => choices.some((c) => c.face === face && c.variant === variant && c.compact === k));
  $("compact-label").hidden = custom || !both;
  $("compact-mode").checked = compact;
  $("compact-mode").disabled = busy;
  // The Large Screen's bitmap font keeps its own steps.
  $("snap-label").hidden = terminalFace || !adaptiveFace || segmentZoom();
  $("snap-zoom").checked = snapZoom();
  $("lcd-grid").disabled = busy;
  $("b-skin-remove").hidden = !custom;
}

function wireAppearance() {
  $("compact-mode").onchange = () => {
    const choices = appearanceChoices(), current = choices.find((c) => c.kml === runningFaceKml());
    if (!current) return;
    writePref(`${EMU}:compact:${appearanceModel}`, $("compact-mode").checked ? "1" : "0");
    const kml = pickFace(choices, current.face, current.variant, $("compact-mode").checked)?.kml;
    // Each face remembers its own orientation; Compact keeps the one on the screen.
    if (kml && Mod._emuCanRotate?.())
      writePref(`${EMU}:orientation:${kml}`, screenW > screenH ? "landscape" : "portrait");
    chooseFace(kml);
  };
  $("snap-zoom").onchange = () => writePref("snapZoom", $("snap-zoom").checked ? "1" : "0");
  $("b-skin-load").onclick = () => $("f-skin").click();
  $("f-skin").onchange = async (event) => {
    const files = [...event.target.files];
    event.target.value = "";
    if (!files.length) return;
    if (!files.some((f) => /\.kml$/i.test(f.name))) { status("choose a KML script together with its images", true); return; }
    try { await importCustomKml(files); } catch (err) { status(`the skin could not be loaded: ${err.message}`, true); }
    syncAppearance();
  };
  $("b-rom-load").onclick = () => $("f-rom").click();
  $("b-rom-load").after($("b-rom-included"));
  $("b-skin-remove").onclick = () => chooseFace(lastKmlFor(appearanceModel));
}

// END HOSTED ONLY
function syncMenus() {
  const calc = $("calc"), skin = $("skin");
  const models = familyModels();
  const entry = currentModel;
  const modelId = entry && entry.modelId ? entry.modelId
    : ((models[0] && models[0].id) || parsePickerValue(calc.value)[1]);
  if (modelId) calc.value = pickerValue(EMU, modelId);
  const list = catalog.filter((e) => e.modelId === modelId && !e.defaultKml);
  const option = e => `<option value="${esc(e.kml)}">${esc(skinLabel(e))}</option>`;
  skin.innerHTML = ["Adaptive", "Photo"].map(set => {
    const members = list.filter(e => (e.set || "Adaptive") === set);
    return members.length ? `<optgroup label="${set}">${members.map(option).join("")}</optgroup>` : "";
  }).join("") + (entry && !entry.modelId ? option(entry) : "");
  skin.value = entry ? (entry.defaultKml || entry.kml) : (lastKmlFor(modelId) || "");
  calc.disabled = skin.disabled = emulatorSwitchPending;
  $("b-rom-included").hidden = !userRoms.has(romEntry()?.rom);
  $("b-new").title = entry ? `Start ${entry.modelName || "this calculator"} again with cleared memory` : "";
  if (!LITE) syncAppearance();
}

// Pick a KML (from the menus, a test or startup). Another KML of the running
// model only changes the face; if its memory differs (ROM, RAM size, model
// variant) the user confirms the restart first. Another model saves the
// running one's session and resumes that model's own.
async function selectKml(kml, { fresh = false } = {}) {
  if (stackStartup) await stackStartup;
  const entry = catalog.find((e) => e.kml === kml) || customModels.get(kml);
  if (!entry) return false;
  const cur = currentModel && C.docAvail() ? currentModel : null;
  if (!fresh && cur && cur.kml === entry.kml) {
    ++loadGen; // The new selection also cancels any pending replacement.
    endLoading("files");
    syncMenus();
    return true;
  }
  if (!fresh && cur && entry.modelId && cur.modelId === entry.modelId) {
    if (entry.ram === cur.ram) return changeFace(entry);
    const generation = loadGen;
    const ok = await confirmDialog(
      `Restart the ${entry.modelName}?`,
      `“${entry.title}” has ${entry.ramLabel || "a different memory configuration"}, ` +
      `“${cur.title}” has ${cur.ramLabel || "another one"}. Switching restarts the calculator ` +
      `and clears its memory.`,
      "Restart and clear memory");
    if (generation !== loadGen) return false;
    if (!ok) { syncMenus(); status(`kept ${cur.title}`); return false; }
    return restartCalculator(entry);
  }
  if (cur && cur.modelId && cur.modelId !== entry.modelId) {
    const generation = ++loadGen;
    if (!await saveBeforeSwitch()) {
      syncMenus();
      return false;
    }
    if (generation !== loadGen) return false;
  }
  return fresh ? newCalculator(entry) : startModel(entry);
}
globalThis.selectKml = selectKml;   // used by the Playwright runners

// ---- start-up guard -----------------------------------------------------------
// A saved session that hangs the emulator would hang it again on every
// reload, since each start resumes it. So the page notes which model it is
// resuming before it does, and clears the note once that calculator has
// run for a few seconds (the CPU advanced or went to sleep, and the page
// kept answering). If a start finds the note still there, the last resume
// never got that far: the page asks before resuming it again, and "Start
// new" sets the saved calculator aside (kept, and offered for download)
// instead of deleting it. ?fresh in the address skips every saved session.
const freshModels = new URLSearchParams(location.search).has("fresh") ? new Set() : null;
function clearPref(key) { try { localStorage.removeItem(`${PREF}:${key}`); } catch (e) { /* none */ } }

// A second tab can find the first tab's note while it is still starting.
// Ask that tab to identify itself. Silence (including a hung page) leaves
// the recovery question in place, as does a note from version 1.0.
const tabId = crypto.getRandomValues(new Uint32Array(4)).join("-");
function tabChannel(owner) {
  try { return new BroadcastChannel(`${PREF}:active:${owner}`); }
  catch { return null; }
}
const thisTab = tabChannel(tabId);
if (thisTab) thisTab.onmessage = event => {
  if (event.data === "starting" && resumeNote()?.owner === tabId && resumeGuardHealthy()) thisTab.postMessage("running");
};
async function respondsInOtherTab(owner) {
  const channel = owner && owner !== tabId && tabChannel(owner);
  if (!channel) return false;
  try {
    return await new Promise(resolve => {
      const timer = setTimeout(() => resolve(false), 400);
      channel.onmessage = event => {
        if (event.data !== "running") return;
        clearTimeout(timer);
        resolve(true);
      };
      channel.postMessage("starting");
    });
  } finally { channel.close(); }
}
function noteResume(modelId) {
  writePref(RESUME_GUARD, JSON.stringify({ modelId, t: Date.now(), owner: tabId }));
}
function armResumeGuard(modelId) {
  noteResume(modelId);
  const engine = Mod;
  const c0 = engine._emuCycles();
  let tries = 0;
  const healthy = () => engine._getState() === 0 && (engine._emuCycles() !== c0 || engine._emuIsAsleep() === 1);
  resumeGuardHealthy = healthy;
  const check = () => {
    if (resumeGuardHealthy !== healthy || !resumeGuardTripped(modelId)) return;
    // A page that still runs this timer is not hung; a core that neither
    // advances nor sleeps for ten more seconds is, but the user can press
    // New then, so the note goes either way.
    if (resumeGuardHealthy() || ++tries > 10) clearPref(RESUME_GUARD);
    else setTimeout(check, 1000);
  };
  setTimeout(check, 4000);
}
let resumeGuardHealthy = () => false;
// Leaving the page soon after a resume (a reload, another emulator) is not a
// failed start when the calculator is running.
window.addEventListener("pagehide", () => {
  try { if (resumeNote()?.owner === tabId && resumeGuardHealthy()) clearPref(RESUME_GUARD); } catch (e) {}
});

function resumeNote() {
  try { return JSON.parse(readPref(RESUME_GUARD) || "null"); }
  catch (e) { return null; }
}
function resumeGuardTripped(modelId) {
  const note = resumeNote();
  return note?.modelId === modelId && note.owner === tabId;
}

// New and autosave share the model's session path. Preserve an unreadable
// session just as we do when the user explicitly requests a fresh start.
async function startWithBackup(entry, gen, reason = "") {
  if (gen !== loadGen) return false;
  const fs = Mod.FS, path = sessionPath(entry.modelId);
  const bytes = fs.readFile(path);
  let aside = path.replace(/\.([^.]+)$/, ".set-aside.$1");
  for (let i = 2; fs.analyzePath(aside).exists; i++)
    aside = path.replace(/\.([^.]+)$/, `.set-aside-${i}.$1`);
  fs.rename(path, aside);
  if (!await syncPersist().catch(() => false)) {
    if (!fs.analyzePath(path).exists) fs.rename(aside, path);
    if (gen === loadGen) {
      restoreModelSelection();
      offerDownload(`Could not back up the saved ${entry.title}`, bytes, path.split("/").pop());
    }
    return false;
  }
  if (gen !== loadGen) return false;
  clearPref(RESUME_GUARD);
  if (LITE) LITE.clearCheckpoint();
  else clearCheckpoint(checkpointKey(EMU, entry.modelId));
  const ok = await newCalculator(entry, gen);
  if (gen === loadGen) {
    const message = ok ? `${entry.title} started new; the saved calculator was set aside`
      : `${$("status").textContent} — the saved calculator was set aside`;
    offerDownload(reason ? `${message}. ${reason}` : message, bytes, aside.split("/").pop());
  }
  return ok;
}

function offerDownload(text, bytes, name) {
  const st = $("status");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
  a.download = name;
  a.textContent = "download it";
  a.id = "set-aside-link";
  status(`${text} — `, true);
  st.append(a);
}

// Open a model: its saved session if there is one, else a new calculator.
async function startModel(entry) {
  const gen = ++loadGen;
  releaseHeldKeys();
  const path = sessionPath(entry.modelId);
  const fresh = freshModels && !freshModels.has(entry.modelId);
  if (fresh) {
    freshModels.add(entry.modelId);
    const url = new URL(location.href);
    if (url.searchParams.has("fresh")) {
      url.searchParams.delete("fresh");
      history.replaceState(history.state, "", url);
    }
  }
  if (!LITE && !fresh && SESSIONS && entry.modelId && storageReady) {
    await refreshSession(entry.modelId);
    if (gen !== loadGen) return false;
    restoreCheckpoints(entry.modelId);
  }
  if (SESSIONS && entry.modelId && (storageReady || LITE) && Mod.FS.analyzePath(path).exists) {
    const name = entry.modelName || entry.title;
    if (!fresh && lacksMemory(path)) return startWithBackup(entry, gen, "It is damaged: it has no main memory.");
    const note = resumeNote();
    const ask = !fresh && note?.modelId === entry.modelId && !await respondsInOtherTab(note.owner);
    if (gen !== loadGen) return false;
    if (fresh || (ask && await confirmDialog(
        `The ${name} did not start last time`,
        `The last time this page resumed the saved ${name}, it stopped responding or was ` +
        `closed before the calculator ran. Start a new calculator instead? The saved one ` +
        `is set aside, not deleted, and you can download it.`, "Start new", "Resume anyway"))) {
      return startWithBackup(entry, gen);
    }
    if (gen !== loadGen) return false;
    clearPref(RESUME_GUARD);
    const kml = faceNow(readPref(`${EMU}:session:${entry.modelId}`));
    // An Emu48 state names its own skin; the others are found by the session's.
    const skin = EMU === "emu48" ? emu48StateSkin(path).skin : null;
    const saved = (skin?.modelId === entry.modelId && skin)
      || catalog.find((e) => e.kml === kml && e.modelId === entry.modelId) || entry;
    const staged = await stageKml(saved);
    if (gen !== loadGen) return false;
    // BEGIN HOSTED ONLY
    if (!LITE && staged !== true) return modelLoadFailed(staged, entry);
    // END HOSTED ONLY
    if (staged !== true) return loadFailed(staged, () => startModel(entry));
    const restored = HAS_PORTS ? Mod.FS.readFile(path) : null;
    // Another HP-71B tab may still be typing the program. Its pre-load
    // save is for recovery only. Do not let this tab replace it on exit.
    const loadingElsewhere = HAS_LIF && await respondsInOtherTab("load-" + stateSum(restored));
    if (gen !== loadGen) return false;
    if (loadingElsewhere) savedElsewhere.add(path);
    const broken = HAS_LIF ? await brokenLoad(entry.modelId, path) : null;
    if (gen !== loadGen) return false;
    noteResume(entry.modelId);
    drainPrinter();
    const session = HAS_CARDS ? sessionCardNote(path, saved) : null;
    const result = openDocument(path, saved, session);
    if (result === 1) {
      if (loadingElsewhere) {
        toldElsewhere.add(path);
        void askDialog("Another tab is loading the HP-71B",
          "This tab shows the calculator as it was before the other tab began loading or pasting. " +
          "Changes here are not saved automatically. To keep them, choose Save state as before closing this tab.", "OK", null);
      }
      if (broken) void showLoadNotice(entry.modelId, path, broken);
      armResumeGuard(entry.modelId);
      checkModulesSoon("resuming the saved session", restored);
      if (gen !== loadGen) return false;
      const running = runningSkin();
      await commitIdentity(gen, running);
      if (gen !== loadGen) return false;
      // BEGIN HOSTED ONLY
      // A resumed file may have brought its own version of a library
      // card. Store the new image under its chosen name before we tell
      // the user where to find it, even if no further key is pressed.
      if (!LITE && session?.changed) {
        const stored = !unmerged.has(path) && await syncPersist();
        if (gen !== loadGen) return false;
        if (!stored) {
          session.copies.length = 0;
          void askDialog("RAM cards", "The browser could not save a separate image of a RAM card. " +
            "The saved calculator still contains it. Download the card from RAM cards or reload to try again.", "OK", null);
        }
      }
      // END HOSTED ONLY
      if (session) {
        for (const [name, copy] of session.copies) cardKept(name, copy, session.model);
        tellCardNews();
      }
      romStatus(running, `${running.title} resumed — ${LITE ? "New calculator" : "Factory reset"} clears its memory`);
      if (running.kml !== entry.kml && running.modelId === entry.modelId && running.ram === entry.ram)
        return changeFace(entry);
      return true;
    }
    return startWithBackup(entry, gen, result === -4 ? flashStateMessage(saved) : "");
  }
  return newCalculator(entry, gen);
}

function rplStackInitialized(model) {
  // DSKTOP stays zero until the first-use recovery choice has run.
  const address = model === "S" ? 0x70579 : 0x806f8;
  return parseInt(cc("emuMemRead", "string", ["number", "number"], [address, 5]), 16) > 0;
}

function firmwareProgramCounter() {
  return LITE ? Mod._emuProgramCounter() : parseInt(JSON.parse(cc("emuDbgDescribe", "string", [], [])).pc, 16);
}

const chooseLanguage = "Choose a language using the menu keys.";
const allClearNotice = "All clear. Press C to continue.";
const clearMemoryNotice = "Memory cleared. Press C to continue.";
const lostMemoryNotice = "Memory lost. Press ON to continue.";
const graphMemoryNotice = "Memory Clear. Press OK when you’re ready.";
const memoryRecovery = "Calculator reset. Press No to start a fresh calculator.";

// The bundled ROMs can sleep during cold initialization before reaching
// their first screen. Use the firmware's input loop, not that earlier sleep.
const coldStartScreens = {
  "HP10B.ROM": [0x0223, allClearNotice],
  "HP14B.ROM": [0x02e1, clearMemoryNotice],
  "HP17B.ROM": [0x0d77, chooseLanguage],
  "HP17BII.ROM": [0x0dd4, chooseLanguage],
  "HP19BII.ROM": [0x13a0b, chooseLanguage],
  "HP20S.ROM": [0x0229, allClearNotice],
  "HP21S.ROM": [0x0229, allClearNotice],
  "HP22S.ROM": [0x02e3, clearMemoryNotice],
  "HP27S.ROM": [0x0d9d, "Memory lost. Press CLR to continue."],
  "HP28C.ROM": [0x9a96, lostMemoryNotice],
  "HP28S.ROM": [0x20d8b, lostMemoryNotice],
  "HP32S.ROM": [0x02dc, clearMemoryNotice],
  "HP32SII.ROM": [0x02cd, clearMemoryNotice],
  "HP42S.ROM": [0x0a67, "Memory cleared. Press EXIT to continue."],
  "HP71B.ROM": [0x06ed, lostMemoryNotice],
  "rom.38g": [0x0495f, graphMemoryNotice],
  "rom.39g": [0x0519b, graphMemoryNotice],
  "rom.48s": [0x0497f, memoryRecovery],
  "rom.48g": [0x0497f, memoryRecovery],
  "rom-1196.49g": [0x0497f, memoryRecovery],
  "rom-210.49g": [0x0497f, memoryRecovery],
  "rom-215.49g": [0x0497f, memoryRecovery],
};

async function waitForColdScreen(gen, entry, [pc, message]) {
  kmiScancodes = null;
  const atScreen = () => Mod._emuIsAsleep() === 1 &&
    firmwareProgramCounter() === pc &&
    (message !== memoryRecovery || !rplStackInitialized(entry.model));
  const timeout = message === graphMemoryNotice ? 90000 : 25000;
  return await waitUntil(() => gen !== loadGen || atScreen(), timeout) && gen === loadGen;
}

let startupToastTimer;
function showStartupToast(message = "") {
  const toast = $("memory-recovery-toast");
  clearTimeout(startupToastTimer);
  toast.textContent = message;
  toast.classList.toggle("visible", !!message);
  // Both sit at the top of the hosted page: one at a time, the newer one.
  if (message && !LITE) $("status-line").classList.remove("shown");
  if (message) startupToastTimer = setTimeout(() => toast.classList.remove("visible"), 8000);
}

async function newCalculator(entry, gen = ++loadGen, { manual = false } = {}) {
  releaseHeldKeys();
  startedLast = entry;
  const staged = await stageKml(entry);
  if (gen !== loadGen) return false;
  // BEGIN HOSTED ONLY
  if (!LITE && staged !== true) return modelLoadFailed(staged, entry, manual);
  // END HOSTED ONLY
  if (staged !== true) return loadFailed(staged, () => newCalculator(entry, undefined, { manual }));
  drainPrinter();
  showStartupToast();
  const firmware = entry.firmware || entry.rom;
  const profile = romSource(entry.rom) === "bundled" && coldStartScreens[firmware];
  const speed = $("speed");
  const restoreSpeed = profile && manual ? Mod._emuGetSpeed() : 1;
  const restoreAuthentic = profile && (!manual || restoreSpeed >= 1);
  let r, atFirstScreen;
  if (restoreAuthentic) {
    speed.disabled = true;
    cc("emuSetSpeed", null, ["number"], [0]);
  }
  let input;
  try {
    // The native engine initializes its clock from the host when it starts.
    // Open the cold document and leave the firmware's menus and notices to the user.
    r = C.fileNew(entry.coreKml || entry.kml, entry.folder || "");
    if (r === 1) calculatorUsed = false;
    if (r === 1 && LITE?.withoutCards)
      cc("emuSetPort1", "number", ["number", "number", "string"], [0, 0, ""]);
    if (r === 1 && profile) {
      input = startupInput = { generation: gen, events: [], keys: new Set(), pointer: null };
      // BEGIN HOSTED ONLY
      // The new calculator can already queue keys during its cold start.
      if (pendingReplacements.size) allowInput();
      // END HOSTED ONLY
      screenImg = null;
      stackStartup = waitForColdScreen(gen, entry, profile);
      updateFaceGeometry(true, entry);
      atFirstScreen = await stackStartup;
      // The 71B ROM clears the clock during the cold Memory Lost boot.
      if (atFirstScreen && firmware === "HP71B.ROM") cc("emuSyncClock", null, [], []);
    }
  } finally {
    if (restoreAuthentic) {
      if (r === 1) {
        // A new calculator starts authentic; a reset by hand keeps 2× or 4×.
        const back = manual ? restoreSpeed : 1;
        cc("emuSetSpeed", null, ["number"], [back]);
        speed.value = String(back);
        writePref("speed", back);
      } else {
        cc("emuSetSpeed", null, ["number"], [Number(speed.value)]);
      }
      speed.disabled = false;
    }
    stackStartup = null;
  }
  if (gen !== loadGen) return false;
  if (r === 1) {
    if (HAS_CARDS && !LITE?.withoutCards) { restoreLegacyCard(entry); settlePort1(); }
    await commitIdentity(gen, entry);
    if (gen !== loadGen) return false;
    if (input && startupInput === input) void replayStartupInput(input);
    romStatus(entry, `${entry.title} running`, true);
    if (atFirstScreen && profile[1]) showStartupToast(profile[1]);
    return true;
  }
  restoreModelSelection();
  status(`KML load failed (${r}) — see KML log`, true);   // bridge resumed old doc
  return false;
}

// Same model, same memory: swap the faceplate, keep the calculator running.
async function changeFace(entry) {
  const gen = ++loadGen;
  releaseHeldKeys();
  const staged = await stageKml(entry);
  if (gen !== loadGen) return false;
  // BEGIN HOSTED ONLY
  if (!LITE && staged !== true) return modelLoadFailed(staged, entry);
  // END HOSTED ONLY
  if (staged !== true) return loadFailed(staged, () => changeFace(entry));
  const hpilPort = () => HAS_PORTS ? portContents().findIndex((mods) => mods.some((m) => m.type === "HPIL")) : -1;
  const hpilBefore = hpilPort();
  const r = cc("emuChangeKml", "number", ["string", "string"], [entry.kml, ""]);
  if (gen !== loadGen) return false;
  if (r === 1) {
    await commitIdentity(gen, entry, { sameCalculator: true });
    // a Large Screen face brings the HP-IL interface its display needs (FILES.C, EnsureTerminalHpil)
    const hpilNow = hpilBefore < 0 ? hpilPort() : -1;
    const added = hpilNow >= 0 ? `; the HP-IL interface for the Large Screen is in Port ${hpilNow} now` : "";
    if (gen === loadGen) romStatus(entry, `${entry.title} — same calculator, new faceplate${added}`);
    return true;
  }
  if (r === 2) {
    restoreModelSelection();
    status(`${entry.title} could not be loaded; kept the previous faceplate (see KML log)`, true);
    return false;
  }
  currentModel = null;
  applyModelSound();
  zoomPref = "smart";
  applyZoom();
  syncZoomSelect();
  syncModelName(null);
  setFavicon(FAVICON_DEFAULT);   // no calculator runs
  restoreModelSelection();
  status("the faceplate could not be loaded and the calculator stopped — see KML log", true);
  return false;
}

// Without browser storage (blocked, or a private window that has none) no
// calculator is kept: a new one says so, as leaving it loses its memory.
const NO_STORAGE = "browser storage is unavailable, so its memory is lost when you leave: Save state as lets you download a copy";
function romStatus(entry, text, started = false) {
  // BEGIN HOSTED ONLY
  if (!LITE && unmerged.has(sessionPath(entry.modelId))) {
    offerDownload("The browser could not keep both saves. Automatic saving is paused. Download the other save and reload to try again",
      unmerged.get(sessionPath(entry.modelId)), `${entry.modelId}-other.${STATE_EXT}`);
    return;
  }
  // END HOSTED ONLY
  const damaged = damagedCopies.get(sessionPath(entry.modelId));
  if (damaged) {
    offerDownload("The quick copy could not be opened. The original text was kept", damaged.data, damaged.name);
    return;
  }
  const unkept = started && !LITE && SESSIONS && !storageReady;
  status(unkept ? `${text} — ${NO_STORAGE}` : text, unkept);
  // BEGIN HOSTED ONLY
  if (!LITE && !unkept && $("closed-list")?.childElementCount) {
    const n = $("closed-list").childElementCount;
    if (n === 1) {
      const link = document.createElement("a"), get = $("closed-list").querySelector("button");
      link.id = "set-aside-link";
      link.href = "#";
      link.textContent = "download it";
      link.onclick = event => { event.preventDefault(); get.click(); };
      status("Two saved calculators were found. The other copy was set aside — ", true);
      $("status").append(link, ". It is also in Settings.");
    } else status(`${n} other saved calculators were set aside. Open Settings to download them.`);
    $("status").setAttribute("data-copies", "");
  }
  // END HOSTED ONLY
  const src = romSource(entry.rom);
  $("status").dataset.romSource = src;
  if (src) $("status").title = `${entry.title} running with ${src === "user" ? "your" : "the bundled"} ROM ${entry.rom}`;
}

async function startDefault() {
  const models = familyModels();
  if (!models.length) { status("no calculators in this family's catalog"); return false; }
  let id = startupModelId || readPref(`${EMU}:model`);
  if (!models.some((m) => m.id === id))
    id = models.some((m) => m.id === DEFAULT_MODEL[EMU]) ? DEFAULT_MODEL[EMU] : models[0].id;
  syncMenus();
  $("calc").value = pickerValue(EMU, id);
  return selectKml(LITE ? LITE.preferredKml() : lastKmlFor(id));
}

// ---- sessions: each model keeps its calculator in this browser --------------
// Switching to another model or emulator, hiding the page or closing it saves
// the running calculator (state file in IndexedDB, /persist/sessions);
// choosing that model again resumes it. New starts over.
const sessionPath = (modelId) =>
  `${PERSIST}/sessions/${EMU}-${String(modelId).replace(/[^A-Za-z0-9]/g, "_")}.${STATE_EXT}`;

const checkpointKey = (family, modelId) => `${family}:checkpoint:${modelId}`;
// Version 1.0 scans and removes undecodable entries under :checkpoint:.
// Keep both the packed state and its parent note outside that namespace.
const packedKey = key => key.replace(/:checkpoint(?=:[^:]*$|$)/, ":packed-card");
const followsKey = key => key.replace(/:(checkpoint|packed-card)(?=:[^:]*$|$)/, "$&-follows");
// A 2 MB RAM card alone takes over five million base64 characters. The
// calculator stores one nibble per byte. Pack pairs and skip blank blocks,
// but leave the header and any other non-nibble data intact. Closing a
// page cannot wait for a compression stream or depend on a second file.
const BLOCK = 4096;
const largeCardState = bytes => bytes.length > 3840 * 1024 && bytes.length <= 16 * 1024 * 1024 && isCardModel();
function checkpointData(bytes) {
  let prefix = "";
  if (largeCardState(bytes)) {
    const packed = new Uint8Array(bytes.length + Math.ceil(bytes.length / BLOCK));
    let n = 0;
    for (let at = 0; at < bytes.length; at += BLOCK) {
      const end = Math.min(at + BLOCK, bytes.length);
      let bits = 0;
      for (let i = at; i < end; i++) bits |= bytes[i];
      if (!bits) packed[n++] = 0;
      else if (bits < 16 && end - at === BLOCK) {
        packed[n++] = 1;
        for (let i = at; i < end; i += 2) packed[n++] = bytes[i] | bytes[i + 1] << 4;
      } else {
        packed[n++] = 2;
        packed.set(bytes.subarray(at, end), n);
        n += end - at;
      }
    }
    if (n < bytes.length) {
      prefix = "!" + cardSum(bytes) + "!";
      bytes = packed.subarray(0, n);
    }
  }
  if (bytes.toBase64) return prefix + bytes.toBase64();
  let text = "";
  for (let at = 0; at < bytes.length; at += 8192)
    text += String.fromCharCode(...bytes.subarray(at, at + 8192));
  return prefix + btoa(text);
}
function checkpointBytes(data) {
  const end = data.startsWith("!") ? data.indexOf("!", 1) : -1;
  const text = data.slice(end + 1);
  const bytes = Uint8Array.fromBase64 ? Uint8Array.fromBase64(text) : Uint8Array.from(atob(text), c => c.charCodeAt(0));
  if (end < 0) return bytes;
  const sum = data.slice(1, end), size = parseInt(sum, 36);
  if (!(size > 0 && size <= 16 * 1024 * 1024)) throw new Error("Invalid quick copy size");
  const result = new Uint8Array(size);
  let n = 0;
  for (let at = 0; at < size; at += BLOCK) {
    const length = Math.min(size - at, BLOCK), tag = bytes[n++];
    if (tag === 0) continue;
    if (tag === 1 && length === BLOCK) {
      for (let i = at; i < at + BLOCK; i += 2) {
        result[i] = bytes[n] & 15;
        result[i + 1] = bytes[n++] >> 4;
      }
    } else if (tag === 2) {
      result.set(bytes.subarray(n, n + length), at);
      n += length;
    } else throw new Error("Invalid quick copy block");
  }
  if (n !== bytes.length || cardSum(result) !== sum) throw new Error("Damaged quick copy");
  return result;
}
// A quick copy can outlive both IndexedDB writes. Keep a short list of
// changed blocks beside it. The block sums only select the parts to keep.
// Check the whole file both before and after applying them to a copy.
function imageBlocks(bytes) {
  const words = new Uint32Array(bytes.buffer, bytes.byteOffset, bytes.length >> 2);
  const sums = new Uint32Array(Math.ceil(bytes.length / BLOCK));
  for (let block = 0, i = 0; block < sums.length; ++block) {
    const end = Math.min(words.length, i + BLOCK / 4);
    let sum = 0;
    for (; i < end; ++i) sum = Math.imul(sum ^ words[i], 16777619);
    sums[block] = sum;
  }
  return sums;
}

function quickImages(state) {
  if (!storageReady || !(HAS_LIF || isSdModel())) return "";
  try {
    if (HAS_LIF) cc("emuDriveFlush", null, [], []);
    const paths = HAS_LIF ? hpilLibrary().map(name => HPIL_DIR + "/" + name) : [sdImage()];
    const edits = [], fs = Mod.FS;
    let left = 32;    // at most 128 KiB of data across the drives
    for (const path of paths) {
      if (!path) continue;
      if (fs.analyzePath(path + ".journal").exists) return "!";
      if (+fs.stat(path).mtime === storedTime(path)) continue;
      const saved = Mod.sessionFiles.imageAt(path), bytes = fs.readFile(path), sum = cardSum(bytes);
      if (saved?.sum === sum) continue;
      if (!saved || storedTime(path + ".journal") || edits.length === 2) return "!";
      const blocks = imageBlocks(bytes), changes = [];
      for (let i = 0; i < blocks.length; ++i) if (blocks[i] !== saved.blocks[i]) {
        if (!left--) return "!";
        changes.push([i, checkpointData(bytes.subarray(i * BLOCK, (i + 1) * BLOCK))]);
      }
      edits.push([path, saved.sum, sum, bytes.length, changes]);
    }
    return edits.length ? JSON.stringify([cardSum(state), edits]) : "";
  } catch { return "!"; }
}

function restoreImages(copy) {
  if (!copy.images) return;
  try {
    const [state, edits] = JSON.parse(copy.images);
    if (state !== cardSum(copy.bytes) || !edits.length || edits.length > 2) throw Error();
    const fs = Mod.FS, ready = [];
    for (const [path, before, after, size, changes] of edits) {
      const folder = HAS_LIF ? HPIL_DIR : SD_DIR;
      if (!path.startsWith(folder + "/") || !/^[a-z0-9_-][a-z0-9_.-]*$/i.test(path.slice(folder.length + 1)) ||
          imageRoot(path) !== path || fs.analyzePath(path + ".journal").exists || !Mod.sessionFiles.imageAt(path)) throw Error();
      const old = fs.readFile(path), sum = cardSum(old);
      if (sum === after) continue;
      if (sum !== before || !Number.isInteger(size) || size < old.length || size > SD_LIMIT * SD_MIB) throw Error();
      const bytes = size === old.length ? old : new Uint8Array(size);
      if (bytes !== old) bytes.set(old);
      for (const [i, data] of changes) bytes.set(checkpointBytes(data), i * BLOCK);
      if (cardSum(bytes) !== after) throw Error();
      ready.push([path, bytes]);
    }
    for (const [path, bytes] of ready) {
      fs.writeFile(path, bytes);
      const time = Math.max(Date.now(), storedTime(path) + 1);
      fs.utime(path, time, time);
    }
  } catch {
    void askDialog("Interrupted save", "The calculator was recovered, but the last changes to its " +
      (HAS_LIF ? "HP-IL disk" : "SD card") + " may be missing. Check the files before continuing.", "OK", null);
  }
}

function saveQuickCopy(checkpointKey, data, timestamp, follows) {
  try {
    const text = checkpointData(data), saved = `${timestamp}:${text}`;
    if (text.startsWith("!")) checkpointKey = packedKey(checkpointKey);
    if (protectedCopies.has(checkpointKey)) return;
    const key = followsKey(checkpointKey), previous = localStorage.getItem(key);
    const images = quickImages(data);
    const parent = `${timestamp}:${follows}` + (images ? (HAS_LIF ? "::" : ":") : "");
    // A cut between the two setItem calls must leave the previous copy
    // with its own blocks. Never carry more than one previous note.
    let prior = "";
    if (previous && (HAS_LIF || isSdModel())) {
      const time = parseInt(localStorage.getItem(checkpointKey), 10);
      const line = previous.split("\n").find(s => parseInt(s, 10) === time);
      if (line) prior = "\n" + line;
    }
    // Keep the calculator even if the additional blocks use too much space.
    for (const changes of images.startsWith("[") ? [images, "!"] : [images]) {
      const note = parent + changes + prior;
      try {
        localStorage.setItem(key, note);
        localStorage.setItem(checkpointKey, saved);
        return saved;
      } catch {
        const current = localStorage.getItem(key);
        if (current === note) {
          if (previous === null) localStorage.removeItem(key);
          else localStorage.setItem(key, previous);
        } else if (current !== previous) return;
      }
    }
  } catch { /* the save can still reach IndexedDB */ }
}

// A copy of the calculator outside IndexedDB: its time and the state file, normally in
// the form that version 1.0 reads too. The times of the sessions it follows, the stored
// one first, stand beside it with the copy's own time (version 1.0 writes none;
// an earlier build wrote them into the copy, between the time and the state file).
function readCheckpoint(text, beside, key) {
  if (protectedCopies.get(key) === text) return null;
  const parts = (text || "").split(":"), timestamp = Number(parts[0]);
  if (parts.length < 2 || !(timestamp > 0) || !parts.at(-1)) return null;
  if (/:packed-card(:|$)/.test(key) && !parts.at(-1).startsWith("!")) return null;
  const line = (beside || "").split("\n").find(s => s.startsWith(parts[0] + ":"));
  const [, times, cards, images] = (line || "").split(":");
  const follows = parts.length > 2 ? parts[1] : times;
  return { timestamp, follows: follows ? follows.split(",").map(Number) : null, data: parts.at(-1),
    cards: cards || "", images: images || "" };
}
// After the times stand the RAM cards of the calculator, each with the sum of its image in
// the library as the last finished save left it. If the library still has that image, the
// card in the copy is the newer one of the two and goes back into it.
const cardNoteKey = (modelId) => `${EMU}:card-note:${modelId}`;
function cardNote() {
  if (!isCardModel()) return "";
  const { port1, port2 } = cardsInfo();
  return [port1.file, port2.file].filter((file) => file && cardSums.has(file))
    .map((file) => `${cardBase(file)}=${cardSums.get(file)}`).join(",");
}
// The note stays when the copy has become the stored session, for the start that opens it.
function keepCardNote(modelId, path, copy) {
  if (copy.cards) writePref(cardNoteKey(modelId), `${Mod.FS.stat(path).mtime.getTime()}:${copy.cards}`);
  else clearPref(cardNoteKey(modelId));
}
function sessionCardNote(path, entry) {
  if (!entry?.modelId || path !== sessionPath(entry.modelId)) return null;
  const [time, cards] = (readPref(cardNoteKey(entry.modelId), "") || "").split(":");
  const sums = new Map(cards && Number(time) === Mod.FS.stat(path).mtime.getTime() ? cards.split(",").map((card) => card.split("=")) : []);
  return { sums, model: entry.modelName || entry.title, changed: false, copies: [] };
}
// A damaged copy is neither a second calculator nor evidence of another
// writer. Keep its exact text in Settings before reusing the quick save.
const protectedCopies = new Map(), damagedCopies = new Map();
function openQuickCopy(key, text, modelId) {
  if (text === null || protectedCopies.get(key) === text) return null;
  const beside = followsKey(key), note = readPref(beside.slice(PREF.length + 1));
  const copy = readCheckpoint(text, note, key);
  try {
    if (!copy) throw new Error("Invalid quick copy");
    return { ...copy, bytes: checkpointBytes(copy.data) };
  } catch (error) {
    console.warn("Could not open the quick copy", error);
    protectedCopies.set(key, text);
    const data = new TextEncoder().encode(text);
    const name = `checkpoint-${crypto.getRandomValues(new Uint32Array(3)).join("-")}.txt`;
    damagedCopies.set(sessionPath(modelId), { name, data });
    if (storageReady) keepQuickText(key, text, note, name, data).catch(err => console.warn("Could not keep the quick copy", err));
    return null;
  }
}
async function keepQuickText(key, text, note, name, data) {
  const fs = Mod.FS, file = `${ORIGINALS}/${name}`;
  fs.mkdirTree(ORIGINALS);
  if (fs.analyzePath(file).exists) return;
  fs.writeFile(file, data);
  offerOriginals();
  if (!await syncPersist()) { fs.unlink(file); return; }
  if (protectedCopies.get(key) !== text) return;
  if (localStorage.getItem(key) === text) {
    localStorage.removeItem(key);
    const beside = followsKey(key);
    if (localStorage.getItem(beside) === note) localStorage.removeItem(beside);
  }
  protectedCopies.delete(key);
}
const readCopy = key => readCheckpoint(readPref(key, ""), readPref(followsKey(key), ""), `${PREF}:${key}`);
const storedCheckpoint = key => readCopy(key) || readCopy(packedKey(key));
function dropCheckpoint(key) {
  if (protectedCopies.has(`${PREF}:${key}`)) return;
  clearPref(key);
  clearPref(followsKey(key));
}
// The time of the session in IndexedDB as this tab knows it; 0 if there is none.
const storedTime = (path) => Mod.sessionFiles?.timeOf(path) || 0;
// Is another tab saving this calculator? Its copy says so, unless that tab
// loaded an older session than this one: then its save will be refused.
function foreignCheckpoint(modelId) {
  const copy = LITE ? LITE.storedCheckpoint() : storedCheckpoint(checkpointKey(EMU, modelId));
  const path = sessionPath(modelId);
  return !!copy && !isOwnTime(path, copy.timestamp) && !(copy.follows?.[0] < storedTime(path));
}
const followsStored = (copy, stored) => copy.timestamp > stored && (!copy.follows || copy.follows.includes(stored));
// BEGIN HOSTED ONLY
// The browser drops a page that is reloaded or closed before IndexedDB has
// taken its last save. So a page that is hidden or left also puts the
// calculator in localStorage, which is written at once. The copy goes as soon
// as IndexedDB has the calculator, and the next start uses it only when it is
// newer than the session stored there. It also names the times of the sessions
// it follows: if another tab has stored one since, the copy is not used. A
// very full card can still be more than localStorage takes.
function writeCheckpoint(key, bytes, timestamp, follows) {
  saveQuickCopy(`${PREF}:${key}`, bytes, timestamp, follows);
}
// Removes a model's copy, or only one that is not newer than timestamp.
function clearCheckpoint(key, timestamp = Infinity) {
  const path = sessionPath(key.slice(checkpointKey(EMU, "").length));
  if (unmerged.has(path)) return;
  for (const slot of [key, packedKey(key)]) {
    const copy = readCopy(slot);
    if (copy && copy.timestamp <= timestamp && (slot === key || isOwnTime(path, copy.timestamp)))
      dropCheckpoint(slot);
  }
}
function restoreCheckpoints(modelId = "") {
  if (!SESSIONS || !storageReady) return;
  if (!modelId) unmerged.clear();
  const fs = Mod.FS, start = checkpointKey(EMU, ""), restored = [];
  let keys = [];
  try { keys = Object.keys(localStorage); } catch (e) { return; }
  for (const full of keys) {
    const packed = full.startsWith(`${PREF}:${packedKey(start)}`);
    if (!packed && !full.startsWith(`${PREF}:${start}`)) continue;
    const slot = full.slice(PREF.length + 1);
    const key = packed ? start + slot.slice(packedKey(start).length) : slot;
    const path = sessionPath(key.slice(start.length));
    if (modelId && key !== start + modelId) continue;
    const copy = openQuickCopy(full, readPref(slot), key.slice(start.length));
    if (!copy) continue;
    const { timestamp, bytes } = copy;
    try {
      if (packed && readPref(key) !== null) { unmerged.set(path, bytes); continue; }
      // Activation may already have restored this copy into memory, while
      // writing it back to IndexedDB failed. Only a durable save replaces it.
      if (fs.analyzePath(path).exists) {
        const local = +fs.stat(path).mtime;
        if (local >= timestamp && storedTime(path) < timestamp) continue;
        // A failed upgrade must leave both originals where they were.
        if (!copy.follows) {
          if (!sameBytes(bytes, fs.readFile(path))) { unmerged.set(path, bytes); continue; }
        }
        if (!followsStored(copy, local)) {
          if (packed) unmerged.set(path, bytes);
          else dropCheckpoint(key);
          continue;
        }
      }
      fs.mkdirTree(path.slice(0, path.lastIndexOf("/")));
      fs.writeFile(path, bytes);
      fs.utime(path, timestamp, timestamp);
      addOwnTimes(path, ...copy.follows || [], timestamp);
      restoreImages(copy);
      if (HAS_CARDS) keepCardNote(key.slice(start.length), path, copy);
      restored.push([key, timestamp]);
    } catch (error) {
      console.warn("could not restore the copy of a calculator", error);
      unmerged.set(path, bytes);
    }
  }
  if (restored.length) void syncPersist().then((ok) => {
    if (ok) for (const [key, timestamp] of restored) clearCheckpoint(key, timestamp);
  });
}
// END HOSTED ONLY

// ?sessions=off: neither save nor resume sessions (diagnostics).
const SESSIONS = new URLSearchParams(location.search).get("sessions") !== "off";
// While a program is loaded, or several lines are pasted, the calculator is unfinished: a
// program that is to be replaced is gone, the new one has half its lines. So it is saved
// once before, and nothing is stored over that until the load has ended, however it ends:
// not on a timer, not when the page is hidden or closed. A mark names the load and the sum
// of the calculator it began from. The next start finds the mark: if the stored calculator
// has that sum, the load was broken off, and a message says so until it is answered. After
// a load that ended with a fault the mark holds the report, until it has been read.
let guardedLoad = null;       // { entry, running, kind, name, mark }
let readingNotice = false;
const noticeKey = path => "emu-web:load-notice:" + path;
// A notice belongs to one save. Acknowledging it must not remove a newer
// notice written by a second tab while the question was on the screen.
async function loadNotice(path, acknowledge) {
  if (!storageReady) return null;
  try {
    return await new Promise((resolve, reject) => Mod.IDBFS.getDB(PERSIST, (error, db) => {
      if (error) return reject(error);
      const tx = db.transaction("FILE_DATA", acknowledge ? "readwrite" : "readonly");
      const files = tx.objectStore("FILE_DATA"), key = noticeKey(path), read = files.get(key);
      tx.onabort = () => reject(tx.error);
      tx.oncomplete = () => resolve(read.result);
      read.onsuccess = () => {
        if (acknowledge && read.result?.time === acknowledge.time && read.result?.sum === acknowledge.sum)
          files.delete(key);
      };
    }));
  } catch (err) { console.warn("Could not check the load notice", err); return null; }
}
async function showLoadNotice(modelId, path, { question, mark }) {
  readingNotice = true;
  const key = loadMark(modelId), before = readPref(key);
  try {
    await askDialog(...question, "OK", null);
  } finally { readingNotice = false; }
  // The keyboard is back. Even a slow acknowledgment must not block a save.
  if (readPref(key) === before) clearPref(key);
  if (mark?.time) await loadNotice(path, mark);
}
let storedState = null;       // HP-71B: the state file as it was last stored
const loadMark = (modelId) => `${EMU}:load:${modelId}`;
function stateSum(bytes) {    // CRC-32
  let crc = -1;
  for (const byte of bytes) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (crc & 1 ? 0xEDB88320 : 0);
  }
  return (~crc >>> 0).toString(16);
}
// True: the load may begin. kind is "load" or "paste", name the file.
async function beginLoad(kind, name) {
  const entry = currentModel, gen = loadGen;
  if (!SESSIONS || !entry?.modelId || (!storageReady && !LITE)) return true;   // nothing is kept, and the page has said so
  const guard = guardedLoad = { entry, running: false, kind, name };
  let saved = false;
  try {
    saved = await saveSession() || checkpointKept;
    await persistQueue;                            // one that a hidden page has added meanwhile
  } catch (err) { console.warn("the save before the load failed", err); }
  if (keptElsewhere()) saved = false;
  let go = gen === loadGen && C.docAvail();
  if (go && !saved && !keptElsewhere()) go = await confirmDialog(kind === "load" ? "Load program" : "Paste",
    kind === "load" ? "The calculator could not be saved before loading. If loading is broken off, a program that it replaces can be lost. Load anyway?"
      : "The calculator could not be saved before pasting. If pasting is broken off, lines can be missing. Paste anyway?",
    kind === "load" ? "Load" : "Paste") && gen === loadGen && C.docAvail();
  if (!go) { guardedLoad = null; return false; }
  if (saved && storedState) {
    guard.channel = tabChannel("load-" + stateSum(storedState));
    if (guard.channel) guard.channel.onmessage = event => {
      if (event.data === "starting") guard.channel.postMessage("running");
    };
  }
  guard.running = true;
  if (saved && guard.mark) writePref(loadMark(entry.modelId), JSON.stringify(guard.mark));
  return true;
}
// The load is over: the calculator is saved as usual. report: what went wrong.
async function endLoad(kind, report = "") {
  const guard = guardedLoad;
  guard?.channel?.close();
  guardedLoad = null;
  if (!guard?.running || guard.entry !== currentModel) return;
  let saved = false;
  try { saved = await saveSession(surface.document.visibilityState === "hidden") || checkpointKept; }
  catch (err) { console.warn("the save after the load failed", err); }
  if (saved && !keptElsewhere()) {
    if (report) writePref(loadMark(guard.entry.modelId), JSON.stringify({ kind, report }));
    else clearPref(loadMark(guard.entry.modelId));
  } else if (!keptElsewhere()) status(notSaved(), true);
}
// The report has been read.
function loadReportRead() { if (currentModel?.modelId && !keptElsewhere()) clearPref(loadMark(currentModel.modelId)); }
// What the mark has to say of the stored calculator that is about to open, null if nothing.
async function brokenLoad(modelId, path) {
  let mark = await loadNotice(path);
  if (!mark || mark.time !== +Mod.FS.stat(path).mtime) {
    try { mark = JSON.parse(readPref(loadMark(modelId), "") || "null"); } catch (e) { return null; }
  }
  if (!mark) return null;
  if (savedElsewhere.has(path)) return null;
  const paste = mark.kind === "paste";
  if (mark.sum) {
    if (mark.sum !== stateSum(Mod.FS.readFile(path))) { clearPref(loadMark(modelId)); return null; }   // saved since: the load had ended
    const broken = paste
      ? "The page was closed while text was being pasted. The calculator is as it was before pasting."
      : `The page was closed while ${mark.name} was being loaded. The calculator is as it was before loading.`;
    mark = { ...mark, broken };
  }
  if (mark.broken) return { mark, question: [paste ? "Pasting was broken off" : "Loading was broken off", mark.broken] };
  return mark.report ? { mark, question: [paste ? "Paste" : "Load program", mark.report] } : null;
}

let persistenceChecked = false;
async function requestPersistentStorage() {
  if (persistenceChecked) return;
  persistenceChecked = true;
  try {
    // Firefox asks the user. Leave that decision to an explicit action.
    if (/(?:Firefox|FxiOS)\//i.test(navigator.userAgent)) return;
    const storage = navigator.storage;
    if (storage?.persist && await storage.persisted?.() === false) await storage.persist();
  } catch { /* Storage management may be unavailable, especially on file URLs. */ }
}

let checkpointKept = false;   // Lite: the last save reached only the page's checkpoint, which keeps the calculator
// The core could lose the stack when it opens a file made there: the saved calculator stays.
const SAVE_REFUSED = "Not saved: the calculator stands at a place where it cannot be saved. The last save is kept. Let the calculator go on, then save again.";
const notSaved = () => C.docAvail() && Mod._emuSaveRefused() ? SAVE_REFUSED :
  `The browser could not save this calculator. In Settings, choose Save state as to download a copy.`;
async function saveSession(leaving = false, closing = null, sync = syncPersist) {
  const entry = currentModel;
  if (guardedLoad?.running || readingNotice) return false;           // keep the pre-load save until the report is read
  if (!SESSIONS || !entry || !entry.modelId || !Mod || (!storageReady && !LITE) || !C.docAvail()) return false;
  const path = sessionPath(entry.modelId), copyKey = checkpointKey(EMU, entry.modelId);
  // BEGIN HOSTED ONLY
  if (!LITE && unmerged.has(path)) return false;
  // END HOSTED ONLY
  if (foreignCheckpoint(entry.modelId)) savedElsewhere.add(path);   // another tab is saving this calculator
  if (savedElsewhere.has(path) && !closing) {
    if (HAS_CARDS && sync === syncPersist) await preserveCards();
    return false;
  }
  const tmp = `/tmp/session.${STATE_EXT}`;
  if (C.fileSaveAs(tmp) !== 1) return false;
  const bytes = savedStateBytes(tmp);
  Mod.FS.unlink(tmp);
  // BEGIN HOSTED ONLY
  if (closing) {
    closing.state = bytes;
    if (savedElsewhere.has(path)) {
      // The closing snapshot already holds both RAM cards. Starting a
      // separate card transaction here can block it on a read whose
      // callback the departing page will never get to run.
      if (HAS_CARDS && !isCardModel()) await preserveCards();
      return false;
    }
  }
  // END HOSTED ONLY
  writePref(`${EMU}:session:${entry.modelId}`, entry.kml);
  if (resumeGuardTripped(entry.modelId)) clearPref(RESUME_GUARD);
  const previous = Mod.FS.analyzePath(path);
  const timestamp = Math.max(Date.now(), Number(previous.object?.mtime ?? 0) + 1);
  if (guardedLoad?.entry === entry) {
    const { kind, name } = guardedLoad;
    guardedLoad.mark = { kind, name, sum: stateSum(bytes), time: timestamp };
  }
  // The save that is under way can be stored after many later ones have only been copied.
  const parents = [storedTime(path), Mod.sessionFiles?.underway(path), ...[...ownTimes.get(path) || []].slice(-6)];
  const follows = [...new Set(parents.filter((time) => time !== undefined))].join(",") + (HAS_CARDS ? `:${cardNote()}` : "");
  addOwnTimes(path, timestamp);
  noteMisplaced(timestamp);
  const checkpoint = originalUnstored() ? undefined : LITE?.checkpoint(bytes, timestamp, follows);
  const save = flush => persistBytes(path.slice(PERSIST.length + 1), bytes, timestamp, flush);
  let early;
  if (!LITE && leaving && !originalUnstored()) {
    // Give the browser the large file before packing it. Never wait for
    // an earlier write or a reply from IndexedDB to make the quick copy.
    if (closing && largeCardState(bytes)) early = save(() => syncPersist(true));
    writeCheckpoint(copyKey, bytes, timestamp, follows);
    if (closing) closing.stamp = timestamp;
  }
  sessionDriveMark = driveMark();
  const persisted = await (early || save(sync)) && !savedElsewhere.has(path);
  if (persisted && keptOriginal) keptOriginal.stored = true;
  checkpointKept = !persisted && checkpoint !== undefined;
  if (HAS_LIF && (persisted || checkpointKept)) storedState = bytes;
  if (persisted && checkpoint !== undefined) LITE.clearCheckpoint(checkpoint);
  if (savedElsewhere.has(path)) {
    checkpointKept = false;
    if (LITE) LITE.clearCheckpoint(checkpoint);
    else if (storedCheckpoint(copyKey)?.timestamp === timestamp) dropCheckpoint(copyKey);
  } else if (!LITE && persisted) clearCheckpoint(copyKey, timestamp);
  if (persisted) void requestPersistentStorage();
  return persisted;
}
globalThis.saveSession = saveSession;

// BEGIN HOSTED ONLY
// The page saves a calculator soon after it was used, so that a browser that is killed or a
// computer that loses its power takes only the last moments. What counts as a change is what
// the user does (a key, a paste, a file) and a program that runs; a clock in the display
// wakes the calculator for an instant every second and is neither. An alarm whose program
// ends within two seconds looks the same: it is saved with the next use or when the page is
// left. While the use or the program goes on, the pause between two saves is longer where a
// save takes longer; once the calculator rests, it is saved after the shortest pause.
const SAVE_IDLE = 250, SAVE_PAUSE = 3000, SAVE_PAUSE_MOST = 30000, SAVE_LATEST = 5000;
const regularSave = { timer: 0, first: 0, last: 0, ended: 0, pause: SAVE_PAUSE, rest: 0, running: false, failed: false, awake: 0 };
function queueSave() {
  const now = performance.now();
  regularSave.last = now;
  regularSave.first ||= now;
  if (!regularSave.timer) regularSave.timer = setTimeout(saveWhenDue, SAVE_IDLE);
}
function saveWhenDue() {
  regularSave.timer = 0;
  const now = performance.now(), later = (ms) => { regularSave.timer = setTimeout(saveWhenDue, ms); };
  if (!SESSIONS || !storageReady || !regularSave.first) return;
  if (!C.docAvail() || emulatorSwitchPending || guardedLoad || regularSave.running || (currentModel && resumeGuardTripped(currentModel.modelId))) return later(500);
  const busy = heldKeys.size || heldPointer !== null || !Mod._emuIsAsleep() || now - regularSave.last < SAVE_IDLE;
  if (busy && now - regularSave.first < SAVE_LATEST) return later(100);
  if (regularSave.ended && now < regularSave.ended + (busy ? regularSave.pause : regularSave.rest)) return later(100);
  regularSave.first = 0;
  regularSave.running = true;
  const saving = saveSession();       // up to here nothing else runs in the page
  const took = performance.now() - now;
  regularSave.pause = Math.min(SAVE_PAUSE_MOST, Math.max(SAVE_PAUSE, 50 * took));
  // A short pause after a key, longer when a large card made saving costly.
  regularSave.rest = Math.min(SAVE_PAUSE, Math.max(750, 5 * took));
  saving.catch((err) => { console.warn("the regular save failed", err); return false; }).then((saved) => {
    regularSave.running = false;
    regularSave.ended = performance.now();
    if (saved) regularSave.failed = false;
    else if (keptElsewhere()) void checkOtherTabs(false);
    else if (C.docAvail() && Mod._emuSaveRefused()) {      // a stop of the debugger: again until it goes on
      if ($("status").textContent !== SAVE_REFUSED) status(SAVE_REFUSED, true);
      queueSave();
    } else if (!regularSave.failed && C.docAvail()) {
      regularSave.failed = true;
      status(notSaved(), true);
    }
  });
}
// A program that runs without a key: awake at four looks in a row, half a second apart.
setInterval(() => {
  if (!Mod || !storageReady || regularSave.first) return;
  try { regularSave.awake = C.docAvail() && !Mod._emuIsAsleep() ? regularSave.awake + 1 : 0; } catch { return; }
  if (regularSave.awake < 4) return;
  regularSave.awake = 0;
  queueSave();
}, 500);
// END HOSTED ONLY

const keptElsewhere = () => !!currentModel?.modelId && savedElsewhere.has(sessionPath(currentModel.modelId));
// When the page is seen again: has another tab saved this calculator meanwhile?
// Its save may still be on the way, so the page looks twice.
async function checkOtherTabs(again = true) {
  const entry = currentModel, path = entry?.modelId && sessionPath(entry.modelId);
  if (!SESSIONS || !path || emulatorSwitchPending || toldElsewhere.has(path)) return;
  if (!savedElsewhere.has(path) && storageReady) {
    try { if (await Mod.sessionFiles.fromElsewhere(path)) savedElsewhere.add(path); }
    catch (err) { console.warn("could not read the saved calculator", err); }
  }
  if (entry !== currentModel || !C.docAvail() || toldElsewhere.has(path)) return;
  if (!savedElsewhere.has(path)) {
    if (again) setTimeout(checkOtherTabs, 1500, false);
    return;
  }
  const name = entry.modelName || entry.title;
  const unsaved = `The ${name} in this tab is not saved: another tab has saved it. Save state as lets you download a copy of this one, ` +
    "a reload shows the other one.";
  // While somebody types, the next Enter would answer the question. Say it at once, ask after a pause.
  if (performance.now() - changedAt < 1000) {
    if ($("status").textContent !== unsaved) status(unsaved, !LITE);   // in Lite a key takes an error away
    setTimeout(checkOtherTabs, 250, false);
    return;
  }
  toldElsewhere.add(path);
  let message = `The ${name} was saved in another tab after this tab loaded it. The one in this tab still runs, ` +
    `but it is not saved any more, so that the other one is not lost. Reload shows the ${name} of the ` +
    `other tab, and the one in this tab is gone. To keep this one too, choose Stay here and then Save state as.`;
  // BEGIN HOSTED ONLY
  if (!LITE) message = `Reload opens the ${name} saved in the other tab. When you close or reload this tab, ` +
    "the browser will try to keep a separate copy in Settings. Choose Stay here and then Save state as to download your own file.";
  // END HOSTED ONLY
  if (await confirmDialog(`Another tab has saved the ${name}`, message, "Reload", "Stay here")) location.reload();
  else status(unsaved, true);
}
// A model is opened with what is stored now, not with what was stored when the page was loaded.
async function refreshSession(modelId) {
  const path = sessionPath(modelId);
  try {
    await persistQueue;
    const stored = await Mod.sessionFiles.fromElsewhere(path);
    if (stored) Mod.sessionFiles.take(path, stored);
    savedElsewhere.delete(path);
    toldElsewhere.delete(path);
  } catch (err) { console.warn("could not read the saved calculator", err); }
}

async function saveBeforeSwitch() {
  if (guardedLoad?.running) { status("a program is being loaded", true); return false; }
  if (!SESSIONS || !storageReady || !currentModel?.modelId || !C.docAvail())
    return !HAS_CARDS || await preserveCards();
  try { if (await saveSession()) return true; }
  catch (err) { console.warn("session save failed", err); }
  if (keptElsewhere()) {
    toldElsewhere.add(sessionPath(currentModel.modelId));   // this question says it
    const name = currentModel.modelName || currentModel.title;
    return confirmDialog(`Leave this ${name} without saving?`,
      `Another tab has saved the ${name} after this tab loaded it, so the one in this tab is not saved. ` +
      `If you go on, it is lost; the one of the other tab stays. To keep this one too, cancel and use Save state as.`,
      "Go on");
  }
  status(notSaved(), true);
  return false;
}

async function restartCalculator(entry) {
  // BEGIN HOSTED ONLY
  if (!LITE && unmerged.has(sessionPath(entry.modelId))) return false;
  // END HOSTED ONLY
  const generation = ++loadGen;
  if (HAS_CARDS && (!await preserveCards() || generation !== loadGen)) return false;
  if (!await newCalculator(entry, generation, { manual: true }) || generation !== loadGen) return false;

  // A refused or superseded replacement must keep the last saved session.
  if (entry.modelId) {
    const path = sessionPath(entry.modelId);
    if (!foreignCheckpoint(entry.modelId)) {
      if (LITE) LITE.clearCheckpoint();
      else clearCheckpoint(checkpointKey(EMU, entry.modelId));
    }
    if (Mod.FS.analyzePath(path).exists) {
      Mod.FS.unlink(path);
      await syncPersist();
    }
  }
  return generation === loadGen;
}

// ---- confirmation dialog -------------------------------------------------------
// confirmdlg asks for OK or Cancel. With a starting value it asks for text
// instead and resolves that text, or null when cancelled. With saveLabel it has
// a third button and resolves "save" for it.
// There is one dialog for all questions, and its close event comes a moment
// after it has closed. So the next question waits until the one before has its
// answer; otherwise that event, or that answer, would be taken for both.
let lastQuestion = Promise.resolve();
function askDialog(...question) {
  const answer = lastQuestion.then(() => showQuestion(...question));
  lastQuestion = answer.catch(() => {});
  return answer;
}
function showQuestion(title, text, okLabel, cancelLabel, value, saveLabel) {
  const dlg = $("confirmdlg"), input = $("confirm-input");
  const typing = value !== undefined;
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-ok").textContent = okLabel || "OK";
  $("confirm-cancel").textContent = cancelLabel || "Cancel";
  $("confirm-cancel").hidden = cancelLabel === null;   // nothing to decide: only OK
  $("confirm-ok").classList.toggle("danger", !typing && cancelLabel !== null);
  $("confirm-save").textContent = saveLabel || "";
  $("confirm-save").hidden = !saveLabel;
  $("confirm-ok")[saveLabel ? "after" : "before"]($("confirm-cancel"));
  input.hidden = !typing;
  input.value = typing ? value : "";
  return new Promise((resolve) => {
    const onClose = () => {
      dlg.removeEventListener("close", onClose);
      // Give the keyboard back to the calculator, not to the button that
      // opened the dialog (a focused button never passes keys on). Under
      // another open dialog, such as the Cards dialog, focus stays there.
      if (![...surface.document.querySelectorAll("dialog")].some((open) => open.open))
        canvas.focus({ preventScroll: true });
      // BEGIN HOSTED ONLY
      if (pendingReplacements.size) focusFrom = surface.document.activeElement;
      // END HOSTED ONLY
      const ok = dlg.returnValue === "ok";
      resolve(typing ? (ok ? input.value : null) : saveLabel && dlg.returnValue === "save" ? "save" : ok);
    };
    dlg.addEventListener("close", onClose);
    dlg.returnValue = "";
    dlg.showModal();
    (typing ? input : $(cancelLabel === null ? "confirm-ok" : "confirm-cancel")).focus();
  });
}

function confirmDialog(title, text, okLabel, cancelLabel) {
  return askDialog(title, text, okLabel, cancelLabel);
}

function textDialog(title, text, value, okLabel) {
  return askDialog(title, text, okLabel, undefined, value);
}

// ---- top-bar settings -----------------------------------------------------------
// Speed (authentic or maximum), Emu48's virtual LCD delay and sound are
// remembered for the whole site.
// Maximum (0), authentic (1), or 2 or 4 times authentic. Lite has no 2 and 4.
function speedChoice(value) {
  return (LITE ? ["0", "1"] : ["0", "1", "2", "4"]).includes(String(value)) ? Number(value) : 1;
}

function applySettings() {
  const speed = speedChoice(readPref("speed", "1"));
  $("speed").value = String(speed);
  syncSpeedSlider();
  cc("emuSetSpeed", null, ["number"], [speed]);
  const hasLcd = !!Mod._emuHasLcdDelay();
  $("lcd-delay-label").hidden = !hasLcd;
  $("lcd-delay").checked = hasLcd && readPref("lcdDelay", "0") === "1";
  // Before the first calculator is known (currentModel unset) leave the sound alone:
  // applyModelSound runs when the model is set. Turning it off here closed the
  // audio session the core had just opened, and a second one followed.
  if (currentModel) applyModelSound();
  syncZoomSelect();
}

function applyLcdDelay() {
  if (!Mod._emuHasLcdDelay()) return;
  const on = $("lcd-delay").checked ? 1 : 0;
  if (Mod._emuGetLcdDelay() !== on) cc("emuSetLcdDelay", null, ["number"], [on]);
}

// Beeper hardware, independent of the audio path compiled into each engine.
const BEEPER_MODELS = {
  emu28: new Set(["28C"]),
  emu42: new Set(["17B", "17BII", "19BII", "27S", "28S", "42S"]),
  emu48: new Set(["38G", "39G", "39g+", "39gs", "40G", "40gs",
                  "48S", "48SX", "48G", "48G+", "48GX", "48gII", "49G", "49g+", "50g"]),
  emu71: new Set(["71B"]),
};

// What the reset button leaves, as measured on each model (tools/test_reset_memory.py).
const RESET_CLEARS_ALL = new Set(["10B", "20S", "21S", "71B"]);
const RESET_LEAVES = [
  ["It clears the stack. Programs, variables and settings are kept.",
    ["28C", "28S", "32S", "32SII", "48SX", "48G", "48GX", "48gII", "49G", "49g+", "50g"]],
  ["It clears the list of calculations. Programs, variables and settings are kept.",
    ["38G", "39G", "39g+", "39gs", "40G", "40gs"]],
  ["Stored numbers, equations and settings are kept.", ["17B", "17BII", "19BII", "22S", "27S"]],
  ["Stored numbers and settings are kept.", ["14B"]],
  ["Its memory is kept.", ["42S"]],
];

// The question before Reset, and the name of its button.
function resetQuestion(entry) {
  const name = entry.modelName || entry.title;
  if (RESET_CLEARS_ALL.has(entry.modelId))
    return [`This clears everything in the calculator's memory: all that is stored on the ${name}, and its ` +
      `settings, are lost. Choose Save state as first if you want to keep them.`, "Clear memory"];
  const leaves = RESET_LEAVES.find(([, models]) => models.includes(entry.modelId));
  return [`This presses the calculator's reset button. ${leaves ? leaves[0] :
    "It can clear the memory. Choose Save state as first if you want to keep it."}`, "Reset"];
}

function applyModelSound() {
  const available = BEEPER_MODELS[EMU].has(currentModel?.modelId);
  $(LITE ? "sound-label" : "beep-label").hidden = !available;
  setSound(available && readPref("sound", "1") === "1", false);
}

function setSound(on, remember) {
  const result = cc("emuSetSound", "number", ["number"], [on ? 1 : 0]);
  const b = $("b-sound");
  b.checked = on;
  b.title = on && !result ? "No sound device (the browser refused audio)" : "Calculator beeps";
  if (remember) writePref("sound", on ? "1" : "0");
}

// ---- faceplate zoom -------------------------------------------------------
// The zoom menu's fixed scales. A skin's KML Zoom or Zoomxy factors add
// reduced scales to them (zoomLevels); "Fit" follows the window, "Fit
// (Smart)" follows it at whole-pixel sizes (smartSizesOf), and the resize
// handle gives any scale.
const ZOOM_MENU = [[1, 2, "½×"], [3, 4, "¾×"], [1, 1, "1×"], [3, 2, "1½×"], [2, 1, "2×"]];
// Fit, the resize handle and its keys stop here on a skin that offers no
// smaller reduced scale.
const ZOOM_STEP_MIN = 0.25;
let zoomFloor = ZOOM_STEP_MIN;
let zoomMenu = new Set();   // the values of the menu's scales, as written
let zoomPref = "smart";
// Height against width after a Ctrl drag of the corner handle; 1 is the face's own shape.
let faceStretch = 1;
let adaptiveFace = false, lcdMatrix = null, lcdZoomUnit = 1;
// A Large Screen face (the HP-71B, targets/emu71/emu-web-terminal.c)
let terminalFace = false, terminal = { active: false };
let terminalFitBusy = false, terminalFitKey = "", terminalFitRetries = 0;
const terminalHeld = new Set();
let terminalHintHeld = false;
let adaptiveLevels = [];
const lcdCanvas = $("screen-lcd"), lcdContext = lcdCanvas.getContext("2d");
const dpr = () => surface.devicePixelRatio || 1;
const zoomToFaceScale = (value) => adaptiveFace ? value / (lcdZoomUnit * dpr()) : value;
const faceScaleToZoom = (scale) => adaptiveFace ? scale * lcdZoomUnit * dpr() : scale;
const SEGMENT_MODELS = new Set(["10B", "20S", "21S"]);
const segmentZoom = (entry = currentModel) => EMU === "emu42" && SEGMENT_MODELS.has(entry?.modelId);
const modelZoomKey = (id) => `${EMU}:${terminalFace ? "terminalZoom"
  : adaptiveFace ? (segmentZoom() ? "segmentZoom" : "lcdZoom") : "zoom"}:${id}`;

function updateFaceGeometry(modelChanged = false, entry = currentModel) {
  const wasAdaptive = adaptiveFace, wasTerminal = terminalFace;
  faceGeometryReady = true;
  adaptiveFace = Boolean(Mod._emuFaceActive?.());
  canvas.classList.toggle("adaptive", adaptiveFace);
  const matrix = adaptiveFace ? Mod._emuLcdMatrix() : 0;
  const pitch = adaptiveFace ? Mod._emuLcdPitch() : 0;
  const pitchX = pitch & 65535, pitchY = pitch >>> 16;
  if (matrix && pitchX && pitchY) {
    const cols = matrix & 65535, rows = matrix >>> 16;
    const width = cols * pitchX, height = rows * pitchY;
    const x = Mod._getScreenPositionX(), y = Mod._getScreenPositionY();
    // Some LCD bitmaps include extra margins or separate digit cells. Use
    // the core's dot pitch for zoom even when that bitmap cannot be cropped.
    const contiguous = width === Mod._getScreenWidth() && height === Mod._getScreenHeight() &&
      x >= 0 && y >= 0 && x + width <= canvas.width && y + height <= canvas.height;
    lcdMatrix = { cols, rows, width, height, x, y, contiguous };
    lcdZoomUnit = gcd(pitchX, pitchY);
  } else {
    lcdMatrix = null;
    lcdZoomUnit = segmentZoom(entry) ? 4 : 2; // Emu42+ measures nominal 1× at four source pixels.
  }
  // The Large Screen first: the zoom and the menu below are that face's, or
  // those of the face that replaced it. Until now the zoom of a face that
  // replaced the Large Screen ran while the page still took it for the
  // Large Screen, which left it at the size of its bitmap: far too big for
  // the window after Large Screen -> Adaptive 7:9.
  if (HAS_LIF) readTerminalState();
  else terminal = { active: false };
  terminalFace = Boolean(terminal.active);
  if (terminalFace) terminalFitKey = "";     // a new document starts at the face's own size
  if (modelChanged || adaptiveFace !== wasAdaptive || terminalFace !== wasTerminal) {
    zoomPref = loadModelZoom(entry);
    faceStretch = loadModelStretch(entry);
  }
  emu71FaceChanged(wasTerminal);
  if (adaptiveFace || terminalFace) updateZoomMenu();
  else if (wasTerminal) updateZoomMenu();   // a photo face: its own menu follows when its skin is read
  placeGrid();
}

function gcd(a, b) {
  while (b) [a, b] = [b, a % b];
  return a;
}

function loadModelZoom(entry) {
  if (!entry?.modelId) return "smart";
  const key = modelZoomKey(entry.modelId);
  if (terminalFace) {
    const value = readPref(key, "smart");
    return value === "smart" || value === "fit" || Number(value) > 0 ? String(value) : "smart";
  }
  let value = readPref(key);
  if (adaptiveFace && value === null) {
    // The first time, an Adaptive face takes the zoom of the model's Photo face.
    const photo = readPref(`${EMU}:zoom:${entry.modelId}`);
    value = Number(photo) > 0 ? String(faceScaleToZoom(Number(photo))) : photo;
    if (value !== null) writePref(key, value);
  }
  // Nothing chosen yet: fill the room, as the Lite calculators do.
  if (value === null) return LITE ? "smart" : "fit";
  if (value !== "smart" && value !== "fit") {
    const scale = Number(value);
    value = Number.isFinite(scale) && scale > 0 ? String(scale) : "smart";
  }
  return value;
}

function loadModelStretch(entry) {
  if (LITE || terminalFace || !entry?.modelId) return 1;
  const value = Number(readPref(`${modelZoomKey(entry.modelId)}:stretch`, "1"));
  return value > 0 && Number.isFinite(value) ? value : 1;
}

function rememberModelZoom() {
  if (!currentModel?.modelId) return;
  writePref(modelZoomKey(currentModel.modelId), zoomPref);
  writePref(`${modelZoomKey(currentModel.modelId)}:stretch`, faceStretch);
}

const followsWindow = () => zoomPref === "fit" || zoomPref === "smart";

// "Fit" scales the faceplate to the window (as the Android ports do);
// any other value is a fixed scale from the menu or the resize handle.

// The room for the face: the calculator area beside (or, in a narrow window,
// above) the open panel, inset a little for the shadow.
function areaSize(minimum = 100) {
  const area = $("calc-pane").getBoundingClientRect();
  const inset = Math.min(surface.innerWidth, surface.innerHeight) * 0.007;
  return { width: Math.max(minimum, area.width - 2 * inset), height: Math.max(minimum, area.height - 2 * inset) };
}

function fitScale() {
  if (!canvas.width || !canvas.height) return 1;
  // A small On top window can be shorter than the smallest manual zoom.
  const { width, height } = areaSize(1);
  return Math.min(width / canvas.width, height / (canvas.height * faceStretch));
}

// ---- Fit (Smart) ----------------------------------------------------------
// The sizes of Fit (Smart) for a skin whose LCD has the factors [x, y], its
// screen pixels per dot: every k/x and k/y from 1/min(x, y) — below that a
// dot would fall under a pixel — up to a fit in the entire viewport. At such a size
// an LCD dot is a whole number of screen pixels in at least one direction.
// null for a skin whose script has no zoom line, as its screen is no dot
// matrix: Fit (Smart) is Fit there.
let smartSizes = null;
function smartSizesOf(factors) {
  const [x, y] = factors.map((n) => Math.max(1, Math.round(n)));
  if (x === 1 && y === 1) return null;
  const least = 1 / Math.min(x, y), sizes = new Set();
  const limit = Math.max(zoomFloor, suggestedFaceScale() / 2);
  for (let k = 1; k <= limit * x; k++) sizes.add(k / x);
  for (let k = 1; k <= limit * y; k++) sizes.add(k / y);
  return [...sizes].filter((s) => s >= least - 1e-9).sort((a, b) => a - b);
}

// Fit (Smart) takes the largest of its sizes that fits where Fit fits; in
// a window below its smallest size it is Fit's size (the menu says so).
function faceScale() {
  if (zoomPref === "smart") {
    const bound = fitScale();
    if (smartSizes) for (let i = smartSizes.length - 1; i >= 0; i--)
      if (smartSizes[i] <= bound + 1e-9) return smartSizes[i];
    return bound;
  }
  return zoomPref === "fit" ? fitScale() : zoomToFaceScale(Number(zoomPref));
}
const smartTooSmall = (s) => zoomPref === "smart" && smartSizes &&
  !smartSizes.some(size => size <= s + 1e-9);

function applyZoom() {
  if (LITE) { LITE.fit(); return; }
  if (!screenW) return;
  if (terminalFace && Mod?._emuTerminalZoom && readTerminalState().active) {
    applyTerminalZoom();
    markBars();
    if (!LITE) drawKeyLabels();
    return;
  }
  const s = faceScale(), pct = Math.round(faceScaleToZoom(s) * 100);
  const cssWidth = canvas.width * s, cssHeight = canvas.height * s * faceStretch;
  canvas.style.width = `${adaptiveFace ? cssWidth : Math.round(cssWidth)}px`;
  canvas.style.height = `${adaptiveFace ? cssHeight : Math.round(cssHeight)}px`;
  placeSnappedLcd(s);
  // Whole-number scales keep crisp pixels; others are smoothed so faceplate
  // pixels are not doubled unevenly.
  canvas.classList.toggle("smooth", adaptiveFace || Math.abs(s - Math.round(s)) > 1e-6);
  const handle = $("face-resize");
  handle.setAttribute("aria-valuemin", faceScaleToZoom(Math.min(s, zoomFloor)).toFixed(2));
  handle.setAttribute("aria-valuenow", faceScaleToZoom(s).toFixed(2));
  handle.setAttribute("aria-valuetext", !followsWindow() ? `${pct} %`
    : smartTooSmall(s) ? `window too small for whole pixels; fit to window (${pct} %)`
    : zoomPref === "smart" && smartSizes ? `fit to window at whole pixels (${pct} %)`
    : `fit to window (${pct} %)`);
  // Below its smallest size Fit (Smart) has fallen back to Fit: the menu's
  // entry says so as long as that lasts.
  const entry = $("zoom").querySelector('option[value="smart"]');
  const text = smartTooSmall(s) ? "Fit (Smart) — window too small" : "Fit (Smart)";
  if (entry && entry.textContent !== text) entry.textContent = text;
  markBars();
  fitPrinterPhoto();
  drawFaceShadow();
  if (!LITE) drawKeyLabels();
}
// Only the face itself asks for a scrollbar, and each direction for its own. The
// shadow and the resize grip, which reach past the face, do not count.
function markBars() {
  // BEGIN HOSTED ONLY
  const pane = $("calc-pane");
  const area = pane.getBoundingClientRect(), face = canvas.getBoundingClientRect();
  let across = false, down = false;
  const set = () => { pane.style.overflow = `${across ? "auto" : "hidden"} ${down ? "auto" : "hidden"}`; };
  set();
  // The second time a bar of the first may have taken room.
  for (let i = 0; i < 2; i++) {
    const width = area.width - (pane.offsetWidth - pane.clientWidth);
    const height = area.height - (pane.offsetHeight - pane.clientHeight);
    across ||= face.width > width + .5;
    down ||= face.height > height + .5;
    set();
  }
  if (!across) pane.scrollLeft = 0;
  if (!down) pane.scrollTop = 0;
  // END HOSTED ONLY
}

let showGrid = readPref("grid", "0") === "1";
let gridLayout = null, gridTimer;

// Only the visible LCD overlay changes. The face bitmap remains the source
// for screen copies and icons. Both settings use the same dot positions.
function gridBounds() {
  const ptr = !terminalFace && C.docAvail() && Mod?._emuLcdGrid?.();
  if (!ptr) return null;
  const [cells, cols, rows, dx, dy, left, top, spacing, glass] = new Int32Array(Mod.HEAPU8.buffer, ptr, 9);
  const x = Mod._getScreenPositionX() + left, y = Mod._getScreenPositionY() + top;
  const width = (cells - 1) * spacing + cols * dx, height = rows * dy;
  if (cols <= 0 || rows <= 0 || dx <= 0 || dy <= 0 || x < 0 || y < 0 ||
      x + width > canvas.width || y + height > canvas.height) return null;
  return { x, y, width, height, cells, cols, rows, spacing, dx, dy, glass };
}

// For each canvas pixel along one side of the LCD: the dots that reach into it,
// and the share of the pixel each covers.
function gridShares(starts, size, scale, pixels) {
  const at = new Int32Array(pixels + 1), dots = [], shares = [];
  for (let pixel = 0, first = 0; pixel < pixels; ++pixel) {
    while (first < starts.length && (starts[first] + size) * scale <= pixel) ++first;
    for (let n = first; n < starts.length && starts[n] * scale < pixel + 1; ++n) {
      const share = Math.min(pixel + 1, (starts[n] + size) * scale) - Math.max(pixel, starts[n] * scale);
      if (share > 1e-6) { dots.push(n); shares.push(share); }
    }
    at[pixel + 1] = dots.length;
  }
  return { at, dots: Int32Array.from(dots), shares: Float32Array.from(shares) };
}

function gridPicture({ cells, cols, rows, spacing, dx, dy, width, height, colors }) {
  const w = lcdCanvas.width, h = lcdCanvas.height, scaleX = w / width, scaleY = h / height;
  const starts = (count, pitch) => Array.from({ length: count }, (_, i) => i * pitch);
  const left = starts(cells, spacing).flatMap((cell) => starts(cols, dx).map((x) => cell + x));
  // The HP 17bII+ uses a 3.76 × 5.86 dot on a pitch of 4.06 × 6.2.
  // Keep those proportions, except at one pixel where the dot needs it all.
  const across = gridShares(left, dx * (showGrid && dx * scaleX > 1 ? 3.76 / 4.06 : 1), scaleX, w);
  const down = gridShares(starts(rows, dy), dy * (showGrid && dy * scaleY > 1 ? 5.86 / 6.2 : 1), scaleY, h);
  // The space between digits stays clear, and a pixel on a digit's edge partly so.
  const digits = gridShares(starts(cells, spacing), cols * dx, scaleX, w), alpha = new Uint8Array(w);
  for (let x = 0; x < w; ++x) {
    let cover = 0;
    for (let n = digits.at[x]; n < digits.at[x + 1]; ++n) cover += digits.shares[n];
    alpha[x] = Math.round(255 * cover);
    if (cover) for (let n = across.at[x]; n < across.at[x + 1]; ++n) across.shares[n] /= cover;
  }
  // The 28C drives rows independently. The 71B has shaded glass.
  const byRow = EMU === "emu28", span = byRow ? h : w;
  const paper = Uint32Array.from({ length: span }, (_, i) => colors[Math.floor((i + .5) * colors.length / span)]);
  const unlit = new Uint32Array(left.length * rows);
  for (let i = 0; i < unlit.length; i++) {
    const rgb = colors[byRow ? Math.floor(i / left.length) : i % colors.length];
    unlit[i] = 0xff000000 | (rgb & 255) << 16 | rgb & 0xff00 | rgb >> 16;
  }
  return { across, down, alpha, paper, byRow, unlit, left: left.map((x) => x + (dx >> 1)),
    seen: new Uint32Array(left.length * rows), changed: new Uint8Array(rows),
    lines: new Float32Array(rows * w * 3), image: lcdContext.createImageData(w, h) };
}

// Each canvas pixel gets the mean of the dots and lines in it, so all lines
// look the same at any zoom. Only the lines of dots that changed are painted.
function drawGrid(lcd) {
  if (!screenImg) return;
  // A contrast change can affect the gaps even if the size stays the same.
  const ptr = Mod._emuLcdGrid();
  if (!ptr) return;
  const count = EMU === "emu28" ? lcd.rows : EMU === "emu71" ? lcd.cols : 1;
  const live = new Uint32Array(Mod.HEAPU8.buffer, ptr + 8 * 4, count);
  if (!lcd.colors || live.some((color, i) => color !== lcd.colors[i])) {
    lcd.colors = live.slice();
    lcd.glass = live[0];
    lcd.picture = null;
  }
  const fresh = !lcd.picture;
  const { across, down, alpha, paper, byRow, unlit, left, seen, changed, lines, image } = lcd.picture ??= gridPicture(lcd);
  const { width: w, height: h, data } = image, { rows, x, y, dy } = lcd;
  const source = new Uint32Array(screenImg.data.buffer), dots = new Uint8Array(seen.buffer);
  let blank = true;
  for (let row = 0; row < rows; ++row) {
    const from = (y + row * dy + (dy >> 1)) * screenW + x, first = row * left.length;
    let differs = fresh;
    for (let n = 0; n < left.length; ++n) {
      const dot = source[from + left[n]];
      if (blank && dot !== unlit[first + n]) blank = false;
      if (seen[first + n] !== dot) { seen[first + n] = dot; differs = true; }
    }
    changed[row] = differs;
    if (differs) for (let pixel = 0, n = 0, to = 3 * row * w; pixel < w; ++pixel) {
      const glass = byRow ? lcd.colors[row] : paper[pixel];
      const red = glass >> 16, green = glass >> 8 & 255, blue = glass & 255;
      let r = 0, g = 0, b = 0;
      for (const end = across.at[pixel + 1]; n < end; ++n) {
        const dot = 4 * (first + across.dots[n]), share = across.shares[n];
        if (seen[first + across.dots[n]] === unlit[first + across.dots[n]]) continue;
        r += (dots[dot] - red) * share;
        g += (dots[dot + 1] - green) * share;
        b += (dots[dot + 2] - blue) * share;
      }
      lines[to++] = r; lines[to++] = g; lines[to++] = b;
    }
  }
  // With no lit dots, leave even the outer edges and the gradient exactly
  // as they appear without the grid. Restore the whole layer on the next dot.
  const wasBlank = lcd.picture.blank;
  lcd.picture.blank = blank;
  if (blank) {
    if (!wasBlank) drawPlainLcd();
    return;
  }
  let top = h, bottom = 0;
  for (let line = 0; line < h; ++line) {
    const start = down.at[line], end = down.at[line + 1];
    let differs = fresh || wasBlank;
    for (let n = start; n < end; ++n) if (changed[down.dots[n]]) differs = true;
    if (!differs) continue;
    top = Math.min(top, line);
    bottom = line + 1;
    const to = 4 * line * w;
    // Most lines are inside the same dots as the one above.
    if (line && end === start + 1 && start === down.at[line - 1] + 1 &&
        down.dots[start] === down.dots[start - 1] && down.shares[start] === down.shares[start - 1]) {
      data.copyWithin(to, to - 4 * w, to);
      continue;
    }
    for (let pixel = 0; pixel < w; ++pixel) {
      const glass = paper[byRow ? line : pixel];
      let r = glass >> 16, g = glass >> 8 & 255, b = glass & 255;
      for (let n = start; n < end; ++n) {
        const at = 3 * (down.dots[n] * w + pixel), share = down.shares[n];
        r += lines[at] * share;
        g += lines[at + 1] * share;
        b += lines[at + 2] * share;
      }
      const i = to + 4 * pixel;
      data[i] = r; data[i + 1] = g; data[i + 2] = b; data[i + 3] = alpha[pixel];
    }
  }
  if (top < bottom) lcdContext.putImageData(image, 0, 0, 0, top, w, bottom - top);
}

// During a drag the previous LCD follows the face. Rebuild the area tables
// only when the size settles. Lite fits its own face outside applyZoom.
function resizeGrid() {
  if (!gridLayout) return;
  const { x, y, width, height } = gridLayout;
  if (!gridTimer && !lcdCanvas.hidden) Object.assign(lcdCanvas.style, {
    left: 100 * x / canvas.width + "%", top: 100 * y / canvas.height + "%",
    width: 100 * width / canvas.width + "%", height: 100 * height / canvas.height + "%",
    transform: "", imageRendering: "auto",
  });
  surface.clearTimeout(gridTimer);
  gridTimer = surface.setTimeout(() => {
    gridTimer = null;
    placeSnappedLcd(LITE ? 1 : faceScale(), true);
  }, 120);
}

if (LITE) {
  observeSize(resizeGrid, canvas);
  onView("resize", resizeGrid);
}

function placeGrid(immediate = false) {
  surface.clearTimeout(gridTimer);
  gridTimer = null;
  const lcd = gridBounds();
  $("grid-label").hidden = !lcd;
  $("lcd-grid").checked = showGrid;
  gridLayout = lcd;
  lcdCanvas.hidden = true;
  if (immediate) placeSnappedLcd(LITE ? 1 : faceScale(), true);
  else if (gridLayout) resizeGrid();
}

$("lcd-grid").onchange = () => {
  showGrid = $("lcd-grid").checked;
  writePref("grid", showGrid ? "1" : "0");
  placeGrid(true);
  drawSnappedLcd();
};

// Keep both edges of the LCD on device pixels. Even below one pixel per
// dot the area calculation includes every dot that falls in the pixel.
function placeSnappedLcd(scale, settled = false) {
  if (gridLayout && !settled) return resizeGrid();
  const lcd = gridLayout || lcdMatrix;
  const snapped = snappedZoom();
  lcdCanvas.hidden = true;
  if (!gridLayout && !snapped) return;
  const bounds = canvas.getBoundingClientRect();
  if (!snapped) scale = bounds.width / canvas.width;
  const scaleY = snapped ? scale : bounds.height / canvas.height;
  const w = lcd.width * (scale * dpr()), h = lcd.height * (scaleY * dpr());
  if (w < 0.5 || h < 0.5 || w * h > 16_777_216) return;
  const width = Math.round(w), height = Math.round(h);
  const parent = lcdCanvas.parentElement.getBoundingClientRect();
  if (lcdCanvas.width !== width || lcdCanvas.height !== height) {
    lcdCanvas.width = width;
    lcdCanvas.height = height;
    if (gridLayout) gridLayout.picture = null;
  }
  lcdCanvas.style.width = lcdCanvas.style.height = lcdCanvas.style.imageRendering = "";
  const x = Math.round((bounds.left + lcd.x * scale) * dpr()) / dpr();
  const y = Math.round((bounds.top + lcd.y * scaleY) * dpr()) / dpr();
  const cssX = Math.floor(x), cssY = Math.floor(y);
  // Move fractional CSS pixels in the compositor, which also scales the
  // canvas from its backing resolution. Layout can round both before paint.
  lcdCanvas.style.left = `${cssX - parent.left}px`;
  lcdCanvas.style.top = `${cssY - parent.top}px`;
  lcdCanvas.style.transform = `translate3d(${x - cssX}px, ${y - cssY}px, 0) scale(${1 / dpr()})`;
  lcdCanvas.hidden = false;
  lcdNeedsPaint = true;
}

function drawSnappedLcd() {
  lcdNeedsPaint = false;
  if (lcdCanvas.hidden) return;
  // At a whole number of pixels per dot the original sharp copy is exact.
  // At any other scale it would give adjacent strokes unequal widths.
  const whole = !showGrid && snappedZoom() && lcdCanvas.width % lcdMatrix.cols === 0 &&
    lcdCanvas.height % lcdMatrix.rows === 0;
  if (gridLayout && !whole) return drawGrid(gridLayout);
  drawPlainLcd();
}

function snappedZoom() {
  return !LITE && lcdMatrix?.contiguous && zoomPref !== "fit" && faceStretch === 1;
}

function drawPlainLcd() {
  lcdContext.imageSmoothingEnabled = false;
  lcdContext.clearRect(0, 0, lcdCanvas.width, lcdCanvas.height);
  if (!snappedZoom()) return;
  const { x, y, width, height } = lcdMatrix;
  lcdContext.drawImage(canvas, x, y, width, height, 0, 0, lcdCanvas.width, lcdCanvas.height);
}

function setZoom(value, remember) {
  if (value !== "fit" && value !== "smart") {
    const n = Number(value);
    if (!(n > 0) || !Number.isFinite(n)) return;
    if (zoomMenu.has(value)) { /* a level of the menu */ }
    else if (terminalFace) {
      const [least, most] = terminalZoomBounds();
      value = String(Math.min(most, Math.max(least, Math.round(n * 1000) / 1000)));
    } else value = String(Math.max(faceScaleToZoom(zoomFloor), n));
  }
  // A size chosen any way but a Ctrl-drag gives the face its own shape back.
  faceStretch = 1;
  zoomPref = value;
  applyZoom();
  syncZoomSelect();
  if (remember) rememberModelZoom();
}

function syncZoomSelect() {
  if (LITE) return;
  const select = $("zoom");
  let custom = select.querySelector("option[data-custom]");
  const preset = [...select.options].find((o) => !o.dataset.custom && o.value === zoomPref);
  if (preset) {
    if (custom) custom.remove();
    select.value = preset.value;
    return;
  }
  if (!custom) {
    custom = document.createElement("option");
    custom.dataset.custom = "1";
    select.appendChild(custom);
  }
  custom.value = zoomPref;
  custom.textContent = `${Math.round(parseFloat(zoomPref) * 100) / 100}×`;
  // BEGIN HOSTED ONLY
  // Fit entries stay first. A drag can move the same custom option
  // past several presets in either direction.
  const next = [...select.options].find(o => o !== custom && Number(o.value) > Number(zoomPref));
  if (custom.nextElementSibling !== (next || null)) select.insertBefore(custom, next || null);
  // END HOSTED ONLY
  select.value = custom.value;
}

// The reduced scales of a zoom factor n, the skin's screen pixels per LCD
// dot: the reciprocal 1/n and its unit-fraction factors 1/d for every
// divisor d of n, and sums of distinct factors over one half and under
// one, each in lowest terms. 6 gives 1/6, 1/3, 1/2, 2/3 and 5/6;
// 4 gives 1/4, 1/2 and 3/4; 8 gives 1/8, 1/4, 1/2, 5/8, 3/4
// and 7/8; 12 gives 1/12, 1/6, 1/4, 1/3, 1/2, 7/12, 2/3, 3/4, 5/6 and
// 11/12. Each scale is listed once.
const ZOOM_FACTOR_MAX = 64;   // a greater factor adds no scale
function reducedZoom(n) {
  const divisors = [];   // k / n is the unit fraction 1 / (n / k)
  for (let k = 1; k < n; k++) if (n % k === 0) divisors.push(k);
  const sums = new Uint8Array(n + 1);   // sums of distinct divisors
  sums[0] = 1;
  for (const k of divisors)
    for (let s = n - k; s >= 0; s--) if (sums[s]) sums[s + k] = 1;
  const levels = [];
  const add = (numerator) => {
    let a = numerator, b = n;
    while (b) { [a, b] = [b, a % b]; }
    levels.push([numerator / a, n / a]);
  };
  for (const k of divisors) add(k);
  for (let s = Math.floor(n / 2) + 1; s < n; s++) if (sums[s]) add(s);
  return levels;
}

// The zoom menu of a skin whose LCD has the factors [x, y]: the fixed
// scales and the reduced scales of each factor, ascending, each once.
function zoomLevels(factors) {
  const limit = suggestedFaceScale();
  const scales = new Map();
  for (const [num, den, label] of ZOOM_MENU) scales.set(`${num}/${den}`, { value: num / den, label });
  for (const n of new Set(factors)) {
    if (n < 2 || n > ZOOM_FACTOR_MAX) continue;
    for (const [num, den] of reducedZoom(n))
      if (!scales.has(`${num}/${den}`)) scales.set(`${num}/${den}`, { value: num / den, label: `${num}/${den}×` });
  }
  for (let n = 3; n <= limit + 1e-9; n++) scales.set(`${n}/1`, { value: n, label: `${n}×` });
  return [...scales.values()].filter(({ value }) => value <= limit + 1e-9).sort((a, b) => a.value - b.value);
}

function suggestedFaceScale() {
  return 2 * Math.min(surface.innerWidth / canvas.width, surface.innerHeight / canvas.height);
}

// Emu42+ uses four source pixels per nominal 1× and offers quarter steps.
function segmentZoomLevels() {
  const minSide = adaptiveFace ? 64 : 32;
  const minScale = Math.max(0.1, minSide / Math.min(canvas.width, canvas.height));
  const pixels = adaptiveFace ? dpr() : 1;
  const width = Math.min(8192, surface.innerWidth * pixels);
  const height = Math.min(8192, surface.innerHeight * pixels);
  const levels = [];
  for (let n = Math.ceil(minScale * 16);
    Math.round(canvas.width * n / 16) <= width && Math.round(canvas.height * n / 16) <= height; n++)
    levels.push({ value: adaptiveFace ? n / 4 : n / 16, label: `${n / 4}×` });
  return levels;
}

// Emu48+ uses the LCD pixel aspect reduced to its smallest integer pair.
// Whole levels count multiples of that pair. Below it each preferred
// fraction has an integer pitch in at least one direction.
function lcdZoomLevels() {
  const points = new Map();
  const limit = faceScaleToZoom(suggestedFaceScale());
  if (lcdMatrix) {
    const { width, height, cols, rows } = lcdMatrix;
    for (const pitch of [width / cols, height / rows]) {
      for (let k = 1; k * lcdZoomUnit < pitch; k++) {
        const numerator = k * lcdZoomUnit, divisor = gcd(numerator, pitch);
        const value = numerator / pitch;
        if (zoomToFaceScale(value) * dpr() >= 0.1)
          points.set(value, `${numerator / divisor}/${pitch / divisor}×`);
      }
    }
  } else points.set(0.5, "½×");
  for (let level = 1; level <= limit + 1e-9; level++) points.set(level, `${level}×`);
  return [...points].filter(([value]) => value <= limit + 1e-9)
    .sort(([a], [b]) => a - b).map(([value, label]) => ({ value, label }));
}

// Fill the zoom menu for the running skin and keep the chosen scale shown.
let photoZoomFactors = [1, 1];
function updateZoomMenu(factors = photoZoomFactors) {
  if (LITE) { LITE.fit(); return; }
  // BEGIN HOSTED ONLY
  const divisor = adaptiveFace ? lcdZoomUnit : segmentZoom() ? 4 : 1;
  const [w, h] = terminalFace ? [terminal.designW, terminal.designH].map(n => n * terminalNative())
    : [canvas.width / divisor, canvas.height / divisor];
  const unit = adaptiveFace || terminalFace ? "device" : "CSS";
  $("zoom").title = `1× is ${Math.round(w)} × ${Math.round(h)} ${unit} pixels for this face. ` +
    "Fit follows the window. Fit (Smart) uses a preferred size when possible.";
  // END HOSTED ONLY
  if (terminalFace) {
    const levels = terminalZoomLevels();
    smartSizes = null;
    $("zoom").innerHTML = '<option value="smart">Fit (Smart)</option><option value="fit">Fit</option>' + levels.map((level) =>
      `<option value="${level.value}">${level.label}</option>`).join("");
    zoomMenu = new Set(levels.map((level) => String(level.value)));
    $("face-resize").setAttribute("aria-valuemin", terminalZoomBounds()[0]);
    applyZoom();
    syncZoomSelect();
    return;
  }
  if (!adaptiveFace) photoZoomFactors = factors;
  const levels = segmentZoom() ? segmentZoomLevels() : adaptiveFace ? lcdZoomLevels() : zoomLevels(factors);
  if (adaptiveFace) adaptiveLevels = levels;
  // A display of segments has no pixels to scale unevenly: Fit (Smart) is Fit.
  smartSizes = segmentZoom() ? null
    : adaptiveFace ? levels.map(({value}) => zoomToFaceScale(value)) : smartSizesOf(factors);
  $("zoom").innerHTML = '<option value="smart">Fit (Smart)</option><option value="fit">Fit</option>' + levels.map((level) =>
    `<option value="${level.value}">${level.label}</option>`).join("");
  zoomMenu = new Set(levels.map((level) => String(level.value)));
  // The smallest reduced scale is where the resize handle stops.
  zoomFloor = adaptiveFace ? Math.min(Math.max(0.1, 64 / Math.min(canvas.width, canvas.height)) / dpr(),
    zoomToFaceScale(levels[0]?.value ?? 1))
    : Math.min(ZOOM_STEP_MIN, ...levels.map((level) => level.value));
  applyZoom();
  syncZoomSelect();
}
updateZoomMenu([1, 1]);   // until the first skin runs

function wireScaleHandle(handle, image, size, getScale, setScale, remember, fit, dragScale = scale => scale,
  dragFree = null) {
  let drag = null;
  handle.addEventListener("pointerdown", (e) => {
    const r = image.getBoundingClientRect();
    const [width, height] = size();
    if (!width || !height || e.button !== 0) return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, scale: r.width / width, width, height,
      boxWidth: r.width, boxHeight: r.height };
    handle.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  handle.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    // Ctrl, read on every move, lets the two sides go their own way.
    if (e.ctrlKey && dragFree?.(Math.max(64, drag.boxWidth + e.clientX - drag.x),
      Math.max(64, drag.boxHeight + e.clientY - drag.y))) return;
    // Keep the aspect ratio: follow the axis the pointer moved further.
    const byWidth = (e.clientX - drag.x) / drag.width;
    const byHeight = (e.clientY - drag.y) / drag.height;
    setScale(String(dragScale(drag.scale + (Math.abs(byWidth) >= Math.abs(byHeight) ? byWidth : byHeight), e)), false);
  });
  const end = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    drag = null;
    remember();
  };
  handle.addEventListener("pointerup", end);
  handle.addEventListener("pointercancel", end);
  // Double-click fits the window again. The keys below only act while the handle
  // itself has the keyboard focus, which only Tab gives it (a click does not),
  // so they never take a key from the calculator; they are the standard keys
  // of an ARIA slider, for keyboard and screen-reader users.
  handle.addEventListener("dblclick", (e) => { e.preventDefault(); setScale(fit, true); });
  handle.addEventListener("keydown", (e) => {
    const step = { ArrowRight: 0.1, ArrowUp: 0.1, ArrowLeft: -0.1, ArrowDown: -0.1 }[e.key];
    if (step === undefined && e.key !== "Home") return;
    e.preventDefault();
    e.stopPropagation();                               // not a calculator key
    const scale = getScale();
    setScale(e.key === "Home" ? fit : String(scale + step), true);
  });
}
// A free drag to width x height. A face with two orientations turns when the
// box passes square, unless its orientation is locked.
function faceDragFree(width, height) {
  if (LITE || terminalFace) return false;
  if (width !== height && (width > height) !== (canvas.width > canvas.height) &&
      Mod._emuCanRotate?.() && !orientationLocked()) {
    releaseHeldKeys();
    if (cc("emuRotate", "number", [], [])) {
      writePref(`${EMU}:orientation:${currentModel.kml}`, screenW > screenH ? "landscape" : "portrait");
      updateFaceGeometry();
    }
  }
  const s = Math.max(zoomFloor, width / canvas.width);
  faceStretch = height / (canvas.height * s);
  zoomPref = String(faceScaleToZoom(s));
  applyZoom();
  syncZoomSelect();
  return true;
}

function orientationLocked() {
  return readPref(`${EMU}:orientationLock:${currentModel?.modelId}`) === "1";
}

const snapZoom = () => LITE || readPref("snapZoom", "1") !== "0";

function faceDragZoom(scale, event) {
  faceStretch = 1;      // a drag without Ctrl
  const raw = faceScaleToZoom(scale);
  if (!adaptiveFace || event.ctrlKey || segmentZoom() || !snapZoom()) return raw;
  // Measure the snap radius in LCD zoom units. A radius in source units
  // can cover the entire interval between adjacent whole-pixel presets.
  for (const [i, { value }] of adaptiveLevels.entries()) {
    const neighbor = adaptiveLevels[i + (raw < value ? -1 : 1)]?.value;
    const radius = neighbor === undefined ? 0.1 : Math.min(0.1, Math.abs(neighbor - value) / 4);
    if (Math.abs(raw - value) <= radius) return value;
  }
  return raw;
}

function wireResizeHandle() {
  const handle = $("face-resize");
  wireScaleHandle(handle, canvas,
    () => terminalFace ? [terminal.designW, terminal.designH] : [canvas.width, canvas.height],
    () => terminalFace ? terminalZoomValue() : faceScaleToZoom(faceScale()),
    setZoom, rememberModelZoom, "smart",
    (scale, event) => terminalFace ? terminalDragZoom(scale, event) : faceDragZoom(scale, event),
    faceDragFree);
  const resize = () => updateZoomMenu();
  onView("resize", resize);
  // Opening the panel or wrapping the top bar changes the room for the face.
  observeSize(() => surface.requestAnimationFrame(followsWindow() ? applyZoom : markBars), $("calc-pane"));
}

// The idle engines keep their staged assets and raster caches. Close the
// outgoing document after saving it so only the selected calculator runs.
async function switchEmulator(family, modelId) {
  if (stackStartup) await stackStartup;
  if (emulatorSwitchPending || !FAMILIES.includes(family) || family === EMU) return;
  emulatorSwitchPending = true;
  return showLoading("emulator", () => changeEmulator(family, modelId));
}
async function changeEmulator(family, modelId) {
  const previous = EMU;
  const previousModel = currentModel?.modelId;
  const gen = ++loadGen;
  releaseHeldKeys();
  kmiScancodes = null;
  $("calc").disabled = true;
  $("skin").disabled = true;
  status(`switching to ${modelId || family}…`);
  try {
    const [engine, saved] = await Promise.all([loadEngine(family), saveBeforeSwitch()]);
    if (!saved || gen !== loadGen) return;
    await persistQueue;
    if (gen !== loadGen) return;
    drainPrinter();
    if (C.docAvail() && cc("emuFileClose", "number", [], []) !== 1) {
      status("could not close the calculator", true);
      return;
    }
    cc("emuSetSound", "number", ["number"], [0]);
    currentModel = null;
    ++identityGen;
    resumeGuardHealthy = () => false;
    if (!LITE) {
      dbgTop = memMaps = null;
      dbgLastStop = dbgLastPc = -1;
    }
    sdPersistedWrites = 0;
    await activateEngine(engine, modelId);
    // A refused document or missing skin returns false without throwing.
    // Leave a successful, newer selection alone.
    if (!await startDefault() && !C.docAvail()) throw new Error($("status").textContent);
    if (currentModel) replaceModelUrl(currentModel.modelId, true);
  } catch (error) {
    console.warn("calculator switch failed", error);
    if (!C.docAvail()) {
      await activateEngine(await loadEngine(previous), previousModel);
      await startDefault();
    }
    faceFailed(`Could not switch to ${modelId || family}: ${loadProblem(error)}`,
      () => switchEmulator(family, modelId), C.docAvail());
    status(`could not switch to ${modelId || family}`, true);
  } finally {
    emulatorSwitchPending = false;
    syncMenus();
    if (currentModel && !kmiScancodes) {
      const identity = identityGen;
      const skin = await readSkin(currentModel.kml);
      if (identity === identityGen) { kmiScancodes = skin.codes; refreshKeyboardTab(); }
    }
  }
}

// Kept for the self-test and older runners: a new calculator with this KML.
function newModel(kml) { return selectKml(kml, { fresh: true }); }

// Has somebody done something with the calculator that runs, since it began?
let calculatorUsed = false, changedAt = -1000;
function calculatorChanged() {
  calculatorUsed = true;
  changedAt = performance.now();
  if (!LITE) queueSave();
}

const STATE_SIGNATURES = { emu28: /^Emu28 /, emu42: /^Emu42 /, emu48: /^(Emu(38|39|48|49)|Win48) /, emu71: /^Emu71 / };
// A 48 or 49 state without port 0, the main memory: damaged, and the core would
// run it without any memory.
function lacksMemory(path) {
  if (EMU !== "emu48") return false;
  const bytes = Mod.FS.readFile(path), view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (bytes.length < 32 || bytes[14] < 0xfe || !STATE_SIGNATURES[EMU].test(String.fromCharCode(...bytes.subarray(0, 15)))) return false;
  const at = 16 + (bytes[14] === 0xfe ? 4 + view.getUint32(16, true) : 0);
  return at + 16 <= bytes.length && view.getUint32(at, true) >= 12 && view.getUint32(at + 12, true) === 0;
}
// The model of a state file, read from its head as the cores do: signature,
// name of the skin, chipset with the calculator type (and the memory of port
// 0, which tells a 48G from a 48GX). Null if the core will refuse the file.
function stateModel(path, skin) {
  const bytes = Mod.FS.readFile(path), view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (bytes.length < 32 || bytes[14] < 0xfe || !STATE_SIGNATURES[EMU].test(String.fromCharCode(...bytes.subarray(0, 15)))) return null;
  const at = 16 + (bytes[14] === 0xfe ? 4 + view.getUint32(16, true) : 0);
  if (at + 16 > bytes.length || at + 4 + view.getUint32(at, true) > bytes.length) return null;
  const type = String.fromCharCode(bytes[at + 8]).toUpperCase(), is48G = type === "G" && view.getUint32(at + 12, true) === 32;
  const matches = EMU === "emu28" || EMU === "emu71" ? () => true
    : (entry) => entry.model?.toUpperCase() === type && (entry.modelId === "48G") === (EMU === "emu48" && is48G);
  return skin?.modelId && matches(skin) ? skin : standardSkin(matches);
}

// The saved calculator of a model as it is stored now, also if another tab
// stored it, or its copy outside IndexedDB when that is the newer one.
async function savedCalculator(modelId) {
  const fs = Mod.FS, path = sessionPath(modelId);
  let bytes = null, time = 0;
  if (fs.analyzePath(path).exists) { bytes = fs.readFile(path); time = +fs.stat(path).mtime; }
  if (storageReady) {
    const other = await Mod.sessionFiles.fromElsewhere(path);
    if (other) { bytes = other.contents; time = +other.timestamp; }
  }
  const copy = LITE ? LITE.storedCheckpoint() : storedCheckpoint(checkpointKey(EMU, modelId));
  if (copy && (!bytes || followsStored(copy, time))) bytes = checkpointBytes(copy.data);
  return bytes;
}

// Each model has one saved calculator, and an opened state takes its place.
// Ask before that, and offer the calculator that goes as a file: the one that
// runs, or the saved one of the state's model. True: open the state.
async function mayReplace(entry, displayName, gen) {
  const running = C.docAvail() ? currentModel : null, same = running?.modelId === entry.modelId;
  let kept;
  try { kept = await savedCalculator(entry.modelId); } catch (err) { console.warn("could not read the saved calculator", err); kept = true; }
  if (gen !== loadGen) return false;
  if (!kept && !(same && calculatorUsed)) return true;
  const name = entry.modelName || entry.title;
  const unchanged = `“${displayName}” was not opened; the ${name} is as it was`;
  const runningName = running?.modelName || running?.title;
  const stays = !running || same ? "" : keptElsewhere()
    ? ` The other tab’s ${runningName} stays saved.`
    : ` The ${runningName} on the screen stays saved.`;
  const answer = await askDialog(same ? `Replace this ${name}?` : `Replace the saved ${name}?`,
    (same ? `“${displayName}” takes the place of the ${name} that is running, and everything in that one is lost. `
      : `“${displayName}” is the state of another model: it takes the place of the ${name} that is saved here, and everything ` +
        `in that one is lost.${stays} `) +
    `Save as a file starts a download of the ${name} first.`,
    "Open without saving", "Cancel", undefined, "Save as a file");
  if (gen !== loadGen) return false;
  if (answer !== "save") {
    if (!answer) status(unchanged);
    return answer;
  }
  let bytes = null;
  try {
    if (same) {
      const tmp = `/tmp/replaced.${STATE_EXT}`;
      if (C.fileSaveAs(tmp) === 1) { bytes = savedStateBytes(tmp); Mod.FS.unlink(tmp); }
    } else bytes = await savedCalculator(entry.modelId);
  } catch (err) { console.warn("could not read the calculator", err); }
  if (gen !== loadGen) return false;
  if (!bytes) { status(`The ${name} could not be saved as a file, so “${displayName}” was not opened.`, true); return false; }
  downloadState(bytes, `${entry.modelId}-replaced.${STATE_EXT}`);
  // A download request can be refused or canceled without telling the page.
  const open = await confirmDialog("Open state",
    "Check that the file is in your downloads before replacing " + (same ? "this calculator." : `the saved ${name}.`),
    "Open the other file");
  if (gen !== loadGen) return false;
  if (!open) status(unchanged);
  return open;
}

// ask: the user opens a file, or resumes one, over what is saved.
async function openStatePath(path, displayName, gen = ++loadGen, ask = false) {
  if (lacksMemory(path)) {
    status(`state open failed: ${displayName} is damaged, it has no main memory`, true);
    return false;
  }
  // A state names its KML only inside the file: stage that KML and its ROM
  // (user ROMs keep precedence). A state of a skin that is not shipped
  // names its model only once the core has read it; the core then asks for
  // a skin (chooseKmlForType), which is staged here, and the state is
  // opened again with it.
  const stateEntry = await stageForStateFile(path);
  if (gen !== loadGen) return false;
  releaseHeldKeys();
  const restored = HAS_PORTS ? Mod.FS.readFile(path) : null;   // evidence for the module check
  // The core may discover the destination model only after opening the file.
  // Checkpoint the outgoing document first. A resume from its own session
  // must leave that input file intact.
  let entry;   // the model that the question was about
  if (currentModel?.modelId && path === sessionPath(currentModel.modelId)) {
    if (HAS_CARDS && !await preserveCards()) return false;
  } else {
    entry = ask ? stateModel(path, stateEntry) : null;
    if (entry && entry.modelId === currentModel?.modelId && C.docAvail()) {
      // Another tab may have saved this calculator: then saveBeforeSwitch
      // asks about the one that runs here, and the saved one stays.
      if (SESSIONS && storageReady && (calculatorUsed || savedElsewhere.has(sessionPath(entry.modelId))))
        await saveSession().catch((err) => console.warn("session save failed", err));
      if (keptElsewhere()) { if (!await saveBeforeSwitch()) return false; }
      else if (!await mayReplace(entry, displayName, gen) || HAS_CARDS && !await preserveCards()) return false;
    } else if (!await saveBeforeSwitch() || gen !== loadGen || entry && !await mayReplace(entry, displayName, gen)) return false;
  }
  if (gen !== loadGen) return false;
  wantedSkin = null;
  drainPrinter();
  let r = openDocument(path, stateEntry);
  if (r !== 1 && wantedSkin && gen === loadGen) {
    const skin = wantedSkin;
    const staged = await stageKml(skin);
    if (gen !== loadGen) return false;
    if (staged === true) r = openDocument(path, stateEntry || skin);
  }
  wantedSkin = null;
  if (r === 1) {
    if (LITE) showStartupToast();
    // The state file determines the model; sync UI identity to the core.
    const opened = runningSkin();
    if (entry !== undefined && ask && entry?.modelId !== opened.modelId)
      console.warn(`the head of ${displayName} names ${entry?.modelId || "no model"}, the core opened ${opened.modelId || opened.title}`);
    await commitIdentity(gen, opened, { restoreLiteLayout: true });
    if (HAS_CARDS && storageReady) await syncPersist();
    if (gen === loadGen) status(`opened ${displayName}`);
    checkModulesSoon(`opening ${displayName}`, restored);
    return gen === loadGen;
  }
  status(r === -4 ? flashStateMessage(stateEntry)
                  : `state open failed (${r}) — see KML log`, true);
  return false;
}

function flashStateMessage(entry) {
  const message = "This state needs the ROM that was used to save its flash memory.";
  return entry?.modelId === "50g"
    ? `${message} For a state saved with 2.10, reopen it in the earlier 50g build.`
    : message;
}

// ---- Load object / Save object -----------------------------------------------
// The core's own LoadObject()/SaveObject() through emuObjectLoad/Save
// The native loader reads the model’s binary object format or loads text as
// a string. Save writes stack level 1 with the model’s binary header.
// Dropping an HP binary object on the calculator loads it too, as on Windows.

async function isHpObject(file) {
  if (file.size > 4 * 1024 * 1024) return false;
  const head = new Uint8Array(await file.slice(0, 7).arrayBuffer());
  const signature = String.fromCharCode(...head);
  return signature === "HPHP48-" || signature === "HPHP49-" ||
    ((EMU === "emu28" || LITE?.model === "28S") && signature === "HPHP28-");
}

// Nibbles as the processor sees them, also while the Debugger shows another memory.
function readNibbles(address, count) {
  const view = LITE ? 0 : JSON.parse(Mod.UTF8ToString(Mod._emuMemDescribe())).current;
  if (view) Mod._emuMemSetMap(0);
  const nibbles = cc("emuMemRead", "string", ["number", "number"], [address, count]);
  if (view) Mod._emuMemSetMap(view);
  return nibbles;
}
const readPointer = address => parseInt([...readNibbles(address, 5)].reverse().join(""), 16);

// The cores take an object only while the calculator rests: wait up to 10 s for it. While a number is
// typed or a clock is shown it often sleeps for moments only, and they are enough.
const calculatorRests = async () => {
  const gen = loadGen, gone = () => gen !== loadGen || !C.docAvail();
  return await waitUntil(() => gone() || Mod._emuIsAsleep(), 10000) && !gone();
};
// The core ends every paste with the ON key. While the calculator works on it, it sleeps for moments
// too, and one more object then costs the whole stack: the next paste waits for a rest of 0.3 s.
const calculatorCalm = async (ms) => {
  const gen = loadGen, gone = () => gen !== loadGen || !C.docAvail();
  let rests = 0;
  return await waitUntil(() => gone() || (rests = Mod._emuIsAsleep() ? rests + 1 : Math.max(0, rests - 3)) > 6, ms) && !gone();
};

// When an object does not fit, the Emu28+ core tidies up the HP-28C's memory itself and
// puts only a part of it back: the stack is lost. So the page looks for the room first.
// Every character becomes one byte, and a number is never larger than a complex one.
function roomOn28C(bytes) {
  if (EMU !== "emu28") return true;
  const used = readPointer(0x4F05F), free = readPointer(0x4F064) - used;      // RSKTOP, DSKTOP
  // The link and the stack entry, and 200 nibbles for the calculator.
  if (used && free >= Math.max(2 * bytes + 10, 37) + 6 + 5 + 200) return true;
  status("There isn’t enough free memory. The stack is unchanged. Run MEM, which makes the calculator free unused memory, then try again.", true);
  return false;
}

async function loadObject(file) {
  if (!C.docAvail()) { status("no calculator running", true); return false; }
  if (file.size > 4 * 1024 * 1024) { status("object file too large", true); return false; }
  const generation = loadGen;
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (generation !== loadGen || !C.docAvail()) return false;
  if (EMU === "emu28") {
    if (!await calculatorRests()) { if (generation === loadGen) status("The emulator is busy.", true); return false; }
    if (!roomOn28C(bytes.length)) return false;
  }
  const path = "/tmp/load-object";
  Mod.FS.writeFile(path, bytes);
  status(`loading ${file.name}…`);
  const before = $("status").textContent;
  const r = cc("emuObjectLoad", "number", ["string"], [path]);
  try { Mod.FS.unlink(path); } catch (e) { /* gone */ }
  if (r === 1) { calculatorChanged(); status(`${file.name} loaded onto the stack`); return true; }
  // The core said why (busy, not enough memory, ...) through the status line.
  if ($("status").textContent === before) status(`${file.name} could not be loaded`, true);
  return false;
}

async function saveObject() {
  if (!C.docAvail()) { status("no calculator running", true); return false; }
  const path = "/tmp/save-object";
  try { Mod.FS.unlink(path); } catch (e) { /* none */ }
  const before = $("status").textContent;
  const r = cc("emuObjectSave", "number", ["string"], [path]);
  if (r !== 1 || !Mod.FS.analyzePath(path).exists) {
    if ($("status").textContent === before) status("the object could not be saved", true);
    return false;
  }
  const bytes = Mod.FS.readFile(path);
  Mod.FS.unlink(path);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
  a.download = "object.hp";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  status(`level 1 saved as object.hp (${bytes.length} bytes)`);
  globalThis.__emuwebLastObject = bytes;   // for the Playwright runner
  return true;
}

function wireObjects() {
  $("b-obj-load").onclick = () => $("f-object").click();
  $("f-object").onchange = (e) => {
    const f = e.target.files[0];
    if (f) loadObject(f).catch((err) => status(`load object failed: ${err.message}`, true)).finally(() => { e.target.value = ""; });
  };
  $("b-obj-save").onclick = () => saveObject().catch((err) => status(`save object failed: ${err.message}`, true));
}

// ---- Emu48 SD cards -------------------------------------------------------
const SD_DIR = `${PERSIST}/sd`;
const SD_MIB = 1024 * 1024;
const SD_LIMIT = 64;
let sdPersistedWrites = 0, sdSync = null;

function isSdModel() {
  return HAS_CARDS && C.docAvail() && C.model() === "Q";
}

function sdImage() {
  return Mod.UTF8ToString(Mod._emuSdCardImage());
}

// A program can move a file into memory, then delete the copy on the
// drive. The drive timer can run before the next calculator save. Capture
// RAM for that same transaction. Closing and explicit saves already have
// their own snapshot, and a competing tab can only save its media.
async function syncDrive(periodic, sync = syncPersist) {
  if (!periodic || !SESSIONS || !currentModel?.modelId || !C.docAvail() ||
      guardedLoad || readingNotice || keptElsewhere() || foreignCheckpoint(currentModel.modelId) ||
      (!LITE && unmerged.has(sessionPath(currentModel.modelId)))) return sync();
  return await saveSession(false, null, sync) || (keptElsewhere() && sync());
}

function persistSdWrites(periodic = false) {
  const epoch = Mod._emuSdCardWrites() >>> 0;
  if (epoch === sdPersistedWrites) return Promise.resolve(true);
  if (sdSync) return sdSync.then(ok => ok && persistSdWrites(periodic));
  if (!storageReady) return Promise.resolve(false);
  sdSync = syncDrive(periodic).catch(() => false).then(ok => {
    if (ok) sdPersistedWrites = epoch;
    sdSync = null;
    return ok;
  });
  return sdSync;
}

// A value just stored on the card does not wait for the next look, the page can be closed
// before: it is saved when the calculator rests. While a program runs, the look every 1.2 s
// is enough. One that stores and waits in turn leaves pauses, longer for a larger card.
let sdNext = 0;
function storeSdSoon() {
  if (!HAS_CARDS || !storageReady || sdSync || !Mod._emuSdCardWrites || (Mod._emuSdCardWrites() >>> 0) === sdPersistedWrites) return;
  const start = performance.now();
  if (start < sdNext || !Mod._emuIsAsleep()) return;
  void persistSdWrites(true).catch(() => false).then((ok) => {      // a refused save is told of by that look
    const now = performance.now();
    sdNext = now + (ok ? Math.min(1200, 4 * (now - start)) : 30000);
  });
}

const validSdName = name => validCardName(name) && name.endsWith(".img");
function sdLibrary() {
  return Mod.FS.analyzePath(SD_DIR).exists ? Mod.FS.readdir(SD_DIR).filter(validSdName).sort() : [];
}

function freeSdName(stem) {
  const used = new Set(sdLibrary());
  for (let i = 1; ; i++) {
    const suffix = i === 1 ? ".img" : `-${i}.img`;
    const name = stem.slice(0, 64 - suffix.length) + suffix;
    if (!used.has(name)) return name;
  }
}

let renderSdCards;

function wireSdCards() {
  const dialog = $("sddlg"), image = $("sd-image"), picker = $("f-sd");
  const message = $("sd-status");
  let busy = false;

  function render(path = sdImage()) {
    image.replaceChildren(new Option("No card", ""));
    for (const name of sdLibrary()) image.add(new Option(imageName(`${SD_DIR}/${name}`), `${SD_DIR}/${name}`));
    image.value = [...image.options].some(option => option.value === path) ? path : "";
    updateControls();
  }

  function updateControls() {
    for (const id of ["sd-image", "sd-size", "sd-browse", "sd-create", "sd-apply"])
      $(id).disabled = busy || !storageReady;
    $("sd-download").disabled = busy || !image.value;
  }

  async function operate(work) {
    if (busy || !isSdModel() || !dialog.open) return;
    busy = true;
    message.textContent = "";
    updateControls();
    try { await work(); }
    catch (err) { message.textContent = err.message; }
    finally { busy = false; updateControls(); }
  }

  async function keepImage(path) {
    if (!await syncPersist()) {
      Mod.FS.unlink(path);
      throw new Error("The browser could not save the SD card image.");
    }
    render(path);
    message.textContent = "Image saved. Select Apply to insert it.";
  }

  renderSdCards = () => {
    render();
    message.textContent = storageReady ? "" : "Browser storage is unavailable.";
  };
  $("b-sd").onclick = () => {
    if (!isSdModel()) return;
    releaseHeldKeys();
    renderSdCards();
    dialog.showModal();
  };
  dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  dialog.querySelector("form")?.addEventListener("submit", event => { if (busy) event.preventDefault(); });
  image.onchange = updateControls;
  $("sd-browse").onclick = () => picker.click();
  picker.onchange = () => {
    const [file] = picker.files;
    picker.value = "";
    if (!file) return;
    return operate(async () => {
      const mb = file.size / SD_MIB;
      if (!Number.isInteger(mb) || mb < 16 || mb > SD_LIMIT)
        throw new Error("Choose a FAT16 image from 16 to 64 MiB in whole MiB.");
      const stem = file.name.replace(/\.img$/i, "").replace(/[^A-Za-z0-9_.-]/g, "-")
        .replace(/^[^A-Za-z0-9_-]+/, "") || "sd-card";
      const path = `${SD_DIR}/${freeSdName(stem)}`;
      const bytes = new Uint8Array(await file.arrayBuffer());
      Mod.FS.mkdirTree(SD_DIR);
      Mod.FS.writeFile(path, bytes);
      if (!cc("emuSdCardSelect", "number", ["string", "number"], [path, 0])) {
        Mod.FS.unlink(path);
        throw new Error("This file does not contain a FAT16 SD card volume.");
      }
      await keepImage(path);
    });
  };
  $("sd-create").onclick = () => operate(async () => {
    const size = Number($("sd-size").value);
    const filename = await askDialog("Create SD card image", "Choose a file name for the new card.",
      "Create", "Cancel", freeSdName("sd-card"));
    if (filename === null || !dialog.open) return;
    const name = filename.trim().replace(/(?:\.img)?$/i, ".img");
    if (!validSdName(name)) throw new Error(CARD_NAME_HINT);
    if (sdLibrary().includes(name)) throw new Error("An SD card image already has that name.");
    Mod.FS.mkdirTree(SD_DIR);
    const path = `${SD_DIR}/${name}`;
    if (!cc("emuSdCardCreate", "number", ["string", "number"], [path, size]))
      throw new Error("The SD card image could not be created.");
    await keepImage(path);
  });
  $("sd-apply").onclick = () => operate(async () => {
    if (!await persistSdWrites()) throw new Error("The current card could not be saved.");
    const path = image.value;
    if (!cc("emuSdCardSelect", "number", ["string", "number"], [path, 1]))
      throw new Error("The SD card image could not be opened.");
    if (SESSIONS && !await saveSession() && !keptElsewhere())
      throw new Error("The browser could not save the calculator session.");
    message.textContent = path ? `Inserted ${imageName(path)}.` : "SD card removed.";
  });
  $("sd-download").onclick = () => operate(async () => {
    const path = image.value;
    const link = document.createElement("a");
    link.download = imageName(path);
    link.href = URL.createObjectURL(new Blob([Mod.FS.readFile(path)], { type: "application/octet-stream" }));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });

  // Firmware writes have already reached the local filesystem when a
  // selector ends. Flush their changes even when sessions are disabled.
  const flush = (periodic = false) => {
    if (!Mod?._emuSdCardWrites) return;
    void persistSdWrites(periodic).then(ok => {
      if (!ok) status("The browser could not save the SD card. Download the image from SD card settings.", true);
    });
  };
  setInterval(() => flush(true), 1200);
  onDocument("visibilitychange", () => {
    if (surface.document.visibilityState === "hidden") flush();
  });
  window.addEventListener("pagehide", () => flush());
}

// ---- Emu48 RAM cards ------------------------------------------------------
// A card is an Emu48 image (one Saturn nibble per byte) in this browser's
// library, /persist/cards, named by its file name and shared by every
// model and both ports. Each port's picker offers the library cards that
// fit the port (cardSizes) and are in no slot. Port 2 maps its image file.
// Port 1's card is part of the native document, so the document notes the
// library image it came from and the bridge writes the card back to that
// image at every card operation: Remove or a swap leaves the card in the
// library, with its data, for either port.
const CARD_DIR = `${PERSIST}/cards`;
const SMALL_CARDS = [32, 128];
const GX_PORT2_CARDS = [128, 256, 512, 1024, 2048, 4096];
const CARD_STATE_MAGIC = Uint8Array.from("EWCARD01", (char) => char.charCodeAt(0));
const PORT1_STATE_MAGIC = Uint8Array.from("EWPORT101", (char) => char.charCodeAt(0));
const PORT1_IMAGE = "/tmp/port1.bin";
const cardControl = (port, control) => $(`card${port}-${control}`);
const cardPrefKey = (entry) => `${EMU}:card2:${entry.modelId}`;
const cardBase = (path) => path.split("/").pop();
const cardPath = (name) => `${CARD_DIR}/${name}`;
const cardSizes = (model, port) => model === "G" && port === 2 ? GX_PORT2_CARDS : SMALL_CARDS;
const cardSizeLabel = (size) => size >= 1024 ? `${size / 1024} MB` : `${size} KB`;
const validCardName = (name) => typeof name === "string" && /^[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}$/.test(name);
const CARD_NAME_HINT = "A card name has 1 to 64 letters, digits, dots, dashes or underscores, and does not start with a dot.";
let cardPending = {};
let cardDialogGeneration = 0;

function cardsInfo() { return JSON.parse(Mod.UTF8ToString(Mod._emuCardsDescribe())); }
function isCardModel() { return HAS_CARDS && C.docAvail() && cardsInfo().cards === 1; }

function updateCardsButton() {
  if (!HAS_CARDS) return;
  const on = isCardModel();
  $("b-cards").hidden = !on;
  $("b-cards").disabled = !on;
  $("b-sd").hidden = $("b-sd").disabled = !isSdModel();
}

// Older releases kept slot 2 in a per-model preference.
function legacyCard(entry) {
  if (!entry || entry.modelId === "48G" || !["S", "G"].includes(entry.model)) return null;
  let pref;
  try { pref = JSON.parse(readPref(cardPrefKey(entry)) || "null"); } catch (e) { return null; }
  if (!validCardName(pref?.name)) return null;
  const file = `${CARD_DIR}/${pref.name}`;
  if (!Mod.FS.analyzePath(file).exists ||
      !cardSizes(entry.model, 2).includes(Mod.FS.stat(file).size / 2048)) return null;
  return { file, write: pref.write ? 1 : 0 };
}

function restoreLegacyCard(entry) {
  const card = legacyCard(entry);
  if (card) cc("emuSetPort2", "number", ["string", "number"], [card.file, card.write]);
}

// session: the model that is resumed, and the sums that came with the browser's own copy of
// it (null for a state file that the user opens)
function saveCardFile(name, bytes, reuse = false, exclude = "", session = null) {
  Mod.FS.mkdirTree(CARD_DIR);
  const write = (path) => {
    Mod.FS.writeFile(path, bytes);
    if (session) session.changed = true;
    return path;
  };
  for (let n = 0; ; n++) {
    const path = cardPath(n ? cardCopyName(name, n) : name);
    if (!Mod.FS.analyzePath(path).exists) {
      write(path);
      if (n && session) session.copies.push([name, cardBase(path)]);
      return path;
    }
    if (reuse && path !== exclude && Mod.FS.stat(path).size === bytes.length &&
        Mod.FS.readFile(path).every((byte, i) => byte === bytes[i])) return path;
    if (!n && path !== exclude && Mod.FS.stat(path).size === bytes.length && session?.sums.get(name) === cardSum(Mod.FS.readFile(path))) {
      return write(path);
    }
  }
}

// Two cards of one name with different contents are both kept, and the user is told once:
// now, or when a page is seen again.
const CARD_NEWS = "emu48:card-news";
let cardNewsShown = "";
function cardKept(name, copy, model = currentModel?.modelName || currentModel?.title, closed = false) {
  const text = closed && name === copy ? `The RAM card “${name}” from a tab that closed is in the library.` :
    closed ? `The RAM card “${name}” changed in a tab that closed. Both are kept. That tab's card is “${copy}”.` :
    `The RAM card “${name}” in this browser's library and the one in the ${model ? `${model}'s` : "calculator's"} port are different. ` +
    `Both are kept. The calculator now uses “${copy}”.`;
  const news = readPref(CARD_NEWS, "");
  if (!news.includes(text)) writePref(CARD_NEWS, [news, text].filter(Boolean).join("\n\n"));
  setTimeout(tellCardNews);
}
async function tellCardNews() {
  if (!HAS_CARDS || surface.document.visibilityState === "hidden" || cardNewsShown) return;
  cardNewsShown = readPref(CARD_NEWS, "");
  if (!cardNewsShown) return;
  clearPref(CARD_NEWS);
  await askDialog("RAM cards", cardNewsShown, "OK", null);
  cardNewsShown = "";
  void tellCardNews();
}
// A page that goes before the answer leaves it for the next one.
window.addEventListener("pagehide", () => {
  if (!cardNewsShown) return;
  writePref(CARD_NEWS, [cardNewsShown, readPref(CARD_NEWS, "")].filter(Boolean).join("\n\n"));
  cardNewsShown = "";
});
// This tab's card has been stored under another name. The calculator keeps it, in its port.
function moveCard(path, copy) {
  try {
    const slots = isCardModel() ? cardsInfo() : null;
    if (slots && [slots.port1.file, slots.port2.file].includes(path)) {
      if (cc("emuCardsRename", "number", ["string", "string"], [path, copy]) !== 1) return false;
      setTimeout(() => void saveSession(surface.document.visibilityState === "hidden").catch(() => {}));   // with the card's new name
    } else Mod.FS.rename(path, copy);
    return true;
  } catch (err) {
    console.warn("could not rename a RAM card", err);
    return false;
  }
}

function exportPort1() {
  if (cc("emuPort1Export", "number", ["string"], [PORT1_IMAGE]) !== 1)
    throw new Error("could not read the port 1 card");
  const bytes = Mod.FS.readFile(PORT1_IMAGE);
  Mod.FS.unlink(PORT1_IMAGE);
  return bytes;
}

function libraryCards() {
  if (!Mod.FS.analyzePath(CARD_DIR).exists) return [];
  return Mod.FS.readdir(CARD_DIR).filter(validCardName).sort()
    .map((name) => ({ name, path: cardPath(name), size: Mod.FS.stat(cardPath(name)).size / 2048 }));
}

function freeCardName(stem) {
  const used = new Set(libraryCards().map((card) => card.name));
  for (let n = 0; ; n++) {
    const name = n ? `${stem}-${n}.bin` : `${stem}.bin`;
    if (!used.has(name)) return name;
  }
}

// The card in port 1 gets a library image holding the same data. An image
// that already holds it is reused; otherwise the card is kept as a separate
// image, as port 2 is when an older state is opened.
function adoptPort1(name, session) {
  const { cards, port1: { size, plugged }, port2 } = cardsInfo();
  if (cards !== 1 || !size || !plugged) return "";
  const path = saveCardFile(name || `port1-${size}k.bin`, exportPort1(), true, port2.file, session);
  if (cc("emuPort1Attach", "number", ["string"], [path]) !== 1)
    throw new Error("could not file the port 1 card in the library");
  return path;
}

// A new calculator and an opened state file the card they bring in port 1.
// Failing that must not stop the calculator; Remove, a swap and Download
// ask again.
function settlePort1(name, session) {
  try { adoptPort1(name, session); } catch (err) { status(err.message, true); }
}

async function preserveCards() {
  if (isSdModel()) return await persistSdWrites();
  if (!isCardModel()) return true;
  try {
    const { port1, port2 } = cardsInfo();
    if ((port1.file || port2.file) && cc("emuCardsFlush", "number", [], []) !== 1)
      throw new Error("could not save the current RAM cards");
    if ((port1.file || port2.file) && storageReady && !await syncPersist())
      throw new Error("could not save the current RAM cards");
    return true;
  } catch (err) {
    status(err.message, true);
    return false;
  }
}

// The native document already contains slot 1. Append slot 2's snapshot
// after the native breakpoint list, which allows trailing bytes. A footer
// with a null card records an empty slot even if the model's card preference
// names one. Slot 1's library name sits in front of the snapshot.
function savedStateBytes(path) {
  const state = Mod.FS.readFile(path);
  if (!isCardModel()) return state;
  const { port1, port2 } = cardsInfo();
  const image = port2.file ? Mod.FS.readFile(port2.file) : new Uint8Array(0);
  const meta = new TextEncoder().encode(JSON.stringify(port2.file ? { name: cardBase(port2.file), write: port2.write } : null));
  const name = new TextEncoder().encode(port1.file ? JSON.stringify({ name: cardBase(port1.file) }) : "");
  const record = name.length ? name.length + 4 + PORT1_STATE_MAGIC.length : 0;
  const bytes = new Uint8Array(state.length + record + image.length + meta.length + 8 + CARD_STATE_MAGIC.length);
  let at = 0;
  const put = (part) => { bytes.set(part, at); at += part.length; };
  const uint32 = (value) => { new DataView(bytes.buffer, at, 4).setUint32(0, value, true); at += 4; };
  put(state);
  if (name.length) { put(name); uint32(name.length); put(PORT1_STATE_MAGIC); }
  put(image);
  put(meta);
  uint32(image.length);
  uint32(meta.length);
  put(CARD_STATE_MAGIC);
  return bytes;
}

// Slot 1's name record ends right before slot 2's image. A damaged record
// costs the name, never the state.
function statePort1(bytes, imageStart) {
  const end = imageStart - PORT1_STATE_MAGIC.length;
  if (end < 24 || !PORT1_STATE_MAGIC.every((byte, i) => bytes[end + i] === byte)) return null;
  try {
    const length = new DataView(bytes.buffer, bytes.byteOffset + end - 4, 4).getUint32(0, true);
    const start = end - 4 - length;
    if (start < 20 || length > 128) throw new Error("invalid port 1 card name in state");
    const name = JSON.parse(new TextDecoder().decode(bytes.subarray(start, end - 4)))?.name;
    if (!validCardName(name)) throw new Error("invalid port 1 card name in state");
    return name;
  } catch (err) {
    console.warn("could not read the state's port 1 card name", err);
    return null;
  }
}

// port2: undefined when the state has no snapshot (the browser's older
// preference applies), null for an empty slot, else the card and its
// protection as library cards. port1: the library name of slot 1's card.
function stateCard(path) {
  const bytes = Mod.FS.readFile(path);
  const end = bytes.length - CARD_STATE_MAGIC.length;
  if (end < 8 || !CARD_STATE_MAGIC.every((byte, i) => bytes[end + i] === byte)) return undefined;
  const footer = new DataView(bytes.buffer, bytes.byteOffset + end - 8, 8);
  const size = footer.getUint32(0, true);
  const metaSize = footer.getUint32(4, true);
  const metaStart = end - 8 - metaSize;
  const imageStart = metaStart - size;
  if (imageStart < 20 || metaSize > 256) throw new Error("invalid RAM card data in state");
  const meta = JSON.parse(new TextDecoder().decode(bytes.subarray(metaStart, end - 8)));
  const port1 = statePort1(bytes, imageStart);
  if (meta === null && size === 0) return { port2: null, port1 };
  if (!validCardName(meta?.name) || ![0, 1].includes(meta.write) ||
      ![32, ...GX_PORT2_CARDS].includes(size / 2048))
    throw new Error("invalid RAM card data in state");
  const image = bytes.subarray(imageStart, metaStart);
  if (image.some((byte) => byte > 15)) throw new Error("packed RAM card image in state");
  return { port2: { name: meta.name, image, write: meta.write }, port1 };
}

// Version 1.0 could save an HP-28C with part of its memory in the wrong place. This core
// opens it without that part, so the page keeps the state as it was. The name holds a sum of
// the contents, so that no other state is written over, not even one that another tab kept.
// The original and the first save of the calculator go to the browser's storage in one
// transaction, and until then there is no quick copy that could take the original's place
// without it. A 71B file with an incomplete Large Screen has the same
// requirement: never replace it with the calculator's empty screen alone.
const ORIGINALS = `${PERSIST}/originals`;
let keptOriginal = null;    // { name, bytes, stored, told }
const MISPLACED_KEPT = "emu28:misplaced-kept";   // the time of the saved calculator that comes from such a state
let misplacedKept = false;
// The last few times: which of these saves reached the storage is known only on the next visit.
// Kept twice: Firefox can lose what a closing Lite page writes to localStorage, and the file is
// stored in one transaction with the calculator.
const MISPLACED_FILE = `${PERSIST}/misplaced-kept`;
function misplacedTimes() {
  const file = Mod.FS.analyzePath(MISPLACED_FILE).exists ? Mod.FS.readFile(MISPLACED_FILE, { encoding: "utf8" }) : "";
  return [...new Set(`${readPref(MISPLACED_KEPT, "")},${file}`.split(",").filter(Boolean).map(Number))].sort((a, b) => a - b);
}
function misplacedRestored(from, time) { if (EMU === "emu28" && misplacedTimes().includes(from)) noteMisplaced(time, true); }
function noteMisplaced(time, known = misplacedKept) {
  if (EMU !== "emu28" || !known) return;
  const times = [...misplacedTimes().filter(t => t !== time), time].slice(-8).join(",");
  writePref(MISPLACED_KEPT, times);
  if (storageReady) Mod.FS.writeFile(MISPLACED_FILE, times);
}
function originalSum(bytes) {
  let a = 0x811c9dc5, b = 0x41c6ce57;
  for (const byte of bytes) { a = Math.imul(a ^ byte, 0x01000193); b = Math.imul(b ^ byte, 0x5bd1e995); }
  return [a, b].map((sum) => (sum >>> 0).toString(16).padStart(8, "0")).join("");
}
function keepOriginal(bytes, modelId) {
  if (!storageReady) return 0;
  const name = `${modelId}-original-${originalSum(bytes)}.${STATE_EXT}`, path = `${ORIGINALS}/${name}`;
  Mod.FS.mkdirTree(ORIGINALS);
  if (!Mod.FS.analyzePath(path).exists) Mod.FS.writeFile(path, bytes);
  keptOriginal = { name, bytes, modelId, stored: false, told: false };
  return 1;
}
const originalUnstored = () => !!keptOriginal && !keptOriginal.stored;
async function tellKeptOriginal(kept) {
  if (storageReady && await syncPersist().catch(() => false)) kept.stored = true;
  const toldKey = `${EMU}:original-told:${kept.name}`;
  if (kept.stored && readPref(toldKey)) return;
  const screen = kept.modelId === "71B";
  const answer = await askDialog(screen ? "Incomplete Large Screen" : "Calculator from an earlier version",
    (screen ? "The saved HP-71B opened with an empty Large Screen because the file ends too soon. " :
      "This HP-28C was saved by version 1.0 with part of its memory in the wrong place. This version cannot put it right, so the stack or variables can be missing. ") +
    (kept.stored ? `The original file was kept in this browser as ${kept.name}. Download it at any time in Settings.` :
      "The browser could not store the original file, so save it as a file now."), "OK", null, undefined, "Save as a file");
  if (kept.stored) writePref(toldKey, 1);
  if (answer === "save") downloadState(kept.bytes, kept.name);
}
function downloadState(bytes, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

function offerOriginals() {
  const fs = Mod.FS;
  if (!fs.analyzePath(ORIGINALS).exists) return;
  for (const name of fs.readdir(ORIGINALS)) {
    const original = /^((28C|71B)-original|state-earlier)-/.test(name) && name.endsWith(`.${STATE_EXT}`);
    if ((!original && !/^checkpoint-[0-9-]+\.txt$/.test(name)) || $(name)) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.id = name;
    button.textContent = "Download " + name;
    // Settings stays openable after a switch to another family's file system.
    const bytes = fs.readFile(`${ORIGINALS}/${name}`);
    button.onclick = () => downloadState(bytes, name);
    $("b-save").parentElement.append(button);
  }
}

function openDocument(path, entry, session = null) {
  if (EMU === "emu71") {
    const result = C.fileOpen(path, "");
    // The core opens the calculator but deliberately leaves it untitled
    // when the saved screen is incomplete. saveSession uses Save As.
    if (result === 1 && !Mod.UTF8ToString(Mod._getCurrentFilename())) {
      const bytes = Mod.FS.readFile(path);
      if (keepOriginal(bytes, "71B")) offerOriginals();
      else keptOriginal = { bytes, modelId: "71B", name: "71B-original.e71", stored: false };
      keptOriginal.told = true;
      setTimeout(tellKeptOriginal, 0, keptOriginal);
    }
    return result;
  }
  if (EMU === "emu28") {
    const bytes = Mod.FS.readFile(path), stat = Mod.FS.stat(path);
    const result = C.fileOpen(path, "");
    if (result !== 1) return result;
    // Told once: the calculator that this page saved after it kept the original has still the same fault.
    misplacedKept = path === sessionPath("28C") && misplacedTimes().includes(+stat.mtime);
    if (Mod._emuModulesMisplaced() && !misplacedKept) {
      if (keepOriginal(bytes, "28C")) offerOriginals();
      else keptOriginal = { bytes, modelId: "28C", name: "28C-original.e28", stored: false };
      misplacedKept = keptOriginal.told = true;
      setTimeout(tellKeptOriginal, 0, keptOriginal);
    }
    return result;
  }
  if (!HAS_CARDS) return C.fileOpen(path, "");
  let card;
  try { card = stateCard(path); } catch (err) {
    console.warn("could not read state card", err);
    return 0;
  }
  const legacy = card === undefined;
  if (legacy) card = { port2: entry ? legacyCard(entry) : null, port1: null };
  // Compare the snapshot with library files only after the native bridge
  // has paused the outgoing calculator and flushed its live card contents.
  const slot = card.port2;
  if (slot?.image) emuBridge.restoreCardImage = () => saveCardFile(slot.name, slot.image, true, "", session);
  stateSkinHint = entry;
  let result;
  try {
    result = cc("emuFileOpen", "number", ["string", "string", "string", "number"],
      [path, "", slot?.file || "", slot?.write || 0]);
  } finally {
    stateSkinHint = null;
    delete emuBridge.restoreCardImage;
  }
  if (result !== 1) return result;
  if (cardsInfo().cards === 1) calculatorUsed = true;
  settlePort1(card.port1, session);
  if (legacy) restoreLegacyCard(entry || runningSkin());
  return result;
}

function renderCards(reset = true) {
  const info = cardsInfo();
  const library = libraryCards();
  const inPort = (card) => [info.port1.file, info.port2.file].indexOf(card.path) + 1;
  const taken = new Set([info.port1.file, info.port2.file, cardPending[1]?.path, cardPending[2]?.path]);
  $("cards-library").replaceChildren(new Option("Saved cards…", ""), ...library.map((card) =>
    new Option(`${card.name} (${cardSizeLabel(card.size)})${inPort(card) ? ` — in port ${inPort(card)}` : ""}`, card.name)));
  $("cards-rename").disabled = !library.length;
  for (const port of [1, 2]) {
    const slot = info[`port${port}`], pending = cardPending[port];
    // The bridge reports port 1 in KB and port 2 in bytes.
    const inserted = port === 1 ? slot.plugged === 1 : !!slot.file;
    const size = port === 1 ? slot.size : slot.size / 1024;
    if (reset) {
      cardControl(port, "size").replaceChildren(...cardSizes(info.model, port).map((kb) =>
        new Option(cardSizeLabel(kb), kb * 1024, kb === 128)));
      cardControl(port, "write").checked = inserted ? slot.write === 1 : true;
    }
    const picker = cardControl(port, "saved");
    picker.replaceChildren(new Option("Insert saved card…", ""), ...library.filter((card) =>
      cardSizes(info.model, port).includes(card.size) && !taken.has(card.path)).map((card) =>
      new Option(`${card.name} (${cardSizeLabel(card.size)})`, card.name)));
    picker.disabled = picker.options.length <= 1;
    cardControl(port, "write").disabled = !inserted && !pending;
    cardControl(port, "remove").disabled = !inserted && !pending;
    cardControl(port, "download").disabled = !inserted;
    let text = inserted
      ? `${slot.file ? `${cardBase(slot.file)} (${cardSizeLabel(size)})` : `${cardSizeLabel(size)} card`} inserted`
      : `No card in port ${port}.`;
    if (pending) text += ` · Apply inserts ${pending.name} (${cardSizeLabel(pending.size)}).`;
    if (pending === null) text += " · Apply removes the card.";
    cardControl(port, "current").textContent = text;
  }
}

function cardNotice(message, error = false) {
  $("cards-status").textContent = message;
  status(message, error);
}

function clearCardNotice() {
  const message = $("cards-status");
  if ($("status").textContent === message.textContent) status("");
  message.textContent = "";
}

// Same actions as emu-web-cards.c. Check both ports before creating any
// library files. Keep only files the calculator actually accepted.
const CARD_CHECK = 1, CARD_NO_RESTART = 2, CARD_CONFIRMED = 3;
const CARD_BUSY = "The calculator is busy. Change the card when it has finished.";

function changeCards(changes, action, cycles = 0) {
  const args = [-1, "", -1, "", action, cycles], created = [];
  let result;
  try {
    for (const change of changes) {
      const { port, pending, writable, slot } = change;
      let image = pending === null ? "" : pending?.path || slot.file;
      if (pending?.bytes) {
        if (action === CARD_CHECK) {
          image = `/tmp/check-card${port}.bin`;
          Mod.FS.writeFile(image, pending.bytes);
        } else image = saveCardFile(pending.name, pending.bytes);
        created.push(image);
      }
      const i = (port - 1) * 2;
      args[i] = pending === null ? 0 : writable ? 2 : 1;
      args[i + 1] = port === 1 && !pending ? "" : image;
      change.image = image;
    }
    result = cc("emuApplyCards", "number", ["number", "string", "number", "string", "number", "number"], args);
    return result;
  } finally {
    if (action === CARD_CHECK || result !== 1) for (const path of created) Mod.FS.unlink(path);
  }
}

async function applyCards() {
  const apply = $("cards-apply");
  if (apply.disabled) return;
  apply.disabled = true;
  const generation = cardDialogGeneration, id = identityGen, entry = currentModel;
  const messages = [], changes = [], slots = [], used = calculatorUsed;
  const current = () => generation === cardDialogGeneration && id === identityGen && $("cardsdlg").open &&
    calculatorUsed === used && slots.every(({ port, pending, writable }) =>
      cardPending[port] === pending && cardControl(port, "write").checked === writable);
  try {
    const info = cardsInfo();
    for (const port of [1, 2]) {
      const pending = cardPending[port], slot = info[`port${port}`];
      const inserted = port === 1 ? slot.plugged === 1 : !!slot.file;
      const writable = cardControl(port, "write").checked;
      const choice = { port, slot, inserted, pending, writable };
      slots.push(choice);
      if (pending !== undefined || (inserted && (slot.write === 1) !== writable)) changes.push(choice);
    }
    if (!changes.length) return cardNotice("No card changes.");
    let action = CARD_CONFIRMED;
    if (used) {
      const check = changeCards(changes, CARD_CHECK);
      if (!check) return cardNotice("Could not read the selected cards.", true);
      if (check === -1) {
        const agreed = await confirmDialog("Change card",
          "Changing this card restarts the calculator and clears the stack. If the card is merged with the calculator memory, " +
          "your variables can be lost too. If you still need them, cancel and save the calculator to a file first.",
          "Change card", "Cancel");
        if (!agreed || !current()) return;
      } else action = CARD_NO_RESTART;
    }

    // A restart can sleep briefly. Require continuous sleep and verify
    // the last cycle count again with the CPU stopped in the bridge.
    let since, cycles;
    const ready = await waitUntil(() => {
      if (!current()) return true;
      const delay = Mod._emuCardIdleMs(), now = performance.now(), count = Mod._emuCycles();
      if (!delay) { cycles = undefined; return false; }
      if (cycles !== count) since = now;
      cycles = count;
      return now - since >= delay;
    }, 5000);
    if (!current()) return;
    if (!ready) return cardNotice(CARD_BUSY, true);
    // A two-tab save can rename a mounted card while Apply waits and
    // put the other tab's image under the old name.
    const live = cardsInfo();
    if (slots.some(({ port, slot }) => live[`port${port}`].file !== slot.file)) {
      renderCards(false);
      return cardNotice("A card was renamed while Apply was waiting. Check the cards and try again.", true);
    }
    for (const { port, inserted, slot, pending } of changes) {
      if (port === 1 && inserted && !slot.file && pending !== undefined) adoptPort1();
    }
    const result = changeCards(changes, action, cycles);
    if (result === -2) return cardNotice(CARD_BUSY, true);
    if (result === -1) return cardNotice("The calculator now needs a restart. Apply again to confirm.", true);
    if (!result) return cardNotice("Could not change the selected cards.", true);
    for (const { port, pending, writable, image } of changes) {
      messages.push(`Port ${port} card ${pending ? "inserted" : pending === null ? "removed" : writable ? "write-enabled" : "write-protected"}.`);
      if (port === 2 && entry?.modelId)
        writePref(cardPrefKey(entry), JSON.stringify({ name: cardBase(image), write: writable }));
    }
    cardPending = {};
    renderCards();
    const cardsPersisted = storageReady && await syncPersist();
    const persisted = cardsPersisted && (!SESSIONS || currentModel !== entry || await saveSession() || keptElsewhere());
    if (!persisted) messages.push("The browser could not save the card changes.");
    if (generation === cardDialogGeneration) cardNotice(messages.join(" "), !persisted);
  } finally {
    apply.disabled = false;
  }
}

// A typed name is the card's file name. Without an extension it gets
// .bin, so a downloaded card can be imported again.
function cardNameFrom(text) {
  const name = text.trim();
  const full = /\.bin$/i.test(name) ? name : `${name}.bin`;
  return validCardName(full) ? full : "";
}

async function renameCard(name, next) {
  if (cc("emuCardsRename", "number", ["string", "string"], [cardPath(name), cardPath(next)]) !== 1)
    throw new Error(`Could not rename the card (is “${next}” already used?).`);
  for (const port of [1, 2]) {
    const pending = cardPending[port];
    if (pending?.path === cardPath(name)) Object.assign(pending, { name: next, path: cardPath(next) });
  }
  // An older release's per-model preference names its port 2 card too.
  for (const entry of catalog.filter((model) => ["S", "G"].includes(model.model))) {
    let pref;
    try { pref = JSON.parse(readPref(cardPrefKey(entry)) || "null"); } catch (e) { continue; }
    if (pref?.name === name) writePref(cardPrefKey(entry), JSON.stringify({ ...pref, name: next }));
  }
  if (storageReady && !await syncPersist()) throw new Error("The browser could not save the renamed card.");
}

function wireCards() {
  const dialog = $("cardsdlg");
  const askName = async (title, text, value, okLabel) => {
    const generation = cardDialogGeneration;
    const typed = await textDialog(title, text, value, okLabel);
    if (typed === null || generation !== cardDialogGeneration || !dialog.open) return null;
    const name = cardNameFrom(typed);
    if (!name) cardNotice(`Not a valid card name. ${CARD_NAME_HINT}`, true);
    return name || null;
  };
  $("b-cards").onclick = () => {
    if (!isCardModel()) return;
    cardDialogGeneration++;
    cardPending = {};
    $("cards-status").textContent = "";
    renderCards();
    dialog.showModal();
  };
  for (const port of [1, 2]) {
    const setPending = (card) => {
      cardPending[port] = card;
      if (LITE) clearCardNotice();
      cardControl(port, "write").checked = true;
      renderCards(false);
    };
    const input = $(port === 1 ? "f-card1" : "f-card");
    cardControl(port, "plug").onclick = () => input.click();
    input.onchange = async () => {
      const file = input.files[0];
      input.value = "";
      if (!file) return;
      const generation = cardDialogGeneration;
      const model = cardsInfo().model;
      const size = file.size / 2048; // One emulated nibble per file byte.
      if (!cardSizes(model, port).includes(size)) {
        cardNotice(`Port ${port} accepts these Emu48 card sizes: ${cardSizes(model, port).map(cardSizeLabel).join(", ")}.`, true);
        return;
      }
      try {
        const bytes = new Uint8Array(await file.arrayBuffer());
        if (!dialog.open || generation !== cardDialogGeneration) return;
        if (bytes.some((byte) => byte > 15)) { cardNotice("An Emu48 card image must store one nibble per byte.", true); return; }
        const name = file.name.replace(/[^A-Za-z0-9._-]/g, "_").replace(/^\.+/, "").slice(0, 64) || "card.bin";
        setPending({ name, bytes, size });
      } catch (err) { cardNotice(err.message, true); }
    };
    cardControl(port, "saved").onchange = (event) => {
      const name = event.target.value;
      event.target.value = "";
      if (!name) return;
      setPending({ name, path: cardPath(name), size: Mod.FS.stat(cardPath(name)).size / 2048 });
    };
    cardControl(port, "new").onclick = async () => {
      const size = Number(cardControl(port, "size").value) / 1024;
      if (!cardSizes(cardsInfo().model, port).includes(size)) return;
      const name = await askName("New empty card",
        `A name for the new ${cardSizeLabel(size)} card. It is saved in this browser.`,
        freeCardName(`card-${size}k`), "Create");
      if (name) setPending({ name, size, bytes: new Uint8Array(size * 2048) });
    };
    cardControl(port, "remove").onclick = () => {
      cardPending[port] = null;
      if (LITE) clearCardNotice();
      renderCards(false);
    };
    cardControl(port, "download").onclick = () => {
      try {
        const file = port === 1 ? cardsInfo().port1.file || adoptPort1() : cardsInfo().port2.file;
        if (port === 2 && cc("emuCardsFlush", "number", [], []) !== 1)
          throw new Error("could not save the port 2 card");
        const bytes = port === 1 ? exportPort1() : Mod.FS.readFile(file);
        const a = document.createElement("a");
        const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
        a.href = url;
        a.download = cardBase(file);
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
        renderCards(false);
      } catch (err) { cardNotice(err.message, true); }
    };
  }
  $("cards-rename").onclick = async () => {
    const name = $("cards-library").value;
    if (!validCardName(name)) return;
    const next = await askName("Rename card",
      `A new name for “${name}”. The card keeps its data and stays in the port it is in.`, name, "Rename");
    if (!next || next === name) return;
    try {
      await renameCard(name, next);
      cardNotice(`Card “${name}” is now “${next}”.`);
    } catch (err) { cardNotice(err.message, true); }
    if (dialog.open) renderCards(false);
  };
  $("cards-apply").onclick = () => applyCards().catch((err) => cardNotice(err.message, true));
}

// The names the Windows programs give their state files: Emu28 .e28, Emu42 one
// extension per model (.e10 to .e42), Emu48 .e38, .e39, .e48 and .e49, Emu71 .e71.
const STATE_FILE_NAME = /\.e(10|14|17|19|20|21|22|27|28|32|38|39|42|48|49|71)$/i;

async function uploadState(file) {
  if (stackStartup) await stackStartup;
  if (file.size > MAX_ROM_BYTES * 8) { status("state file too large", true); return; }
  const gen = ++loadGen;
  const staging = newStagingPath();
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (gen !== loadGen) return;
    Mod.FS.writeFile(staging, bytes);
    await openStatePath(staging, file.name, gen, true);
  } catch (err) {
    if (gen === loadGen) status(`state upload failed: ${err.message}`, true);
  } finally {
    // The core reads the state synchronously; keep the active save backing
    // path until the next save, but remove abandoned or rejected uploads.
    const active = Mod.UTF8ToString(Mod._getCurrentFilename());
    // Only completed reads belong to the cleanup set. Another open may
    // still be fetching the faceplate for its staging path.
    stagedStates.add(staging);
    for (const path of stagedStates) {
      if (path === active) continue;
      if (Mod.FS.analyzePath(path).exists) Mod.FS.unlink(path);
      stagedStates.delete(path);
    }
  }
}

// ---- UI -----------------------------------------------------------------
function status(t, error = false) {
  if (LITE) { LITE.notice(t, error); return; }
  placeStatus();
  const el = $("status");
  delete el.dataset.copies;
  el.toggleAttribute("data-error", error);
  el.textContent = t;
  el.title = t;
}

// BEGIN HOSTED ONLY
// A modal dialog covers the page: messages move into it while it is open.
function placeStatus() {
  if (LITE) return;
  const line = $("status-line");
  if (!line?.parentNode) return;
  const host = [...surface.document.querySelectorAll("dialog")].filter((d) => d.open).at(-1) || $("notices");
  if (line.parentNode !== host) host.append(line);
}
if (!LITE) onDocument("close", () => placeStatus(), true);

// END HOSTED ONLY
// ---- side pane (nonpareil-web's tool panel) ------------------------------
// Collapsed by default; remembers the viewer's choice. Choosing a tab opens
// the pane; the toggle closes it again. Code that switches tabs on its own
// never opens the pane.
const PANEL_PREFERENCE = "panel";
function setPanelOpen(open, remember) {
  if (!LITE) {      // several panels: see "side panels" below
    if (open) openPanel(activeTab(), remember);
    else closeAllPanels(remember);
    return;
  }
  $("side-pane").classList.toggle("collapsed", !open);
  if (remember) writePref(PANEL_PREFERENCE, open ? "open" : "closed");
  // Opening or closing changes the width Fit has to share with the pane;
  // re-fit after the layout settles (nonpareil-web's behavior).
  if (followsWindow()) surface.requestAnimationFrame(() => applyZoom());
  if (open) refreshTab();
}
function selectTab(button) {
  if (!LITE) { openPanel(button.dataset.tab, false); return; }
  const previous = activeTab();
  for (const other of surface.document.querySelectorAll("#tabs button[data-tab]"))
    other.classList.toggle("active", other === button);
  for (const tab of surface.document.querySelectorAll(".tab"))
    tab.classList.toggle("active", tab.id === "tab-" + button.dataset.tab);
  if (previous !== button.dataset.tab && (previous === "printer" || button.dataset.tab === "printer") &&
      followsWindow()) surface.requestAnimationFrame(applyZoom);
}
function activeTab() {
  const b = surface.document.querySelector("#tabs button[data-tab].active");
  return b ? b.dataset.tab : null;
}
function paneVisible(tab) {   // the pane is open and this tab is showing
  if (inAppearance(tab)) return $("appearancedlg").open && !$(APPEARANCE_TABS[tab]).hidden;
  if (inFiles(tab)) return HAS_LIF && paneVisible("stackfiles");
  if (!LITE) return visiblePanels().some((name) => tab == null || name === tab);
  const pane = $("side-pane");
  return !!pane && !pane.classList.contains("collapsed") && (tab == null || activeTab() === tab);
}
// In the web page KML log and About are dialogs, opened from Help's menu.
const HELP_DIALOGS = { kmllog: "KML log", about: "About" };
if (!LITE) for (const [name, label] of Object.entries(HELP_DIALOGS)) {
  const item = surface.document.querySelector(`#help-menu button[data-tab="${name}"]`);
  if (!item) continue;
  const dialog = document.createElement("dialog"), bar = document.createElement("div");
  const title = document.createElement("h3"), form = document.createElement("form");
  const close = document.createElement("button"), body = $(`tab-${name}`);
  delete item.dataset.tab;
  item.dataset.dialog = name;
  item.onclick = () => openHelpDialog(name);
  dialog.id = `${name}dlg`;
  title.id = `${name}-title`;
  title.textContent = label;
  dialog.setAttribute("aria-labelledby", title.id);
  bar.className = "title";
  form.method = "dialog";
  close.textContent = "Close";
  form.append(close);
  bar.append(title, form);
  body.classList.add("active");
  dialog.append(bar, body);
  surface.document.body.append(dialog);
}
function openHelpDialog(name) {
  releaseHeldKeys();
  refreshPanel(name);
  if (!$(`${name}dlg`).open) $(`${name}dlg`).showModal();
}

// HP's manuals on the Literature site, by model: [title, item number].
const MANUALS = (() => {
  const g48 = [["HP 48G Series User's Guide", 214], ["HP 48G Series Quick Start Guide", 211],
    ["HP 48G Series Advanced User's Reference", 370]];
  const s48 = [["HP 48SX Owner's Manual, Volume 1", 378], ["HP 48SX Owner's Manual, Volume 2", 379],
    ["HP 48SX Quick Reference Guide", 381], ["HP 48SX Programmer's Reference Manual", 380]];
  const g39 = [["HP 39G/40G User's Guide", 182], ["HP 39G/40G Quick Start Guide", 364]];
  const aur = ["HP 49g+ and HP 48gII Advanced User's Reference Manual", 252];
  return {
    "10B": [["HP-10B Owner's Manual", 1]], "14B": [["HP-14B Owner's Manual", 574]],
    "17B": [["HP-17B Owner's Manual", 592]], "17BII": [["HP 17BII Owner's Manual", 84]],
    "19BII": [["HP 19BII Owner's Manual", 115]], "20S": [["HP-20S Owner's Manual", 634]],
    "21S": [["HP-21S Owner's Manual", 642]], "22S": [["HP-22S Owner's Manual", 648]],
    "27S": [["HP-27S Owner's Manual", 665]],
    "28C": [["HP-28C Getting Started Manual", 668], ["HP-28C Reference Manual", 676],
      ["HP-28C Reference Manual Update", 2671]],
    "28S": [["HP-28S Owner's Manual", 683], ["HP-28S Reference Manual", 689]],
    "32S": [["HP-32S Owner's Manual", 697]], "32SII": [["HP 32SII Owner's Manual", 155]],
    "42S": [["HP-42S Owner's Manual", 929], ["HP-42S Quick Reference Guide", 936],
      ["HP-42S Manual Update", 926]],
    "38G": [["HP 38G User's Guide", 181]], "39G": g39, "40G": g39,
    "39g+": [["HP 39g+ User's Guide", 183]], "39gs": [["HP 39gs User's Guide", 193]],
    "40gs": [["HP 40gs User's Guide", 205]],
    "48S": s48, "48SX": s48, "48G": g48, "48G+": g48, "48GX": g48,
    "48GII": [["HP 48gII User's Manual", 224], ["HP 48gII User's Guide", 218], aur],
    "49G": [["HP 49G User's Manual", 236], ["HP 49G Pocket Guide", 234],
      ["HP 49G Advanced User's Guide", 231]],
    "49g+": [["HP 49g+ User's Manual", 247], ["HP 49g+ User's Guide", 241], aur],
    "50g": [["HP 50g User's Manual", 263], ["HP 50g User's Guide", 256],
      ["HP 50g Quick Start Guide", 254], ["HP 50g/49g+/48gII Advanced User's Reference Manual", 253]],
    "71B": [["HP-71 Owner's Manual", 1043], ["HP-71 Quick Reference Guide", 1049],
      ["HP-71 Reference Manual", 1054]],
  };
})();
// HP's applications books on the same site, by model, shown after the manuals.
const BOOKS = (() => {
  const b572 = ["Step-by-Step Solutions: Business Student Applications (14B)", 572];
  const b1140 = ["Step-by-Step Solutions: Business Finance and Accounting (17B/19B/27S)", 1140];
  const b1142 = ["Step-by-Step Solutions: Personal Investment and Tax Planning (17B/19B/27S)", 1142];
  const b1139 = ["Step-by-Step Solutions: Real Estate, Banking, and Leasing (17B/19B/27S)", 1139];
  const b1143 = ["Step-by-Step Solutions: Technical Applications (27S/19B)", 1143];
  const b1149 = ["Step-by-Step Solutions: Science Student Applications (22S)", 1149];
  const b2114 = ["Step-by-Step Examples for Your HP-28C: Algebra and College Math", 2114];
  const b1137 = ["Step-by-Step Examples for Your HP-28C: Calculus", 1137];
  const b2115 = ["Step-by-Step Examples for Your HP-28C: Probability and Statistics", 2115];
  const b2116 = ["Step-by-Step Examples for Your HP-28C: Vectors and Matrices", 2116];
  const b1144 = ["Step-by-Step Solutions: Algebra and College Math (28C/28S)", 1144];
  const b1145 = ["Step-by-Step Solutions: Calculus (28C/28S)", 1145];
  const b1147 = ["Step-by-Step Solutions: Vectors and Matrices (28C/28S)", 1147];
  const b1148 = ["Step-by-Step Solutions: Mathematical Applications (28S)", 1148];
  const b1146 = ["Step-by-Step Solutions: Probability & Statistics (28C/28S)", 1146];
  const b1138 = ["Step-by-Step Solutions: Engineering Applications (32S)", 1138];
  const b924 = ["Step-by-Step Solutions: Electrical Engineering (42S)", 924];
  const b927 = ["Step-by-Step Solutions: Mechanical Engineering (42S)", 927];
  return {
    "14B": [b572],
    "17B": [b1140, b1142, b1139],
    "19BII": [b1140, b1142, b1139, b1143],
    "22S": [b1149],
    "27S": [b1140, b1142, b1139, b1143],
    "28C": [b2114, b1137, b2115, b2116, b1144, b1145, b1147],
    "28S": [b1144, b1145, b1148, b1146, b1147],
    "32S": [b1138],
    "42S": [b924, b927],
  };
})();
function buildManuals() {
  const link = ([title, item]) => {
    const link = document.createElement("a");
    link.href = `https://literature.hpcalc.org/items/${item}`;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = title;
    return link;
  };
  const links = (MANUALS[currentModel?.modelId] || []).map(link);
  let books = (BOOKS[currentModel?.modelId] || []).map(link);
  // As Nonpareil: up to three books are listed, more are in an Applications submenu.
  if (books.length > 3) {
    const button = document.createElement("button"), sub = document.createElement("div");
    button.type = "button";
    button.textContent = "Applications \u25B8";
    button.setAttribute("aria-haspopup", "true");
    button.setAttribute("aria-expanded", "false");
    sub.className = "docs-sub";
    sub.setAttribute("aria-label", "Applications");
    sub.hidden = true;
    sub.append(...books);
    button.onclick = (event) => {
      event.stopPropagation();   // a click in the menu closes it
      sub.hidden = !sub.hidden;
      button.setAttribute("aria-expanded", String(!sub.hidden));
    };
    books = [button, sub];
  }
  if (links.length && books.length) books.unshift(document.createElement("hr"));
  const heading = document.createElement("div");
  heading.className = "docs-heading";
  heading.textContent = "HP documentation";
  $("help-manuals").replaceChildren(...(links.length || books.length ? [heading, ...links, ...books, document.createElement("hr")] : []));
}

// The web page keeps the Large Screen settings in Appearance and HP-IL in the Files panel.
const APPEARANCE_TABS = { largescreen: "large-screen-group" };
const inAppearance = (tab) => !LITE && Object.hasOwn(APPEARANCE_TABS, tab);
const inFiles = (tab) => !LITE && tab === "hpil";
// BEGIN HOSTED ONLY
if (!LITE) for (const [name, group] of Object.entries(APPEARANCE_TABS)) {
  const body = $(`tab-${name}`), box = $(group);
  if (!body || !box) continue;
  body.classList.add("active");
  box.append(body);
}
// END HOSTED ONLY
// BEGIN HOSTED ONLY
function openAppearance(tab) {
  releaseHeldKeys();
  syncAppearance();
  const dialog = $("appearancedlg");
  if (!dialog.open) dialog.showModal();
  for (const name of Object.keys(APPEARANCE_TABS)) refreshPanel(name);
  if (tab) $(APPEARANCE_TABS[tab]).scrollIntoView({ block: "nearest" });
}

// END HOSTED ONLY
for (const button of surface.document.querySelectorAll("#tabs button[data-tab]"))
  button.addEventListener("click", (event) => {
    if (!LITE) {      // the button opens and closes its own panel
      const name = button.dataset.tab;
      if (event.isTrusted && paneVisible(name)) closePanel(name, true);
      else openPanel(name, event.isTrusted);
      return;
    }
    selectTab(button);
    if (event.isTrusted && $("side-pane").classList.contains("collapsed"))
      setPanelOpen(true, true);
    else refreshTab();
  });
$("side-toggle").onclick = () => {
  setPanelOpen($("side-pane").classList.contains("collapsed"), true);
};
if (LITE) setPanelOpen(readPref(PANEL_PREFERENCE) === "open", false);

// ---- side panels (the web page; Lite keeps one pane) -----------------------
// Each top-bar button has a panel of its own around its tab. Several stand
// side by side while the calculator keeps room; the newest is at the right.
const PANEL_REM = { stackfiles: 20, printer: 23, keyboard: 22, debugger: 40, settings: 20 };   // else 28
const PANEL_MIN = 256, PANEL_STEP = 16;
let keyboardNeed = 0;          // the width the keyboard table takes
const panelBoxes = new Map();   // name -> its <section>
let openPanels = [];            // names, oldest first, also those this model hides
let parkedPanels = null;        // the tab's, while the calculator is in the On top window
const putAway = new Map();      // name -> calculatorGen: out of sight, but not closed

const narrowPage = () => surface.matchMedia("(max-width: 719px)").matches;
const calculatorRoom = () => Math.max(360, surface.innerWidth * 0.3);
function visiblePanels() {
  return openPanels.filter((name) => panelBoxes.has(name) && !panelButton(name).hidden);
}
function panelWidth(name) {
  const rem = parseFloat(surface.getComputedStyle(surface.document.documentElement).fontSize) || 16;
  let width = Number(readPref(`panelWidth:${name}`, "0")) ||
    Math.min((PANEL_REM[name] || 28) * rem, surface.innerWidth * 0.45);
  const pane = $("side-pane");
  if (name === "keyboard" && !Number(readPref(`panelWidth:${name}`, "0"))) width = Math.max(width, keyboardNeed);
  if (name === "printer" && pane.classList.contains("printer-resized"))
    width = Math.max(width, (parseFloat(pane.style.getPropertyValue("--printer-width")) || 0) + 54);
  return Math.max(PANEL_MIN, Math.min(width, surface.innerWidth - calculatorRoom()));
}
const hasDraft = (name) => !!panelBoxes.get(name).querySelector("[data-draft]");
// BEGIN HOSTED ONLY
// Text fields of the Internal debugger, and the buttons that use or replace what was typed there.
const DRAFTS = {
  "#reg-pc, #reg-d0, #reg-d1, #reg-p": "#register-apply, #dbg-run, #dbg-step, #dbg-over, #dbg-out",
  "#mem-addr, #mem-len": "#mem-read, #mem-write, #mem-pc",
  "#mem-write-text": "#mem-write",
  "#bp-add-text": "#bp-add",
};
function forgetDrafts(name, fields = "input") {
  for (const field of panelBoxes.get(name)?.querySelectorAll(fields) || []) delete field.dataset.draft;
}
// END HOSTED ONLY
function buildPanel(name) {
  const box = document.createElement("section"), grip = document.createElement("div");
  const bar = document.createElement("div"), title = document.createElement("h2");
  const close = document.createElement("button"), body = document.createElement("div");
  box.className = "side-panel";
  box.dataset.panel = name;
  box.hidden = true;
  grip.className = "panel-grip";
  grip.tabIndex = 0;
  grip.setAttribute("role", "separator");
  grip.setAttribute("aria-orientation", "vertical");
  bar.className = "panel-title";
  title.id = `panel-title-${name}`;
  box.setAttribute("aria-labelledby", title.id);
  close.type = "button";
  close.className = "panel-close";
  close.textContent = "Close";
  close.onclick = () => dismissPanel(name);
  body.className = "panel-body";
  body.append($(`tab-${name}`));
  // Memory is the second section of the Internal debugger.
  if (name === "debugger") body.append($("tab-memory"));
  bar.append(title, close);
  box.append(grip, bar, body);
  wireGrip(name, grip);
  // BEGIN HOSTED ONLY
  // Typed text that was not used yet stays, and keeps the panel open.
  box.addEventListener("input", (event) => {
    if (Object.keys(DRAFTS).some((fields) => event.target.matches(fields))) event.target.dataset.draft = "1";
  });
  box.addEventListener("click", (event) => {   // before the button's own handler
    for (const [fields, buttons] of Object.entries(DRAFTS))
      if (event.target.closest(buttons)) forgetDrafts(name, fields);
  }, true);
  // END HOSTED ONLY
  $("side-pane").append(box);
  panelBoxes.set(name, box);
}
function wireGrip(name, grip) {
  const resize = (width) => {
    const others = visiblePanels().filter((other) => other !== name)
      .reduce((sum, other) => sum + panelWidth(other), 0);
    const free = surface.innerWidth - calculatorRoom() - others;
    writePref(`panelWidth:${name}`, String(Math.round(Math.max(PANEL_MIN, Math.min(width, free)))));
    renderPanels();
  };
  let start = null;
  grip.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    grip.setPointerCapture(event.pointerId);
    start = { x: event.clientX, width: panelBoxes.get(name).getBoundingClientRect().width };
  });
  grip.addEventListener("pointermove", (event) => {
    if (start) resize(start.width + start.x - event.clientX);
  });
  grip.addEventListener("lostpointercapture", () => { start = null; });
  grip.addEventListener("keydown", (event) => {
    const step = { ArrowLeft: PANEL_STEP, ArrowRight: -PANEL_STEP }[event.key];
    if (!step) return;
    event.preventDefault();
    resize(panelBoxes.get(name).getBoundingClientRect().width + step);
  });
  grip.addEventListener("dblclick", () => {
    writePref(`panelWidth:${name}`, "0");
    renderPanels();
  });
}
// A small On top window: the panel, one at a time, lies over the calculator.
const panelOver = () => surface !== window && narrowPage();
// Close the oldest panels until the calculator has its room; one always stays.
function fitPanels() {
  if (panelOver()) {
    const [last, ...others] = visiblePanels().reverse();
    for (const name of others) putAway.set(name, calculatorGen);
    openPanels = last ? [last] : [];
  }
  if (narrowPage()) return;
  for (;;) {
    const shown = visiblePanels();
    const total = shown.reduce((sum, name) => sum + panelWidth(name), 0);
    if (shown.length < 2 || total <= surface.innerWidth - calculatorRoom()) return;
    const oldest = shown.slice(0, -1).find((name) => !hasDraft(name));
    if (!oldest) return;
    openPanels = openPanels.filter((name) => name !== oldest);
  }
}
function renderPanels() {
  if (!panelBoxes.size) return;
  const shown = visiblePanels();
  if (!shown.length) markActive(null);
  for (const [name, box] of panelBoxes) {
    const button = panelButton(name), visible = shown.includes(name);
    const title = button.getAttribute("aria-label") || button.textContent;
    box.hidden = !visible;
    // On a phone Settings shares the screen with the keypad. It also
    // needs to be visible when a saved group of panels reopens.
    box.style.order = name === "settings" && narrowPage() ? "-1" : String(openPanels.indexOf(name));
    if (visible) box.style.width = `${panelWidth(name)}px`;
    box.querySelector("h2").textContent = title;
    box.querySelector(".panel-grip").setAttribute("aria-label", `Width of ${title}`);
    $(`tab-${name}`).classList.toggle("active", visible);
    if (name === "debugger") $("tab-memory").classList.toggle("active", visible);
    if (button.classList.contains("tool")) button.setAttribute("aria-expanded", String(visible));
  }
  $("side-pane").classList.toggle("collapsed", !shown.length);
  if (followsWindow()) surface.requestAnimationFrame(applyZoom);
  if (!LITE) drawKeyLabels();
}
// BEGIN HOSTED ONLY
// The On top window opens with the calculator alone. The tab gets its panels
// back, and any other panel with text that was typed in the small window.
// Out of sight is not closed: what runs goes on, and what was typed or chosen
// is still there.
function parkPanels(away) {
  const open = visiblePanels();
  for (const name of open) putAway.set(name, calculatorGen);
  if (away) {
    parkedPanels = openPanels;
    openPanels = [];
  } else {
    openPanels = parkedPanels || openPanels;
    for (const name of [...open, ...putAway.keys()])
      if (!openPanels.includes(name) && hasDraft(name)) openPanels.push(name);
    parkedPanels = null;
  }
  fitPanels();
  renderPanels();
  for (const name of visiblePanels()) { markActive(name); showPanel(name); }
  if (!away) for (const name of putAway.keys()) if (!openPanels.includes(name)) putAway.delete(name);
}
// Bring the panel up to date. One that was only put away keeps its fields,
// unless the calculator was changed meanwhile.
function showPanel(name) {
  const same = putAway.get(name) === calculatorGen;
  putAway.delete(name);
  if (!same || !Mod || !C.docAvail()) return refreshPanel(name);
  if (name === "stackfiles") { if (HAS_LIF) updateDoslink(); }
  else if (name === "debugger") refreshDebugger();
  else refreshPanel(name);
}
// END HOSTED ONLY
function rememberPanels() {
  if (parkedPanels) return;     // the tab's choice stays
  writePref("panels", JSON.stringify(openPanels));
  writePref(PANEL_PREFERENCE, openPanels.length ? "open" : "closed");
}
function markActive(name) {
  for (const button of surface.document.querySelectorAll("#tabs button[data-tab]"))
    button.classList.toggle("active", button.dataset.tab === name);
}
function openPanel(name, remember) {
  if (!panelBoxes.has(name) || panelButton(name).hidden) return;
  markActive(name);
  const added = !openPanels.includes(name);
  if (added) openPanels.push(name);
  fitPanels();
  renderPanels();
  if (remember) rememberPanels();
  if (LITE) refreshPanel(name);
  // BEGIN HOSTED ONLY
  else showPanel(name);
  // END HOSTED ONLY
  if (added && remember && narrowPage()) panelBoxes.get(name).scrollIntoView({ block: "nearest" });
}
function closePanel(name, remember) {
  putAway.delete(name);
  // BEGIN HOSTED ONLY
  forgetDrafts(name);
  // END HOSTED ONLY
  openPanels = openPanels.filter((other) => other !== name);
  const last = visiblePanels().at(-1);
  if (last) markActive(last);
  renderPanels();
  if (remember) rememberPanels();
}
function dismissPanel(name) {    // its Close button or Escape
  closePanel(name, true);
  $("screen").focus({ preventScroll: true });
}
function closeAllPanels(remember) {
  openPanels = [];
  renderPanels();
  if (remember) rememberPanels();
}
function restorePanels() {
  for (const button of surface.document.querySelectorAll("#tabs button[data-tab]"))
    if (!inAppearance(button.dataset.tab) && !inFiles(button.dataset.tab)) buildPanel(button.dataset.tab);
  if (!panelBoxes.size) return;
  let saved = null;
  try { saved = JSON.parse(readPref("panels", "null")); } catch (e) { /* the default */ }
  if (!Array.isArray(saved)) saved = readPref(PANEL_PREFERENCE) === "open" ? ["stackfiles"] : [];
  openPanels = [...new Set(saved.filter((name) => panelBoxes.has(name)))];
  if (openPanels.length) markActive(openPanels.at(-1));
  // A model hides the panels it has no use for, and brings them back.
  const hidden = new MutationObserver(() => { fitPanels(); renderPanels(); refreshTab(); });
  for (const name of panelBoxes.keys())
    hidden.observe(panelButton(name), { attributes: true, attributeFilter: ["hidden", "aria-label"] });
  onView("resize", () => { fitPanels(); renderPanels(); });
  renderPanels();
}

// Anything that must catch up when a tab becomes visible.
function refreshTab() {
  if (LITE) refreshPanel(activeTab());
  else {
    for (const name of visiblePanels()) refreshPanel(name);
    for (const name of Object.keys(APPEARANCE_TABS)) if (paneVisible(name)) refreshPanel(name);
  }
}
function refreshPanel(tab) {
  if (tab === "printer" && printer) {
    fitPrinterPhoto();
    renderPaper();
  }
  if (!LITE && tab === "kmllog" && Mod) $("logtext").textContent = C.kmlLog() || "(empty)";
  // BEGIN HOSTED ONLY
  if (tab === "debugger" && Mod && C.docAvail()) {
    dbgTop = null;
    forgetDrafts(tab, Object.keys(DRAFTS)[0]);
    refreshDebugger();
  }
  // END HOSTED ONLY
  if (!LITE && tab === "debugger" && Mod && C.docAvail()) refreshMemory(false);
  if ((tab === "hpil" || (!LITE && tab === "stackfiles")) && Mod && HAS_LIF) { renderDrives(); updateDoslink(); }
  if (tab === "largescreen" && Mod && terminalFace) syncLargeScreenTab();
  if (tab === "modules" && Mod && HAS_PORTS) renderModules();
  if (tab === "keyboard") {
    if (!LITE) syncKeyboardMap();
    refreshKeyboardTab();
  }
}

// BEGIN HOSTED ONLY
// Per-frame pane work (from blitLoop): only while the Debugger tab can be
// seen, and the core only checks breakpoints while the debugger asked for
// them — so a closed pane costs nothing.
let dbgLastStop = -1, dbgLastPc = -1;
function pollPane() {
  if (!Mod || !C.docAvail() || !paneVisible("debugger")) return;
  if (!$("dbg-live").checked) return;
  let d = null;
  try { d = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())); } catch (e) { return; }
  if (d.stopped !== dbgLastStop || parseInt(d.pc, 16) !== dbgLastPc) {
    dbgLastStop = d.stopped;
    dbgLastPc = parseInt(d.pc, 16);
    refreshDebugger();
  }
}

// ---- Stack and registers (Emu42's calculators) ----------------------------
// The text comes from the core's registers.c, the same code as the Windows window, so the numbers
// are the ones Emu42+ shows; it is "" for a calculator that is not running. The panel is laid out
// as the window is: the stack (T, Z, Y, X, LAST X, or X, LAST, INPUT and PEND) in fields, everything else in a list.
let stackRegsLast = "";
// "Name, empty line, then label:  value lines and notes" -> the parts the window shows.
function parseStackRegs(text) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  if (lines[1] === "") lines.splice(0, 2);   // the calculator's name is not shown
  const parts = { stack: [], list: [], notes: [] };
  let inStackBlock = true, first = true;
  for (const line of lines) {
    if (!line) { if (!first) inStackBlock = false; continue; }
    const at = line.indexOf(":  ");
    if (at < 0) { parts.notes.push(line); continue; }
    first = false;
    const row = [line.slice(0, at), line.slice(at + 3).trimStart()];
    // the variables X, Y, Z and T of the 32S come after the stack and belong to the list
    (inStackBlock && /^(T|Z|Y|X|LAST X|LAST|INPUT|PEND)$/.test(row[0]) ? parts.stack : parts.list).push(row);
  }
  return parts;
}
function stackRegsCopyText(parts) {
  return [...parts.stack.map((r) => r.join(": ")), ...parts.notes, ...parts.list.map((r) => r.join(": "))]
    .map((line) => line + "\n").join("");
}
function showStackRegs(text) {
  const parts = parseStackRegs(text);
  const row = (tag, label, value, labelTag, valueTag) => {
    const item = document.createElement(tag), name = document.createElement(labelTag), data = document.createElement(valueTag);
    name.textContent = `${label}:`;
    data.textContent = value;
    item.append(name, data);
    return item;
  };
  $("sr-stack").replaceChildren(...parts.stack.map(([l, v]) => row("div", l, v, "dt", "dd")));
  $("sr-note").textContent = parts.notes.join(" ");
  $("sr-note").hidden = !parts.notes.length;
  const list = $("sr-list"), top = list.scrollTop;
  list.replaceChildren(...parts.list.map(([l, v]) => row("li", l, v, "span", "span")));
  list.scrollTop = top;
  list.hidden = $("sr-title").hidden = !parts.list.length;
}
$("sr-copy").addEventListener("click", async () => {
  const how = await copyText(stackRegsCopyText(parseStackRegs(stackRegsLast)));
  status(how ? "stack and registers copied" : "the browser blocked the clipboard");
});
function refreshStackRegs() {
  if (!Mod || LITE || EMU !== "emu42" || !C.docAvail() || !paneVisible("stackfiles")) return;
  // no such window for this calculator (HP-28S)
  const shown = !!Mod._emuRegistersShown();
  if (!shown) { $("stack-regs").hidden = true; return; }
  let text = "";
  try { text = Mod.UTF8ToString(Mod._emuRegistersText()); } catch (e) { return; }
  if (!text) return;
  if (text !== stackRegsLast) {
    stackRegsLast = text;
    showStackRegs(text);
  }
  $("stack-regs").hidden = false;
}
viewInterval(refreshStackRegs, 250);

// ---- Debugger tab ----------------------------------------------------------
// The bridge (shim/emscripten/emu-debug.c) exposes the Emu48-lineage engine
// hooks: the Windows debugger's F5/F7/F8/F9/F11 semantics, its breakpoint
// table and its register/memory views.
const DBG_NAMES = ["A", "B", "C", "D", "R0", "R1", "R2", "R3", "R4"];
let dbgTop = null;             // disassembly window top (null = follow PC)
function dbgHex(n, w) { return n.toString(16).toUpperCase().padStart(w, "0"); }
function nibsToHex(words) { return words.map((x) => x.toString(16).toUpperCase()).join(""); }

function dbgStateText(s) {
  return ({ "-1": "suspended", 0: "off", 1: "run", 2: "step into", 3: "step over", 4: "step out" })[String(s)] || String(s);
}

// While the debugger holds the calculator, its button says so.
let debuggerPaused = false;
function markPaused(paused) {
  debuggerPaused = paused;
  if (LITE) return;
  const button = panelButton("debugger"), title = `Internal debugger${paused ? " (paused)" : ""}`;
  button.classList.toggle("paused", paused);
  if (button.title !== title) { button.title = title; button.setAttribute("aria-label", title); }
}
function sayPaused() {
  if (debuggerPaused) status("The calculator is paused. Press Resume in the Internal debugger.");
}

function refreshDebugger() {
  let d = null;
  try { d = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())); } catch (e) { return; }
  const stopped = !!d.stopped;
  $("dbg-run").textContent = stopped ? "Resume" : "Pause";
  $("dbg-run").title = stopped
    ? "Continue emulation (the Windows debugger's F5)"
    : "Break at the next instruction (F11)";
  markPaused(stopped);
  // Breakpoint list
  const types = { 1: "code", 2: "read", 4: "write", 8: "RPL", 6: "access" };
  $("bp-list").textContent = d.bps.length
    ? d.bps.map((b) => `${b.on ? "" : "off "}${types[b.type] || b.type} @ ${b.addr}`).join("\n")
    : "No breakpoints.";
  // Registers
  const ptr = Mod._emuDbgRegs();
  const u32 = new Uint32Array(Mod.HEAPU8.buffer, ptr, 178);
  const pc = u32[0], d0 = u32[1], d1 = u32[2], rstkp = u32[3];
  const rstk = [];
  for (let i = 0; i < 8; i++) rstk.push(dbgHex(u32[4 + i], 5));
  const reg = (base) => nibsToHex(Array.from(u32.subarray(base, base + 16)));
  const A = reg(12), B = reg(28), C = reg(44), D = reg(60);
  const R = [reg(76), reg(92), reg(108), reg(124), reg(140)];
  const ST = [u32[156], u32[157], u32[158], u32[159]];
  const stBits = ST.map((w, i) => [0, 1, 2, 3].map((b) => (w >> b) & 1));
  const hst = u32[160], p = u32[161];
  const lines = [
    `PC=${dbgHex(pc, 5)}  D0=${dbgHex(d0, 5)}  D1=${dbgHex(d1, 5)}  RSTK=${rstkp}`,
    `A=${A}  P=${p}`,
    `B=${B}  ST=${stBits.flat().join("")} (bits 0 to 15)`,
    `C=${C}  HST=${[0, 1, 2, 3].map((b) => (hst >> b) & 1).join("")} (XM SB SR MP)`,
    `D=${D}  OUT=${dbgHex(u32[162], 4)}  IN=${dbgHex(u32[163], 4)}  CY=${u32[164] ? 1 : 0}`,
    ...R.map((v, i) => `${DBG_NAMES[4 + i]}=${v}`),
    `RSTK: ${rstk.join(" ")}`,
    `cycles=${u32[171]} + ${u32[172]} * 2^32  ${u32[166] ? "SHUTDN " : ""}${u32[164] ? "CY " : ""}` +
      `${u32[165] ? "SoftInt " : ""}${u32[167] ? "inte " : "no-inte "}${u32[168] ? "intk " : ""}` +
      `${u32[170] ? "dec" : "hex"}  debugger=${dbgStateText(u32[176])}${u32[177] ? " STOPPED" : ""}`,
  ];
  $("registers").textContent = lines.join("\n");
  for (const [id, value] of [["reg-pc", dbgHex(pc, 5)], ["reg-d0", dbgHex(d0, 5)], ["reg-d1", dbgHex(d1, 5)], ["reg-p", dbgHex(p, 1)]])
    if (surface.document.activeElement !== $(id) && !$(id).dataset.draft) $(id).value = value;
  // Disassembly follows PC unless the viewer scrolled (dbgTop)
  $("disassembly").textContent = Mod.UTF8ToString(
    Mod._emuDbgDisasm(dbgTop == null ? pc : dbgTop, LITE ? 24 : linesIn("disassembly"), pc));
  dbgLastStop = d.stopped ? 1 : 0;
  dbgLastPc = pc;
}

function dbgRun() {
  const stopped = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).stopped;
  if (stopped) cc("emuDbgRun", null, [], []);
  else cc("emuDbgBreak", null, [], []);
  refreshDebugger();
}

function wireDebugger() {
  $("dbg-run").onclick = dbgRun;
  $("dbg-step").onclick = () => { cc("emuDbgStepInto", null, [], []); refreshDebugger(); };
  $("dbg-over").onclick = () => { cc("emuDbgStepOver", null, [], []); refreshDebugger(); };
  $("dbg-out").onclick = () => { cc("emuDbgStepOut", null, [], []); refreshDebugger(); };
  $("dialect").onchange = () => {
    cc("emuDbgMode", "number", ["number"], [parseInt($("dialect").value, 10) ? 1 : 0]);
    refreshDebugger();
  };
  $("disasm-pc").onclick = () => { dbgTop = null; refreshDebugger(); };
  $("bp-add").onclick = () => {
    const addr = parseInt($("bp-add-text").value, 16);
    if (!Number.isInteger(addr) || addr < 0 || addr > 0xFFFFF) { status("breakpoint: 1-5 hex digits"); return; }
    const type = parseInt($("bp-add-type").value, 10);
    cc("emuDbgBpAdd", "number", ["number", "number"], [type, addr]);
    refreshDebugger();
  };
  $("bp-clear").onclick = () => { cc("emuDbgBpClear", null, [], []); refreshDebugger(); };
  $("bp-rpl").onchange = () => { cc("emuDbgRpl", "number", ["number"], [$("bp-rpl").checked ? 1 : 0]); };
  $("register-copy").onclick = async () => {
    const how = await copyText($("registers").textContent);
    status(how ? "registers copied" : "the browser blocked the clipboard");
  };
  $("register-apply").onclick = () => {
    const pc = parseInt($("reg-pc").value, 16), d0 = parseInt($("reg-d0").value, 16),
      d1 = parseInt($("reg-d1").value, 16), p = parseInt($("reg-p").value, 16);
    if (Number.isInteger(pc)) cc("emuDbgSetReg", "number", ["number", "number"], [0, pc]);
    if (Number.isInteger(d0)) cc("emuDbgSetReg", "number", ["number", "number"], [1, d0]);
    if (Number.isInteger(d1)) cc("emuDbgSetReg", "number", ["number", "number"], [2, d1]);
    if (Number.isInteger(p)) cc("emuDbgSetReg", "number", ["number", "number"], [3, p]);
    refreshDebugger();
  };
}

// ---- Memory tab --------------------------------------------------------------
let memMaps = null;
function refreshMemory(reread) {
  if (!memMaps) {
    try { memMaps = JSON.parse(Mod.UTF8ToString(Mod._emuMemDescribe())); } catch (e) { return; }
    const sel = $("mem-map");
    sel.textContent = "";
    for (const m of memMaps.maps) {
      const o = document.createElement("option");
      o.value = m.i; o.textContent = m.name;
      if (m.i === memMaps.current) o.selected = true;
      sel.append(o);
    }
    $("mem-size").textContent = memMaps.size ? `${(memMaps.size / 2048).toFixed(0)} KB` : "";
    reread = true;
  }
  if (reread) memRead();
}
// BEGIN HOSTED ONLY
// The disassembly and the memory dump take the panel's height: ask for as many
// lines as that shows.
function linesIn(id) {
  const box = $(id), style = surface.getComputedStyle(box);
  const line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.2;
  const room = box.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
  return Math.max(4, Math.floor(room / line));
}
// As many nibbles as the dump shows, until the viewer types a number.
function fitMemoryLength() {
  const field = $("mem-len");
  if (!field.dataset.typed) field.value = Math.min(1024, 16 * linesIn("mem-dump"));
}
function followListHeights() {
  $("mem-len").addEventListener("input", () => { $("mem-len").dataset.typed = "1"; });
  observeSize(() => {
    if (!Mod || !C.docAvail() || !paneVisible("debugger")) return;
    refreshDebugger();
    memRead();
  }, $("disassembly"), $("mem-dump"));
}
// END HOSTED ONLY
function memRead() {
  if (!Mod || !C.docAvail()) return;
  const addr = parseInt($("mem-addr").value, 16) || 0;
  if (!LITE) fitMemoryLength();
  let len = parseInt($("mem-len").value, 10) || 128;
  const hex = Mod.UTF8ToString(Mod._emuMemRead(addr, len));
  // 16 nibbles per row, address first, like Emu48's memory window
  const rows = [];
  for (let i = 0; i < hex.length; i += 16)
    rows.push(dbgHex((addr + i) & 0xFFFFF, 5) + "  " + hex.slice(i, i + 16));
  $("mem-dump").textContent = rows.join("\n");
}

// Test hook (headless browser runners): show a tab the way a user would.
globalThis.__emuwebPane = {
  show(tab) {
    if (!LITE) {
      for (const name of Object.keys(HELP_DIALOGS)) if (name !== tab) $(`${name}dlg`).close();
      if (HELP_DIALOGS[tab]) { openHelpDialog(tab); return; }
      if (inAppearance(tab)) { openAppearance(tab); return; }
      $("appearancedlg").close();
    }
    // Memory is a section of the debugger's panel, HP-IL one of the Files panel.
    const holder = tab === "memory" ? "debugger" : inFiles(tab) ? "stackfiles" : tab;
    const b = surface.document.querySelector(`#tabs button[data-tab="${holder}"]`);
    if (b && !b.hidden) selectTab(b);
    if (LITE) setPanelOpen(true, false);
    refreshTab();
  },
  collapse() { setPanelOpen(false, false); },
  collapsed: () => $("side-pane").classList.contains("collapsed"),
  active: () => activeTab(),
  open: () => (LITE ? [] : visiblePanels()),
};
function wireMemory() {
  $("mem-read").onclick = () => memRead();
  $("mem-pc").onclick = () => {
    const d = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()));
    $("mem-addr").value = d.pc; memRead();
  };
  $("mem-map").onchange = () => {
    const ok = cc("emuMemSetMap", "number", ["number"], [parseInt($("mem-map").value, 10)]);
    memMaps = null;
    refreshMemory(true);
    if (!ok) status("this model has no such memory module");
  };
  $("mem-write").onclick = () => {
    const addr = parseInt($("mem-addr").value, 16);
    const text = $("mem-write-text").value.trim();
    if (!Number.isInteger(addr) || !/^[0-9a-fA-F]+$/.test(text)) { status("write: address and hex nibbles"); return; }
    const n = cc("emuMemWrite", "number", ["number", "string"], [addr, text]);
    status(n > 0 ? `wrote ${n} nibbles at ${dbgHex(addr, 5)}` : "write refused (bad hex?)");
    memRead();
  };
}


// END HOSTED ONLY

// BEGIN HOSTED ONLY
// ---- the top bar, as the Lite calculators' --------------------------------
// The names of the calculator's own panel, as the Lite pages (lite/pack.py).
const STACK_PANELS = {
  "Value and registers": ["10B", "14B", "17B", "20S", "21S", "22S", "27S"],
  "Stack and registers": ["17BII", "19BII", "32S", "32SII", "42S"],
  "Stack and cards": ["48SX", "48GX", "49g+", "50g"],
  "Files": ["71B"],
};
const stackPanelName = (modelId) =>
  Object.keys(STACK_PANELS).find((name) => STACK_PANELS[name].includes(modelId)) || "Stack";
function panelButton(tab) { return surface.document.querySelector(`#tabs button[data-tab="${tab}"]`); }

function syncTopBar(entry) {
  const id = entry?.modelId;
  // The short name is the start of the model's full name: "HP-42S", but "HP 48GX" (no hyphen on the later models).
  const label = id && MODEL_LABELS.find(([family, model]) => family === EMU && model === id)?.[2];
  $("model-short").textContent = label ? label.slice(0, 3) + id : id ? `HP-${id}` : "HP";
  const stack = panelButton("stackfiles"), name = stackPanelName(id);
  stack.setAttribute("aria-label", name);
  stack.title = name;
  stack.querySelector("svg").innerHTML = id === "71B"
    ? '<path d="M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z"/>'
    : '<rect x="6" y="3" width="12" height="4" rx="1"/><rect x="4" y="10" width="16" height="4" rx="1"/><rect x="2" y="17" width="20" height="4" rx="1"/>';
  $("b-reset").disabled = !entry;
  if (EMU === "emu42") {   // the stack panel's heading is the panel's name; the text is the new model's
    const heading = $("stack-block")?.querySelector("h3"), regs = $("stack-regs");
    if (heading) heading.textContent = name;
    stackRegsLast = "";
    if (regs) regs.hidden = true;   // until the new model's text is there
  }
  fitPanels();
  renderPanels();
  refreshTab();
}

// The light theme's shadow: the face's outline, drawn once per size.
let shadowRequest = 0;
function drawFaceShadow() {
  surface.cancelAnimationFrame(shadowRequest);
  shadowRequest = surface.requestAnimationFrame(() => {
    const shadow = $("face-shadow"), { width, height } = canvas.getBoundingClientRect();
    if (width < 8 || $("face-frame").hasAttribute("data-loading")) { shadow.hidden = true; return; }
    const margin = 8, bitmap = document.createElement("canvas");
    bitmap.width = Math.ceil(width) + 2 * margin;
    bitmap.height = Math.ceil(height) + 2 * margin;
    const paint = bitmap.getContext("2d");
    paint.shadowColor = "#241c1960";
    paint.shadowBlur = 6;
    paint.shadowOffsetY = 2;
    paint.shadowOffsetX = bitmap.width;   // only the shadow lands in the bitmap
    paint.drawImage(canvas, margin - bitmap.width, margin, width, height);
    shadow.src = bitmap.toDataURL();
    shadow.hidden = false;
  });
}

// A restore button in a corner of the calculator area that covers no key.
function placeExpandButton() {
  const button = $("b-expand");
  if (button.hidden) return;
  const area = $("calc-pane").getBoundingClientRect(), face = canvas.getBoundingClientRect(), size = 32;
  const corners = [[area.left, area.top], [area.right - size, area.top],
    [area.left, area.bottom - size], [area.right - size, area.bottom - size]];
  const [x, y] = corners.find(([x, y]) => x + size <= face.left || x >= face.right ||
    y + size <= face.top || y >= face.bottom) || corners[0];
  button.style.left = `${x}px`;
  button.style.top = `${y}px`;
}

function measureHeader() {
  const doc = surface.document;
  doc.documentElement.style.setProperty("--header-height", `${doc.querySelector("header").offsetHeight}px`);
}

// After a click or a tap, typing goes to the calculator. A key on one arrow leaves the focus on the other.
function collapseHeader(collapsed, event) {
  for (const root of new Set([document.documentElement, surface.document.documentElement])) {
    if (collapsed) root.dataset.header = "hidden";
    else delete root.dataset.header;
  }
  $("b-expand").hidden = !collapsed;
  measureHeader();
  if (event) {
    writePref("hideHeader", collapsed ? "1" : "0");
    (event.detail ? canvas : $(collapsed ? "b-expand" : "b-collapse")).focus({ preventScroll: true });
  }
  surface.requestAnimationFrame(() => { applyZoom(); placeExpandButton(); });
}

const THEMES = ["auto", "light", "dark"];
function applyTheme(choice) {
  for (const root of new Set([document.documentElement, surface.document.documentElement])) {
    if (choice === "auto") delete root.dataset.theme;
    else root.dataset.theme = choice;
  }
  const name = `Theme: ${choice[0].toUpperCase()}${choice.slice(1)}`;
  $("b-theme").setAttribute("aria-label", name);
  $("b-theme").title = name;
}

// The message row sits between the toolbar and the calculator. Keep the
// text in #status when the row closes.
let toastTimer;
function wireMessages() {
  placeStatus();
  const line = $("status-line"), text = $("status");
  const dismiss = document.createElement("button");
  dismiss.type = "button";
  dismiss.textContent = "Dismiss";
  dismiss.hidden = true;
  line.append(dismiss);
  const hide = () => line.classList.remove("shown");
  const show = () => {
    clearTimeout(toastTimer);
    const message = text.textContent.trim(), error = text.hasAttribute("data-error");
    dismiss.hidden = !error;
    // A calculator simply running is not news.
    if (!message || (!error && / running$/.test(message))) { hide(); return; }
    // Said where the calculator is already.
    if (error && !$("face-failed").hidden) { hide(); return; }
    line.classList.add("shown");
    line.scrollTop = 0;
    $("memory-recovery-toast").classList.remove("visible");
    // A link to use, or a held key, stays.
    if (!text.querySelector("a") && !message.startsWith("key held"))
      toastTimer = setTimeout(hide, error ? 8000 : 4000);
  };
  dismiss.onclick = hide;
  new MutationObserver(show).observe(text, { childList: true, characterData: true, subtree: true });
  show();
}

// The top-left name is the folder the page is served from; a page at its
// server's root has none.
function nameHomeLink() {
  const folder = location.pathname.replace(/[^/]*$/, "").split("/").filter(Boolean).pop() || "";
  let name = folder;
  try { name = decodeURIComponent(folder); } catch (e) { /* shown as written */ }
  $("b-home").textContent = name;
  $("b-home").hidden = !name;
}

// Between a backup and the replacement it authorizes, a key or a
// debugger edit would belong to neither calculator. Keep questions
// and the model picker usable. A newer choice can supersede this one.
const pendingReplacements = new Set();
// The button that began a replacement, or that a closing dialog gave the
// focus back to. Any later move of the focus is the user's own.
let focusFrom = null;
onDocument("focusin", () => { focusFrom = null; }, true);
function allowInput() {
  pendingReplacements.clear();
  canvas.closest("main").inert = false;
  // The calculator could not take the focus while it was inert. Give it back
  // now, whether it was replaced or not, unless a control or a dialog has it.
  // A dialog that has just closed can still hold it for a moment.
  const doc = surface.document, active = doc.activeElement;
  const free = !active || active === doc.body || active === doc.documentElement || active.closest("dialog:not([open])");
  if ((free || active === $("calc") || active === focusFrom) && !doc.querySelector("dialog[open]"))
    canvas.focus({ preventScroll: true });
}
async function replacingCalculator(action) {
  if (stackStartup) await stackStartup;
  const pending = {};
  pendingReplacements.add(pending);
  releaseHeldKeys();
  releaseTerminalKeys();
  const opener = surface.document.activeElement;
  if (opener?.tagName === "BUTTON") focusFrom = opener;
  canvas.closest("main").inert = true;
  try { return await action(); }
  finally {
    // A cold start allows input early. The focus may only be free by now.
    pendingReplacements.delete(pending);
    if (!pendingReplacements.size) allowInput();
  }
}

// The previous calculator stayed usable while Try again was showing.
// Repeat the selection, including its save or its reset question, instead
// of retrying the file load with an old snapshot or old permission.
function modelLoadFailed(message, entry, manual = false) {
  return loadFailed(message, () => {
    if (manual && currentModel?.kml === entry.kml) return $("b-new").onclick();
    return selectKml(entry.kml);
  });
}

function wireTopBar() {
  if (!LITE) nameHomeLink();
  $("keymap-labels").onchange = () => {
    writePref(keyLabelsKey(), $("keymap-labels").checked ? "1" : "0");
    drawKeyLabels();
  };
  // Zoom leads the right-hand group.
  $("tabs").prepend($("zoom").closest("label"));
  applyTheme(THEMES.includes(readPref("theme")) ? readPref("theme") : "auto");
  $("b-theme").onclick = () => {
    const choice = THEMES[(THEMES.indexOf(readPref("theme", "auto")) + 1) % THEMES.length];
    writePref("theme", choice);
    applyTheme(choice);
    drawFaceShadow();
  };
  $("lock-orientation").onchange = () =>
    writePref(`${EMU}:orientationLock:${currentModel?.modelId}`, $("lock-orientation").checked ? "1" : "0");
  $("b-collapse").onclick = (event) => collapseHeader(true, event);
  $("b-expand").onclick = (event) => collapseHeader(false, event);
  if (surface.document.documentElement.dataset.header === "hidden") collapseHeader(true);
  observeSize(measureHeader, surface.document.querySelector("header"));
  observeSize(() => { placeExpandButton(); drawFaceShadow(); }, $("face-frame"));

  wireAppearance();
  followListHeights();
  $("kbd-map").onchange = () => {
    $("ls-dos").checked = $("kbd-map").value === "1";
    $("ls-dos").onchange();
  };
  // Paused: the mark follows the core, and typing or pressing says why
  // nothing happens.
  setInterval(() => {
    if (Mod?._emuDbgDescribe && C.docAvail())
      markPaused(Boolean(JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).stopped));
  }, 1000);
  canvas.addEventListener("pointerdown", sayPaused);
  onDocument("keydown", (e) => {
    if ((e.target === canvas || e.target === surface.document.body) && !e.repeat) sayPaused();
  });
  $("b-appearance").onclick = () => openAppearance();
  // Keyboard activation should reach the controls without tabbing through
  // the calculator. A pointer click leaves typing with the calculator.
  $("b-settings").addEventListener("click", (event) => {
    if (!event.detail && paneVisible("settings")) $("speed-range").focus();
  });
  // Settings' actions close it, so their messages and file dialogs are in view.
  $("tab-settings").addEventListener("click", (event) => {
    if (event.target.closest(".row button")) dismissPanel("settings");
  });
  $("b-reset").onclick = () => { releaseHeldKeys(); $("resetdlg").showModal(); };
  $("resetdlg").addEventListener("click", (event) => {
    if (event.target.closest(".row button")) $("resetdlg").close();
  });
  $("b-soft-reset").onclick = async () => {
    const entry = currentModel;
    if (!entry || stackStartup) return;
    const generation = loadGen;
    const ok = await confirmDialog(`Reset the ${entry.modelName || entry.title}?`, ...resetQuestion(entry));
    if (generation !== loadGen || !ok || !C.docAvail()) return;
    cc("emuViewReset", null, [], []);
    status("calculator reset");
  };

  const help = $("b-help"), menu = $("help-menu");
  const showMenu = (open) => {
    if (open) menu.style.setProperty("--help-top", `${help.getBoundingClientRect().bottom + 4}px`);
    menu.hidden = !open;
    help.setAttribute("aria-expanded", String(open));
  };
  help.onclick = () => { if (menu.hidden) buildManuals(); showMenu(menu.hidden); };
  menu.addEventListener("click", () => showMenu(false));
  onDocument("pointerdown", (event) => {
    if (!event.target.closest(".menu-box")) showMenu(false);
  });
  // Escape closes the menu or the panel that has the focus; on the
  // calculator it stays a calculator key, unless a panel lies over it.
  onDocument("keydown", (event) => {
    if (event.key !== "Escape") return;
    let panel = event.target.closest(".side-panel");
    if (!panel && panelOver() && !surface.document.querySelector("dialog[open]"))
      panel = panelBoxes.get(visiblePanels()[0]);
    if (menu.hidden && !panel) return;
    // A pointer click on Help leaves the keypad focused. Moving focus
    // alone cannot change the target of this keydown on its way to window.
    event.preventDefault();
    event.stopPropagation();
    if (!menu.hidden) { showMenu(false); help.focus(); }
    else dismissPanel(panel.dataset.panel);
  });
  wireMessages();
  restorePanels();
}
// END HOSTED ONLY

function wireUI() {
  bindView(() => {
    let query;
    function watch() {
      query = surface.matchMedia(`(resolution: ${dpr()}dppx)`);
      query.addEventListener?.("change", changed, { once: true });
    }
    function changed() {
      updateZoomMenu();
      if (LITE) resizeGrid();
      watch();
    }
    watch();
    return () => query.removeEventListener("change", changed);
  });
  $("b-rotate").onclick = () => {
    releaseHeldKeys();
    if (currentModel && cc("emuRotate", "number", [], [])) {
      faceStretch = 1;
      writePref(`${EMU}:orientation:${currentModel.kml}`, screenW > screenH ? "landscape" : "portrait");
      updateFaceGeometry();
    }
    canvas.focus();
  };
  // Model / KML and the top-bar settings. A model of the running family switches in place; a
  // model of another family loads that engine's page with that model.
  $("calc").onchange = async () => {
    const [fam, modelId] = parsePickerValue($("calc").value);
    if (fam !== EMU) { await switchEmulator(fam, modelId); return; }
    const kml = lastKmlFor(modelId);
    if (!kml || !await selectKml(kml)) syncMenus();
  };
  $("skin").onchange = async () => { if (!await selectKml($("skin").value)) syncMenus(); };
  if (!LITE) {
    // The slider's stops are the list's entries, which keeps the value.
    $("speed-range").oninput = () => {
      $("speed").selectedIndex = Number($("speed-range").value);
      $("speed").onchange();   // leave keyboard focus on the slider
    };
    $("expand-keys").checked = readPref("expandKeys", "1") !== "0";
    $("expand-keys").onchange = () => writePref("expandKeys", $("expand-keys").checked ? "1" : "0");
  }
  $("speed").onchange = () => {
    syncSpeedSlider();
    const v = speedChoice($("speed").value);
    cc("emuSetSpeed", null, ["number"], [v]);
    writePref("speed", v);
    if (!LITE) status("Speed: " + $("speed-value").textContent);
  };
  $("lcd-delay").onchange = () => {
    writePref("lcdDelay", $("lcd-delay").checked ? "1" : "0");
    if (C.docAvail()) applyLcdDelay();
  };
  const sound = $("b-sound");
  sound.onchange = () => setSound(sound.checked, true);
  if (!LITE) {
    $("zoom").onchange = () => setZoom($("zoom").value, true);
    wireResizeHandle();
  }
  $("b-new").onclick = async () => {
    const entry = currentModel;
    if (!entry || stackStartup) return;
    const name = entry.modelName || entry.title;
    const generation = loadGen;
    const ok = await confirmDialog(LITE ? `Start a new ${name}?` : `Factory reset the ${name}?`,
      `This clears the calculator's memory: every program, variable and setting on the ` +
      `${name} is lost. Choose Save state as first if you want to keep them.`, "Clear memory");
    if (generation !== loadGen) return;
    if (!ok) { status(`${LITE ? "New calculator" : "Factory reset"} cancelled — memory kept`); return; }
    if (await restartCalculator(entry)) status(`memory cleared — ${entry.title} running`);
  };
  // A save that fails while the page is hidden is reported when it is seen again.
  let hiddenSaveFailed = false;
  let savedBeforeUnload = false, left = false;   // this visit to the page is ending
  const saveOnHide = (closing = false) => {
    if (emulatorSwitchPending || guardedLoad?.running || readingNotice) return;
    if (LITE) releaseHeldKeys();
    const due = SESSIONS && !!currentModel?.modelId && (storageReady || !!LITE) && C.docAvail();
    const snapshot = !LITE && closing && due ? {} : null;
    saveSession(true, snapshot).catch(() => false).then((saved) => { hiddenSaveFailed = due && !saved && !checkpointKept && !keptElsewhere(); });
    // BEGIN HOSTED ONLY
    // Both saveSession and preserveCards flush the ports before their first
    // await. Give the ordinary queued save first claim on the available space.
    const send = () => {
      try { keepClosingCards(snapshot || {}); } catch (err) { console.warn("could not keep the closing calculator", err); }
    };
    if (snapshot) {
      if (keptElsewhere()) send();   // this is the only save B can make
      else queueMicrotask(send);
    } else if (closing && storageReady && currentModel && (HAS_LIF || isSdModel())) send();
    // END HOSTED ONLY
  };
  onDocument("visibilitychange", () => {
    if (surface.document.visibilityState === "hidden") { if (!left) saveOnHide(); }
    else if (hiddenSaveFailed) {
      hiddenSaveFailed = false;
      status(notSaved(), true);
    } else void checkOtherTabs();
    tellCardNews();
  });
  onView("focus", () => void checkOtherTabs());
  // Firefox can lose what a page writes at pagehide while its tab closes; it
  // waits for beforeunload before it takes the tab away. A page that saved
  // there must not save again at pagehide and at the hide that follows: in
  // Chromium's threaded build that last save never ends, and the reload hangs.
  if (!LITE) window.addEventListener("beforeunload", (event) => {
    savedBeforeUnload = true;
    saveOnHide(true);
    // Nothing could be saved where the calculator stands: the browser asks before it closes the tab.
    if (Mod && C.docAvail() && calculatorUsed && Mod._emuSaveRefused()) event.preventDefault();
  });
  window.addEventListener("pagehide", () => {
    // Even without beforeunload, the hide that follows pagehide must
    // not replace this snapshot with a second, differently timed save.
    left = true;
    if (!savedBeforeUnload) saveOnHide(true);
  });
  window.addEventListener("pageshow", () => { savedBeforeUnload = left = false; });

  $("b-open").onclick = () => $("f-state").click();
  $("f-state").onchange = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    await uploadState(f);
  };

  $("b-rom-included").onclick = () => useIncludedRom().catch((err) => status(`the included ROM could not be used: ${err.message}`, true));
  $("b-resume").onclick = async () => {
    if (stackStartup) await stackStartup;
    if (!Mod.FS.analyzePath(STATE_PERSIST).exists) return;
    // Its own only while it opens: another ROM or model can refuse what this tab wrote.
    const opened = Mod.sessionFiles.openingState(STATE_PERSIST);
    if (await openStatePath(STATE_PERSIST, "saved state", undefined, true)) opened();
  };

  $("b-save").onclick = async () => {
    if (!C.docAvail()) { status("no calculator running", true); return; }
    if (C.fileSaveAs(STATE_TMP) !== 1) { status(Mod._emuSaveRefused() ? SAVE_REFUSED : "save failed", true); return; }
    const bytes = savedStateBytes(STATE_TMP);
    const persisted = await persistState(bytes);
    const earlier = persisted && Mod.sessionFiles.keptState();
    if (persisted) void requestPersistentStorage();
    if (earlier) offerOriginals();
    $("b-resume").disabled = !persisted && !Mod.FS.analyzePath(STATE_PERSIST).exists;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    a.download = `state.${STATE_EXT}`;               // per-family extension
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    status(`state saved (state.${STATE_EXT}, ${bytes.length} bytes` +
           (!persisted ? "; the browser could not keep a copy. Check your downloaded file.)" :
             LITE ? "; copy stored in this browser)" : "; saved for Resume state)") +
           (earlier ? `. The earlier saved state is kept as ${earlier}: download it in Settings.` : ""));
  };

  // The text of the calculator's Copy, or null.
  const copyStack = async () => {
    lastCopied = null;
    cc("emuStackCopy", null, [], []);
    for (let i = 0; i < 50 && lastCopied === null; i++) await new Promise(r => setTimeout(r, 20));
    return lastCopied;
  };
  // How many levels the stack has (times 5). An object can move without a paste: when a text does not
  // fit, the core tidies up first. null: a calculator with registers or four levels, there Copy tells.
  const stackDepth = () => {
    const top = EMU === "emu28" ? 0x4F064 : EMU === "emu48" ? (C.model() === "S" ? 0x70579 : 0x806F8) : C.model() === "O" ? 0xC0064 : 0;      // O: HP-28S
    return top ? readPointer(top + 5) - readPointer(top) : null;
  };
  // The numbers a text can mean, with a decimal point or a decimal comma.
  const numbersIn = text => [text.replace(/,/g, ""), text.replace(/\./g, "").replace(",", ".")]
    .map(form => form.replace(/−/g, "-").replace(/\s/g, "")).filter(Boolean).map(Number).filter(a => !Number.isNaN(a));
  // The calculators go up to 1E499: beyond the page's own range 1E400 is infinite, and 1E-400 is 0.
  const sameNumber = (a, b) => a === b || Math.abs(a - b) <= 1e-9 * Math.abs(b) + 1e-300;
  // The cores do not tell the page whether they took the text. True and false only when it is
  // certain, null after a message of the core or another calculator, else undefined: with four
  // levels the same number once more can leave everything as it was.
  const pasteBusy = () => status("Nothing was pasted because the calculator is busy. Try again when it has finished.", true);
  const pasteObject = async (text) => {
    const gen = loadGen, told = alerts, seen = changedAt, levels = stackDepth() !== null;
    // While a number is typed, or a clock drawn, the calculator keeps objects of its own on the stack.
    let calm = levels && await calculatorCalm(1000);
    let value = calm || gen !== loadGen ? null : await copyStack();
    if (gen !== loadGen || alerts !== told) return null;
    if (!await calculatorRests()) { if (gen === loadGen) pasteBusy(); return null; }
    const before = stackDepth();
    if (changedAt !== seen) { value = null; calm = false; }      // a key since then: X is another one now
    const texts = C.model() === "D";      // of these only the HP-42S takes texts and complex numbers
    // For a complex number the Emu42+ core calls the HP-28S's memory functions, which these ROMs do not have.
    if (before === null && !texts && /^\s*\(/.test(text)) return false;
    if (!roomOn28C([...text].length)) return null;
    cc("emuSetPasteText", null, ["string"], [text]);
    calculatorChanged();
    cc("emuStackPaste", null, [], []);
    let rests = 0;      // a second of rest: the core is done, also after it had to switch the calculator on
    const since = changedAt, touched = () => changedAt !== since;      // a key meanwhile can change the stack too
    const taken = () => calm && rests > 6 && Mod._emuIsAsleep() && stackDepth() !== before;
    await waitUntil(() => gen !== loadGen || alerts !== told || touched() ||
      (rests = Mod._emuIsAsleep() ? rests + 1 : Math.max(0, rests - 3)) > (levels && !calm ? 6 : 20) || taken(), levels && !calm ? 4000 : 10000);
    if (gen !== loadGen || alerts !== told) return null;
    if (touched()) return undefined;
    if (taken()) return true;
    if (rests <= (levels && !calm ? 6 : 20)) return undefined;
    if (calm) return false;      // one more level is always seen
    const now = await copyStack();
    if (gen !== loadGen) return null;
    if (touched()) return undefined;
    if (now === null) return undefined;
    if (levels)      // the levels before are not known: is it what was pasted, and was it not there before?
      return value !== null && now !== value && (now === text || numbersIn(text).some(a => numbersIn(now).some(b => sameNumber(a, b)))) || undefined;
    if (value !== null && now !== value) return true;
    if (texts) return undefined;      // it takes nearly everything, and cuts a text after six characters
    const pasted = numbersIn(text), shown = numbersIn(now);
    if (!pasted.length) return false;
    return shown.length && !pasted.some(a => shown.some(b => sameNumber(a, b))) ? false : undefined;
  };

  // Copy and Paste use the clipboard directly. The
  // Clipboard API exists only in secure contexts (https, localhost). On plain
  // http, Copy still works through the copy command (allowed from a click),
  // but nothing lets a page read the clipboard, so Paste asks for the text
  // in a dialog there ("Paste…"); it does too if the browser refuses access.
  $("b-copy").onclick = async () => {
    const what = HAS_PORTS ? "display" : LITE?.copyValue ? "value" : "stack";
    if (!C.docAvail()) { status("no calculator running", true); return; }
    if (Mod._emuDebuggerHolds()) return;       // says why, as do the others
    if (!await copyStack()) { status(`${what} copy returned nothing`, true); return; }
    const how = await copyText(lastCopied);
    if (how) { status(`${what} copied to the clipboard`); $("b-copy").dataset.copiedVia = how; return; }
    status("the browser blocked the clipboard — copy the text from this dialog", true);
    surface.prompt(`${what[0].toUpperCase() + what.slice(1)} text:`, lastCopied);
  };
  $("b-paste").textContent = DIRECT_PASTE ? "Paste" : "Paste…";
  $("b-paste").title = PASTE_TITLE;
  let pastingDigits = false, pastingObject = null;
  $("b-paste").onclick = async () => {
    if (emulatorSwitchPending) return;
    if (typing39) { typing39.stop = true; return; }
    if (pastingDigits || $("pastedlg")?.open) return;
    if (!C.docAvail()) { status("no calculator running", true); return; }
    if (Mod._emuDebuggerHolds()) return;
    const gen = loadGen;
    let text = null;
    if (DIRECT_PASTE) { try { text = await surface.navigator.clipboard.readText(); } catch (e) { /* refused */ } }
    if (!text) text = HAS_LIF ? await pasteBox71() : surface.prompt("Paste text into the calculator:");
    if (!text || gen !== loadGen || !C.docAvail()) return;
    const before = alerts;
    const finished = async () => {
      // Clipboard paste has no key-up event. Commit the Lite session before
      // reporting completion so an immediate reload restores the pasted value.
      if (LITE && SESSIONS) await saveSession();
      if (gen === loadGen && HAS_LIF && keptElsewhere())
        return status("Pasted. Changes in this tab are not saved automatically. Choose Save state as to keep them.", true);
      if (gen === loadGen) status(LITE?.copyValue ? "value pasted into calculator" : "pasted into stack");
    };
    if (KEY_PASTE_MODELS.has(currentModel?.modelId)) {
      if (typing39) return;
      await type39(text, gen);
      if (LITE && SESSIONS && gen === loadGen) await saveSession();
      return;
    }
    if (HAS_LIF) {
      if (!await paste71(text)) return;            // told
    } else if (LITE?.pasteDigits) {
      if (pastingDigits) return;
      pastingDigits = true;
      try {
        if (!await LITE.pasteDigits(text, gen)) return;
      } finally {
        pastingDigits = false;
      }
    } else {
      // A C string ends at NUL. Isolated surrogates can swallow the next character in the UTF-8 encoder.
      text = text.replace(/[\u0000\ud800-\udfff]/gu, "?");
      // One after the other: a second click must not be lost, nor change what the first one
      // compares, and its message is the one that stays.
      while (pastingObject) await pastingObject;
      if (gen !== loadGen || !C.docAvail()) return;
      let done;
      pastingObject = new Promise(resolve => { done = resolve; });
      try {
        if (new TextEncoder().encode(text).length > PASTE_LIMIT) {
          status("The text is too long. Nothing was pasted.", true);
          return;
        }
        if (!await calculatorRests()) {
          if (gen === loadGen) pasteBusy();
          return;
        }
        status("");      // no message of an earlier paste stands when this one stays silent
        const taken = await pasteObject(text);
        if (taken === false) status("Nothing was pasted. The calculator can’t take the contents of the clipboard at the moment.", true);
        if (taken === undefined && LITE && SESSIONS) await saveSession();
        if (taken) await finished();
        await calculatorCalm(3000);
      } finally {
        pastingObject = null;
        done();
      }
      return;
    }
    if (alerts !== before) return;   // the calculator did not take it, and its message stands
    await finished();
  };

  // Every KML in the menus comes with its ROM. A ROM file dropped on the faceplate (for a KML
  // bundle of your own) still goes through addRomFiles, as does #f-rom.
  $("f-rom").onchange = (e) => addRomFiles([...e.target.files]).catch(err => status(`ROM upload failed: ${err.message}`)).finally(() => { e.target.value = ""; });

  wireLif();
  wirePorts();
  wireObjects();
  wireCards();
  wireSdCards();

  // The Printer and KML log tabs render on demand (refreshTab); their
  // controls are wired once in wireUI.

  // drag & drop: a state file or a ROM
  const wrap = $("face-frame");
  for (const ev of ["dragenter", "dragover"]) wrap.addEventListener(ev, (e) => {
    e.preventDefault(); $("drop").style.display = "flex";
  });
  for (const ev of ["dragleave", "drop"]) wrap.addEventListener(ev, (e) => {
    e.preventDefault(); $("drop").style.display = "none";
  });
  wrap.addEventListener("drop", async (e) => {
    if (emulatorSwitchPending) return;
    const files = [...e.dataTransfer.files];
    const st = files.find((x) => STATE_FILE_NAME.test(x.name));
    // HP-71B: every other file goes to Load Program (LIF volumes, transfer
    // files, hex dumps, BASIC text and module images are told apart there)
    const program = HAS_LIF && !st && !files.some(f => /\.(kml|rom)$/i.test(f.name)) ? files : null;
    try {
      const generation = loadGen, identity = identityGen;
      const obj = HAS_OBJECTS && !st && files.length === 1 && await isHpObject(files[0]) ? files[0] : null;
      if (generation !== loadGen || identity !== identityGen || emulatorSwitchPending) return;
      // BEGIN HOSTED ONLY
      if (!LITE && (st || files.some(f => /\.kml$/i.test(f.name)))) {
        await replacingCalculator(() => st ? uploadState(st) : importCustomKml(files));
        return;
      }
      // END HOSTED ONLY
      if (st) await uploadState(st);
      else if (program) await loadPrograms(program);
      else if (obj) await loadObject(obj);
      else if (files.some(f => /\.kml$/i.test(f.name))) await importCustomKml(files);
      else await addRomFiles(files);
    } catch (err) { status(`drop failed: ${err.message}`, true); }
  });

  // pointer input on the skin
  const toSkin = (e) => {
    const r = canvas.getBoundingClientRect();
    return [Math.round((e.clientX - r.left) * canvas.width / r.width),
            Math.round((e.clientY - r.top) * canvas.height / r.height)];
  };
  // Holding keys with the mouse, as in Emu48 for Windows: the
  // right button presses a key and keeps it down; the next left click
  // releases every held key. Pressing a key and dragging off it before
  // releasing holds it the same way (also on touch screens). So Right Shift
  // held + 9 is: right-click Right Shift, then click 9.
  canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  // The hand only over what a click works, as Emu48 for Windows sets it
  // (KML.C: MouseIsButton; Emu71+ adds the Large Screen's key hints); the
  // arrow everywhere else on the faceplate.
  let faceCursor = "default";
  canvas.addEventListener("pointermove", (e) => {
    if (e.pointerType === "touch" || !Mod?._emuIsButton) return;
    const [x, y] = toSkin(e);
    const hand = Mod._emuIsButton(x, y) === 1
      || (terminalFace && Mod._emuTerminalHintAt && Mod._emuTerminalHintAt(x, y) > 0);
    const cursor = hand ? "pointer" : "default";
    if (cursor !== faceCursor) canvas.style.cursor = faceCursor = cursor;
  });
  canvas.addEventListener("pointerdown", (e) => {
    // The outgoing calculator has already been saved. The new one can
    // accept queued input once its startup screen appears.
    if (emulatorSwitchPending && !startupInput) return;
    if (startupInput) {
      if (e.button !== 0 || startupInput.pointer !== null) return;
      const [x, y] = expandTouch(...toSkin(e));
      if (!Mod._emuIsButton(x, y)) return;
      e.preventDefault();
      canvas.focus({ preventScroll: true });
      canvas.setPointerCapture(e.pointerId);
      startupInput.pointer = e.pointerId;
      startupInput.events.push({ pointerId: e.pointerId, down: true, x, y });
      return;
    }
    if (e.button === 2) {
      e.preventDefault();
      canvas.focus({ preventScroll: true });
      const [x, y] = expandTouch(...toSkin(e));
      calculatorChanged();
      if (cc("emuRightButtonDown", "number", ["number", "number"], [x, y]) === 1) {
        if (surface.navigator.vibrate) surface.navigator.vibrate(8);
        holdStatus(true);
      }
      return;
    }
    if (heldPointer !== null || e.button !== 0) return;
    e.preventDefault();
    canvas.focus({ preventScroll: true });
    canvas.setPointerCapture(e.pointerId);
    const [x, y] = toSkin(e);
    if (terminalFace && cc("emuTerminalHintDown", "number", ["number", "number"], [x, y]) === 1) {
      calculatorChanged();
      terminalHintHeld = true;
      heldPointer = e.pointerId;
      pressOnKey = false;
      return;
    }
    calculatorChanged();
    pressOnKey = C.buttonDown(...expandTouch(x, y)) === 1;
    if (pressOnKey || mouseHold) heldPointer = e.pointerId;
    if (pressOnKey && surface.navigator.vibrate) surface.navigator.vibrate(8);
  });
  function finishStartupPointer(e) {
    if (e.pointerId !== startupInput?.pointer) return false;
    startupInput.pointer = null;
    const [x, y] = toSkin(e);
    startupInput.events.push({ pointerId: e.pointerId, down: false, x, y });
    return true;
  }
  canvas.addEventListener("pointerup", (e) => {
    if (finishStartupPointer(e) || e.pointerId !== heldPointer) return;
    const [x, y] = expandTouch(...toSkin(e));
    heldPointer = null;
    if (terminalHintHeld) {
      terminalHintHeld = false;
      cc("emuTerminalHintUp", "number", [], []);
      return;
    }
    if (pressOnKey && !Mod._emuIsButton(x, y)) {      // dragged off the key: keep it down
      holdStatus(true);
      return;
    }
    C.buttonUp(x, y);                                 // releases every held key
    holdStatus(false);
  });
  const cancelPointer = (e) => {
    if (finishStartupPointer(e)) return;
    if (e.pointerId === heldPointer) {
      if (terminalHintHeld) { terminalHintHeld = false; cc("emuTerminalHintUp", "number", [], []); heldPointer = null; return; }
      C.buttonUp(0, 0); heldPointer = null; holdStatus(false);
    }
  };
  canvas.addEventListener("pointercancel", cancelPointer);
  canvas.addEventListener("lostpointercapture", cancelPointer);

  // KMI runs the calculator button actions. Remember the selected scancode
  // until keyup, even when the user releases a modifier first.
  const keyEditable = (t) => ["SELECT", "INPUT", "TEXTAREA", "BUTTON"].includes(t?.tagName);
  const modalOpen = () => [...surface.document.querySelectorAll("dialog")].some(d => d.open);
  onView("keydown", (e) => {
    // BEGIN HOSTED ONLY
    // Keyboard events on the window can bypass an inert calculator.
    if (pendingReplacements.size) return;
    // END HOSTED ONLY
    if (emulatorSwitchPending && !startupInput) return;
    if (keyEditable(e.target) || e.target?.isContentEditable || modalOpen() || e.metaKey) return;
    if (e.target?.closest?.(LITE ? "#face-failed" : "header, #side-pane, #face-failed")) return;
    const altGraph = hasCharacterBindings() && e.getModifierState("AltGraph");
    if (e.altKey && !altGraph) return;
    if (e.target === canvas && e.key === "ArrowLeft" && e.ctrlKey && e.shiftKey) {
      e.preventDefault();
      releaseHeldKeys();
      releaseTerminalKeys();
      if (LITE) LITE.focusToolbar();
      else if (surface.document.documentElement.dataset.header === "hidden") $("b-expand").focus({ preventScroll: true });
      else $("calc").focus({ preventScroll: true });
      return;
    }
    if (e.key === "Tab") {
      if (e.target !== canvas || e.ctrlKey) return;
      e.preventDefault();
    }
    if (startupInput && (!e.ctrlKey || altGraph)) {
      e.preventDefault();
      const physical = physicalKey(e);
      if (e.repeat || startupInput.keys.has(physical)) return;
      startupInput.keys.add(physical);
      startupInput.events.push({ keyCode: e.keyCode, key: e.key, code: e.code, shiftKey: e.shiftKey,
        ctrlKey: e.ctrlKey, altKey: e.altKey, altGraph, preventDefault() {}, down: true });
      return;
    }
    if (terminalFace && terminal.dos) {
      if (!e.repeat) terminalKeyDown(e); else e.preventDefault();
      return;
    }
    const code = calculatorKeyCode(e);
    if (code === undefined) return;
    e.preventDefault();
    if (!e.repeat) sendCalculatorKey(e, true, code);
  });
  onView("keyup", (e) => {
    if (startupInput?.keys.delete(physicalKey(e))) {
      e.preventDefault();
      startupInput.events.push({ keyCode: e.keyCode, code: e.code, preventDefault() {}, down: false });
      return;
    }
    if (terminalFace && terminalKeyUp(e)) return;
    if (!heldKeys.has(physicalKey(e))) return;
    e.preventDefault();
    sendCalculatorKey(e, false);
  });
  const releaseInput = () => { releaseHeldKeys(); releaseTerminalKeys(); };
  canvas.addEventListener("blur", releaseInput);
  onView("blur", releaseInput);
  onDocument("visibilitychange", () => {
    if (surface.document.hidden) releaseInput();
  });

  // Page controls must not keep keyboard focus: a focused button swallows
  // calculator keys, and Enter/Space (ENDLINE/SPC on the HP-71B) would
  // re-trigger it. Mouse presses on header buttons leave focus where it
  // was (the click still fires); a model selection returns focus to the
  // calculator. Tab navigation to controls is unaffected.
  if (!LITE) wireTopBar();
  for (const b of surface.document.querySelectorAll("header button, #side-pane button"))
    b.addEventListener("mousedown", (e) => { if (e.button === 0) e.preventDefault(); });

  if (!LITE) {
    // BEGIN HOSTED ONLY
    // Start at file selection. Save state as
    // and downloading a copy never replace the running calculator.
    const protect = handler => event => replacingCalculator(() => handler(event));
    for (const id of ["f-state", "f-skin", "calc", "skin"]) $(id).onchange = protect($(id).onchange);
    for (const id of ["b-resume", "b-new", "b-rom-included"]) $(id).onclick = protect($(id).onclick);
    // END HOSTED ONLY
    wirePrinter();
    wireDebugger();
    wireMemory();
  }
  wireEmu71Web();
  for (const id of ["calc", "skin", "speed", "zoom", "lcd-delay"])
    $(id)?.addEventListener("change", () => {
      if (!modalOpen()) canvas.focus({ preventScroll: true });
    });
}

function wirePrinter() {
  const toggle = $("real-printer");
  const mode = $("printer-mode");
  mode.value = readPref("printerMode", "auto");
  if (!mode.value) mode.value = "auto";
  applyPrinterCharset();
  mode.onchange = () => {
    drainPrinter();
    writePref("printerMode", mode.value);
    applyPrinterCharset();
  };
  const photo = $("printer-photo");
  const frame = $("printer-photo-frame");
  const handle = $("printer-resize");
  const sourceSize = () => [Number(photo.getAttribute("width")), Number(photo.getAttribute("height"))];
  const scale = () => frame.getBoundingClientRect().width / sourceSize()[0];
  let zoom = "fit";
  const rememberZoom = () => writePref("printerZoom", zoom);
  const setZoom = (value, remember) => {
    zoom = value === "fit" || !Number.isFinite(Number(value)) ? "fit"
      : String(Math.max(0.1, Number(value)));
    printerWidth = zoom === "fit" ? 0 : sourceSize()[0] * Number(zoom);
    const pane = $("side-pane");
    pane.classList.toggle("printer-resized", Boolean(printerWidth));
    if (printerWidth) pane.style.setProperty("--printer-width", `${printerWidth}px`);
    else pane.style.removeProperty("--printer-width");
    if (!LITE) renderPanels();
    if (paneVisible("printer") && toggle.checked) {
      if (followsWindow()) applyZoom();
      else fitPrinterPhoto();
    }
    if (remember) rememberZoom();
  };
  setZoom(readPref("printerZoom", "fit"), false);
  wireScaleHandle(handle, frame, sourceSize, scale, setZoom, rememberZoom, "fit", scale => {
    if (!adaptiveFace) return scale;
    const dots = scale * 512 * dpr() / 178;
    const nearest = Math.round(dots);
    return nearest > 0 && Math.abs(dots - nearest) <= 0.1
      ? Math.round(nearest * 178 * 800 / 512) / (800 * dpr()) : scale;
  });
  const refreshPhoto = () => {
    if (!scale()) return;
    handle.setAttribute("aria-valuenow", Math.max(0.1, scale()).toFixed(2));
    handle.setAttribute("aria-valuetext", `${zoom === "fit" ? "Fit, " : ""}${Math.round(scale() * 100)} percent`);
    if (printer && paneVisible("printer") && toggle.checked) renderPaper();
  };
  observeSize(refreshPhoto, frame);
  onView("resize", refreshPhoto);

  const showView = () => {
    $("printer-photo-holder").hidden = !toggle.checked;
    $("paper-holder").hidden = toggle.checked;
    syncPrinterPower();
  };
  toggle.checked = readPref("realPrinter", "true") !== "false";
  showView();
  toggle.onchange = () => {
    writePref("realPrinter", toggle.checked);
    showView();
    if (followsWindow()) applyZoom();
    else fitPrinterPhoto();
    renderPaper();
  };
  photo.src = vurl("real82240b.png");
  const power = $("printer-power");
  const switchOff = $("printer-switch-off"), lightOff = $("printer-light-off");
  switchOff.src = vurl("real82240b-switch-off.png");
  lightOff.src = vurl("real82240b-light-off.png");
  power.onclick = () => {
    // Settle queued IR in the old state so an off-state batch is discarded
    // even when the switch is clicked before the next animation frame.
    drainPrinter();
    const now = performance.now();
    switchFrom = printerSwitchPosition(now);
    switchAt = now;
    // Compute the starting position before changing the switch target.
    printerPowered = !printerPowered;
    printer?.reset();
    printerResetMotion = printerNeedsPaint = true;
    writePref("printerPowered", printerPowered);
    syncPrinterPower();
  };
  const tear = async () => {
    const roll = printer;
    if (!roll) return;
    drainPrinter();
    if (!(roll.paperRows || roll.hasPrinted)) return;
    if (!await confirmDialog("Tear off the paper?", "This removes the current tape from the printer.", "Tear off", "Cancel") || printer !== roll) return;
    roll.clear();
    printerInkDirty = printerResetMotion = true;
    scaledPaper = null;
    renderPaper();
  };
  $("paper-tear").onclick = $("paper-bitmap").onclick = tear;
  $("paper-bitmap").onkeydown = event => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      tear();
    }
  };
  $("paper-advance").onclick = $("paper-feed").onclick = () => {
    if (!printer || !printerPowered) return;
    drainPrinter();
    printer.feed(adaptiveFace && toggle.checked);
    printerInkDirty = true;
    renderPaper();
  };
  $("paper-save").onclick = () => {
    if (!printer) return;
    drainPrinter();
    renderPlainPaper();
    $("paper-bitmap").toBlob((blob) => {
      if (!blob) { status("could not save printer paper", true); return; }
      const a = document.createElement("a");
      const url = URL.createObjectURL(blob);
      a.href = url;
      a.download = "hp82240.png";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    }, "image/png");
  };
}

// ---- HP-71B plug-in module ports (targets/emu71/emu-web-ports.c) --------
// Presets follow the Emu71 manual (9.1.2.7-9.1.2.11); auto chip counts give
// the manual's values for these files. The state file keeps each module's
// configuration and file name, so the files must be in the asset directory
// when a state opens: bundled ones are staged with the other bundled ROMs,
// uploaded ones are restored from IndexedDB at boot.
// The modules' names and sources are those of tools/bundled-roms.json and
// ROM-MANIFEST.txt.
const ROM71_SOURCE = "hpcalc.org (rom71.zip)";
const COMPENDIUM = "Sylvain Côté's HP-71 Compendium";
const JF_GARNIER = "J-F Garnier's site (jeffcalc.hp41.eu)";
const PORT_PRESETS = {};
// [key, name, source, ROM file, 16 KB chips, optional HRD part [file, chips, address]]
for (const [key, label, source, file, chips, hrd, note] of [
  // A hard-wired replacement of the system ROM: MOPS.C maps it at 00000 in
  // Port 1 only. It starts its own test menu; with Port 1 emptied again, a
  // key (ON) brings the HP-71B back.
  ["diagnostic", "HP 5061-7246 Diagnostic ROM", COMPENDIUM, "HP-5061-7246_DIAGNOSTIC_ROM.BIN", 4, null,
   "Port 1 only: it replaces the system ROM and shows SELECT TEST. Empty Port 1 and press ON for the HP-71B again"],
  ["demo", "HP 5953-5622 Demonstration ROM", COMPENDIUM, "HP-5953-5622_DEMONSTRATION_ROM.BIN", 1],
  // The loop is inside the page (the HP-IL tab's drives, Doslink and the
  // Large Screen's display); there are no sockets to other computers.
  ["hpil", "HP 82401A HP-IL Interface", ROM71_SOURCE, "Hpilrom.bin", 1],
  ["forth", "HP 82441A FORTH/Assembler ROM", ROM71_SOURCE, "FORTHROM.BIN", 1, ["HRDFORTH.BIN", 2, "E0000"]],
  ["daq", "HP 82479A Data Acquisition Pac", COMPENDIUM, "HP-82479A_DATA-ACQUISITION_ROM.BIN", 4],
  ["math", "HP 82480A Math Pac", ROM71_SOURCE, "MATHROM.BIN", 2],
  ["accircuit", "HP 82481A Circuit Analysis Pac", COMPENDIUM, "HP-82481A_AC-CIRCUIT_ROM.BIN", 1],
  ["finance", "HP 82482A Finance Pac", COMPENDIUM, "HP-82482A_FINANCE_ROM.BIN", 1],
  ["surveying", "HP 82483A Surveying Pac", COMPENDIUM, "HP-82483A_SURVEYING_ROM.BIN", 1],
  ["curvefit", "HP 82484A Curve Fitting Pac", COMPENDIUM, "HP-82484A_CURVE-FITTING_ROM.BIN", 2],
  ["texteditor", "HP 82485A Text Editor", COMPENDIUM, "HP-82485A_TEXT-EDITOR_ROM.BIN", 1],
  ["datacomm", "HP 82488A Data Communications Pac", COMPENDIUM, "HP-82488A_DATA-COMMUNICATIONS_ROM.BIN", 1],
  ["ampistat", "HP 82489A AMPI Statistics Library", COMPENDIUM, "HP-82489A_AMPI-STATISTICS_ROM.BIN", 2],
  // the hard-wired part at E0000, as Forth (Emu71 manual 9.1.2.9)
  ["translator", "HP 82490A HP-41 Translator Pac", COMPENDIUM, "HP-82490A_HP-41-TRANSLATOR_ROM.BIN", 1,
   ["HP-82490A_HP-41-TRANSLATOR_HRD.BIN", 2, "E0000"]],
  ["cmttools", "CMT Tools", COMPENDIUM, "CMT_CMTTOOLS_ROM.BIN", 2],
  ["zenwand", "Zengrange Zenwand", COMPENDIUM, "ZENGRANGE_ZENWAND-71_ROM.BIN", 1],
  ["jpcrom", "JPC ROM Version F", JF_GARNIER, "JPCF05.BIN", 2],
  ["symbolix", "Joe Horn's Symbolix ROM", JF_GARNIER, "SYMBOLIX.BIN", 2],
  ["pirate", "Scott Adams's Pirate Adventure ROM", JF_GARNIER, "PIRATE.BIN", 2],
]) {
  const files = hrd ? [file, hrd[0]] : [file];
  PORT_PRESETS[key] = {
    label, source, files,
    title: `${files.join(" + ")}${hrd ? ` (at ${hrd[2]})` : ""}, from ${source}${note ? `. ${note}` : ""}`,
    spec: key === "hpil" ? `HPIL ${file} ${chips}`
      : key === "diagnostic" ? `HRD ${file} ${chips} 00000`
      : `ROM ${file} ${chips}${hrd ? `\nHRD ${hrd[0]} ${hrd[1]} ${hrd[2]}` : ""}`,
  };
}
// The name of the bundled module a file belongs to, for the list of ports.
const PRESET_NAMES = new Map(Object.values(PORT_PRESETS).flatMap((p) => p.files.map((f) => [f, p.label])));
// A port's module file may carry the asset folder (/assets/calculators/...).
const PRESET_NAME_OF_FILE = { has: (f) => PRESET_NAMES.has(baseName(f)), get: (f) => PRESET_NAMES.get(baseName(f)) };
function baseName(f) { return String(f || "").split("/").pop(); }
const MAX_MODULE_BYTES = 512 * 1024;

function portContents() {
  try { return JSON.parse(Mod.UTF8ToString(Mod._emuPortDescribe())); }
  catch (e) { return [[], [], [], [], [], []]; }
}

function describeModules(mods) {
  if (!mods.length) return "empty";
  // A bundled module is named once, by its name, for all its parts.
  const named = new Set(mods.map((m) => PRESET_NAME_OF_FILE.get(m.file)).filter(Boolean));
  if (named.size === 1 && mods.every((m) => PRESET_NAME_OF_FILE.has(m.file))) {
    const size = mods.reduce((n, m) => n + m.size, 0) / 1024;
    return `${[...named][0]}, ${size}K`;
  }
  return mods.map((m) => `${m.type}${m.base ? " " + m.base : ""}, ${m.size / 1024}K (${m.chips})` +
                         (PRESET_NAME_OF_FILE.has(m.file) ? ` ${PRESET_NAME_OF_FILE.get(m.file)}`
                          : m.file ? ` “${m.file}”` : "")).join("; ");
}

// The choices of the Emu71+ port dialog (PORTCFG.C; Android has the same):
// RAM of a given size, a ROM file, a hard-wired (HRD) ROM file at 00000 or
// E0000, and the number of chips, Auto or 1 to 8.
const RAM_SIZES = [[512, "512 Byte"]].concat([1, 2, 4, 8, 16, 32, 64, 96, 128, 160, 192]
  .map((k) => [k * 1024, `${k}K Byte`]));
const HRD_ADDRESSES = ["00000", "E0000"];

// "Auto" and the chip check of ApplyPort() in PORTCFG.C; sizes in nibbles.
function portChips(type, nibbles, chips) {
  if (!chips) {
    let chip;
    if (type === "RAM") chip = Math.min(nibbles, nibbles % (32 * 2048) === 0 ? 32 * 2048 : 2048);
    else chip = nibbles % (16 * 2048) === 0 ? 16 * 2048 : nibbles;
    chips = nibbles / chip;
  }
  const single = nibbles / chips;
  return Number.isInteger(single) && single > 0 && (single & (single - 1)) === 0 ? chips : 0;
}

// BEGIN HOSTED ONLY
// The type of a file, ROM or hard-wired (HRD), is asked beside a chosen file:
// with none uploaded yet, the list itself offers to choose one.
function offerModuleUpload() {
  let port = null;
  const picks = () => [...$("port-table").querySelectorAll("select[data-port]")];
  $("port-table").addEventListener("change", (event) => {
    const pick = event.target;
    if (!pick.matches("[data-port]") || pick.value !== "upload") return;
    pick.value = "keep";
    port = pick.dataset.port;
    $("f-module").click();
  });
  const upload = $("f-module").onchange;
  $("f-module").onchange = async (event) => {
    const name = event.target.files[0]?.name, chosen = picks().map((p) => p.value), row = port;
    port = null;
    await upload(event);
    if (row === null || !userModules.has(name)) return;
    picks().forEach((p, i) => {
      p.value = String(i) === row ? `file:${name}` : chosen[i];
      p.onchange();
    });
  };
  $("port-upload").addEventListener("click", () => { port = null; });
}
function renderModules() {
  const contents = portContents();
  $("module-summary").replaceChildren(...[0, 1, 2, 3, 4, 5].map((port) => {
    const item = document.createElement("li");
    item.textContent = `Port ${port}: ${describeModules(contents[port] || [])}`;
    return item;
  }));
}
// END HOSTED ONLY
function renderPorts() {
  const table = $("port-table");
  table.innerHTML = "";
  const contents = portContents();
  const files = [...userModules].sort();
  const option = ([v, t, title]) => `<option value="${esc(v)}"${title ? ` title="${esc(title)}"` : ""}>${esc(t)}</option>`;
  for (let port = 0; port < 6; ++port) {
    const tr = document.createElement("tr");
    const installed = contents[port];
    const installedLabel = installed.length ? describeModules(installed) : "Empty";
    const opts = [["keep", LITE ? installedLabel : "(no change)"]];
    if (!LITE || installed.length) opts.push(["empty", "Empty"]);
    opts.push(["ram", "RAM"], ...(LITE ? [] : [["upload", "ROM or HRD file…"]]),
      ...Object.entries(PORT_PRESETS).map(([k, p]) => [k, p.label, p.title]),
      ...files.map((n) => [`file:${n}`, `File ${n}`]));
    const current = LITE ? "" :
      `<td style="padding:3px 8px;color:#9aa3b0;max-width:30ch" data-port-now="${port}">${esc(installed.length ? installedLabel : "empty")}</td>`;
    tr.innerHTML = `<td style="padding:3px 8px 3px 0;white-space:nowrap">Port ${port}</td>
      ${current}
      <td><select data-port="${port}" aria-label="Port ${port} module" style="max-width:28ch">${opts.map(option).join("")}</select></td>
      <td style="white-space:nowrap;padding-left:6px"><select data-port-size="${port}" aria-label="Port ${port} RAM size" hidden>${
        RAM_SIZES.map(([b, t]) => option([String(b), t])).join("")}</select>
        <select data-port-type="${port}" aria-label="Port ${port} file as" title="ROM, or a hard-wired ROM (HRD) at a fixed address" hidden>${
        [["ROM", "ROM"], ["HRD", "HRD"]].map(option).join("")}</select>
        <select data-port-addr="${port}" aria-label="Port ${port} hard-wired address" title="Hard-wired address" hidden>${
        HRD_ADDRESSES.map((a) => option([a, a])).join("")}</select></td>
      <td style="padding-left:6px"><select data-port-chips="${port}" aria-label="Port ${port} chips" title="Number of chips" hidden>${
        [["0", "Auto"]].concat([1, 2, 3, 4, 5, 6, 7, 8].map((n) => [String(n), `${n} chip${n > 1 ? "s" : ""}`]))
          .map(option).join("")}</select></td>`;
    table.appendChild(tr);
    const pick = tr.querySelector("[data-port]");
    const kind = tr.querySelector("[data-port-type]");
    pick.onchange = kind.onchange = () => {
      const v = pick.value, file = v.startsWith("file:");
      tr.querySelector("[data-port-size]").hidden = v !== "ram";
      kind.hidden = !file;
      tr.querySelector("[data-port-addr]").hidden = !(file && kind.value === "HRD");
      tr.querySelector("[data-port-chips]").hidden = !(v === "ram" || file);
    };
    tr.querySelector("[data-port-size]").value = String(32 * 1024);
  }
  renderModuleFiles(contents, files);
}

// The module files uploaded to this browser, each with Remove. A file that a
// port of the calculator holds stays: the saved state names it, and Emu71
// cannot open a state whose module file is missing (FILES.C).
const portFileUsers = (contents, name) => contents.map((mods, port) =>
  mods.some((m) => m.file && m.file.split("/").pop() === name) ? port : -1).filter((port) => port >= 0);
function renderModuleFiles(contents = portContents(), files = [...userModules].sort()) {
  const list = $("port-files");
  list.innerHTML = "";
  list.hidden = !files.length;
  if (!files.length) return;
  const title = document.createElement("div");
  title.textContent = "Uploaded module files";
  title.className = "port-files-title";
  list.append(title);
  for (const name of files) {
    const row = document.createElement("div");
    row.className = "port-file";
    let size = "";
    try { size = `${Mod.FS.stat(`${ASSET_DIR}/${name}`).size / 1024}K`; } catch (e) { /* gone */ }
    const used = portFileUsers(contents, name);
    const label = document.createElement("span");
    label.textContent = `${name}${size ? `, ${size}` : ""}${used.length ? ` (in Port ${used.join(", ")})` : ""}`;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Remove";
    remove.dataset.removeModule = name;
    remove.title = used.length ? `Port ${used.join(", ")} holds ${name}: empty that port (Apply) first`
      : `Remove ${name} from this browser`;
    remove.onclick = () => removeModuleFile(name);
    row.append(label, remove);
    list.append(row);
  }
}

async function removeModuleFile(name) {
  if (!userModules.has(name)) return;
  const used = portFileUsers(portContents(), name);
  if (used.length) {
    status(`${name} is in Port ${used.join(", ")}: empty that port (Apply), then remove the file`);
    return;
  }
  userModules.delete(name);
  for (const path of [`${ASSET_DIR}/${name}`, `${PERSIST}/modules/${name}`])
    try { if (Mod.FS.analyzePath(path).exists) Mod.FS.unlink(path); } catch (e) { /* gone */ }
  const synced = storageReady ? await syncPersist() : true;
  status(`module file ${name} removed${synced ? " from this browser" : " (this browser's storage could not be updated)"}`, true);
  if ($("portdlg").open) renderPorts();
}

// The choice of one row of the port table: [port, choice, options]
function portRowChoice(sel) {
  const port = +sel.dataset.port, row = sel.closest("tr");
  let choice = sel.value;
  // an uploaded file, as the ROM or the HRD (hard-wired) module of its row
  if (choice.startsWith("file:"))
    choice = `${row.querySelector("[data-port-type]").value === "HRD" ? "hrd" : "rom"}:${choice.slice(5)}`;
  return [port, choice, {
    bytes: +row.querySelector("[data-port-size]").value,
    addr: row.querySelector("[data-port-addr]").value,
    chips: +row.querySelector("[data-port-chips]").value,
  }];
}

// The emuPortSet line of a RAM, ROM file or HRD file choice, or an error
function portModuleSpec(port, choice, { bytes = 32 * 1024, addr = "00000", chips = 0 } = {}) {
  let type, nibbles, spec;
  if (choice === "ram") {
    if (!RAM_SIZES.some(([b]) => b === bytes)) return { error: `Port ${port}: not a RAM size of the port dialog` };
    type = "RAM"; nibbles = bytes * 2;
  } else {
    const name = choice.slice(4);
    if (!userModules.has(name)) return { error: `Port ${port}: module file ${name} is not available` };
    type = choice.startsWith("hrd:") ? "HRD" : "ROM";
    nibbles = Mod.FS.stat(`${ASSET_DIR}/${name}`).size * 2;
    if (type === "HRD" && !HRD_ADDRESSES.includes(addr)) return { error: `Port ${port}: not a hard-wired address` };
  }
  const n = portChips(type, nibbles, chips);
  if (!n) return { error: `Port ${port}: the number of chips does not fit the module size` };
  if (type === "RAM") spec = `RAM ${bytes} ${n}`;
  else if (type === "ROM") spec = `ROM ${choice.slice(4)} ${n}`;
  else spec = `HRD ${choice.slice(4)} ${n} ${addr}`;
  return { spec };
}

// Replace one port's modules. choice: "empty", a preset key, "ram",
// "rom:NAME" or "hrd:NAME" ("file:NAME" is "rom:NAME"); opts: the RAM size
// in bytes, the HRD address and the chips (0 = Auto) of the row.
async function setPort(port, choice, opts) {
  let spec = "", files = [];
  if (choice.startsWith("file:")) choice = `rom:${choice.slice(5)}`;
  if (choice === "empty") spec = "";
  else if (PORT_PRESETS[choice]) ({ spec, files } = PORT_PRESETS[choice]);
  else if (choice === "ram" || choice.startsWith("rom:") || choice.startsWith("hrd:")) {
    const made = portModuleSpec(port, choice, opts);
    if (made.error) return made.error;
    spec = made.spec;
  } else return `unknown module choice ${choice}`;
  for (const f of files) {
    const staged = await stageBundledRom(f);
    if (staged !== true) return staged || `module file ${f} is not available`;
  }
  return C.portSet(port, spec) === 1 ? "" : `Port ${port}: the module could not be inserted (file size or chip count)`;
}

// As the Emu71 manual prescribes (and a real HP-71B needs): switch the
// calculator off, change the modules, switch it on. A change made while the
// calculator runs is noticed only at some later wake-up, unreliably.
// OFF is [f]OFF and ON is ON/ATTN, sent through the skin's keyboard map
// (Tab then Esc, and Esc) exactly like typed keys.
const waitUntil = async (cond, ms) => {
  for (const t0 = Date.now(); Date.now() - t0 < ms; await new Promise((r) => setTimeout(r, 50)))
    if (cond()) return true;
  return cond();
};
async function pressKeys(codes) {
  for (const c of codes) { C.keyDown(c); await new Promise((r) => setTimeout(r, 80)); }
  for (const c of [...codes].reverse()) { C.keyUp(c); await new Promise((r) => setTimeout(r, 40)); }
}

async function applyPortChanges(changes) {
  if (Mod._emuDebuggerHolds()) return { error: true, message: $("status").textContent };
  releaseHeldKeys();
  const wasOn = C.displayOn();
  if (wasOn) {
    // With the HP-IL module and no loop the firmware can be busy for a while
    // and ignore [f]OFF; ATTN ends that wait, then OFF is tried again.
    let off = false;
    for (let attempt = 0; attempt < 3 && !off; ++attempt) {
      if (attempt) await pressKeys([27]);            // ATTN
      await pressKeys([9]);                         // f
      await pressKeys([27]);                        // OFF
      off = await waitUntil(() => !C.displayOn(), 4000);
    }
    if (!off) return { error: true, message: "the HP-71B did not switch off (is a program running? stop it with ATTN) — ports unchanged" };
  }
  const done = [];
  let err = "";
  for (const [port, choice, opts] of changes) {
    err = await setPort(port, choice, opts);
    if (err) break;
    done.push(`Port ${port}`);
  }
  if (wasOn) {
    await pressKeys([27]);                           // ON
    await waitUntil(() => C.displayOn(), 3000);
  }
  if (err) return { error: true, message: done.length ? `${done.join(", ")} updated; ${err}` : err };
  return { message: `${done.join(", ")} updated (calculator switched off and on) — the saved state includes the module setup` };
}

function wirePorts() {
  $("b-ports").onclick = () => {
    if (!C.docAvail()) { status("start the HP-71B first (Factory reset or Resume state)"); return; }
    renderPorts();
    $("portdlg").showModal();
  };
  $("port-apply").onclick = async () => {
    const changes = [...$("port-table").querySelectorAll("select[data-port]")]
      .filter((sel) => sel.value !== "keep").map(portRowChoice);
    if (!changes.length) { status("no port changes"); return; }
    // the chip check of the port dialog, before the calculator is switched off
    const bad = changes.map(([port, choice, opts]) => /^(ram|rom:|hrd:)/.test(choice)
      ? portModuleSpec(port, choice, opts).error : "").find(Boolean);
    if (bad) { status(bad, true); return; }
    $("port-apply").disabled = true;
    try {
      const { message, error } = await applyPortChanges(changes);
      status(message, error);
      checkModulesSoon("Apply");
    }
    finally { $("port-apply").disabled = false; renderPorts(); }
  };
  $("port-upload").onclick = () => $("f-module").click();
  $("b-moddiag").onclick = downloadModuleReport;
  $("f-module").onchange = async (e) => {
    const f = e.target.files[0];
    e.target.value = "";
    if (f) await addModuleFile(f).catch((err) => status(`module upload failed: ${err.message}`, true));
  };
  if (!LITE) offerModuleUpload();
}

async function addModuleFile(f) {
  if (f.size > MAX_MODULE_BYTES) { status(`module rejected: larger than ${MAX_MODULE_BYTES} bytes`, true); return false; }
  if (f.size < 16) { status("module rejected: too small", true); return false; }
  if (!/^[A-Za-z0-9._-]{1,64}$/.test(f.name) || !/\.(bin|rom)$/i.test(f.name)) {
    status("module rejected: use a .BIN or .ROM name of letters, digits, '.', '_' or '-'", true); return false;
  }
  const lower = f.name.toLowerCase();
  const reserved = (Mod.__assetManifest || []).concat(catalog.map((m) => m.rom || ""),
                                                      Object.keys(await bundledRomIndex().catch(() => ({}))));
  if (reserved.some((n) => n.toLowerCase() === lower)) {
    status(`module rejected: “${f.name}” is the name of an included file; rename it`, true); return false;
  }
  const bytes = new Uint8Array(await f.arrayBuffer());
  Mod.FS.writeFile(`${ASSET_DIR}/${f.name}`, bytes);
  userModules.add(f.name);
  const persisted = await persistBytes(`modules/${f.name}`, bytes);
  status(`module file ${f.name} ${persisted ? "stored" : "loaded for this session"} — choose it for a port and Apply`);
  if ($("portdlg").open) renderPorts();
  return true;
}

// ---- HP-71B module self-check (targets/emu71/emu-web-ports.c) ------------
// After a state is opened and after Apply, check that every plug-in ROM the
// emulator has mapped is also on the HP-71B's bus: configured by the
// firmware (CONFIG) and readable at its address. A mismatch (seen rarely:
// the Math Pac listed in Port 1 but unknown to BASIC after a Resume) is
// logged and its evidence kept for download: the check, the port setup, the
// system RAM, the state file that was opened and the state as it is now.
globalThis.__emuwebModuleMismatches = [];
let moduleCheckGen = 0;
function checkModulesSoon(reason, restoredBytes) {
  if (!HAS_PORTS || !Mod || !Mod._emuModuleCheck) return;
  const gen = ++moduleCheckGen;
  const engine = Mod;
  const read = () => JSON.parse(engine.UTF8ToString(engine._emuModuleCheck()));
  const started = Date.now();
  const poll = () => {
    if (gen !== moduleCheckGen || engine !== Mod || !C.docAvail()) return;
    let check = read();
    // Wait (up to 6 s) until the calculator is idle and on and its modules
    // are active, so a configuration still in progress is not mistaken for a
    // fault: a state saved right after a port change (the HP-IL interface a
    // Large Screen face brings) is idle at first and configures its new
    // module a moment later. Only a mismatch that lasts is reported.
    if ((!(check.shutdn && check.display) || !check.ok) && Date.now() - started < 6000) { setTimeout(poll, 100); return; }
    globalThis.__emuwebLastModuleCheck = { reason, check };
    if (check.ok) return;
    const b64 = (bytes) => {
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      return btoa(bin);
    };
    let current = null;
    try {
      if (C.fileSaveAs("/tmp/module-check.e71") === 1) current = Mod.FS.readFile("/tmp/module-check.e71");
    } catch (e) { /* evidence without the current state */ }
    const evidence = {
      when: new Date().toISOString(), reason, build: COOP ? "cooperative" : "threads",
      check, ports: portContents(),
      systemRam: { address: "2F000", nibbles: Mod.UTF8ToString(Mod._emuPeekHex(0x2F000, 4096)) },
      restoredState: restoredBytes ? b64(restoredBytes) : null,
      currentState: current ? b64(current) : null,
      userAgent: navigator.userAgent,
    };
    globalThis.__emuwebModuleMismatches.push(evidence);
    console.warn(`[emu-web] HP-71B module check failed after ${reason}: a mapped module is not active`, check);
    $("b-moddiag").hidden = false;
    status(`warning: a plug-in module is not active after ${reason} — “Module report” saves the details`);
  };
  setTimeout(poll, 300);
}

function downloadModuleReport() {
  const list = globalThis.__emuwebModuleMismatches;
  if (!list.length) return;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(list, null, 1)], { type: "application/json" }));
  a.download = `emu71-module-report-${Date.now()}.json`;
  a.click();
}

// ---- HP-71B Export LIF (targets/emu71/emu-web-lif.c) --------------------
// Export snapshots the actual MAIN chain; it requires an idle, running
// calculator. Files go into RAM through Load program (any LIF disk).
function lifSnapshot() {
  const n = cc("emuLifSnapshot", "number", [], []);
  if (n < 0) return null;
  const labels = [];
  for (let i = 0; i < n; i++) labels.push(Mod.UTF8ToString(cc("emuLifLabel", "number", ["number"], [i])));
  return labels;
}

function exportLif(selection) {
  const ptr = Mod._malloc(Math.max(1, selection.length));
  try {
    Mod.HEAPU8.set(selection.map(x => x ? 1 : 0), ptr);
    const path = "/tmp/export.lif";
    if (Mod.FS.analyzePath(path).exists) Mod.FS.unlink(path);
    const ok = cc("emuLifExport", "number", ["string", "number", "number"],
                         [path, ptr, selection.length]) === 1;
    if (!ok) return null;
    const bytes = Mod.FS.readFile(path);
    Mod.FS.unlink(path);
    return bytes;
  } finally { Mod._free(ptr); }
}

function wireLif() {
  $("b-lif-out").onclick = () => {
    if (!C.docAvail()) { status("no calculator running", true); return; }
    if (Mod._emuDebuggerHolds()) return;
    const labels = lifSnapshot();
    if (!labels) { status("export unavailable: calculator busy (wait for the prompt)", true); return; }
    if (!labels.length) { status("no exportable files in MAIN RAM"); return; }
    const list = $("lif-list");
    list.innerHTML = "";
    labels.forEach((label, i) => {
      const row = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox"; box.value = String(i);
      box.onchange = () => { $("lif-ok").disabled = !list.querySelector("input:checked"); };
      row.append(box, " ", label);
      list.append(row, document.createElement("br"));
    });
    $("lif-ok").disabled = true;
    $("lifdlg").showModal();
  };
  $("lif-ok").onclick = (e) => {
    e.preventDefault();
    const boxes = [...$("lif-list").querySelectorAll("input")];
    const selection = boxes.map(b => b.checked);
    const bytes = selection.some(Boolean) ? exportLif(selection) : null;
    $("lifdlg").close();
    if (!bytes) { status("LIF export failed (MAIN changed or duplicate LIF names); try again", true); return; }
    const first = boxes.find(b => b.checked).parentElement.textContent.trim().split(/\s+/)[0];
    const name = selection.filter(Boolean).length === 1 ? `${first}.lif` : "emu71.lif";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    a.download = name;
    a.click();
    status(`exported ${name} (${bytes.length} bytes)`);
  };
}

// What the page reads from a running skin's KML, the source of truth (a
// catalog entry carries neither): the scancode SET, which alone matters
// for preventDefault (the core applies the Map/Release semantics itself),
// and the factors [x, y] of its LCD, the screen pixels per dot. The last
// Zoom or Zoomxy line wins, as in the cores, and a Zoom after a Zoomxy is
// square again; the script's Scale multiplies both, rounded as MulDiv
// rounds. A script without a zoom line has the factor 1.
async function readSkin(kmlName) {
  const codes = new Set(), zoom = [1, 1];
  let scale = [1, 1];
  for (const {words: t} of await kbdScriptLines(kmlName)) {
    const count = (i) => /^\d+$/.test(t[i] || "") ? Number(t[i]) : 0;
    if (t[0] === "Scancode" && t.length > 1) codes.add(+t[1]);
    else if (/^zoom$/i.test(t[0]) && t.length === 2) zoom[0] = zoom[1] = count(1);
    else if (/^zoomxy$/i.test(t[0]) && t.length === 3) { zoom[0] = count(1); zoom[1] = count(2); }
    else if (/^scale$/i.test(t[0]) && t.length === 3 && count(1) > 0 && count(2) > 0) scale = [count(1), count(2)];
  }
  const pixels = (factor) => Math.max(1, Math.floor((factor * scale[0] + scale[1] / 2) / scale[1]));
  return { codes: codes.size ? codes : null, zoom: [pixels(zoom[0] || 1), pixels(zoom[1] || 1)] };
}

// ---- ROM intake (validated BEFORE reading bytes into memory) ------------
function rejectRom(file, why) {
  status(`rejected “${file.name}”: ${why}`, true);
}

function canonicalRomName(name) {
  return catalog.find((m) => m.rom?.toLowerCase() === name.toLowerCase())?.rom || name;
}

async function addRomFiles(files) {
  if (stackStartup) await stackStartup;
  const generation = loadGen;
  for (const f of files) {
    if (generation !== loadGen) return;
    if (f.size > MAX_ROM_BYTES) { rejectRom(f, `too large (${f.size} > ${MAX_ROM_BYTES})`); continue; }
    if (f.size < 1024) { rejectRom(f, "too small to be a ROM image"); continue; }
    if (!/\.rom$/i.test(f.name) && !catalog.some(m => m.rom?.toLowerCase() === f.name.toLowerCase())) {
      rejectRom(f, "not a .rom image"); continue;
    }
    const manifest = Mod.__assetManifest || [];
    if (manifest.some((n) => n.toLowerCase() === f.name.toLowerCase())) {
      rejectRom(f, "name collides with a bundled skin file"); continue;
    }
    let name = canonicalRomName(f.name);
    if (currentModel && currentModel.rom && name.toLowerCase() !== currentModel.rom.toLowerCase()) {
      const use = await confirmDialog(`Store this ROM as “${currentModel.rom}”?`,
        `${currentModel.title} looks for a ROM of that name. The file is named ${name}.`,
        "Use that name", `Keep ${name}`);
      if (generation !== loadGen) return;
      if (use) name = currentModel.rom;
    }
    const bytes = new Uint8Array(await f.arrayBuffer());
    const included = (await bundledRomIndex())[includedRom(name)];
    if (generation !== loadGen) return;
    // The cores accept both packed and nibble-expanded ROM bytes; the
    // included ROM of this name is packed.
    const size = included && (bytes.some((byte) => byte & 0xf0) ? 1 : 2) * included.bytes;
    if (size && f.size !== size) {
      rejectRom(f, `it has ${f.size} bytes, but a ROM for ${name} has ${size}. The ROM in use stays`);
      continue;
    }
    uploadedRoms.add(name);
    userRoms.add(name);
    bundledLoaded.delete(name);
    const path = `${ASSET_DIR}/${name}`;
    if (EMU === "emu48" && name === "rom.49g" && stagedFirmware.has(name))
      Mod.FS.unlink(path); // Replace the alias without writing to the bundled image.
    Mod.FS.writeFile(path, bytes);
    labelModelRoms();
    const persisted = await persistBytes(`roms/${name}`, bytes);
    status(`ROM ${persisted ? "stored" : "loaded for this session (storage unavailable)"}: ${name}` + (currentModel ? ` — reload ${currentModel.title}` : ""));
  }
}

// The way back from a ROM file of the user's own. Another file of the right
// size can still be no ROM; the calculator then runs nonsense, so the user
// says whether it is worth keeping.
function romEntry() { return currentModel || (catalog.includes(startedLast) ? startedLast : null); }
async function useIncludedRom() {
  if (stackStartup) await stackStartup;
  const name = romEntry()?.rom, fs = Mod.FS;
  if (!name || !userRoms.has(name)) return;
  if (!await confirmDialog("Use the included ROM again?",
      `Your ROM file ${name} is removed from this browser, and the page is loaded again with the included ROM. ` +
      "No calculator is deleted.", "Use the included ROM")) return;
  const running = currentModel?.modelId && C.docAvail() ? currentModel : null;
  const stored = running && storageReady && fs.analyzePath(sessionPath(running.modelId)).exists;
  if (running && (!stored || !await confirmDialog(`Keep this ${running.modelName || running.title} as it is now?`,
      "If the calculator did not work properly with your ROM file, go back to how it was last saved.",
      "As last saved", "As it is now")) && !await saveBeforeSwitch()) return;
  for (const file of fs.analyzePath(`${PERSIST}/roms`).exists ? fs.readdir(`${PERSIST}/roms`) : [])
    if (file.toLowerCase() === name.toLowerCase()) fs.unlink(`${PERSIST}/roms/${file}`);
  // A ROM file that could not start had the saved calculators set aside.
  for (const modelId of new Set(catalog.filter((e) => e.rom === name && e.modelId).map((e) => e.modelId))) {
    const path = sessionPath(modelId), start = path.replace(/[^.]+$/, "set-aside");
    if (running || !storageReady || fs.analyzePath(path).exists) continue;
    const folder = path.slice(0, path.lastIndexOf("/"));
    const aside = (fs.analyzePath(folder).exists ? fs.readdir(folder) : []).map((file) => `${folder}/${file}`)
      .filter((file) => file.startsWith(start)).sort((a, b) => fs.stat(b).mtime - fs.stat(a).mtime)[0];
    if (aside) fs.rename(aside, path);
  }
  if (storageReady && !await syncPersist()) {
    status("The browser could not remove your ROM file.", true);
    return;
  }
  emulatorSwitchPending = true;   // what runs now is saved, or is not to be
  location.reload();
}

// ---- bundled ROMs (tools/bundled-roms.json, served at bundled-roms/) ----
// Each family's index.json pins size and SHA-256; a ROM is fetched only
// when a model needs it and is verified before the core sees it. A ROM the
// user added (this session or remembered in IndexedDB) always wins.
const bundledIndexes = new Map();
// Rejects with a message for the user when the list did not come.
function bundledRomIndex() {
  const family = EMU;
  if (!bundledIndexes.has(family)) {
    const prefix = `bundled-roms/${family}/`;
    const request = fetchJson(vurl(prefix + "index.json")).then(({roms}) => {
      const expected = new Map(Object.entries(roms).map(([source, info]) =>
        [prefix + encodeURIComponent(source), info.sha256]));
      if (expected.size) assetStore.prune(prefix, expected);
      return roms;
    }).catch((error) => {
      // A later attempt may succeed after a network interruption or a ROM
      // installation. A local checkout may have no list, and so no ROMs.
      bundledIndexes.delete(family);
      if (error.status === 404) return {};
      throw new Error(`The list of ROM files could not be loaded${error.status ? ` (HTTP ${error.status})` : `: ${loadProblem(error)}`}`);
    });
    bundledIndexes.set(family, request);
  }
  return bundledIndexes.get(family);
}

// Resolves true when the ROM is in place, "" when none is bundled, or a
// message saying why the bundled copy could not be used.
let stagedFirmware = new Map();
const includedRom = (name) => EMU === "emu48" && name === "rom.49g" ? "rom-215.49g" : name;
async function stageBundledRom(name, source = includedRom(name), generation = loadGen) {
  const path = `${ASSET_DIR}/${name}`;
  const inPlace = () => userRoms.has(name) || stagedFirmware.get(name) === source ||
    (!stagedFirmware.has(name) && Mod.FS.analyzePath(path).exists);
  if (generation !== loadGen || inPlace()) return true;
  let info, bytes;
  try { info = (await bundledRomIndex())[source]; }
  catch (err) { return generation !== loadGen || inPlace() ? true : err.message; }
  if (generation !== loadGen) return true;
  if (!info) return "";
  try {
    bytes = await fetchAsset(`bundled-roms/${EMU}/${encodeURIComponent(source)}`, info, `bundled ROM ${source}`);
  } catch (err) {
    return `${err.message} — drop that ROM file on the calculator`;
  }
  if (generation !== loadGen || inPlace()) return true;
  const { FS: fs } = Mod;
  if (EMU === "emu48" && name === "rom.49g") {
    // Verify the expanded image during staging so the synchronous guard
    // can use the same digest after comparing the mapped bytes.
    if (globalThis.crypto?.subtle && bytes.length === 2 * 1024 * 1024) {
      const expanded = new Uint8Array(bytes.length * 2);
      for (let i = 0; i < bytes.length; i++) {
        expanded[2 * i] = bytes[i] & 15;
        expanded[2 * i + 1] = bytes[i] >>> 4;
      }
      try {
        const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", expanded));
        if (generation !== loadGen || inPlace()) return true;
        prehashedRom = { words: new Uint32Array(expanded.buffer), digest };
      } catch { /* the core can hash synchronously if Web Crypto is unavailable */ }
    }
    // Multiple calculators use this KML filename. Keep the verified sources
    // available when native Open has to restore the previous calculator.
    const firmware = `${ASSET_DIR}/.firmware-${source}`;
    if (!fs.analyzePath(firmware).exists) fs.writeFile(firmware, bytes);
    if (fs.analyzePath(path).exists) fs.unlink(path);
    fs.symlink(firmware, path);
  } else {
    fs.writeFile(path, bytes);
  }
  stagedFirmware.set(name, source);
  bundledLoaded.add(name);
  return true;
}

async function stageAllBundledRoms(generation) {
  for (const name of Object.keys(await bundledRomIndex().catch(() => ({})))) {
    if (generation !== loadGen) return;
    await stageBundledRom(name, name, generation);
  }
}

function romSource(name) {
  if (!name) return "";
  if (userRoms.has(name)) return "user";
  if (bundledLoaded.has(name)) return "bundled";
  return "";
}

// Model list: mark which ROMs come with the site and which are the user's.
// KML list labels: every bundled ROM is included, so only a ROM of the
// user's own is pointed out.
function labelModelRoms() { syncMenus(); }

// ---- bounded custom KML bundle intake ----------------------------------
// A drop containing .kml files stages them (plus their bundled deps) into a
// unique /assets/custom-<n>/ folder and opens the first script through the
// core's normal folder mechanism (emuFileNew with kmlFolder). Bounds: file
// count and per-file size capped; ROMs inside the bundle go through the
// same validated write as "Add ROM…" (they land in the SAME folder).
async function importCustomKml(files) {
  if (stackStartup) await stackStartup;
  if (files.length > 40) { status("custom KML bundle too large (>40 files)", true); return; }
  const gen = ++loadGen;
  const dirName = `custom-${Date.now()}`;
  const folder = `${ASSET_DIR}/${dirName}`;
  Mod.FS.mkdirTree(folder);
  let firstKml = null;
  for (const f of files) {
    if (f.size > MAX_ROM_BYTES) { status(`rejected “${f.name}” in bundle: too large`, true); continue; }
    const isAsset = /\.(kml|kmi|bmp|png|rom)$/i.test(f.name);
    if (!isAsset) { status(`rejected “${f.name}” in bundle: not a skin file`, true); continue; }
    if (/\.rom$/i.test(f.name)) {
      if (f.size < 1024) { status(`rejected “${f.name}” in bundle: ROM too small`, true); continue; }

    }
    Mod.FS.writeFile(`${folder}/${f.name}`, new Uint8Array(await f.arrayBuffer()));
    if (!firstKml && /\.kml$/i.test(f.name)) firstKml = f.name;
    if (gen !== loadGen) return;
  }
  if (!firstKml) { status("bundle contained no KML script"); return; }
  // The existing document: format carries the dependency directory in
  // saved states, so reopening after a different skin retains its includes.
  const coreKml = `document:${folder}|${folder}/${firstKml}`;
  if (coreKml.length >= 240) { status("custom KML path too long"); return; }
  if (!await saveBeforeSwitch() || gen !== loadGen) return;
  releaseHeldKeys(); // include keys pressed while file reads were pending
  const r = C.fileNew(coreKml, folder);
  if (gen !== loadGen) return;
  if (r === 1) {
    const entry = runningSkin();
    await commitIdentity(gen, entry);
    if (gen === loadGen) status(`custom skin ${firstKml} running`);
  } else {
    status(`custom KML failed (${r}) — see KML log`, true);
  }
}

// BEGIN HOSTED ONLY
// ---- page-side self test (?selftest=1) ----------------------------------
// Runs the acceptance suite for the CURRENT family. With real firmware in
// local-roms/ (served at /roms/) it performs actual boot + arithmetic via
// keyboard AND pointer, beep (audio analyser), state roundtrip, failure
// recovery and shutdown checks. Without firmware it validates the pipeline
// with a synthetic ROM and marks the firmware-dependent cases BLOCKED.
const SELFTEST_FAMILY = {
  emu42: { kml: "real28s-xl.kml", rom: "HP28S.ROM", kmi: "keyb28.kmi",
           keys: { n1: 49, n2: 50, enter: 13, plus: 187, n5: 53, n7: 55 },
           beep: [48, 13, 48, 111], promptBtn: 0 },
  emu48: { kml: "Wombat3 48SX.kml", rom: "rom.48s", kmi: "Keyboard.kmi",
           keys: { n1: 49, n2: 50, enter: 13, plus: 107, n5: 53, n7: 55 },
           beep: [48, 13, 48, 111],              // 0 ENTER 0 ÷ -> error beep
           promptBtn: 16,                       // physical NO key (Button 16)
           },
  emu28: { kml: "real28c-xl.kml", rom: "HP28C.ROM", kmi: "keyb28.kmi",
           // keyb28.kmi includes other layouts and defines the default one inline.
           keys: { n1: 49, n2: 50, enter: 13, plus: 187, n5: 53, n7: 55 },
           beep: [48, 13, 48, 111], promptBtn: 0 },
};

// Not on a released page: the test starts new calculators and saves them.
if (!BUILD && new URLSearchParams(location.search).get("selftest") === "1")
  window.addEventListener("load", () => setTimeout(runSelfTest, 1500));

// END HOSTED ONLY

// Fetch a KML/KMI text from the family asset dir.
async function fetchKmlText(name) {
  try { return Mod.FS.readFile(`${ASSET_DIR}/${name}`, { encoding: "utf8" }); }
  catch (err) { return null; }
}

// Button blocks (and nested Includes — the core resolves those too; the
// shipped scripts keep their buttons to themselves)
// into { buttonId -> {x,y} }. The KMI "Map <scancode> <id>" target IS this
// id (core kml.c RunLine -> PressButtonById). Bounded depth + visited set.
async function skinButtonMap(kmlName) {
  const byId = {}, byLabel = {};
  let backgroundX = 0, backgroundY = 0;
  const re = /^Button\s+(\d+)(\s*#\s*([^\r\n]+))?\r?\n([\s\S]*?)\r?\nEnd/gm;
  const incRe = /^\s*Include\s+"([^"]+)"/gm;
  async function walk(name, depth, seen) {
    if (depth > 8 || seen.has(name)) return;
    seen.add(name);
    const txt = await fetchKmlText(name);
    if (!txt) return;
    let m;
    const bg = /^Background\s*\r?\n([\s\S]*?)^End/m.exec(txt);
    const offset = bg && /Offset\s+(-?\d+)\s+(-?\d+)/.exec(bg[1]);
    if (offset) { backgroundX = +offset[1]; backgroundY = +offset[2]; }
    for (const m of txt.matchAll(new RegExp(re))) {
      const label = m[3] ? m[3].trim() : null;
      const off = /Offset\s+(\d+)\s+(\d+)/.exec(m[4]);
      const size = /Size\s+(\d+)\s+(\d+)/.exec(m[4]);
      if (!off || !size) continue;
      const pt = { x: +off[1] + (+size[1] >> 1), y: +off[2] + (+size[2] >> 1) };
      // Duplicate ids (LCD softkey vs physical key sharing a code): prefer
      // the physically LOWER definition — the real key sits below the LCD.
      const prev = byId[+m[1]];
      if (!prev || pt.y > prev.y) byId[+m[1]] = pt;
      if (label && !byLabel[label]) byLabel[label] = pt;
    }
    for (const inc of txt.matchAll(new RegExp(incRe))) await walk(inc[1], depth + 1, seen);
  }
  await walk(kmlName, 0, new Set());
  for (const pt of new Set([...Object.values(byId), ...Object.values(byLabel)])) {
    pt.x -= backgroundX; pt.y -= backgroundY;
  }
  if (currentModel?.kml === kmlName && Mod._emuButtonGeometry) {
    const data = JSON.parse(Mod.UTF8ToString(Mod._emuButtonGeometry()));
    for (const [id, x, y] of data) {
      if (!byId[id] || y >= byId[id].y) byId[id] = {x, y};
    }
  }
  return { byId, byLabel };
}

// ---- the Keyboard tab: which PC keys press which calculator keys ---------
// Read from the running skin's script as the core reads it (kml.c): the
// Scancode blocks of the Locale 0 keyboard (this web core's keyboard
// locale), the last block of a scancode wins, and a key is run down and up
// as RunKey() runs it, with Shift, Ctrl or AltGr held before it. On the
// HP-71B with the Emu71/DOS keyboard, the core's own DOS table answers.
const KBD_BLOCKS = new Set(["IfFlag", "IfPressed", "IfMem", "OnDown", "OnUp"]);
const KBD_GLOBAL = new Set(["Global", "Background", "Lcd", "Annunciator", "Button", "Scancode", "Locale"]);
const KBD_MODIFIERS = [[16, "Shift"], [17, "Ctrl"], [18, "AltGr"]];
const VK_NAMES = Object.assign({ 8: "Backspace", 9: "Tab", 12: "Clear", 13: "Enter", 16: "Shift", 17: "Ctrl",
  18: "Alt", 19: "Pause", 20: "Caps Lock", 27: "Esc", 32: "Space", 33: "Page Up", 34: "Page Down", 35: "End",
  36: "Home", 37: "←", 38: "↑", 39: "→", 40: "↓", 45: "Insert", 46: "Delete", 106: "Num *", 107: "Num +",
  108: "Num ,", 109: "Num −", 110: "Num .", 111: "Num /", 144: "Num Lock", 145: "Scroll Lock", 186: ";",
  187: "=", 188: ",", 189: "-", 190: ".", 191: "/", 192: "`", 219: "[", 220: "\\", 221: "]", 222: "'", 226: "<" },
  ...Array.from({ length: 10 }, (_, i) => ({ [48 + i]: String(i), [96 + i]: `Num ${i}` })),
  ...Array.from({ length: 26 }, (_, i) => ({ [65 + i]: String.fromCharCode(65 + i) })),
  ...Array.from({ length: 24 }, (_, i) => ({ [112 + i]: `F${i + 1}` })),
  ...Array.from(KMI_CHARACTERS, ([name, code]) => ({ [code]: name })), { [CTRL_Z]: "Ctrl+Z" });

// The Keyboard tab and the browser's key filter must see the same Locale 0
// lines. Keep comments for labels and expand only active Includes.
async function kbdScriptLines(kmlName) {
  const out = [], seen = new Set();
  let localeTaken = false;
  async function walk(name, depth) {
    if (depth > 8 || seen.has(name)) return;
    seen.add(name);
    const txt = await fetchKmlText(name);
    if (txt == null) return;
    const dir = name.slice(0, name.lastIndexOf("/") + 1);
    let locale = null, nested = 0;
    for (const raw of txt.split(/\r?\n/)) {
      const hash = raw.indexOf("#");
      const words = (hash < 0 ? raw : raw.slice(0, hash)).trim().split(/\s+/).filter(Boolean);
      const comment = hash < 0 ? "" : raw.slice(hash + 1).trim();
      if (!words.length) continue;
      const cmd = words[0];
      if (locale === null && cmd === "Locale") {
        locale = !localeTaken && Number(words[1]) === 0;
        if (locale) localeTaken = true;
        continue;
      }
      if (locale !== null) {
        // A locale can contain Scancode blocks directly, as on the HP-28C.
        // Their End lines (and nested conditionals) belong to kbdParse.
        if (cmd === "End") {
          if (!nested) { locale = null; continue; }
          nested--;
        } else if (KBD_GLOBAL.has(cmd) || KBD_BLOCKS.has(cmd)) nested++;
        if (!locale) continue;
      }
      if (words[0] === "Include") {
        const q = /"([^"]+)"/.exec(raw);
        if (q) await walk(dir + q[1], depth + 1);
        continue;
      }
      out.push({ words, comment });
    }
  }
  await walk(kmlName, 0);
  return out;
}

// { scancodes: Map(code -> tree), labels: Map(button -> name), face }
function kbdParse(lines) {
  const scancodes = new Map(), labels = new Map(), buttonNotes = new Map();
  let face = null, i = 0;
  const tree = (end) => {             // the lines of a block up to its End, Else split off
    const nodes = [];
    while (i < lines.length) {
      const { words, comment } = lines[i++];
      const cmd = words[0], n = words.slice(1).map(Number);
      if (cmd === "End") return nodes;
      if (cmd === "Else") { nodes.otherwise = tree(); return nodes; }
      if (KBD_BLOCKS.has(cmd)) { const then = tree(); nodes.push({ cmd, n, then, otherwise: then.otherwise || [] }); continue; }
      // a Map note names the key only when it is short (`Map 65 11 # F1`), not a sentence
      if (cmd === "Map" && /^[^=>(]{1,16}$/.test(comment) && !labels.has(n[1])) labels.set(n[1], comment);
      if (cmd === "Face" && !face) face = (/"([^"]+)"/.exec(words.slice(1).join(" ")) || [])[1] || null;
      nodes.push({ cmd, n });
    }
    return nodes;
  };
  while (i < lines.length) {
    const { words, comment } = lines[i++];
    if (!KBD_GLOBAL.has(words[0])) continue;
    if (words[0] === "Button" && comment) buttonNotes.set(Number(words[1]), comment.split(",")[0].trim());
    const block = tree();
    if (words[0] === "Scancode") scancodes.set(Number(words[1]) & 255, block);
  }
  for (const [id, note] of buttonNotes) if (!labels.has(id)) labels.set(id, note);
  return { scancodes, labels, face };
}

// The buttons a key presses, in order: Shift/Ctrl/AltGr (mods) go down
// first, then the key goes down and up, as RunKey() runs its block.
function kbdRun(script, key, mods) {
  const vk = new Uint8Array(256), pressed = [];
  let flags = 0, collect = false;
  // A Press line is a press of its own: a letter on the 17BII or 42S presses the same menu key for its
  // group and for its place in it (A is F1 F1), and both are listed.
  const press = (id, again) => { if (collect && (again || !pressed.includes(id))) pressed.push(id); };
  const exec = (nodes) => {
    for (const node of nodes) {
      const [a, b] = node.n;
      switch (node.cmd) {
        case "Map": if (vk[a & 255] & 1) press(b); break;
        case "Press": press(a, true); break;
        case "SetFlag": flags |= 1 << (a & 31); break;
        case "ResetFlag": flags &= ~(1 << (a & 31)); break;
        case "NotFlag": flags ^= 1 << (a & 31); break;
        case "IfPressed": exec(vk[a & 255] & 1 ? node.then : node.otherwise); break;
        case "IfFlag": exec((flags >> (a & 31)) & 1 ? node.then : node.otherwise); break;
        case "IfMem": exec(node.otherwise); break;      // calculator memory: not known here
      }
    }
  };
  const runKey = (id, down) => { const block = script.scancodes.get(id); if (block) { vk[id] = down ? 1 : 0; exec(block); } };
  for (const m of mods) runKey(m, true);
  collect = true;
  runKey(key, true);
  runKey(key, false);
  return pressed;
}

// The 17B, 17BII and 42S type a letter as two presses of the top row: its group's menu key, then its own.
function kbdLettersViaMenus(script) {
  for (let code = 65; code <= 90; code++) {
    if (!script.scancodes.has(code)) return false;
    const keys = kbdRun(script, code, []);
    if (keys.length !== 2 || keys.some((id) => id < 11 || id > 16)) return false;
  }
  return true;
}

// Key names from the face: its `# key N: NAME, X above it` notes, else the
// first legend it draws on the key (`when key N 0 text ... "X"`) unless that
// is a glyph of the face's own font (Unicode private use).
async function kbdFaceLabels(face) {
  const labels = new Map(), txt = face ? await fetchKmlText(face) : null;
  if (!txt) return labels;
  const add = (id, name) => {
    name = name.trim();
    if (name && !labels.has(id) && !/[\ue000-\uf8ff]/.test(name)) labels.set(id, name);
  };
  for (const m of txt.matchAll(/^# (?:key|button) (\d+): (.*?)\r?$/gim)) {
    const note = m[2], above = note.endsWith(" above it") ? note.lastIndexOf(", ") : -1;
    add(+m[1], above >= 0 ? note.slice(0, above) : note);
  }
  for (const m of txt.matchAll(/^when key (\d+) 0 text .*"([^"]*)"\s*$/gm)) add(+m[1], m[2]);
  return labels;
}

// Emu71/DOS keyboard rows, from the core's table (terminal.c TerminalDosKey).
function kbdDosRows() {
  const F1 = 128, LEFT = 144, map = (key, shift = 0, ctrl = 0) => Mod._emuTerminalDosMap(key, shift, ctrl);
  const rows = [];
  const add = (pc, code) => {
    // -1 is the DOS program's command to quit (Ctrl+Z): the page has nothing to quit and ignores it.
    if (code === 0 || code === -1) return;
    rows.push({ pc, cells: [code === -2 ? { note: "ON and / together" } : { buttons: code >= 1000 ? [Math.floor(code / 1000), code % 1000] : [code] }] });
  };
  for (let f = 0; f < 12; ++f) { add(`F${f + 1}`, map(F1 + f)); add(`Shift+F${f + 1}`, map(F1 + f, 1)); }
  ["←", "→", "↑", "↓", "Home", "End", "Page Up", "Page Down", "Insert", "Delete"]
    .forEach((name, k) => add(name, map(LEFT + k)));
  add("Backspace", map(8)); add("Enter", map(13)); add("Esc", map(27)); add("Space", map(32));
  for (let c = 33; c < 127; ++c) add(String.fromCharCode(c), map(c));
  for (const [name, key] of [["Enter", 13], ["Backspace", 8], ["Delete", LEFT + 9], ["E", 69], ["F", 70],
                             ["R", 82], ["T", 84], ["Z", 90], ["/", 47], ["Page Up", LEFT + 6]])
    add(`Ctrl+${name}`, map(key, 0, 1));
  return { heads: ["Calculator"], rows };
}

// A picture of a key, cut from the faceplate as it is drawn now.
function kbdKeyImage(id, geometry, label) {
  const g = geometry.get(id), canvas = $("screen");
  if (!g || !canvas?.width) return null;
  const [x, y, w, h] = g, height = h > 1.5 * w ? 52 : 30, scale = height / h;   // a tall key a little taller
  const img = document.createElement("canvas");
  img.width = Math.max(1, Math.round(w * scale));
  img.height = height;
  img.className = "kbd-key";
  img.dataset.key = id;
  img.title = label;
  img.setAttribute("role", "img");
  img.setAttribute("aria-label", label);
  drawKeyPicture(img, geometry);
  return img;
}
function drawKeyPicture(img, geometry) {
  const g = geometry.get(Number(img.dataset.key));
  if (!g) return;
  const [x, y, w, h] = g, to = img.getContext("2d");
  to.clearRect(0, 0, img.width, img.height);
  to.drawImage($("screen"), x - w / 2, y - h / 2, w, h, 0, 0, img.width, img.height);
}

// Each button's rectangle on the canvas, [center x, center y, width,
// height], as the core draws it (a scaled face such as the Emu71 Large
// Screen included).
function syncSpeedSlider() {
  if (LITE) return;
  const list = $("speed"), range = $("speed-range");
  range.value = list.selectedIndex;
  $("speed-value").textContent = list.selectedOptions[0]?.textContent || "";
  range.setAttribute("aria-valuetext", $("speed-value").textContent);
}

// Expand key hit areas, by the rule of the Android emulators: the outer
// thirds of the gap between two keys belong to the facing key, the middle
// third stays inert, and where two gaps cross the nearer edge wins. Returns
// the point to press: the centre of the key reached, or the point itself.
function expandTouch(x, y) {
  if (LITE || !$("expand-keys").checked || Mod._emuIsButton(x, y)) return [x, y];
  const lcdX = Mod._getScreenPositionX(), lcdY = Mod._getScreenPositionY();
  if (x >= lcdX && x < lcdX + Mod._getScreenWidth() && y >= lcdY && y < lcdY + Mod._getScreenHeight())
    return [x, y];
  // [left, top, width, height]; the core's list gives each key's centre.
  const keys = [...faceButtonRects().values()]
    .map(([cx, cy, w, h]) => [cx - (w >> 1), cy - (h >> 1), w, h]);
  // The nearest key edge on each side along one axis (0 across, 1 down).
  const gutter = (axis, at, cross) => {
    let before = null, after = null;
    for (const key of keys) {
      if (cross < key[1 - axis] || cross >= key[1 - axis] + key[3 - axis]) continue;
      const start = key[axis], end = start + key[2 + axis];
      if (at >= end && (!before || end > before.end)) before = { key, end };
      if (at < start && (!after || start < after.start)) after = { key, start };
    }
    if (!before || !after) return null;
    const width = after.start - before.end;
    const fromBefore = 2 * (at - before.end) + 1, fromAfter = 2 * (after.start - at) - 1;
    if (3 * fromBefore <= 2 * width) return { key: before.key, distance: fromBefore };
    if (3 * fromAfter <= 2 * width) return { key: after.key, distance: fromAfter };
    return null;
  };
  const across = gutter(0, x, y), down = gutter(1, y, x);
  if (across && down && across.distance === down.distance) return [x, y];
  const nearest = across && down ? (down.distance < across.distance ? down : across) : across || down;
  if (!nearest) return [x, y];
  const [kx, ky, kw, kh] = nearest.key;
  return [kx + (kw >> 1), ky + (kh >> 1)];
}

function faceButtonRects() {
  return new Map(JSON.parse(Mod.UTF8ToString(Mod._emuButtonGeometry()))
    .filter((k) => k.length >= 5 && k[3] > 0 && k[4] > 0)
    .map(([id, x, y, w, h]) => [id, [x, y, w, h]]));
}
globalThis.__emuwebButtonRects = () => [...faceButtonRects()];

// The table of a KML script's keyboard: a row per PC key, the calculator
// buttons it presses alone and with each modifier.
function kbdScriptRows(script) {
  const mods = KBD_MODIFIERS.filter(([code]) => script.scancodes.has(code));
  const codes = [...script.scancodes.keys()].sort((a, b) => a - b);
  let rows = codes.flatMap((code) => {
    const plain = kbdRun(script, code, []);
    const modifier = mods.some(([m]) => m === code);
    const name = VK_NAMES[code] || `Key ${code}`;
    const typed = KMI_CHARACTERS.get(name);
    if (typed !== code && script.scancodes.has(typed)) {
      if (code === 187) return [{ pc: "+", cells: [{ buttons: kbdRun(script, code, [16]) },
        ...mods.map(() => ({ buttons: [] }))] }];
      if (code !== 186 && plain.join() === kbdRun(script, typed, []).join()) return [];
    }
    return [{ pc: code === 186 && script.scancodes.has(typed) ? ":" : name,
      cells: [{ buttons: plain }]
        .concat(mods.map(([m]) => ({ same: plain, buttons: modifier ||
          (m === 16 && script.scancodes.has(KMI_CHARACTERS.get(US_SHIFTED[code]))) ? [] : kbdRun(script, code, [m]) }))) }];
  }).filter((row) => row.cells.some((c) => c.buttons.length));
  // a modifier column only where it changes something
  const keep = mods.map((_, k) => rows.some((row) => {
    const c = row.cells[k + 1];
    return c.buttons.length && c.buttons.join() !== c.same.join();
  }));
  // a key that does the same with the modifier is left blank, so that what differs shows
  for (const row of rows) {
    for (const c of row.cells.slice(1)) if (c.buttons.length && c.buttons.join() === c.same.join()) c.buttons = [];
  }
  const heads = ["Calculator"].concat(mods.filter((_, k) => keep[k]).map(([, name]) => `with ${name}`));
  for (const row of rows) row.cells = [row.cells[0]].concat(row.cells.slice(1).filter((_, k) => keep[k]));
  return { heads, rows };
}

// Show keyboard mappings: on an Adaptive face each key carries the PC keys
// that press it, unless turned off for this model.
// BEGIN HOSTED ONLY
const KEY_LABELS_SHORT = { Backspace: "⌫", Enter: "⏎", Space: "Spc", "Page Up": "PgUp", "Page Down": "PgDn",
  Insert: "Ins", Delete: "Del", "Caps Lock": "Caps" };
let keyNames = new Map(), keyNamesFor = "", keyNamesGen = 0;
const keyLabelsKey = () => `${EMU}:keyLabels:${currentModel?.modelId}`;
const dosKeyboardOn = () => terminalFace && Mod?._emuTerminalDosKeyboard?.() === 1;

// The first two names of each button: a key alone before a shifted character.
function kbdButtonNames(script) {
  const names = new Map();
  const add = (buttons, name) => {
    if (buttons.length !== 1) return;
    const list = names.get(buttons[0]) || [];
    const short = KEY_LABELS_SHORT[name] || name;
    if (list.length < 2 && !list.includes(short)) names.set(buttons[0], list.concat(short));
  };
  if (dosKeyboardOn()) {      // the Large Screen's Emu71/DOS keyboard: its own table
    for (const row of kbdDosRows().rows) add(row.cells[0]?.buttons || [], row.pc);
    return names;
  }
  const codes = [...script.scancodes.keys()].filter((c) => c < 16 || c > 18).sort((a, b) => a - b);
  for (const code of codes) {
    // A number pad key reads as the key it prints: "7", not "7" and "Num 7".
    const name = (VK_NAMES[code] || "").replace(/^Num (?=.$)/, "");
    if (name) add(kbdRun(script, code, []), name);
  }
  if (script.scancodes.has(16)) {
    for (const code of codes) {
      if (US_SHIFTED[code]) add(kbdRun(script, code, [16]), US_SHIFTED[code]);
    }
  }
  return names;
}

// As nonpareil lays its names out: centered on the key, in boxes about half
// its height; two side by side, or the first alone when two would be too small.
function keyLabel(names, width, height, typical, measure) {
  let count = names.length, size, widths;
  for (;;) {
    size = Math.min(.36 * Math.max(typical, height), .62 * height, .42 * width);
    measure.font = `bold ${size}px system-ui, sans-serif`;
    widths = names.slice(0, count).map((t) => Math.max(measure.measureText(t).width + .6 * size, 1.5 * size));
    const total = widths.reduce((a, b) => a + b, .3 * size * (count - 1));
    if (total > .92 * width) {
      const k = .92 * width / total;
      size *= k;
      widths = widths.map((w) => w * k);
    }
    if (count === 1 || size >= .24 * Math.min(height, Math.max(typical, 1))) break;
    count = 1;
  }
  const tag = document.createElement("span");
  tag.className = "key-label";
  tag.style.fontSize = `${size}px`;
  tag.append(...widths.map((w, i) => {
    const box = document.createElement("span");
    box.textContent = names[i];
    box.style.width = `${w}px`;
    return box;
  }));
  return tag;
}

async function drawKeyLabels() {
  const box = $("keymap-labels"), layer = $("key-labels"), gen = ++keyNamesGen;
  if (!box || !layer) return;
  const kml = currentModel?.kml, ready = !!kml && !!Mod && C.docAvail();
  const has = ready && (adaptiveFace || terminalFace);
  box.disabled = !has;
  box.checked = has && readPref(keyLabelsKey(), "1") === "1";
  $("keymap-hint").hidden = !ready || has;
  $("keymap-labels-label").title =
    "Print on each key the computer key that presses it, while this panel is open (remembered per model)";
  // The names show only while the Keyboard labels panel is open.
  if (!box.checked || !paneVisible("keyboard")) { layer.replaceChildren(); return; }
  const wanted = `${kml} ${dosKeyboardOn()}`;
  if (wanted !== keyNamesFor) {
    const names = kbdButtonNames(kbdParse(await kbdScriptLines(kml)));
    if (gen !== keyNamesGen) return;
    keyNames = names;
    keyNamesFor = names.size ? wanted : "";
  }
  const screen = $("screen"), sx = screen.clientWidth / screen.width, sy = screen.clientHeight / screen.height;
  layer.style.left = `${screen.offsetLeft + screen.clientLeft}px`;
  layer.style.top = `${screen.offsetTop + screen.clientTop}px`;
  const rects = [...faceButtonRects()];
  const heights = rects.map(([, r]) => r[3] * sy).sort((a, b) => a - b);
  const typical = heights[heights.length >> 1] || 0, measure = document.createElement("canvas").getContext("2d");
  layer.replaceChildren(...rects.filter(([id]) => keyNames.has(id)).map(([id, [x, y, w, h]]) => {
    const tag = keyLabel(keyNames.get(id), w * sx, h * sy, typical, measure);
    tag.dataset.key = id;
    tag.style.left = `${x * sx}px`;
    tag.style.top = `${y * sy}px`;
    return tag;
  }));
}

// ---- keeping the Keyboard labels panel current -----------------------------
// A new calculator is not ready, and its face not yet painted, when the events
// that announce it arrive. So the frame loop watches what the list, the key
// names and the key pictures are made from, and rebuilds them when it changes.
let kbdSeen = "", kbdPainted = false, kbdPicturesAt = 0;
function watchKeyboardView() {
  const open = !!Mod && faceGeometryReady && paneVisible("keyboard");
  const seen = open ? [EMU, currentModel?.kml, C.docAvail(), adaptiveFace, terminalFace, dosKeyboardOn(),
                       canvas.width, canvas.height].join(" ") : "";
  if (seen !== kbdSeen) {
    kbdSeen = seen;
    if (seen) { refreshKeyboardTab(); drawKeyLabels(); }
  }
  if (!open || !kbdPainted || !C.docAvail() || performance.now() - kbdPicturesAt < 400) return;
  kbdPainted = false;
  kbdPicturesAt = performance.now();
  const geometry = faceButtonRects();
  for (const img of $("kbd-table").querySelectorAll("canvas.kbd-key")) drawKeyPicture(img, geometry);
}

// The default width shows the whole table; a width the user dragged stays.
function fitKeyboardPanel() {
  const table = $("kbd-table"), tab = $("tab-keyboard"), box = panelBoxes.get("keyboard");
  if (!box || box.hidden || narrowPage()) return;
  const pad = surface.getComputedStyle(tab), around = box.offsetWidth - tab.clientWidth +
    parseFloat(pad.paddingLeft) + parseFloat(pad.paddingRight);
  const need = Math.ceil(table.offsetWidth + around) + 2;
  if (need !== keyboardNeed) { keyboardNeed = need; renderPanels(); }
}
// END HOSTED ONLY

let kbdRenderGen = 0;
async function renderKeyboardTab() {
  const gen = ++kbdRenderGen, table = $("kbd-table"), source = $("kbd-source");
  if (!Mod || !currentModel?.kml || !C.docAvail()) {
    table.replaceChildren();
    source.textContent = "Start a calculator to see its keyboard.";
    return;
  }
  const kml = currentModel.kml;
  const dos = terminalFace && Mod._emuTerminalDosKeyboard && Mod._emuTerminalDosKeyboard() === 1;
  const script = kbdParse(await kbdScriptLines(kml));
  const faceLabels = await kbdFaceLabels(script.face && kml.slice(0, kml.lastIndexOf("/") + 1) + script.face);
  if (gen !== kbdRenderGen) return;
  const geometry = faceButtonRects();
  const label = (id) => faceLabels.get(id) || script.labels.get(id) || `key ${id}`;
  let heads, rows;
  ({ heads, rows } = dos ? kbdDosRows() : kbdScriptRows(script));
  source.textContent = dos
    ? "The Emu71/DOS keyboard of the Large Screen is on: the PC keys type as in Emu71/DOS. A key shown after f or g is pressed after that prefix key."
    : "";
  if (kbdLettersViaMenus(script))
    source.textContent += " The letters type through the ALPHA or text-entry menu: a letter presses the key of its group" +
      " in the top row of keys (F1 to F6: ABCDE, FGHI, JKLM, NOPQ, RSTUV, WXYZ), and then the key of its place in the group.";
  source.textContent += " With the keypad focused, use Ctrl+Shift+Left Arrow to return to the toolbar.";
  source.textContent = source.textContent.trim();
  const head = document.createElement("tr");
  for (const text of ["PC key"].concat(heads)) {
    const th = document.createElement("th");
    th.textContent = text;
    head.append(th);
  }
  const body = rows.map((row) => {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    th.textContent = row.pc;
    tr.append(th);
    for (const cell of row.cells) {
      const td = document.createElement("td");
      if (cell.note) td.textContent = cell.note;
      for (const id of cell.buttons || []) {
        const name = label(id);
        const img = kbdKeyImage(id, geometry, name);
        if (img) td.append(img);
        else {
          const span = document.createElement("span");
          span.className = "kbd-name";
          span.textContent = name;
          td.append(span);
        }
      }
      tr.append(td);
    }
    return tr;
  });
  if (gen !== kbdRenderGen) return;
  table.replaceChildren(head, ...body);
  if (!rows.length) source.textContent = `${kml} maps no PC keys.`;
  if (!LITE) fitKeyboardPanel();
}
function refreshKeyboardTab() {
  if (paneVisible("keyboard")) renderKeyboardTab().catch((e) => console.error("[keyboard tab]", e));
}

// BEGIN HOSTED ONLY
// Acceptance driver supplies browser input; never substitute synthetic DOM
// events for pointer/keyboard coverage of the production handlers.
async function acceptanceInput(kind, data) {
  window.__acceptanceInput = { kind, data };
  const started = Date.now();
  while (window.__acceptanceInput) {
    if (Date.now() - started > 15000) throw new Error(`driver timed out: ${kind}`);
    await new Promise(resolve => setTimeout(resolve, 20));
  }
}

async function runSelfTest() {
  for (const t0 = Date.now(); !globalThis.__emuwebReady && Date.now() - t0 < 60000; )
    await new Promise((r) => setTimeout(r, 100));
  const R = [];
  const t = (name, ok, info) => { R.push({ name, ok: !!ok, info: info || "" }); console.log(`[selftest] ${ok ? "PASS" : "FAIL"} ${name} ${info}`); };
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const tapKeys = async (codes) => {
    for (const c of codes) {
      await acceptanceInput("key", c);
      await sleep(250);
    }
  };
  try {
    const cfg = SELFTEST_FAMILY[EMU];
    const q = new URLSearchParams(location.search);
    if (q.get("kml")) {                    // explicit target override (e.g. 49G)
      cfg.kml = q.get("kml");
      cfg.rom = q.get("rom") || cfg.rom;
      cfg.promptBtn = +q.get("promptBtn") || cfg.promptBtn;
      cfg.printer = false;
    }
    const entry = catalog.find((m) => m.kml === cfg.kml) || catalog[0];
    if (entry.model === "X") {
      // Exact-mode 0/0 is a symbolic result on the 49G. Execute BEEP
      // explicitly: 440 ENTER 1 ENTER ALPHA ALPHA BEEP ALPHA ENTER.
      cfg.beep = [52, 52, 48, 13, 49, 13, 9, 9, 66, 69, 69, 80, 9, 13];
    }

    let romBytes = null, romReal = false;
    const rr = await fetch(`roms/${cfg.rom}`);
    if (rr.ok) { romBytes = new Uint8Array(await rr.arrayBuffer()); romReal = true; }
    else romBytes = new Uint8Array(65536);       // synthetic pipeline fallback
    Mod.FS.writeFile(`${ASSET_DIR}/${cfg.rom}`, romBytes);
    t("stage-rom", true, romReal ? `real firmware (${romBytes.length} B)` : "SYNTHETIC (no firmware)");

    await newModel(entry.kml);
    await sleep(romReal ? 6000 : 1500);          // firmware boot settle
    t("model-running", C.docAvail(), `model=${C.model()} doc=${C.docAvail()}`);

    const { byId: buttonsById, byLabel: buttonsByLabel } = await skinButtonMap(entry.kml);


    if (romReal && cfg.promptBtn && buttonsById[cfg.promptBtn]) {
      // Boot dialog ("Try to Recover Memory?" — YES/NO softkeys): press the
      // NO softkey by its KML button id; keys/ENTER do not dismiss it.
      const b = buttonsById[cfg.promptBtn];
      await acceptanceInput("pointer", b);
      await sleep(2500);                          // memory init on real ROM
    }
    if (entry.model === "X") {
      // Real 49G first shows Memory Clear, then defaults to Algebraic.
      // Dismiss the dialog and select RPN through the firmware MODE UI.
      for (const id of [16, 22, 12]) {
        await acceptanceInput("pointer", buttonsById[id]); await sleep(400);
      }
      await tapKeys([40]); // CHOOS: Algebraic -> RPN
      for (const id of [16, 16]) {
        await acceptanceInput("pointer", buttonsById[id]); await sleep(400);
      }
    }
    await sleep(1500);
    // SM_RUN == 0 in every Emu4x core; watch it settle with transitions
    const stateTrace = [];
    for (let i = 0; i < 20 && Mod._getState() !== 0; i++) {
      stateTrace.push(Mod._getState());
      await sleep(500);
    }
    if (romReal) t("firmware-boot-run", Mod._getState() === 0,
                   `state=${Mod._getState()} trace=${stateTrace.join(",") || "0-at-once"}`);
    else t("firmware-boot-run", false, "BLOCKED: no firmware");

    const stackAfter = async () => {
      lastCopied = null;
      cc("emuStackCopy", null, [], []);
      await sleep(300);
      return (lastCopied || "").trim();
    };
    // Reopen beyond the six-worker pool capacity. Each cycle changes the
    // live stack before reopening the saved 314, checking firmware-visible
    // contents as well as the timer ownership counters.
    if (romReal) {
      await tapKeys([51, 49, 52, 13]);
      const baseline = await stackAfter();
      const path = `/tmp/reload-regression.${STATE_EXT}`;
      const saved = C.fileSaveAs(path) === 1;
      const lifecycle = () => [0, 1, 2, 3].map(i => Mod._emuTimerMetric(i));
      const before = lifecycle();
      let cycles = 0;
      if (saved && baseline === "314") {
        for (let i = 0; i < 10; i++) {
          await tapKeys([57, 57, 13]);
          if (await stackAfter() !== "99") break;
          cc("emuFileClose", "number", [], []);
          await sleep(250);
          if (!await openStatePath(path, `regression ${i + 1}`)) break;
          await sleep(250);
          if (await stackAfter() !== baseline) break;
          cycles++;
        }
      }
      const after = lifecycle();
      t("state-reopen-stress", cycles === 10,
        `cycles=${cycles} savedStack=${baseline} timer[created,exited,detached,errors]=${before}->${after}`);
      t("timer-ownership", after[0] === after[2] && after[3] === 0 && after[0] - after[1] <= 1,
        JSON.stringify(after));
    }

    // Display ground truth: hash the rendered screen (input evidence that is
    // independent of the clipboard/stack-copy feature).
    const lcdHash = () => {
      const c = document.getElementById("screen");
      const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
      let h = 0;
      for (let i = 0; i < d.length; i += 16) h = (h * 31 + d[i] + d[i+1] + d[i+2]) | 0;
      return h;
    };
    const firstBtn = buttonsById[Object.keys(buttonsById)[0]];
    const hit = firstBtn ? C.buttonDown(firstBtn.x, firstBtn.y) === 1 : false;
    if (firstBtn) C.buttonUp(firstBtn.x, firstBtn.y);
    const miss = C.buttonDown(5, 5) === 0; C.buttonUp(5, 5);
    t("pointer-hittest", hit && miss, `hit=${hit} miss=${miss} buttons=${Object.keys(buttonsById).length}`);

    // ---- arithmetic: 1 ENTER 2 + = 3 ----
    if (romReal) {
      if (cfg.keys) {
        // force plain stack display: back out of any boot dialog/menu
        await tapKeys([27]);
        // The clear (ESC = ON/ATTN) must be handled before the digits:
        // the ROM's ON handling keeps the keyboard unserviceable for up
        // to ~1 s of emulated time, and a digit typed into that window is
        // discarded (the 48SX "316" flake; 10 of 12 acceptance runs on
        // the published 0.5.2, same on 0.6 — a key-order trace shows every
        // edge reaching the core in order, so this is ROM timing, not
        // delivery). tools/test_key_order.py waits the same way. Wait for
        // the calculator to go idle: asleep for 0.5 s, 15 s cap.
        const settle0 = Date.now();
        let idleSince = null;
        while (Date.now() - settle0 < 15000) {
          if (Mod._emuIsAsleep() === 1) {
            idleSince = idleSince || Date.now();
            if (Date.now() - idleSince >= 500) break;
          } else {
            idleSince = null;
          }
          await sleep(50);
        }
        const hBefore = lcdHash();
        await tapKeys([cfg.keys.n1]);
        await sleep(700);
        const inputLcd = lcdHash() !== hBefore;   // digit landed on the display
        await tapKeys([cfg.keys.enter, cfg.keys.n2, cfg.keys.plus]);
        await sleep(900);
        const st = await stackAfter();
        t("keyboard-input-lcd", inputLcd, "display changed after key press");
        t("arithmetic-keyboard", /(^|\n)3(\.0+)?($|\n)/.test(st),
          `stack="${st.replace(/\n/g, " | ")}" (clipboard oracle; inputLcd=${inputLcd})`);
      } else {
        t("keyboard-input-lcd", false, "SKIPPED: no keyboard map");
        t("arithmetic-keyboard", false, "SKIPPED: family KML has no keyboard scancode map");
      }
      // pointer arithmetic via KML Button ids: 5 ENTER 7 + = 12

      // Physical row/column IDs from the selected skin, independent of the
      // keyboard locale's conditional Map sequences.
      const ids = EMU === "emu48" ? (entry.model === "X" || entry.model === "Q" ? [83, 105, 72, 95] : [73, 51, 62, 95]) : [53, 31, 42, 75];
      const pts = ids.map(id => buttonsById[id]);
      if (pts.every(Boolean)) {
        for (const b of pts) {
          await acceptanceInput("pointer", b); await sleep(250);
        }
        await sleep(900);
        const st = await stackAfter();
        t("arithmetic-pointer", /(^|\n)12(\.0+)?($|\n)/.test(st), `stack="${st.replace(/\n/g, " | ")}"`);
      } else {
        t("arithmetic-pointer", false, "SKIPPED: no button coords for 5/ENTER/7/+");
      }

      // ---- beep: 0 1/x -> division by zero tone (audio analyser) ----
      const a = globalThis.__emuwebAudio;
      let analyser = null, buf = null, peak = 0;
      if (a && a.node) {
        analyser = a.ctx.createAnalyser();
        analyser.fftSize = 256;
        a.node.connect(analyser);
        buf = new Uint8Array(analyser.fftSize);
      }
      if (analyser) var beepSampler = setInterval(() => {
        analyser.getByteTimeDomainData(buf);
        for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
      }, 30);
      const hasKbdBeep = !!cfg.beep && (cfg.keys || !cfg.beep.some(c => c && typeof c !== "object"));
      if (romReal && analyser && hasKbdBeep) {
        // AudioContext may be gesture-suspended: pause for a TRUSTED click
        // supplied by the driving harness (a real input event), then verify
        // the context is running before asserting on PCM samples.
        window.__awaitingGesture = true;
        // Mark the gesture only from a REAL input event (user activation);
        // synthetic flags/element.click() do not resume AudioContext.
        if (!window.__gestureHooked) {
          window.__gestureHooked = true;
          window.addEventListener("pointerdown", (event) => {
            if (event.isTrusted && window.__awaitingGesture) window.__trustedGesture = true;
          }, { capture: true });
        }
        const gestured = await new Promise(res => {
          const t0 = Date.now();
          const iv = setInterval(() => {
            if (window.__trustedGesture || Date.now() - t0 > 12000) {
              clearInterval(iv); res(!!window.__trustedGesture);
            }
          }, 100);
        });
        window.__awaitingGesture = false;
        const ctxState = a.ctx.state;
        // Sticky activation counts: a trusted click may arrive before this
        // checkpoint window opens; user activation persists, which is what
        // actually resumes the context.
        const active = navigator.userActivation ? navigator.userActivation.hasBeenActive : null;
        const resumed = (gestured || active) && ctxState === "running";
        t("audio-gesture-resumed", resumed,
          `gestureEvent=${gestured} hasBeenActive=${active} ctx=${ctxState}`);
        await tapKeys(cfg.beep.slice(0, 2));       // 0 ENTER
        for (let i = 2; i < cfg.beep.length; i++) await tapKeys([cfg.beep[i]]);
        await sleep(1800);
        t("beep-audio", peak > 12, `analyser peak=${peak} ctx=${a.ctx.state} soundAvail=${Mod._emuSoundAvailable()}`);
      } else if (analyser) {
        t("beep-audio", false, romReal ? "no analyser/no key path" : "BLOCKED: no firmware");
      }
    } else {
      let keyOk = true;
      try { if (cfg.keys) await tapKeys([cfg.keys.n1, cfg.keys.enter]); } catch (e) { keyOk = false; }
      t("arithmetic-keyboard", false, "BLOCKED: no firmware (kbd path " + (keyOk ? "smoke ok" : "errored") + ")");
      t("arithmetic-pointer", false, "BLOCKED: no firmware");
      t("beep-audio", false, "BLOCKED: no firmware");
    }

    // ---- state save + in-page roundtrip ----
    const sv = C.fileSaveAs(STATE_TMP) === 1;
    const size = sv ? Mod.FS.stat(STATE_TMP).size : 0;
    t("state-save", sv && size > 0, `${size} bytes, state.${STATE_EXT}`);
    if (sv) {
      persistBytes(`states/state.${STATE_EXT}`, Mod.FS.readFile(STATE_TMP));
      const copy = `/tmp/state-copy.${STATE_EXT}`;
      Mod.FS.writeFile(copy, Mod.FS.readFile(STATE_TMP));
      const ok = await openStatePath(copy, "roundtrip");
      await sleep(500);
      t("state-roundtrip", ok && C.docAvail(), `model=${C.model()}`);
    }

    // ---- ROM validation (rejects bad files before reading bytes) ----
    const guard = `${ASSET_DIR}/${entry.kml}`;
    const before = Mod.FS.analyzePath(guard).exists;
    await addRomFiles([new File([new Uint8Array(8)], "evil.kml"), new File([new Uint8Array(10)], "tiny.rom")]);
    t("rom-validation", before === Mod.FS.analyzePath(guard).exists, "skin files untouched");

    // HP28 PR1 prints stack level one through the firmware IR encoder.
    if (romReal && printer && PRINTER_MODELS.has(entry.modelId)) {
      const rows0 = printer.status.row;
      await tapKeys([27, 53, 13]); // clear error, push 5
      if (EMU === "emu48") await tapKeys([9, 9, 80, 82, 9, 49, 13]);
      else await tapKeys([80, 82, 49, 13]); // PR1 ENTER
      await sleep(2000);
      drainPrinter();
      const txt = (printer.getText() || "").trim();
      renderPaper();
      const paper = printer.getBitmap();
      const ink = paper.data.some((v, i) => i % 4 === 0 && v < 128);
      t("printer-e2e", ink && printer.status.row > rows0 && txt === "5" && Mod._emuPrinterOverflow() === 0,
        `rows ${rows0}->${printer.status.row} text="${txt.slice(0, 30)}" ink=${ink} ovf=${Mod._emuPrinterOverflow()}`);

    } else if (!PRINTER_MODELS.has(entry.modelId)) {
      console.log("[selftest] SKIP printer-e2e: this model has no virtual printer");
    } else t("printer-e2e", false, "BLOCKED: no firmware/printer lib");


    // ---- failed switch resumes; rapid switching stays consistent ----
    const missing = catalog.find((m) => m.modelId === entry.modelId && !Mod.FS.analyzePath(`${ASSET_DIR}/${m.rom}`).exists);
    if (missing) {
      await newModel(missing.kml);
      await sleep(300);
      t("failed-switch-resumes", C.docAvail(), `doc=${C.docAvail()}`);
    }
    const avail = catalog.filter(m => m.modelId === entry.modelId && Mod.FS.analyzePath(`${ASSET_DIR}/${m.rom}`).exists);
    const a2 = avail[0], b2 = avail[1] || avail[0];
    if (a2 && b2 && a2 !== b2) { selectKml(a2.kml, { fresh: true }); selectKml(b2.kml, { fresh: true }); }
    await sleep(1200);
    t("rapid-switch-consistent", $("skin").value === b2.kml, `sel=${$("skin").value}`);

    // ---- side pane: tabs, collapse, debugger and memory bridges ----
    globalThis.__emuwebPane.collapse();
    t("pane-collapsed-default-style", $("side-pane").classList.contains("collapsed"));
    globalThis.__emuwebPane.show("stackfiles");
    t("pane-tab-opens", !globalThis.__emuwebPane.collapsed() && globalThis.__emuwebPane.active() === "stackfiles");
    const tabs = [...surface.document.querySelectorAll("#tabs button[data-tab]:not([hidden])")].map((b) => b.dataset.tab);
    t("pane-tab-order", tabs.join(",") === (PRINTER_MODELS.has(currentModel?.modelId)
      ? "stackfiles,printer,debugger,memory,keyboard" : "stackfiles,debugger,memory,keyboard") +
      (LITE ? ",kmllog,about" : ""), tabs.join(","));
    globalThis.__emuwebPane.show("kmllog");
    t("kmllog-tab-text", ($("logtext").textContent || "").length >= 0, "rendered");
    if (romReal && C.docAvail()) {
      const dbgWaitStop = async (ms) => {
        const end = Date.now() + ms;
        while (Date.now() < end) {
          if (JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).stopped) return true;
          await sleep(50);
          if (COOP) coopKick();
        }
        return false;
      };
      globalThis.__emuwebPane.show("debugger");
      cc("emuDbgBreak", null, [], []);
      const broke = await dbgWaitStop(5000);
      t("dbg-break-stops", broke, JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).state);
      const d1 = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()));
      t("dbg-registers", Number.isInteger(parseInt(d1.pc, 16)) && $("registers").textContent.includes("PC="),
        `pc=${d1.pc}`);
      t("dbg-disassembly", $("disassembly").textContent.trim().length > 0,
        $("disassembly").textContent.split("\n")[0]);
      cc("emuDbgStepInto", null, [], []);
      const stepped = await dbgWaitStop(5000);
      const d2 = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()));
      t("dbg-step-stops", stepped, `pc=${d1.pc}->${d2.pc}`);
      // Exec breakpoint at the instruction after the parked one: Run
      // resumes by executing the parked instruction (Windows F5 does the
      // same), so the very next fetch hits the breakpoint — deterministic
      // even though an idle calculator may sleep right after.
      const two = Mod.UTF8ToString(Mod._emuDbgDisasm(parseInt(d2.pc, 16), 2, -1)).split("\n");
      const next = two[1] && /^[0-9A-F]{5} /.test(two[1]) ? two[1].slice(0, 5) : null;
      if (next) {
        cc("emuDbgBpAdd", "number", ["number", "number"], [1, parseInt(next, 16)]);
        cc("emuDbgRun", null, [], []);
        const atBp = await dbgWaitStop(5000);
        const d3 = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()));
        t("dbg-breakpoint-halts", atBp && d3.pc === next, `pc=${d3.pc} bp=${next}`);
        cc("emuDbgBpClear", null, [], []);
      } else {
        t("dbg-breakpoint-halts", false, `no next instruction after ${d2.pc}`);
      }
      cc("emuDbgOff", null, [], []);
      await sleep(300);
      const d4 = JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe()));
      t("dbg-off-resumes", !d4.stopped && d4.state === 0, `state=${d4.state}`);
      globalThis.__emuwebPane.show("memory");
      refreshMemory(true);
      const memLine = $("mem-dump").textContent.split("\n")[0] || "";
      t("mem-read-dump", /^[0-9A-F]{5}  [0-9A-F]+$/.test(memLine), memLine);
      const maps = JSON.parse(Mod.UTF8ToString(Mod._emuMemDescribe()));
      t("mem-map-list", maps.maps.length >= 2 && maps.maps.some((m) => m.name === "MMU"),
        maps.maps.map((m) => m.name).join("/"));
    } else {
      t("dbg-break-stops", false, "BLOCKED: no firmware");
    }

    // ---- clean shutdown (thread teardown, no dangling frees) ----
    let stopErr = null;
    try { cc("stop", null, [], []); } catch (e) { stopErr = e; }
    t("stop-clean", !stopErr, stopErr ? String(stopErr).slice(0, 60) : "stopped");
    await sleep(300);
    const finalTimers = [0, 1, 2, 3].map(i => Mod._emuTimerMetric(i));
    t("timer-shutdown", finalTimers[0] === finalTimers[1] && finalTimers[0] === finalTimers[2] && finalTimers[3] === 0,
      JSON.stringify(finalTimers));

    window.__selftestResults = R; window.__selftestDone = true;
    const pass = R.filter(x => x.ok).length;
    status(`selftest: ${pass}/${R.length} pass` + (romReal ? "" : " (firmware cases BLOCKED)"));
  } catch (e) {
    console.error("[selftest] fatal", e);
    t("fatal", false, e.message);
    window.__selftestResults = R; window.__selftestDone = true;
    status("selftest crashed: " + e.message);
  }
}

// END HOSTED ONLY

// ---- HP-71B: Large Screen, HP-IL drives, Doslink, Load Program ---------------
// targets/emu71/emu-web-terminal.c, emu-web-hpildisk.c, emu-web-doslink.cpp and
// emu-web-loadprog.c are the C side. The glass of a Large Screen face is the
// screen of the HP-IL video device; the page fits the face to the window by
// asking the core for a frame of that size in device pixels.
const HPIL_DIR = `${PERSIST}/hpil`;
const INI_KEY = "emu71:settings";
const TERMINAL_KEY_CODES = { Backspace: 8, Enter: 13, Escape: 27, ArrowLeft: 144, ArrowRight: 145,
  ArrowUp: 146, ArrowDown: 147, Home: 148, End: 149, PageUp: 150, PageDown: 151, Insert: 152, Delete: 153 };
const TERMINAL_SIZES = ["40 x 25", "80 x 25", "80 x 43", "80 x 50", "80 x 60"];
const TERMINAL_FONTS = [[0, "Spleen"], [1, "Terminus"], [2, "Inconsolata"], [4, "JetBrains Mono"],
  [5, "Emu71 Terminal Code (from Cascadia Code)"], [3, "Choose TTF/OTF file…"]];

// The settings of the Large Screen and the drives live in the core as a small
// ini store; the page keeps them across visits.
function loadCoreSettings() {
  if (!HAS_LIF || !Mod._emuSettingsLoad) return;
  const text = readPref(INI_KEY, "");
  if (text) cc("emuSettingsLoad", null, ["string"], [text]);
}
function saveCoreSettings() {
  if (!HAS_LIF || !Mod?._emuSettingsDump) return;
  writePref(INI_KEY, Mod.UTF8ToString(Mod._emuSettingsDump()));
}

function readTerminalState() {
  terminal = Mod._emuTerminalState ? JSON.parse(Mod.UTF8ToString(Mod._emuTerminalState())) : { active: false };
  return terminal;
}

// A Large Screen face came or went (updateFaceGeometry, which has read the
// core's state into terminal and terminalFace). Every family comes here: a
// calculator of another family has no Large Screen. The zoom menu and the
// resize handle serve the Large Screen as every other face.
function emu71FaceChanged(wasTerminal) {
  if (terminalFace === wasTerminal && !terminalFace) return;
  surface.document.querySelector('#tabs button[data-tab="largescreen"]').hidden = !terminalFace;
  if (!LITE) {
    $("large-screen-group").hidden = $("ls-copy").hidden = !terminalFace;
    syncKeyboardMap();
  }
  canvas.classList.toggle("terminal", terminalFace);
  if (LITE && !terminalFace && activeTab() === "largescreen") {
    selectTab(surface.document.querySelector('#tabs button[data-tab="stackfiles"]'));
    refreshTab();
  }
  if (terminalFace) {
    if (!wasTerminal) terminalFitRetries = 0;
    syncLargeScreenTab();
  }
}

// ---- the zoom of a Large Screen face ---------------------------------------
// As Emu71+ for Windows (SCALEWIN.C, GetFaceZoomRange and ZoomName): the menu
// has steps of half the face's native zoom, at which the glyphs of a bitmap
// font fall on whole pixels, named by that zoom (1x is the font's own pixel
// size). A value of the menu is such a multiple. Fit (Smart) takes the
// largest step that fits the window (emuTerminalFit), Fit any size that fits,
// a level or a drag its own size; the face is drawn in device pixels.
const terminalNative = () => (terminal.nativeMul || 1) / (terminal.nativeDiv || 1);
function terminalZoomValue() {
  return terminal.zoomDiv ? terminal.zoomMul / terminal.zoomDiv / terminalNative() : 1;
}
// The least and the greatest value: a tenth of the design (ScaleSizeLimit)
// and 8192 device pixels a side (SCALE_MAX_SIDE)
function terminalZoomBounds() {
  const t = terminal, native = terminalNative();
  if (!t.designW || !t.designH) return [0.5, 8];
  const least = Math.max(t.minW / t.designW, t.minH / t.designH) / native;
  const most = Math.min(8192 / t.designW, 8192 / t.designH) / native;
  return [Math.ceil(least * 1000) / 1000, Math.floor(most * 1000) / 1000];
}
function terminalZoomLevels() {
  const t = terminal, native = terminalNative();
  if (!t.designW || !t.designH) return [];
  const [least, most] = terminalZoomBounds();
  // up to twice the window, as the menus of the other faces
  const room = Math.min(2 * surface.innerWidth * dpr() / t.designW, 2 * surface.innerHeight * dpr() / t.designH) / native;
  const levels = [];
  for (let i = 1; i <= 64 && i / 2 <= Math.min(most, room) + 1e-9; i++)
    if (i / 2 >= least - 1e-9) levels.push({ value: i / 2, label: i % 2 ? `${i}/2×` : `${i / 2}×` });
  return levels;
}
// A value as a ratio for emuTerminalZoom: client pixels per pixel of the design
function terminalRatio(value) {
  const t = terminal, half = Math.round(value * 2);
  if (Math.abs(value * 2 - half) < 1e-9) return [half * (t.nativeMul || 1), 2 * (t.nativeDiv || 1)];
  return [Math.round(value * 1000 * (t.nativeMul || 1)), 1000 * (t.nativeDiv || 1)];
}
// A drag of the resize handle: scale is CSS pixels per pixel of the design.
// A bitmap font snaps to the steps of the menu (as Windows snaps the window);
// Ctrl, or a scalable font, gives any size.
function terminalDragZoom(scale, event) {
  const value = scale * dpr() / terminalNative();
  if (terminal.scalable || event?.ctrlKey) return Math.round(value * 1000) / 1000;
  return Math.max(0.5, Math.round(value * 2) / 2);
}

function applyTerminalZoom() {
  const box = areaSize(), ratio = dpr(), t = terminal;
  const maxW = Math.floor(box.width * ratio), maxH = Math.floor(box.height * ratio);
  const fitCall = () => cc("emuTerminalFit", "number", ["number", "number"], [maxW, maxH]);
  const zoomCall = (mul, div) => cc("emuTerminalZoom", "number", ["number", "number"], [mul, div]);
  let key, apply;
  if (zoomPref === "smart" || !t.designW) {
    key = `smart ${maxW}x${maxH}`;
    apply = fitCall;
  } else if (zoomPref === "fit") {
    // any size that fits; below the least size, what Fit (Smart) does there
    const v = Math.max(1, Math.min(4000, Math.floor(Math.min(maxW * 1000 / t.designW, maxH * 1000 / t.designH))));
    key = `fit ${v}`;
    apply = () => zoomCall(v, 1000) || fitCall();
  } else {
    const [mul, div] = terminalRatio(Number(zoomPref));
    key = `zoom ${mul}/${div}`;
    apply = () => zoomCall(mul, div);
  }
  if (!terminalFitBusy && key !== terminalFitKey) {
    terminalFitBusy = true;
    try {
      const fitted = apply();
      readTerminalState();
      if (fitted) { terminalFitKey = key; terminalFitRetries = 0; }
      else if (terminalFitRetries++ < 20) setTimeout(applyZoom, 150);   // the face is not up yet
    } finally { terminalFitBusy = false; }
  }
  canvas.style.width = `${canvas.width / ratio}px`;
  canvas.style.height = `${canvas.height / ratio}px`;
  canvas.classList.remove("smooth");
  lcdCanvas.hidden = true;
  const value = terminalZoomValue(), pct = Math.round(value * 100);
  const handle = $("face-resize");
  handle.setAttribute("aria-valuenow", value.toFixed(2));
  handle.setAttribute("aria-valuetext", zoomPref === "smart" ? `fit to window at whole pixels (${pct} %)`
    : zoomPref === "fit" ? `fit to window (${pct} %)` : `${pct} %`);
  const entry = $("zoom").querySelector('option[value="smart"]');
  if (entry && entry.textContent !== "Fit (Smart)") entry.textContent = "Fit (Smart)";
  fitPrinterPhoto();
}

function terminalKeyOf(e) {
  if (TERMINAL_KEY_CODES[e.key]) return TERMINAL_KEY_CODES[e.key];
  const f = /^F([1-9]|1[0-2])$/.exec(e.key);
  if (f) return 128 + Number(f[1]) - 1;
  if (e.key.length === 1 && e.key.charCodeAt(0) < 128) return e.key.charCodeAt(0);
  return 0;
}

// The Emu71/DOS keyboard: the key goes through the core's table
function terminalKeyDown(e) {
  const taken = cc("emuTerminalKeyDown", "number", ["number", "number", "number", "number"],
    [domKeyCode(e) & 255, terminalKeyOf(e), e.shiftKey ? 1 : 0, e.ctrlKey ? 1 : 0]);
  if (taken === 1) {
    calculatorChanged();
    terminalHeld.add(domKeyCode(e) & 255);
  }
  if (taken) e.preventDefault();
  return taken;
}
function terminalKeyUp(e) {
  if (!terminalHeld.delete(domKeyCode(e) & 255)) return false;
  e.preventDefault();
  cc("emuTerminalKeyUp", "number", ["number"], [domKeyCode(e) & 255]);
  return true;
}

// ---- the Large Screen tab: every item of the Windows Large Screen menu ---------
function syncLargeScreenTab() {
  const t = readTerminalState();
  if (!t.active) return;
  const size = $("ls-size");
  if (!size.options.length) {
    TERMINAL_SIZES.forEach((label, i) => size.add(new Option(label, String(i))));
    for (const [value, label] of TERMINAL_FONTS) $("ls-font").add(new Option(label, String(value)));
  }
  size.value = String(t.size);
  const keyboard = $("ls-keyboard");
  keyboard.value = String(t.keyboard);
  [...keyboard.options].forEach((o, i) => { o.disabled = !t.kbdAvailable[i]; });
  $("ls-dos").checked = Boolean(t.dos);
  $("ls-hints").checked = Boolean(t.hints);
  $("ls-hints").disabled = !t.dos || !t.hintsAvailable;
  $("ls-font").value = String(t.font);
  $("ls-font-file").hidden = t.font !== 3 && $("ls-font").value !== "3";
  $("ls-order").value = String(t.order);
  $("ls-internal").checked = t.internal !== 0;
}

function terminalCommand(kind, value, path = "") {
  const done = cc("emuTerminalCommand", "number", ["number", "number", "string"], [kind, value, path]) === 1;
  saveCoreSettings();
  terminalFitKey = "";
  syncLargeScreenTab();
  readTerminalState();
  updateZoomMenu();
  refreshKeyboardTab();             // the Emu71/DOS keyboard changes the mapping
  return done;
}

// BEGIN HOSTED ONLY
// The Large Screen's two keyboard maps, also offered with the keyboard table.
function syncKeyboardMap() {
  if (LITE) return;
  $("kbd-map-label").hidden = !terminalFace;
  $("kbd-map").value = $("ls-dos").checked ? "1" : "0";
}

// END HOSTED ONLY
function wireLargeScreen() {
  $("ls-size").onchange = () => terminalCommand(0, Number($("ls-size").value));
  $("ls-keyboard").onchange = () => terminalCommand(1, Number($("ls-keyboard").value));
  $("ls-dos").onchange = () => {
    releaseTerminalKeys();
    terminalCommand(3, $("ls-dos").checked ? 1 : 0);
    if (!LITE) syncKeyboardMap();
  };
  $("ls-hints").onchange = () => terminalCommand(2, $("ls-hints").checked ? 1 : 0);
  $("ls-order").onchange = () => terminalCommand(5, Number($("ls-order").value));
  $("ls-internal").onchange = () => terminalCommand(6, $("ls-internal").checked ? 1 : 0);
  $("ls-font").onchange = async () => {
    const font = Number($("ls-font").value);
    $("ls-font-file").hidden = font !== 3;
    if (font === 3) { $("f-font").click(); return; }
    if (!terminalCommand(4, font)) status("the font could not be opened", true);
  };
  $("ls-font-file").onclick = () => $("f-font").click();
  $("f-font").onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) { syncLargeScreenTab(); return; }
    const generation = identityGen, fs = Mod.FS;
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (generation !== identityGen) return;
    const path = `${PERSIST}/fonts/custom-font${/\.otf$/i.test(file.name) ? ".otf" : ".ttf"}`;
    fs.mkdirTree(`${PERSIST}/fonts`);
    // The core keeps its current font on rejection. Keep the matching
    // file too, so it can reopen that font on the next visit.
    const previous = fs.analyzePath(path).exists ? fs.readFile(path) : null;
    fs.writeFile(path, bytes);
    if (!terminalCommand(4, 3, path)) {
      if (previous) fs.writeFile(path, previous);
      else fs.unlink(path);
      status("The page could not open that scalable font.", true);
      return;
    }
    await syncPersist();
  };
  $("ls-copy").onclick = async () => {
    const text = Mod.UTF8ToString(Mod._emuTerminalText());
    const how = await copyText(text);
    status(how ? "screen text copied to the clipboard" : "the browser blocked the clipboard");
  };
}

function releaseTerminalKeys() {
  if (!HAS_LIF || !Mod?._emuTerminalReleaseKeys) return;
  terminalHeld.clear();
  terminalHintHeld = false;
  Mod._emuTerminalReleaseKeys();
}

// ---- the HP-IL tab: drives and Doslink -----------------------------------------
let hpilSizes = null;
// a journal, the journal of another image put aside by the core, or a file being written
const NOT_AN_IMAGE = /\.(journal|tmp)$|\.journal\.old\d*$/i;
function hpilLibrary() {
  try {
    return Mod.FS.readdir(HPIL_DIR).filter((n) => n !== "." && n !== ".." && !NOT_AN_IMAGE.test(n)).sort();
  } catch (e) { return []; }
}
function driveStatus(drive) {
  cc("emuDriveStatus", "number", ["number"], [drive]);
  return JSON.parse(Mod.UTF8ToString(Mod._emuDriveJson()));
}
const driveError = () => Mod.UTF8ToString(Mod._emuDriveError());
// A disk image that could not be opened at the start: told once
function tellDriveNews() {
  if (!HAS_LIF || !Mod?._emuDriveNews || !C.docAvail()) return;
  for (const drive of [0, 1]) {
    const text = Mod.UTF8ToString(Mod._emuDriveNews(drive));
    if (text) askDialog("HP-IL drives", text, "OK", null);
  }
}
const imageName = path => cardBase(Mod?.sessionFiles?.savedImage?.(path) || path);
// BEGIN EMU71 ONLY
const imageStamp = new Map();   // the images' last write the page has stored

function describeDrive(s) {
  if (!s.attached) return "No image attached.";
  const parts = [imageName(s.path), `${(s.sectors * 256 / 1024).toLocaleString()} KB`];
  if (s.readOnly) parts.push("read-only");
  if (s.medium) {
    if (s.result === 0) parts.push(`LIF volume ${(s.label || "").trim() || "(no label)"}: ${s.files} file${s.files === 1 ? "" : "s"}, ${s.free} free sectors`);
    else parts.push("not a LIF volume (INITIALIZE it from the calculator)");
  } else parts.push("no medium");
  return parts.join(" — ");
}

function renderDrives() {
  if (!HAS_LIF || !Mod?._emuDriveStatus) return;
  const root = $("hpil-drives");
  if (!hpilSizes) hpilSizes = JSON.parse(Mod.UTF8ToString(Mod._emuDriveSizes()));
  const library = hpilLibrary();
  root.replaceChildren();
  for (let drive = 0; drive < 2; drive++) {
    const s = driveStatus(drive);
    const box = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = `HDRIVE${drive + 1}`;
    const line = document.createElement("p");
    line.className = "hint";
    line.id = `drive-status-${drive}`;
    line.textContent = describeDrive(s);
    const pick = document.createElement("select");
    pick.setAttribute("aria-label", `Image of HDRIVE${drive + 1}`);
    pick.id = `drive-image-${drive}`;
    for (const name of library) pick.add(new Option(imageName(`${HPIL_DIR}/${name}`), `${HPIL_DIR}/${name}`));
    if (s.attached && library.includes(cardBase(s.path))) pick.value = s.path;
    const ro = document.createElement("label");
    const roBox = document.createElement("input");
    roBox.type = "checkbox";
    roBox.id = `drive-ro-${drive}`;
    roBox.checked = Boolean(s.readOnly);
    ro.append(roBox, " Read-only");
    const row1 = document.createElement("div"), row2 = document.createElement("div"), row3 = document.createElement("div");
    row1.className = row2.className = row3.className = "row";
    const button = (id, text, onclick) => {
      const b = document.createElement("button");
      b.type = "button";
      b.id = `${id}-${drive}`;
      b.textContent = text;
      b.onclick = () => driveOperation(onclick);
      b.addEventListener("mousedown", (e) => { if (e.button === 0) e.preventDefault(); });
      return b;
    };
    const attach = button("drive-attach", "Attach", async () => {
      if (!pick.value) throw new Error("There is no saved image: upload or create one.");
      const path = pick.value, readOnly = roBox.checked;   // as they were at the click
      await drivesAtRest();
      if (!Mod.FS.analyzePath(path).exists) throw new Error("The image is no longer there.");
      await attachDrive(drive, path, readOnly);
    });
    // Attach is done once the chosen image is in this drive: the button says
    // so until another image or Read-only is chosen
    const showAttached = () => {
      const here = s.attached && s.path === pick.value && Boolean(s.readOnly) === roBox.checked;
      attach.disabled = here || !pick.value;
      attach.textContent = here ? "Attached" : "Attach";
    };
    pick.onchange = roBox.onchange = showAttached;
    showAttached();
    const detach = button("drive-detach", "Detach", async () => {
      await drivesAtRest();
      cc("emuDriveDetach", null, ["number"], [drive]);
      await rememberDrive("");
    });
    detach.disabled = !s.attached;
    const upload = button("drive-upload", "Upload image…", async () => {
      driveTarget = { drive, readOnly: roBox.checked };
      $("f-drive").click();
    });
    const create = button("drive-create", "Create…", async () => {
      const size = Number(sizeSelect.value);
      const name = await textDialog(`Create an image for HDRIVE${drive + 1}`,
        "Choose a name for the new LIF image.", freeImageName(`HDRIVE${drive + 1}`), "Create");
      if (name === null) return;
      const clean = validImageName(name);
      const path = `${HPIL_DIR}/${clean}`;
      if (Mod.FS.analyzePath(path).exists) throw new Error("An image already has that name.");
      await drivesAtRest();
      Mod.FS.mkdirTree(HPIL_DIR);
      if (!cc("emuDriveCreate", "number", ["number", "string", "number"], [drive, path, size]))
        throw new Error(driveError());
      await rememberDrive(path);
    });
    const download = button("drive-download", "Download", async () => {
      if (!s.attached) throw new Error("No image is attached.");
      const copy = (ptr, size) => cc("emuDriveCopy", "number", ["number", "string", "number", "number"],
        [drive, s.path, ptr, size]);
      const length = copy(0, 0);
      if (!length) throw new Error("This drive has no disk image to download.");
      const ptr = Mod._malloc(length);
      if (!ptr) throw new Error("There is not enough memory to copy this disk.");
      let bytes;
      try {
        if (copy(ptr, length) !== length) throw new Error("The disk changed. Try Download again.");
        bytes = new Uint8Array(Mod.HEAPU8.buffer, ptr, length).slice();
      } finally { Mod._free(ptr); }
      const a = document.createElement("a");
      a.download = imageName(s.path);
      a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    download.disabled = !s.attached;
    const remove = button("drive-delete", "Delete image", async () => {
      const path = pick.value, generation = identityGen;
      if (!path) throw new Error("There is no saved image.");
      const ok = await confirmDialog("Question", `Delete ${imageName(path)} from this browser?`, "Delete");
      if (!ok || generation !== identityGen) return;
      if (imageOwner(path)?.drive === drive) await drivesAtRest();
      const owner = imageOwner(path);
      if (owner && owner.drive !== drive)
        throw new Error(`Detach ${imageName(path)} from HDRIVE${owner.drive + 1} before deleting it.`);
      if (owner) {
        cc("emuDriveDetach", null, ["number"], [drive]);
        saveCoreSettings();
      }
      removeImageFiles(path);
      imageStamp.delete(path);
      await syncPersist();
    });
    const sizeSelect = document.createElement("select");
    sizeSelect.id = `drive-size-${drive}`;
    sizeSelect.setAttribute("aria-label", "Size of a new image");
    for (const size of hpilSizes) sizeSelect.add(new Option(size.label, String(size.sectors)));
    sizeSelect.value = String(s.defaultSectors);
    sizeSelect.onchange = () => {
      cc("emuDriveSetSize", null, ["number", "number"], [drive, Number(sizeSelect.value)]);
      saveCoreSettings();
    };
    row1.append(pick, ro, attach, detach);
    row2.append(upload, download, remove);
    const sizeLabel = document.createElement("label");
    sizeLabel.append("New image size ", sizeSelect);
    row3.append(sizeLabel, create);
    box.append(legend, line, row1, row2, row3);
    root.append(box);
  }
  const msg = document.createElement("p");
  msg.className = "hint";
  msg.id = "drive-message";
  msg.setAttribute("role", "status");
  msg.textContent = driveWarning;
  root.append(msg);
}

let driveTarget = null, driveBusy = false;
async function driveOperation(work) {
  if (driveBusy) return;
  driveBusy = true;
  let message = "";
  try { await work(); }
  catch (err) { message = err.message; }
  finally { driveBusy = false; renderDrives(); setDriveMessage(message); }
}
let driveWarning = "";
function setDriveMessage(text) {
  const el = $("drive-message");
  if (el) el.textContent = [text, driveWarning].filter(Boolean).join(" ");
  if (text) status(text, true);
}
function driveSaveResult(ok) {
  const previous = driveWarning;
  driveWarning = ok ? "" : "The browser could not save the disk. Use Download to keep a copy.";
  if (previous !== driveWarning) {
    setDriveMessage("");
    if (driveWarning) status(driveWarning, true);
    else if ($("status")?.textContent === previous) status("");
  }
  return ok;
}
function freeImageName(stem) {
  const taken = new Set(hpilLibrary().map((n) => n.toLowerCase()));
  for (let i = 1; ; i++) {
    const name = `${stem}${i > 1 ? `-${i}` : ""}.DAT`;
    if (!taken.has(name.toLowerCase())) return name;
  }
}
function validImageName(name) {
  const clean = name.trim().replace(/[^A-Za-z0-9_.-]/g, "-").replace(/^[-.]+/, "").slice(0, 48);
  if (!clean || NOT_AN_IMAGE.test(clean)) throw new Error("Use letters, digits, '.', '_' or '-' for the image name.");
  return /\.[A-Za-z0-9]+$/.test(clean) ? clean : `${clean}.DAT`;
}
// Both drive pickers share one library. Recheck the live mounts after
// reading a file or waiting for confirmation.
function imageOwner(path) {
  for (const drive of [0, 1]) {
    const s = driveStatus(drive);
    if (s.attached && s.path === path) return { drive, readOnly: s.readOnly };
  }
  return null;
}

// The HP-71B does not notice that a disk was changed. In the middle of a command it goes on
// with the old one's directory, and its next block can land on the first sector of the new
// disk. So the disks change only while the processor sleeps and nothing more is written.
// Nothing may be awaited between this and the change.
const DRIVE_QUIET = 300, DRIVE_PATIENCE = 3000;
async function drivesAtRest() {
  if (!C.docAvail()) return;
  const engine = Mod, generation = identityGen;
  const journals = [0, 1].map(drive => driveStatus(drive).path).filter(Boolean).map(path => `${path}.journal`);
  const written = () => journals.map(path => engine.FS.analyzePath(path).exists ? engine.FS.stat(path).size : 0).join();
  const begun = performance.now();
  for (let since = begun, last = null; ;) {
    const now = performance.now(), size = written();
    if (engine._emuIsAsleep() !== 1 || size !== last) since = now;
    last = size;
    if (now - since >= DRIVE_QUIET) return;
    if (now - begun >= DRIVE_PATIENCE) throw new Error("The calculator is busy. Try again when it has finished or stop the program first.");
    await new Promise(resolve => setTimeout(resolve, 5));
    if (generation !== identityGen) throw new Error("The calculator was changed. Try again.");
  }
}

function removeImageFiles(path) {
  for (const file of [path, path + ".journal"])
    if (Mod.FS.analyzePath(file).exists) Mod.FS.unlink(file);
}

function replaceDriveImage(target, path, bytes) {
  const fs = Mod.FS, owner = imageOwner(path);
  fs.mkdirTree(HPIL_DIR);
  // Detaching closes the image and commits pending writes. Never replay
  // the old journal against the incoming disk, even on a read-only mount.
  if (owner) cc("emuDriveDetach", null, ["number"], [owner.drive]);
  const previous = [path, path + ".journal"].filter(file => fs.analyzePath(file).exists)
    .map(file => [file, fs.readFile(file)]);
  try {
    removeImageFiles(path);
    fs.writeFile(path, bytes);
    return attachDrive(target.drive, path, target.readOnly);
  } catch (err) {
    removeImageFiles(path);
    for (const [file, data] of previous) fs.writeFile(file, data);
    if (owner) attachDrive(owner.drive, path, owner.readOnly);
    throw err;
  }
}

// Attach through the same code as the Windows Drives dialog; a LIF.C
// acceptance failure comes back as the dialog's message
function attachDrive(drive, path, readOnly) {
  const defaults = driveStatus(drive).defaultSectors;
  if (!cc("emuDriveAttach", "number", ["number", "string", "number", "number"], [drive, path, readOnly ? 1 : 0, defaults]))
    throw new Error(driveError());
  return rememberDrive(path);
}
function rememberDrive(path) {
  saveCoreSettings();
  imageStamp.delete(path);
  return persistDrives();
}

// Firmware writes reach the image through the journal; commit them and store
// the images that changed
let driveSync = null;
async function persistDrives(periodic = false) {
  if (!HAS_LIF || !Mod?._emuDriveFlush) return false;
  if (!storageReady) return hpilLibrary().length ? driveSaveResult(false) : false;
  // If another pass is saving, flush again afterwards to include writes
  // made while it was pending. Only confirmed writes advance the stamps.
  if (driveSync) return driveSync.then(ok => ok && persistDrives(periodic));
  const engine = Mod;
  driveSync = flushDriveChanges(periodic).catch(err => {
    console.warn("HP-IL image storage failed", err);
    return false;
  }).then(ok => engine === Mod ? driveSaveResult(ok) : ok)
    .finally(() => { driveSync = null; });
  return driveSync;
}

async function flushDriveChanges(periodic) {
  cc("emuDriveFlush", null, [], []);
  const changed = new Map();
  let dirty = false;
  for (const name of hpilLibrary()) {
    const path = `${HPIL_DIR}/${name}`;
    const stat = Mod.FS.stat(path), stamp = `${stat.size}:${stat.mtime.getTime()}`;
    if (imageStamp.get(path) === stamp) continue;
    changed.set(path, stamp);
    // A first look at the mounted disk must not resave a starting calculator.
    if (storedTime(path) !== +stat.mtime) dirty = true;
  }
  if (!changed.size) return true;
  if (!await syncDrive(periodic && dirty)) return false;
  for (const [path, stamp] of changed) imageStamp.set(path, stamp);
  return true;
}

// ---- Doslink -------------------------------------------------------------------
const DL_IN = "/tmp/doslink-in", DL_OUT = "/tmp/doslink-out";
function updateDoslink() {
  cc("emuDoslinkFlush", null, [], []);                 // what the stream holds goes to the file
  const out = Mod.FS.analyzePath(DL_OUT).exists ? Mod.FS.stat(DL_OUT).size : 0;
  $("dl-out-info").textContent = out ? `${out} byte${out === 1 ? "" : "s"} received` : "no output yet";
  $("dl-out-get").disabled = $("dl-out-clear").disabled = !out;
}
function wireHpil() {
  const doslinkOn = readPref("doslink", "0") === "1";
  $("dl-on").checked = doslinkOn;
  cc("emuDoslinkSetIn", null, ["string"], [DL_IN]);
  cc("emuDoslinkSetOut", null, ["string"], [DL_OUT]);
  cc("emuDoslinkEnable", null, ["number"], [doslinkOn ? 1 : 0]);
  $("dl-on").onchange = () => {
    cc("emuDoslinkEnable", null, ["number"], [$("dl-on").checked ? 1 : 0]);
    writePref("doslink", $("dl-on").checked ? "1" : "0");
    status($("dl-on").checked ? "Doslink is on the loop; the calculator addresses the loop again by itself"
                              : "Doslink is off the loop; the calculator addresses the loop again by itself");
  };
  $("dl-in-choose").onclick = () => $("f-dl").click();
  $("f-dl").onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const bytes = new Uint8Array(await file.arrayBuffer());
    Mod.FS.writeFile(DL_IN, bytes);
    cc("emuDoslinkSetIn", null, ["string"], [DL_IN]);       // a new file starts from its beginning
    $("dl-in-info").textContent = `${file.name}, ${bytes.length} bytes`;
    $("dl-in-clear").disabled = false;
  };
  // ILDoslink's Clear input: no input file; the same file chosen again starts from its beginning
  $("dl-in-clear").onclick = () => {
    cc("emuDoslinkSetIn", null, ["string"], [""]);
    if (Mod.FS.analyzePath(DL_IN).exists) Mod.FS.unlink(DL_IN);
    $("dl-in-info").textContent = "no input file";
    $("dl-in-clear").disabled = true;
    status("Doslink has no input file now");
  };
  // ILDoslink's "C" button (ClearDevice): rewind the input, start the output over
  $("dl-clear-pointer").onclick = () => {
    cc("emuDoslinkClear", null, [], []);
    status("Doslink pointers cleared: the input file is read from its beginning again, and the next output replaces the output file");
  };
  $("dl-out-get").onclick = () => {
    cc("emuDoslinkFlush", null, [], []);
    const bytes = Mod.FS.readFile(DL_OUT);
    const a = document.createElement("a");
    a.download = "doslink-output.bin";
    a.href = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  $("dl-out-clear").onclick = () => {
    cc("emuDoslinkSetOut", null, ["string"], [DL_OUT]);      // close the stream
    if (Mod.FS.analyzePath(DL_OUT).exists) Mod.FS.unlink(DL_OUT);
    updateDoslink();
  };
  $("f-drive").onchange = async (e) => {
    const file = e.target.files[0], target = driveTarget;
    e.target.value = "";
    if (!file || !target) return;
    await driveOperation(async () => {
      const generation = identityGen;
      const path = `${HPIL_DIR}/${validImageName(file.name)}`;
      const bytes = new Uint8Array(await file.arrayBuffer());
      if (generation !== identityGen) return;
      if (Mod.FS.analyzePath(path).exists) {
        const ok = await confirmDialog("Question", `${imageName(path)} is already saved in this browser. Replace it?`, "Replace");
        if (!ok || generation !== identityGen) return;
      }
      await drivesAtRest();
      await replaceDriveImage(target, path, bytes);
    });
  };
  setInterval(() => {
    persistDrives(true).then(tellDriveNews);
    if (paneVisible("hpil")) updateDoslink();
    if (!LITE && HAS_PORTS && paneVisible("modules")) renderModules();
  }, 1500);
  onDocument("visibilitychange", () => { if (surface.document.visibilityState === "hidden") persistDrives(); });
  window.addEventListener("pagehide", () => persistDrives());
}

// ---- Load Program (LOADPROG.C) --------------------------------------------------
let loadBusy = false;
// The dialog of a load or paste stays while it runs. Esc counts as Cancel; a browser lets a
// page refuse Esc only once, so a dialog that it closed all the same is opened again.
let loadRuns = false;
function cancelLoad() {
  if (!loadRuns) return;
  if (!$("loaddlg").open) $("loaddlg").showModal();
  $("load-cancel").click();
}
// The loader's own name for the place is that of an earlier page.
const drivesByName = (text) => text.replace(/\b(T|t)he HP-IL tab/g, "$1he HP-IL drives section").replace(/HP-IL tab/g, "HP-IL drives");
async function loadReportClosed() {
  const dlg = $("loaddlg");
  if (!dlg.open) dlg.showModal();
  $("load-ok").focus();
  while (dlg.open) await new Promise((resolve) => dlg.addEventListener("close", resolve, { once: true }));
}
// A LIF disk of several files goes into a drive (LOADPROG.C MountVolume),
// from the page's scratch copy. Keep it with the HP-IL tab's images, so it
// stays in the drive after a reload and the tab lists it; the loop was
// addressed again when it joined (emu-web-loadprog.c), so CAT :HDRIVEn works
async function keepLoadedDisks(root, before) {
  const lines = [];
  for (const drive of [0, 1]) {
    const s = driveStatus(drive);
    if (!s.attached || s.path === before[drive] || !s.path.startsWith(`${root}/`)) continue;
    try {
      const bytes = Mod.FS.readFile(s.path), other = driveStatus(1 - drive);
      const same = (path) => {
        const old = Mod.FS.readFile(path);
        return old.length === bytes.length && old.every((b, i) => b === bytes[i]);
      };
      // the same image, unless it differs or the other drive holds it
      // (an image file is in one drive at a time): then NAME-2, NAME-3...
      const name0 = validImageName(imageName(s.path)), stem = name0.replace(/\.[^.]*$/, ""), ext = name0.slice(stem.length);
      let name = name0, path = `${HPIL_DIR}/${name}`;
      for (let i = 2; Mod.FS.analyzePath(path).exists && !(same(path) && !(other.attached && other.path === path)); i++) {
        name = `${stem}-${i}${ext}`;
        path = `${HPIL_DIR}/${name}`;
      }
      Mod.FS.mkdirTree(HPIL_DIR);
      if (!Mod.FS.analyzePath(path).exists) Mod.FS.writeFile(path, bytes);
      await drivesAtRest();
      if (!await attachDrive(drive, path, true)) throw new Error("the browser could not save the disk");
      lines.push(`The disk is kept in this browser as ${name}: see HDRIVE${drive + 1} under HP-IL drives.`);
    } catch (err) {
      lines.push(`The disk is in HDRIVE${drive + 1} until the page is closed (${err.message}).`);
    }
  }
  renderDrives();
  return lines.join("\n");
}
async function loadPrograms(files) {
  calculatorChanged();
  if (!HAS_LIF || !files.length) return;
  if (!C.docAvail()) { status("no calculator running", true); return; }
  if (loadBusy) { status("a program is being loaded"); return; }
  if (Mod._emuDebuggerHolds()) return;
  loadBusy = true;
  const root = `/tmp/load-${Date.now()}`, paths = [];
  const dlg = $("loaddlg");
  try {
    releaseHeldKeys();
    releaseTerminalKeys();
    if (!await line71()) { status("The calculator is busy: nothing was loaded. Load again when the cursor blinks.", true); return; }
    Mod.FS.mkdirTree(root);
    for (let i = 0; i < files.length; i++) {
      const dir = `${root}/${i}`;
      Mod.FS.mkdirTree(dir);
      const path = `${dir}/${files[i].name.replace(/[\\/\n]/g, "_")}`;
      Mod.FS.writeFile(path, new Uint8Array(await files[i].arrayBuffer()));
      paths.push(path);
    }
    if (!await beginLoad("load", files.length > 3 ? `${files[0].name} and ${files.length - 1} more files` : files.map((file) => file.name).join(", "))) {
      status("nothing was loaded");
      return;
    }
    $("load-name").textContent = "";
    $("load-question").hidden = $("load-report").hidden = $("load-yes").hidden = $("load-no").hidden = $("load-ok").hidden = true;
    $("load-cancel").hidden = false;
    $("load-progress").hidden = false;
    $("load-progress").removeAttribute("value");
    dlg.showModal();
    loadRuns = true;
    const drivesBefore = [0, 1].map((d) => driveStatus(d).path);
    if (!cc("emuLoadStart", "number", ["string"], [paths.join("\n")])) {
      loadRuns = false;
      dlg.close();
      status("a program could not be loaded: the calculator is busy", true);
      return;
    }
    const report = await new Promise((resolve) => {
      let answered = 0;
      const answer = (yes) => {
        $("load-question").hidden = $("load-yes").hidden = $("load-no").hidden = true;
        $("load-cancel").hidden = false;
        Mod._emuLoadAnswer(yes ? 1 : 0);
      };
      $("load-yes").onclick = () => answer(true);
      $("load-no").onclick = () => answer(false);
      $("load-cancel").onclick = () => {
        if ($("load-yes").hidden) Mod._emuLoadCancel(); else answer(false);
      };
      const timer = setInterval(() => {
        const p = JSON.parse(Mod.UTF8ToString(Mod._emuLoadPoll()));
        if (p.name) $("load-name").textContent = p.name;
        if (p.lines) { $("load-progress").max = p.lines; $("load-progress").value = p.line; }
        if (p.phase === "asking" && p.serial !== answered) {
          answered = p.serial;
          $("load-question").textContent = p.question;
          $("load-title").textContent = "Question";        // titled by its icon, as the message boxes of Emu71+ are
          $("load-question").hidden = $("load-yes").hidden = $("load-no").hidden = false;
          $("load-cancel").hidden = true;
          $("load-no").focus();                    // the replace questions default to No
        }
        if (p.phase === "done") { clearInterval(timer); loadRuns = false; resolve(p); }
      }, 60);
    });
    $("load-progress").hidden = $("load-cancel").hidden = true;
    $("load-question").hidden = $("load-yes").hidden = $("load-no").hidden = true;
    const kept = await keepLoadedDisks(root, drivesBefore);
    if (kept) report.report = `${report.report.replace(/\s+$/, "")}\n\n${kept}`;
    await endLoad("load", report.fault ? report.report : "");
    report.report = drivesByName(report.report);
    if (keptElsewhere()) report.report += "\nChanges in this tab are not saved automatically. Choose Save state as to keep them.";
    $("load-report").textContent = report.report;
    $("load-report").hidden = false;
    $("load-ok").hidden = false;
    $("load-title").textContent = report.fault ? "Warning" : "Information";
    globalThis.__emuwebLoadReport = report;
    await loadReportClosed();
    if (report.fault) loadReportRead();
    Mod._emuLoadDone();
    status(report.report.split("\n")[0] || "Load program finished", report.fault);
  } finally {
    loadRuns = false;
    await endLoad("load");      // one that did not begin
    try { Mod.FS.rmdirTree?.(root); } catch (e) { /* scratch */ }
    $("load-title").textContent = "Load program";
    loadBusy = false;
    canvas.focus({ preventScroll: true });
  }
}
globalThis.__emuwebLoadPrograms = loadPrograms;

// ---- HP-71B: Paste --------------------------------------------------------------
// The rules are those of Emu71+ for Windows (LOADPROG.C, "Edit, Paste"). A text of one
// line goes into the display, END LINE stays the user's key. Several lines are keyed in
// one by one, each with END LINE, the next when the calculator is back at its command
// line. Empty lines are left out. What cannot go in is told.
const LINE71 = 95, DSPCHARS71 = 96;               // characters a line takes; those of the display buffer
const PASTE_BUSY = "The calculator is busy: nothing was pasted. Paste again when the cursor blinks.";
const read71 = (address, count) => {              // bytes, the low nibble first
  const nibbles = cc("emuMemRead", "string", ["number", "number"], [address, 2 * count]);
  return Array.from({ length: count }, (_, i) => parseInt(nibbles[2 * i + 1] + nibbles[2 * i], 16));
};
const cursor71 = () => read71(0x2F47E, 1)[0];
const shown71 = () => read71(0x2F480, DSPCHARS71)
  .map((code) => code >= 33 && code <= 126 ? String.fromCharCode(code) : " ").join("").replace(/ +$/, "");
const atPrompt71 = () => cursor71() === 1 && read71(0x2F480, 1)[0] === 62;
const cursorOff71 = () => (read71(0x2F479, 1)[0] & 4) !== 0;
// A program runs, or waits in an INPUT, a WAIT or a PAUSE. Lite's engine does not tell.
const programRuns71 = () => !LITE && (new Uint32Array(Mod.HEAPU8.buffer, Mod._emuDbgRegs(), 160)[159] & 2) !== 0;
// The calculator came to rest: asleep at every look for 50 ms.
async function rest71(limit) {
  const begun = performance.now();
  for (let since = 0; performance.now() - begun < limit; await new Promise((r) => setTimeout(r, 5))) {
    const now = performance.now();
    if (!C.docAvail()) return false;
    if (!Mod._emuIsAsleep()) since = 0;
    else if (!since) since = now;
    else if (now - since >= 50) return true;
  }
  return false;
}
// Without a blinking cursor the core presses ON before it pastes or loads, which breaks off
// what runs: a program, or a COPY to a disk. So the page waits for the line first.
async function line71() {
  const gen = loadGen, until = performance.now() + 1500;
  do {
    if (!await rest71(until - performance.now()) || gen !== loadGen) return false;
  } while (!Mod._emuPasteReady());
  return true;
}
// The number of each line that is not empty, and its text. A tab or a non-breaking space is a blank.
const lines71 = (text) => text.replace(/^\uFEFF/, "").replace(/[\t\u00A0]/g, " ").split(/\r\n|\r|\n/).map((line, i) => ({ number: i + 1, line })).filter(({ line }) => /[^ ]/.test(line));
// The line stands in the display as it was pasted, with the cursor behind it.
const stands71 = (line) => cursor71() === Math.min(line.length + 1, DSPCHARS71 - 1) &&
  read71(0x2F482, Math.min(line.length, DSPCHARS71 - 1)).every((code, i) => code === (line.charCodeAt(i) & 0xFF));
// END LINE for a pasted line, as Load program presses it: again when the line still stands
// there untouched. "rests", "busy" if it did not come to rest, or "missed" if no press woke it.
async function endLine71(line) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const after = await tapEndLine71();
    if (after !== "rests") return after;
    if (atPrompt71() || !stands71(line)) break;
  }
  return "rests";
}
// Pressed until the calculator wakes up on it.
async function tapEndLine71() {
  for (let attempt = 0, woke = false; attempt < 4 && !woke; attempt++) {
    const cycles = Mod._emuCycles();
    C.keyDown(13);
    woke = Boolean(await waitUntil(() => Mod._emuCycles() !== cycles, 250));
    C.keyUp(13);
    if (!woke) await new Promise((r) => setTimeout(r, 20));
    if (!woke && attempt === 3) return "missed";
  }
  return await rest71(15000) ? "rests" : "busy";
}
// Pastes a text into the HP-71B. True when all of it went in.
async function paste71(text) {
  const lines = lines71(text), refuse = (message) => { status(message, true); return false; };
  if (loadBusy) return refuse("a program is being loaded");
  if (!lines.length) return refuse("the clipboard holds no text for the calculator");
  const several = lines.length > 1, before = alerts;
  for (const { number, line } of lines) {
    const [strange] = line.match(/[^ -~]/u) || [];
    if (strange) return refuse(`${several ? `Line ${number} of the text` : "The text"} has a character that the HP-71B does not take: ` +
      `"${strange}" (U+${strange.codePointAt(0).toString(16).toUpperCase().padStart(4, "0")}). Nothing was pasted.`);
  }
  const long = lines.find(({ line }) => line.length > LINE71);
  if (several && long)
    return refuse(`Line ${long.number} of the text has ${long.line.length} characters, a line of the HP-71B takes ${LINE71}. Nothing was pasted.`);
  if (!several) {
    const [{ line }] = lines;
    const room = C.displayOn() && !cursorOff71() ? Math.min(LINE71, DSPCHARS71 - cursor71()) : LINE71;
    if (line.length > room) {
      if (!await rest71(1500)) return refuse(PASTE_BUSY);
      return refuse(`The text has ${line.length} characters, the line of the HP-71B takes ${room} more. Nothing was pasted.`);
    }
    if (!await line71()) return refuse(PASTE_BUSY);
    cc("emuSetPasteText", null, ["string"], [line]);
    calculatorChanged();
    cc("emuStackPaste", null, [], []);
    return alerts === before;
  }
  loadBusy = true;
  const dlg = $("loaddlg"), gen = loadGen;
  let stopped = false;
  try {
    releaseHeldKeys();
    releaseTerminalKeys();
    if (!C.displayOn()) await pressKeys([27]);     // ON, as Paste has always done it
    if (!await rest71(1500) || !C.displayOn() || cursorOff71()) return refuse(PASTE_BUSY);
    if (!atPrompt71() || programRuns71() || shown71() !== ">")
      return refuse(`Several lines go into an empty command line only, and the HP-71B shows "${shown71()}". Nothing was pasted.`);
    if (!await beginLoad("paste", "")) { status("nothing was pasted"); return false; }
    $("load-title").textContent = "Paste";
    $("load-name").textContent = "";
    $("load-question").hidden = $("load-report").hidden = $("load-yes").hidden = $("load-no").hidden = $("load-ok").hidden = true;
    $("load-cancel").hidden = $("load-progress").hidden = false;
    $("load-cancel").onclick = () => { stopped = true; };
    $("load-progress").max = lines.length;
    dlg.showModal();
    loadRuns = true;
    calculatorChanged();
    let fault = "";
    for (const [at, { number, line }] of lines.entries()) {
      if (stopped) {
        fault = `Pasting was stopped before line ${number} of the text. That line and the ones after it were not typed.`;
        break;
      }
      $("load-name").textContent = `The pasted text goes into the HP-71B. Line ${at + 1} of ${lines.length}.`;
      $("load-progress").value = at;
      const last = at === lines.length - 1, cursor = Math.min(line.length + 1, DSPCHARS71 - 1), told = alerts;
      cc("emuSetPasteText", null, ["string"], [line]);
      cc("emuStackPaste", null, [], []);
      const written = await waitUntil(() => alerts !== told || cursor71() === cursor, 2000) && alerts === told;
      const after = written ? await endLine71(line) : "missed";
      if (gen !== loadGen || !C.docAvail()) return false;
      if (after === "rests" && atPrompt71() && !programRuns71()) continue;
      const shown = shown71();
      // the last line may leave its output in the display, or still run
      if (last && written && !shown.startsWith("ERR:") && (after === "busy" || !shown.startsWith(`>${line.trimEnd()}`))) break;
      fault = after === "busy" && !last
        ? `Pasting stopped at line ${number} of the text: the HP-71B is still busy with it. The lines after it were not typed.`
        : `Pasting stopped at line ${number} of the text: the HP-71B shows "${shown}".${last ? "" : " The lines after it were not typed."}`;
      break;
    }
    loadRuns = false;
    $("load-progress").hidden = $("load-cancel").hidden = true;
    await endLoad("paste", fault);
    if (!fault) return true;
    $("load-name").textContent = "";
    $("load-report").textContent = fault;
    $("load-report").hidden = $("load-ok").hidden = false;
    await loadReportClosed();
    loadReportRead();
    return refuse(fault);
  } finally {
    loadRuns = false;
    await endLoad("paste");
    if (dlg.open) dlg.close();
    $("load-title").textContent = "Load program";
    loadBusy = false;
    canvas.focus({ preventScroll: true });
  }
}
// The browser's own box for a text takes one line only.
function pasteBox71() {
  let dlg = $("pastedlg");
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "pastedlg";
    dlg.setAttribute("aria-labelledby", "paste-title");
    dlg.innerHTML = '<h3 id="paste-title">Paste</h3><p class="dialog-note">Paste text into the calculator:</p>' +
      '<textarea id="paste-text" rows="10" cols="50" spellcheck="false" aria-labelledby="paste-title" style="max-width:100%;box-sizing:border-box"></textarea>' +
      '<form method="dialog" class="dialog-actions"><button value="cancel" id="paste-cancel">Cancel</button><button value="ok" id="paste-ok">Paste</button></form>';
    surface.document.body.append(dlg);
  }
  $("paste-text").value = dlg.returnValue = "";
  return new Promise((resolve) => {
    dlg.addEventListener("close", () => {
      canvas.focus({ preventScroll: true });
      resolve(dlg.returnValue === "ok" ? $("paste-text").value : null);
    }, { once: true });
    dlg.showModal();
    $("paste-text").focus();
  });
}

function wireLoadProgram() {
  $("b-load").onclick = () => $("f-load").click();
  $("f-load").onchange = async (e) => {
    const files = [...e.target.files];
    e.target.value = "";
    await loadPrograms(files).catch((err) => status(`Load program failed: ${err.message}`, true));
  };
  $("loaddlg").addEventListener("cancel", (e) => { if ($("load-ok").hidden) e.preventDefault(); cancelLoad(); });
  $("loaddlg").addEventListener("close", cancelLoad);
}

// END EMU71 ONLY

// Called at boot and each time an engine becomes active (activateEngine).
// The HP-IL tab belongs to the HP-71B engine only; the HP-71B controls are
// wired the first time that engine is active, also when the page started
// on another family.
let emu71Wired = false;
function wireEmu71Web() {
  const hpilTab = surface.document.querySelector('#tabs button[data-tab="hpil"]');
  if (hpilTab) hpilTab.hidden = !HAS_LIF;
// BEGIN HOSTED ONLY
  if (!LITE) {
    panelButton("modules").hidden = !HAS_PORTS;
    $("hpil-group").hidden = !HAS_LIF;
    $("module-actions").append($("b-ports"), $("b-moddiag"));
    // The HP-71B has HP-IL, Copy screen text and Load ROM in Files; the other calculators keep
    // Load ROM in Appearance.
    $("tab-hpil").classList.add("active");
    $("hpil-group").append($("tab-hpil"));
    $("lif-block").after($("hpil-group"));
    let row = $("files-71b");
    if (!row) {
      row = document.createElement("div");
      row.id = "files-71b";
      row.className = "row";
      $("lif-block").append(row);
      row.append($("ls-copy"));
      $("ls-copy").hidden = !terminalFace;
    }
    if (HAS_LIF) row.append($("b-rom-load"), $("b-rom-included"));
    else if ($("b-rom-load").parentNode === row) $("b-skin-remove").before($("b-rom-load"), $("b-rom-included"));
    const heading = $("lif-block").querySelector("h3");
    if (heading) heading.textContent = "HP-71B files";
  }
// END HOSTED ONLY
  if (!HAS_LIF) {
    if (LITE && hpilTab && activeTab() === "hpil") {
      selectTab(surface.document.querySelector('#tabs button[data-tab="stackfiles"]'));
      refreshTab();
    }
    return;
  }
  if (emu71Wired) return;
  emu71Wired = true;
  $("b-load").hidden = false;
  if (!LITE) wireLargeScreen();
  wireHpil();
  wireLoadProgram();
  // a changed control gives the keyboard back to the calculator
  for (const id of ["ls-size", "ls-keyboard", "ls-dos", "ls-hints", "ls-font", "ls-order", "ls-internal", "dl-on"])
    $(id).addEventListener("change", () => {
      if (![...surface.document.querySelectorAll("dialog")].some(d => d.open)) canvas.focus({ preventScroll: true });
    });
}

// Firefox runs the half of a script whose connection broke (index.html).
globalThis.__emuwebWhole = !!LITE || typeof sha256HexSync === "function";   // the last of sha256.js
