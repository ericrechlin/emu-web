// Node smoke test for the emu42 WASM target: boots the emulator, loads the
// Real 42S skin with a synthetic (non-HP) ROM image, and reports the screen
// geometry + document state. Blocking spin-waits are safe under node.
//
// A real HP ROM is NOT used or needed here: the synthetic image only proves
// the port pipeline (KML, skin, memory map, threads). Real calculator
// behavior requires a user-supplied ROM.
"use strict";
const fs = require("fs");
const path = require("path");
const FAMILY = process.argv[3] || "emu42";
// Photo faceplates: the KML, bitmap and keyboard include only (no face
// renderer fonts), listed with their dependencies in each catalog.json.
const DEFAULTS = {
  emu42: { kml: "real42s-xxxl.kml", rom: "HP42S.ROM" },
  emu48: { kml: "real48sx-xxxl.kml", rom: "rom.48s" },
  emu28: { kml: "real28c-xl.kml", rom: "HP28C.ROM" },
  emu71: { kml: "real71b-xl.kml", rom: "HP71B.ROM" },
};

// The bridges' trace macro reads self.location when there is no document
// (in a page worker). Node has neither: give it a location whose ?v= query
// marks a test build, so the macro sends no trace.
globalThis.self ??= { location: { search: "?v=node-smoke" } };

const watchdog = setTimeout(() => {
  console.error("SMOKE TIMEOUT (deadlock?)");
  process.exit(2);
}, 60000);
watchdog.unref();

(async () => {
  const makeEmu = require(path.resolve(process.argv[2] || "../build/emu42/emu42-node.js"));
  const ASSETS_SRC = path.join(__dirname, "..", "web", "calculators", FAMILY);
  const ASSET_DIR = "/assets/calculators";

  const Emu = await makeEmu({
    print: (t) => console.log("[wasm]", t),
    printErr: (t) => console.log("[wasm-err]", t),
  });

  try {
    const FS = Emu.FS;
    FS.mkdirTree(ASSET_DIR);
    // Stage the chosen KML's dependencies the way the page does: catalog
    // names are flat, the Photo set lives in the photo/ subfolder.
    const catalog = JSON.parse(fs.readFileSync(path.join(ASSETS_SRC, "catalog.json"), "utf8"));
    const entry = catalog.find((e) => e.kml === DEFAULTS[FAMILY].kml);
    if (!entry) throw new Error(`${DEFAULTS[FAMILY].kml} is not in ${FAMILY}/catalog.json`);
    for (const name of entry.deps) {
      const found = [name, path.join("photo", name)].map((n) => path.join(ASSETS_SRC, n)).find((f) => fs.existsSync(f));
      if (!found) throw new Error(`dependency ${name} of ${entry.kml} not found`);
      FS.writeFile(`${ASSET_DIR}/${name}`, fs.readFileSync(found));
    }

    // Synthetic 64 KiB ROM: nibble-clean zeros (NOT an HP ROM image).
    const rom = Buffer.alloc(64 * 1024);
    FS.writeFile(`${ASSET_DIR}/${DEFAULTS[FAMILY].rom}`, rom);
    void rom;

    Emu.ccall("start", null, [], []);
    console.log("[smoke] started, state:", Emu._getState());

    const r = Emu.ccall("emuFileNew", "number", ["string", "string"], [DEFAULTS[FAMILY].kml, ""]);
    console.log("[smoke] emuFileNew ->", r);
    console.log("[smoke] KML log:\n" + Emu.UTF8ToString(Emu._getKMLLog()));
    console.log("[smoke] docAvail:", Emu._isDocumentAvailable(),
                "state:", Emu._getState(),
                "model:", String.fromCharCode(Emu._getCurrentModel()),
                "screenWidth(px):", Emu._screenStride() / 4);

    if (r === 1 && Emu._isDocumentAvailable()) {
      Emu.ccall("drawScreen", null, [], []);
      console.log("[smoke] draw OK, buffer @", Emu._screenBuffer());
      console.log("SMOKE PASS");
      process.exit(0);
    }
    console.error("SMOKE FAIL");
    process.exit(1);
  } catch (e) {
    console.error("SMOKE ERROR", e);
    process.exit(1);
  }
})();
