// What each model's shipped keyboard map presses for a typed key, through the page's own functions
// (kbdScriptLines, kbdParse, kbdRun, calculatorKeyCode in web/app.js), without a browser.
// Reads {requests: [{model, face, family, keys: [[label, {keyCode, key, shift}]]}]} on stdin and
// writes {model: {label: [buttons]}}.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');

function slice(from, to) {
  const a = source.indexOf(from), b = source.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error(`web/app.js: ${from} ... ${to} not found`);
  return source.slice(a, b);
}
const code = [
  slice('const KMI_CHARACTERS', 'const hasCharacterBindings'),
  slice('const FIREFOX_KEYS', 'function sendCalculatorKey'),
  slice('const KBD_BLOCKS', '// Key names from the face'),
].join('\n');

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = {};
(async () => {
  for (const request of input.requests) {
    const dir = path.join(__dirname, '../web/calculators', request.family);
    const sandbox = {
      EMU: request.family, kmiScancodes: null, ASSET_DIR: dir, result: null, Mod: null,
      // the page has all files of a face in one folder
      fetchKmlText: async (name) => {
        for (const folder of [dir, path.join(dir, 'photo')]) try { return fs.readFileSync(path.join(folder, name), 'utf8'); } catch {}
        return null;
      },
      console,
    };
    vm.createContext(sandbox);
    vm.runInContext(`${code}\nconst hasCharacterBindings = () => EMU !== 'emu71';\n
      globalThis.run = async (face, keys) => {
        const script = kbdParse(await kbdScriptLines(face));
        kmiScancodes = script.scancodes;
        const buttons = {};
        for (const [label, k] of keys) {
          const event = { key: k.key, keyCode: k.keyCode, ctrlKey: false, altKey: false, shiftKey: !!k.shift,
                          altGraph: false, getModifierState: () => false };
          const scancode = calculatorKeyCode(event);
          buttons[label] = scancode === undefined ? [] :
            kbdRun(script, scancode, k.shift && script.scancodes.has(16) ? [16] : []);
        }
        return { buttons, scancodes: script.scancodes.size };
      };`, sandbox);
    const { buttons, scancodes } = await sandbox.run(request.face, request.keys);
    out[request.model] = { buttons, scancodes };
  }
  process.stdout.write(JSON.stringify(out));
})().catch((error) => { console.error(error); process.exit(1); });
