// A user's own KML script and picture, made up here, in the emu48 module under node.
// GPL-2.0-or-later.
//
//     node tools/test_own_faceplate.cjs build/emu48/emu48-node.js
//
// Each case runs in a process of its own. The ROM is empty: only the faceplate is tested.
"use strict";
const { spawnSync } = require("child_process");
const path = require("path");
const DIR = "/assets/custom-1";

function bmp(width, height, bits, { sizeImage = 0, header = width } = {}) {
  const data = Math.floor((width * bits + 31) / 32) * 4 * height;
  const file = Buffer.alloc(54 + data, 0x80).fill(0, 0, 54);
  file.write("BM", 0, "latin1");
  file.writeUInt32LE(file.length, 2);
  file.writeUInt32LE(54, 10);
  file.writeUInt32LE(40, 14);
  file.writeInt32LE(header, 18);
  file.writeInt32LE(height, 22);
  file.writeUInt16LE(1, 26);
  file.writeUInt16LE(bits, 28);
  file.writeUInt32LE(sizeImage, 34);
  return file;
}

// 64 x 64 dots in two colors; its last code ends inside a byte.
function gif() {
  const codes = [4];
  for (let i = 0; i < 4096; i++) {
    codes.push(i & 1);
    if (i % 2 && i !== 4095) codes.push(4);
  }
  codes.push(5);
  const bytes = [];
  let held = 0, count = 0;
  for (const code of codes) {
    held |= code << count;
    for (count += 3; count >= 8; count -= 8) { bytes.push(held & 255); held >>= 8; }
  }
  if (count) bytes.push(held & 255);
  const file = [...Buffer.from("GIF89a"), 64, 0, 64, 0, 0x80, 0, 0, 0, 0, 0, 255, 255, 255, 0x2c, 0, 0, 0, 0, 64, 0, 64, 0, 0, 2];
  for (let i = 0; i < bytes.length; i += 255) { const part = bytes.slice(i, i + 255); file.push(part.length, ...part); }
  return Buffer.from([...file, 0, 0x3b]);
}

const button = (id, size, offset, lines = "") =>
  `Button ${id}\n\tType 2\n\tSize ${size} ${size}\n\tOffset ${offset} ${offset}\n${lines}End\n`;
const buttons = (id, size, offset) => Array.from({ length: 256 }, (_, i) => button(id + i, size, offset, "\tOutIn 0 1\n")).join("");
const PLAIN = button(1, 64, 0, "\tOutIn 0 1\n");
const LOOP = button(1, 64, 0, "\tOnDown\n\t\tRelease 1\n\tEnd\n\tOnUp\n\t\tPress 1\n\tEnd\n");

// name: [script after the head, picture, whether it must load (null: either, but the program goes on)]
const CASES = {
  "a plain faceplate": [PLAIN, bmp(64, 64, 24), true],
  "256 buttons": [buttons(1, 10, 20), bmp(64, 64, 24), true],
  "256 buttons with long numbers": [buttons(4000000000, 100000, 1000000000), bmp(64, 64, 24), true],
  "a button that presses itself again": [LOOP, bmp(64, 64, 24), true],
  "a GIF picture": [PLAIN, gif(), true],
  "a bitmap that names too many data": [PLAIN, bmp(64, 64, 24, { sizeImage: 0x800000 }), true],
  "a bitmap that names too few data": [PLAIN, bmp(64, 64, 24, { sizeImage: 16 }), true],
  "a bitmap wider than its data": [PLAIN, bmp(1, 1, 32, { header: 0x08000001 }), null],
  "a bitmap of negative width": [PLAIN, bmp(1, 1, 24, { header: -64 }), null],
};

async function run(module, name) {
  globalThis.self ??= { location: { search: "?v=node-smoke" } };
  const [script, picture, wanted] = CASES[name];
  const file = picture[0] === 0x47 ? "face.gif" : "face.bmp";
  const Emu = await require(module)({ print() {}, printErr() {} });
  Emu.FS.mkdirTree(DIR);
  Emu.FS.writeFile(`${DIR}/own.kml`, `Global\n\tTitle "Own"\n\tModel "S"\n\tRom "rom.48s"\n\tBitmap "${file}"\nEnd\n` +
    `Background\n\tOffset 0 0\n\tSize 64 64\nEnd\nLcd\n\tZoom 1\n\tOffset 0 0\n\tColor 0 255 255 255\nEnd\n${script}`);
  Emu.FS.writeFile(`${DIR}/${file}`, picture);
  Emu.FS.writeFile(`${DIR}/rom.48s`, Buffer.alloc(256 * 1024));
  Emu.ccall("start", null, [], []);
  const loaded = Emu.ccall("emuFileNew", "number", ["string", "string"], [`document:${DIR}|${DIR}/own.kml`, DIR]) === 1;
  if (wanted !== null && loaded !== wanted) throw new Error(`loaded: ${loaded}; ${Emu.UTF8ToString(Emu._getKMLLog()).trim().split(/\r?\n/).slice(-3).join(" | ")}`);
  if (loaded) {
    Emu.ccall("drawScreen", null, [], []);
    const list = JSON.parse(Emu.ccall("emuButtonGeometry", "string", [], []));
    const count = script.split("Button ").length - 1;
    if (list.length !== count || list.some((entry) => entry.length !== 5)) throw new Error(`${list.length} buttons in the list, not ${count}`);
    Emu.ccall("emuButtonDown", "number", ["number", "number"], [10, 10]);
    Emu.ccall("emuButtonUp", null, ["number", "number"], [10, 10]);
    Emu.ccall("drawScreen", null, [], []);
  }
  console.log(loaded ? "loaded" : "not loaded");
}

if (process.argv[3]) {
  const fail = (error) => { console.log(String((error && error.message) || error).slice(0, 300)); process.exit(1); };
  process.on("uncaughtException", fail);
  process.on("unhandledRejection", fail);
  run(path.resolve(process.argv[2]), process.argv[3]).then(() => process.exit(0), fail);
} else {
  let failed = 0;
  for (const name of Object.keys(CASES)) {
    const child = spawnSync(process.execPath, [__filename, process.argv[2], name], { encoding: "utf8", timeout: 90000 });
    const good = child.status === 0;
    if (!good) failed++;
    console.log(`${good ? "ok  " : "FAIL"} ${name}: ${child.stdout.trim() || child.signal || child.stderr.trim().slice(0, 300)}`);
  }
  console.log(failed ? `FAIL own faceplate: ${failed} of ${Object.keys(CASES).length}` : `PASS own faceplate, ${Object.keys(CASES).length} cases`);
  process.exit(failed ? 1 : 0);
}
