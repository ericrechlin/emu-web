// Exercise the actual UI functions with delayed files/storage, without WASM.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
function fixture(globals = {}) {
  let source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
  // Excise only the boot IIFE (it would start page work); everything else —
  // helpers like esc() that live between boot and runtimeReady — stays, so
  // the sandbox sees the production definitions it calls.
  const bootAt = source.indexOf('(async function boot()');
  const bootEnd = source.indexOf('})();', bootAt);
  assert.ok(bootAt > 0 && bootEnd > bootAt, 'boot IIFE not found');
  source = source.slice(0, bootAt) + source.slice(bootEnd + 5);
  const nodes = new Map();
  const files = new Map();
  const events = new Map(), forwarded = [];
  const node = () => ({getContext: () => ({}), disabled: true, textContent: '', dataset: {},
    style: {setProperty() {}, removeProperty() {}},
    options: [], value: '', checked: false, hidden: false, title: '',
    classList: {add() {}, remove() {}, toggle() {}, contains: () => true}, querySelector: selector => selector === "form" ? node() : null,
    setAttribute() {}, toggleAttribute() {}, getAttribute: () => null, hasAttribute: () => false,
    append(o) {this.options.push(o);}, prepend() {}, after() {}, closest: () => null, appendChild(o) {this.options.push(o);},
    insertBefore(o, next) {
      this.options = this.options.filter(x => x !== o);
      this.options.splice(next ? this.options.indexOf(next) : this.options.length, 0, o);
    }, addEventListener() {}});
  const printerTab = node();
  const document = {createElement: node, documentElement: node(), querySelector(selector) {
    if (selector === "main" || selector === "header") return node();
    if (selector === '[data-tab="printer"]') return printerTab;
    // The top bar's own buttons and their icons.
    if (selector.startsWith('#tabs button[data-tab=')) {
      const button = node(); button.querySelector = () => node(); return button;
    }
    return null;
  }, querySelectorAll: () => [],
    // Menus and Escape listen on the document: keep the calculator's window listeners.
    addEventListener(name, fn) {if (!events.has(name)) events.set(name, fn);},
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, node());
      return nodes.get(id);
    }};
  const served = new Map(), fetched = [];
  const context = vm.createContext({...globals, document,
    // Defined in index.html, beside the loading ring.
    faceFailed() {}, faceRecovered() {},
    // Pin the family: these tests stage emu42 assets, and the first-visit
    // default family is a product decision that must not change them.
    location: {pathname: '/', search: '?emu=emu42', href: 'http://localhost/?emu=emu42'}, URL, URLSearchParams,
    history: {replaceState() {}}, Blob,
    console: {warn() {}}, setTimeout, clearTimeout, setInterval: () => 1, performance, Uint8Array, Set, crypto: require('node:crypto').webcrypto,
    // A stub, not Node's real MessageChannel: real ports keep the event
    // loop (and so node --test) alive for the whole run.
    MessageChannel: class { constructor() {
      this.port1 = {onmessage: null};
      this.port2 = {postMessage() {}};
    } },
    requestAnimationFrame: () => {},
    ResizeObserver: class { observe() {} },
    MutationObserver: class { observe() {} },
    encodeURIComponent,
    Printer82240: class {},
    window: {addEventListener(name, fn) {events.set(name, fn);}, isSecureContext: false, matchMedia: () => ({matches: false})},
    // As a static host: the release (?v=) and content (?sha=) stamps of
    // fetchVersioned select nothing; responses can be cloned as the page does.
    fetch(url) {
      if (!String(url).startsWith('bundled-roms/')) throw Error('unexpected fetch');
      const file = String(url).split('?')[0];
      fetched.push(file);
      const body = served.get(file);
      const response = r => Object.assign(r, {clone: () => response({...r})});
      if (body === undefined) return Promise.resolve(response({ok: false, status: 404}));
      return Promise.resolve(typeof body === 'function' ? body() : body).then(b => response({ok: true, status: 200,
        json: async () => b, arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength)}));
    }});
  Object.assign(context.window, { document, ResizeObserver: context.ResizeObserver, setInterval: context.setInterval,
    requestAnimationFrame: context.requestAnimationFrame, clearTimeout, setTimeout });
  document.body = { addEventListener() {}, removeEventListener() {} };
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/sha256.js'), 'utf8'), context);
  vm.runInContext(source, context);
  const api = vm.runInContext(`({uploadState, rehydratePersisted, persistBytes, restartCalculator, sessionPath,
    status: () => $('status').textContent,
    install: m => {Mod = m;}, supersede: () => ++loadGen,
    touched: name => uploadedRoms.add(name),
    configureEngine, bundledRomIndex, onPrune: fn => {assetStore.prune = fn;},
    open: fn => {openStatePath = fn;}, skinButtonMap,
    wire: (codes = [49, 17]) => {kmiScancodes = new Set(codes); wireUI();},
    held: () => heldKeys.size,
    readSkin, kbdScriptLines, kbdParse, kbdRun,
    newModel, startModel, saveSession, openStatePath, importCustomKml,
    persistDrives, driveImage: stat => {
      configureEngine('emu71');
      Mod._emuDriveFlush = () => {};
      Mod.FS.readdir = () => ['disk.DAT'];
      Mod.FS.stat = () => stat;
    },
    storage: sync => {storageReady = true; Mod.FS.syncfs = sync; Mod._emuHasLcdDelay = () => 0;},
    deferRead: filename => {
      const read=fetchKmlText; let release, notify;
      const gate=new Promise(resolve=>release=resolve);
      const entered=new Promise(resolve=>notify=resolve);
      fetchKmlText=async name=>{if(name===filename){notify();await gate;}return read(name);};
      return {release, entered};
    },
    configure: (entries, active) => {catalog=entries; currentModel=active;
      $('skin').options=entries.map(m => ({value:m.kml})); $('skin').value=active?.kml || '';},
    select: kml => {$('skin').value=kml;},
    native: (name, fn) => {C[name]=fn;},
    exports: (kml, folder) => {Mod._getCurrentKml=()=>kml; Mod._getEmuDirectory=()=>folder; Mod._getCurrentModel=()=>79;},
    identity: () => ({kml:currentModel.kml, selected:$('skin').value, keys:[...(kmiScancodes || [])]})})`, context);
  vm.runInContext('configureEngine("emu42")', context);
  let syncCallback;
  api.install({ccall: (...args) => forwarded.push([args[0], args[3]]), FS: {
    mkdirTree() {}, mount() {},
    syncfs(populate, cb) {syncCallback = cb;},
    analyzePath: name => ({exists: files.has(name)}),
    writeFile: (name, bytes) => files.set(name, bytes),
    utime() {},
    readFile: name => {if (!files.has(name)) throw Error('missing'); return files.get(name);},
    readdir: () => ['.', '..', 'HP28S.ROM'],
    rename(from, to) { assert.ok(files.has(from)); files.set(to, files.get(from)); files.delete(from); },
    unlink: name => files.delete(name)
  }, _getCurrentFilename: () => '', _isDocumentAvailable: () => 0, _emuPrinterDrain: () => 0,
    _emuSaveRefused: () => 0, _emuDebuggerHolds: () => 0, UTF8ToString: x => x});
  return {api, files, events, forwarded, served, fetched, nodes, document, sync: err => syncCallback(err),
    run: code => vm.runInContext(code, context)};
}
const delayed = name => {
  let resolve;
  return {name, size: 10, arrayBuffer: () => new Promise(r => {resolve = r;}),
    finish: value => resolve(new Uint8Array([value]).buffer)};
};
test('later upload wins; stale reads never stage bytes or open a document', async () => {
  const {api, files} = fixture();
  const opened = [];
  api.open(async (name, label) => opened.push([name, label]));
  const old = delayed('old.e42'), latest = delayed('latest.e42');
  const a = api.uploadState(old), b = api.uploadState(latest);
  latest.finish(2); await b; old.finish(1); await a;
  assert.equal(opened.length, 1); assert.equal(opened[0][1], 'latest.e42');
  assert.equal(files.size, 0, 'non-active staging is removed');
});
test('model switch during file read cancels upload; read errors reach status', async () => {
  const {api, files} = fixture();
  api.open(async () => assert.fail('stale file opened'));
  const file = delayed('old.e42'); const pending = api.uploadState(file);
  api.supersede(); file.finish(1); await pending;
  assert.equal(files.size, 0);
  await api.uploadState({name: 'bad.e42', size: 10, arrayBuffer: async () => {throw Error('read denied');}});
  assert.match(api.status(), /read denied/);
});
test('late IDB population preserves newly uploaded ROM and blocks racing writes', async () => {
  const {api, files, sync} = fixture();
  const restoring = api.rehydratePersisted();
  assert.equal(await api.persistBytes('roms/HP28S.ROM', new Uint8Array([9])), false);
  assert.equal(files.size, 0);
  files.set('/persist/roms/HP28S.ROM', new Uint8Array([1]));
  files.set('/assets/calculators/HP28S.ROM', new Uint8Array([9]));
  api.touched('HP28S.ROM'); sync(null); await restoring;
  assert.deepEqual([...files.get('/assets/calculators/HP28S.ROM')], [9]);
});
test('button include traversal is cycle safe and subtracts background crop once', async () => {
  const {api, files} = fixture();
  files.set('/assets/calculators/test.kml', 'Background\n Offset 24 124\nEnd\nInclude "keys.kmi"\nInclude "keys.kmi"\n');
  files.set('/assets/calculators/keys.kmi', 'Button 53\n Offset 570 491\n Size 36 31\nEnd\nInclude "test.kml"\n');
  const map = await api.skinButtonMap('test.kml');
  assert.deepEqual(JSON.parse(JSON.stringify(map.byId)), {53: {x: 564, y: 382}});
});

test('production keyboard forwards raw codes once and releases on blur or focus change', () => {
  const {api, events, forwarded} = fixture(); api.wire();
  const event = {keyCode: 49, target: {}, getModifierState: () => false, preventDefault() {}};
  events.get('keydown')(event); events.get('keydown')(event);
  assert.equal(api.held(), 1);
  events.get('blur')(); assert.equal(api.held(), 0);
  assert.deepEqual(JSON.parse(JSON.stringify(forwarded)), [['emuKeyDown', [49]], ['emuKeyUp', [49]]]);
  events.get('keydown')(event);
  events.get('keyup')({...event, target: {tagName: 'INPUT'}});
  assert.equal(api.held(), 0, 'keyup releases despite focus moving to an input');
  events.get('keydown')({...event, target: {isContentEditable: true}});
  assert.equal(api.held(), 0);
  for (const tagName of ['INPUT','TEXTAREA','SELECT','BUTTON']) {
    events.get('keydown')({...event, target:{tagName}});
    assert.equal(api.held(),0,tagName+' must retain its own keyboard input');
  }
});

test('typed KMI aliases follow AltGr and release the original code after modifiers change', () => {
  const {api, events, forwarded} = fixture(); api.wire([49, 184]);
  const down = {key: "[", code: "Digit8", keyCode: 56, altKey: true, ctrlKey: true,
    getModifierState: name => name === "AltGraph", target: {}, preventDefault() {}};
  events.get('keydown')(down);
  events.get('keydown')({...down, repeat: true});
  events.get('keyup')({...down, key: "8", altKey: false, ctrlKey: false});
  events.get('keydown')({...down, getModifierState: () => false});
  assert.equal(api.held(), 0);
  assert.deepEqual(JSON.parse(JSON.stringify(forwarded)), [['emuKeyDown', [184]], ['emuKeyUp', [184]]]);
});

test('a hidden tab releases a held calculator key', () => {
  const {api, document, events, forwarded} = fixture(); api.wire();
  const event = {keyCode: 49, code: "Digit1", getModifierState: () => false, target: {}, preventDefault() {}};
  events.get('keydown')(event);
  document.hidden = true;
  events.get('visibilitychange')();
  events.get('keyup')(event);
  assert.equal(api.held(), 0);
  assert.deepEqual(JSON.parse(JSON.stringify(forwarded)), [['emuKeyDown', [49]], ['emuKeyUp', [49]]]);
});

test('state open uses exact alternate KML and its production allowlist', async () => {
  const {api, files} = fixture();
  const first={kml:'first.kml',model:'O'}, alternate={kml:'alternate.kml',model:'O'};
  api.configure([first,alternate],first);
  files.set('/assets/calculators/first.kml','Scancode 49\nEnd');
  files.set('/assets/calculators/alternate.kml','Scancode 50\nEnd');
  api.native('fileOpen',()=>1);api.exports('alternate.kml','assets/calculators/');
  assert.equal(await api.openStatePath('/tmp/test.e42','alternate'),true);
  assert.deepEqual(JSON.parse(JSON.stringify(api.identity())),
    {kml:'alternate.kml',selected:'alternate.kml',keys:[50]});
});
test('custom state identity preserves folder for nested keyboard includes', async () => {
  const {api, files} = fixture();api.configure([],null);
  files.set('/assets/calculators/custom-a/custom.kml','Include "keys.kmi"');
  files.set('/assets/calculators/custom-a/keys.kmi','Scancode 90\nEnd');
  api.native('fileOpen',()=>1);
  api.exports('document:/assets/calculators/custom-a|/assets/calculators/custom-a/custom.kml','/assets/calculators/custom-a');
  await api.openStatePath('/tmp/custom.e42','custom');
  assert.deepEqual(JSON.parse(JSON.stringify(api.identity())),
    {kml:'custom-a/custom.kml',selected:'custom-a/custom.kml',keys:[90]});
});
test('custom import releases keys acquired during upload before native replacement', async () => {
  const {api, files, events, forwarded} = fixture();api.configure([],null);api.wire();
  const upload=delayed('custom.kml'); const pending=api.importCustomKml([upload]);
  events.get('keydown')({keyCode:49,target:{},getModifierState:()=>false,preventDefault(){}});
  api.native('fileNew',(kml,folder)=>{
    assert.equal(api.held(),0);assert.equal(forwarded.at(-1)[0],'emuKeyUp');
    assert.match(kml,/^document:/);api.exports(kml,folder);
    files.set(folder+'/custom.kml','Scancode 90\nEnd');return 1;
  });
  upload.finish(1);await pending;
  assert.deepEqual(JSON.parse(JSON.stringify(api.identity().keys)),[90]);
});
test('missing ROM and rejected native New restore the running selection and allowlist', async () => {
  const {api,files}=fixture();
  const old={kml:'old.kml',rom:'old.rom',model:'O'}, bad={kml:'bad.kml',rom:'bad.rom',model:'O'};
  api.configure([old,bad],old);api.wire();api.select(bad.kml);
  await api.newModel(bad.kml);
  assert.equal(api.identity().selected,old.kml);
  files.set('/assets/calculators/bad.rom',new Uint8Array([0]));
  api.native('fileNew',()=>0);api.select(bad.kml);await api.newModel(bad.kml);
  assert.deepEqual(JSON.parse(JSON.stringify(api.identity())),{kml:old.kml,selected:old.kml,keys:[49,17]});
});

test('pending committed skin map survives failed New/Open and only a new identity supersedes it', async () => {
  const {api,files}=fixture();
  const old={kml:'old.kml',rom:'rom',model:'O'};
  const next={kml:'next.kml',rom:'rom',model:'O'};
  const missing={kml:'missing.kml',rom:'absent',model:'O'};
  const newer={kml:'newer.kml',rom:'rom',model:'O'};
  api.configure([old,next,missing,newer],old);
  files.set('/assets/calculators/rom',new Uint8Array([0]));
  files.set('/assets/calculators/next.kml','Include "slow.kmi"');
  files.set('/assets/calculators/slow.kmi','Scancode 90\nEnd');
  files.set('/assets/calculators/newer.kml','Scancode 51\nEnd');
  api.native('fileNew',()=>1); api.native('fileOpen',()=>0);
  const delay=api.deferRead('slow.kmi');
  const pending=api.newModel(next.kml); await delay.entered;
  await api.newModel(missing.kml); await api.openStatePath('/tmp/bad.e42','bad');
  delay.release();await pending;
  assert.deepEqual(JSON.parse(JSON.stringify(api.identity())),{kml:next.kml,selected:next.kml,keys:[90]});
  const second=api.deferRead('slow.kmi');
  const stale=api.newModel(next.kml);await second.entered;
  await api.newModel(newer.kml);second.release();await stale;
  assert.deepEqual(JSON.parse(JSON.stringify(api.identity())),{kml:newer.kml,selected:newer.kml,keys:[51]});
});

// ---- bundled ROMs ---------------------------------------------------------
const sha256 = bytes => require('node:crypto').createHash('sha256').update(bytes).digest('hex');
function bundledFixture(bytes, indexBytes = bytes) {
  const f = fixture();
  const entry = {kml: 'a.kml', rom: 'HP.ROM', model: 'O', title: 'A'};
  f.api.configure([entry], null);
  f.files.set('/assets/calculators/a.kml', 'Scancode 49\nEnd');
  f.served.set('bundled-roms/emu42/index.json', {roms: {'HP.ROM': {bytes: indexBytes.length, sha256: sha256(indexBytes)}}});
  f.served.set('bundled-roms/emu42/HP.ROM', bytes);
  f.api.native('fileNew', () => 1);
  f.api.exports('a.kml', '');
  return {...f, entry};
}

test('bundled ROM is verified and staged only when the user has none', async () => {
  const bundled = new Uint8Array([1, 2, 3]);
  const {api, files, fetched, nodes, entry} = bundledFixture(bundled);
  await api.newModel(entry.kml);
  assert.deepEqual([...files.get('/assets/calculators/HP.ROM')], [1, 2, 3]);
  assert.equal(nodes.get('status').dataset.romSource, 'bundled');
  assert.ok(fetched.includes('bundled-roms/emu42/HP.ROM'));
});

test('a user ROM always wins: the bundled copy is never fetched over it', async () => {
  const {api, files, fetched, entry} = bundledFixture(new Uint8Array([1, 2, 3]));
  files.set('/assets/calculators/HP.ROM', new Uint8Array([9]));
  await api.newModel(entry.kml);
  assert.deepEqual([...files.get('/assets/calculators/HP.ROM')], [9]);
  assert.ok(!fetched.includes('bundled-roms/emu42/HP.ROM'));
});

test('a bundled ROM that fails its hash is refused and the model does not start', async () => {
  const {api, files, entry} = bundledFixture(new Uint8Array([1, 2, 4]), new Uint8Array([1, 2, 3]));
  let started = false;
  api.native('fileNew', () => { started = true; return 1; });
  await api.newModel(entry.kml);
  assert.equal(files.has('/assets/calculators/HP.ROM'), false);
  assert.equal(started, false);
  assert.match(api.status(), /integrity check/);
});

test('a ROM uploaded while the bundled one downloads is kept', async () => {
  let release;
  const gate = new Promise(r => { release = r; });
  const bundled = new Uint8Array([1, 2, 3]);
  const {api, files, served, entry} = bundledFixture(bundled);
  served.set('bundled-roms/emu42/HP.ROM', () => gate.then(() => bundled));
  const pending = api.newModel(entry.kml);
  await new Promise(r => setTimeout(r, 0));
  files.set('/assets/calculators/HP.ROM', new Uint8Array([7]));   // what addRomFiles writes
  release();
  await pending;
  assert.deepEqual([...files.get('/assets/calculators/HP.ROM')], [7]);
});

test('refused and superseded New preserve the saved model, successful New removes it', async () => {
  const {api, files, sync} = fixture();
  const entry = {kml: 'new.kml', modelId: '42S', title: '42S'};
  const saved = api.sessionPath(entry.modelId);
  const snapshot = new Uint8Array([12, 34]);
  api.configure([entry], entry);
  files.set(saved, snapshot);
  // An unavailable dependency fails before native New.
  assert.equal(await api.restartCalculator(entry), false);
  assert.equal(files.get(saved), snapshot);
  files.set('/assets/calculators/new.kml', 'Include "slow.kmi"');
  files.set('/assets/calculators/slow.kmi', 'Scancode 49\nEnd');
  api.native('fileNew', () => 0);
  assert.equal(await api.restartCalculator(entry), false);
  assert.equal(files.get(saved), snapshot);
  api.native('fileNew', () => 1);
  const delay = api.deferRead('slow.kmi');
  const superseded = api.restartCalculator(entry);
  await delay.entered;
  api.supersede();
  delay.release();
  assert.equal(await superseded, false);
  assert.equal(files.get(saved), snapshot);

  const success = api.restartCalculator(entry);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(files.has(saved), false);
  sync(null);
  assert.equal(await success, true);
});

test('a failed resume keeps the old session safe from autosave, even if backup fails', async () => {
  for (const error of [null, Error('quota')]) {
    const {api, files} = fixture();
    const model = {modelId: '42S', kml: '42.kml', title: 'HP-42S'};
    const saved = api.sessionPath(model.modelId);
    const backup = saved.replace('.e42', '.set-aside.e42');
    const original = new Uint8Array([42]);
    files.set(saved, original);
    files.set('/assets/calculators/42.kml', 'Scancode 49\nEnd');
    api.configure([model], null);
    api.storage((populate, done) => done(error));
    api.native('fileOpen', () => 0);
    api.native('docAvail', () => true);
    api.native('fileNew', () => { assert.equal(error, null); return 1; });
    api.native('fileSaveAs', file => { files.set(file, new Uint8Array([99])); return 1; });
    assert.equal(await api.startModel(model), !error);
    if (error) {
      assert.equal(files.get(saved), original);
      assert.equal(files.has(backup), false);
    } else {
      assert.equal(await api.saveSession(), true);
      assert.equal(files.get(saved)[0], 99);
      assert.equal(files.get(backup), original);
    }
  }
});

test('a custom skin cannot replace a running calculator when its checkpoint fails', async () => {
  const {api, files} = fixture();
  const active = {modelId: '42S', kml: '42.kml'};
  api.configure([active], active);
  api.storage((populate, done) => done(Error('quota')));
  api.native('docAvail', () => true);
  api.native('fileSaveAs', file => { files.set(file, new Uint8Array([7])); return 1; });
  api.native('fileNew', () => assert.fail('replaced unsaved calculator'));
  const upload = delayed('custom.kml');
  const pending = api.importCustomKml([upload]);
  upload.finish(1);
  await pending;
  assert.match(api.status(), /could not save/);
  assert.equal(api.identity().kml, active.kml);
});

test('a drive save includes the calculator after a file moves into memory', async () => {
  for (const model of ['50g', '71B']) {
    const {run, api, files} = fixture();
    if (model === '71B') api.driveImage({size: 1024, mtime: new Date(200)});
    else api.configureEngine('emu48');
    const path = api.sessionPath(model);
    const active = {modelId: model, kml: 'test.kml'};
    api.configure([active], active);
    api.native('docAvail', () => true);
    api.native('model', () => 'Q');
    files.set(path, Uint8Array.of(1));
    api.native('fileSaveAs', file => { files.set(file, Uint8Array.of(2)); return 1; });
    run(`
      Mod.sessionFiles = {timeOf: () => 100, underway: () => undefined};
      Mod._emuCardsDescribe = () => '{"cards":0}';
      Mod._emuSdCardWrites = () => 1;
      Mod._emuSdCardImage = () => SD_DIR + '/card.img';
      Mod.FS.stat = () => ({size: 1024, mtime: new Date(200)});
    `);
    const saved = [];
    api.storage((_, done) => { saved.push(files.get(path)[0]); done(null); });
    assert.ok(await run(model === '71B' ? 'persistDrives(true)' : 'persistSdWrites(true)'), model);
    assert.deepEqual(saved, [2], model);

    // Another move finishes after the snapshot, while a preceding transaction
    // still holds the queue. The file system will see the second deletion.
    run('let release; persistQueue = new Promise(f => {release = f;})');
    const saving = api.saveSession();
    api.native('fileSaveAs', file => { files.set(file, Uint8Array.of(3)); return 1; });
    run(`
      Mod._emuSdCardWrites = () => 2;
      Mod.FS.stat = () => ({size: 1024, mtime: new Date(300)});
      release();
    `);
    assert.ok(await saving);
    assert.deepEqual(saved, [2, 3], model);

    // A different faceplate still displays the same running calculator.
    run('persistQueue = new Promise(f => {release = f;})');
    const changing = api.saveSession();
    api.native('fileSaveAs', file => { files.set(file, Uint8Array.of(4)); return 1; });
    run(`
      Mod._emuSdCardWrites = () => 3;
      Mod.FS.stat = () => ({size: 1024, mtime: new Date(400)});
      ++identityGen;
      release();
    `);
    assert.ok(await changing);
    assert.deepEqual(saved, [2, 3, 4], model);
  }
});

test('HP-IL retries an unchanged image after a failed sync and skips it after success', async () => {
  const {api} = fixture();
  api.driveImage({size: 1024, mtime: new Date(123)});
  let attempts = 0;
  api.storage((populate, done) => done(++attempts === 1 ? Error('quota') : null));
  await api.persistDrives();
  await api.persistDrives();
  await api.persistDrives();
  assert.equal(attempts, 2);
});

test('a missing bundled ROM index can be retried without switching models', async () => {
  const {api, served, fetched} = fixture();
  const path = 'bundled-roms/emu42/index.json';
  assert.equal(Object.keys(await api.bundledRomIndex()).length, 0);
  const roms = {'HP42S.ROM': {sha256: 'abc'}};
  served.set(path, {roms});
  assert.deepEqual(await api.bundledRomIndex(), roms);
  assert.deepEqual(fetched, [path, path]);
});

test('a late ROM index prunes only the family that requested it', async () => {
  const {api, served} = fixture();
  const pruned = [];
  api.onPrune(prefix => pruned.push(prefix));
  let release;
  served.set('bundled-roms/emu42/index.json', () => new Promise(done => { release = done; }));
  const pending = api.bundledRomIndex();
  await new Promise(done => setImmediate(done));
  api.configureEngine('emu71');
  release({roms: {'HP42S.ROM': {sha256: 'abc'}}});
  await pending;
  assert.deepEqual(pruned, ['bundled-roms/emu42/']);
  assert.equal(Object.keys(await api.bundledRomIndex()).length, 0);
});

test('HP-28C selects the default keyboard and distinguishes equals from plus', async () => {
  const {api, files} = fixture();
  for (const name of ['keyb28.kmi', 'kb28-us.kmi']) {
    const kmi = fs.readFileSync(path.join(__dirname, '../web/calculators/emu28', name), 'latin1');
    files.set(`/assets/calculators/${name}`, kmi);
  }
  files.set('/assets/calculators/kb28-gr.kmi', 'Scancode 208\n Map 208 10\nEnd');
  const script = api.kbdParse(await api.kbdScriptLines('keyb28.kmi'));
  assert.deepEqual([...api.kbdRun(script, 8, [])], [35]);
  assert.deepEqual([...api.kbdRun(script, 9, [])], [21]);
  assert.deepEqual([...api.kbdRun(script, 187, [])], [163]);
  assert.deepEqual([...api.kbdRun(script, 187, [16])], [75]);
  assert.deepEqual([...api.kbdRun(script, 16, [])], []);
  const {codes} = await api.readSkin('keyb28.kmi');
  assert.equal(codes.has(9), true);
  assert.equal(codes.has(208), false);
});

test('Firefox numbers ;, = and - like the other browsers', () => {
  const {run} = fixture();
  // Firefox's keyCode for the key, and the one the skins' tables use.
  for (const [firefox, table, key] of [[59, 186, ';'], [61, 187, '='], [171, 187, '+'], [173, 189, '-']]) {
    const event = `({keyCode: ${firefox}, key: ${JSON.stringify(key)}, ctrlKey: false, altKey: false, getModifierState: () => false})`;
    assert.equal(run(`kmiScancodes = new Set([186, 187, 189]); calculatorKeyCode(${event})`), table, key);
  }
});

function saved42() {
  // The page reads preferences on startup. Supply the storage object before
  // that first read, just as the browser does, including in a warm VM.
  const tab = fixture({atob, btoa, localStorage: Object.create({
    getItem(k) { return this[k] ?? null; }, setItem(k,v) { this[k]=v; }, removeItem(k) { delete this[k]; }
  })});
  tab.run(`
    currentModel = {modelId: '42S', kml: '42.kml'};
    storageReady = true;
    C.docAvail = () => true;
    const key = checkpointKey(EMU, '42S'), path = sessionPath('42S');
    const stamps = new Map([[path, 100]]);
    Mod.FS.writeFile(path, Uint8Array.of(1));
    Mod.FS.stat = file => ({mtime: new Date(stamps.get(file))});
    Mod.FS.utime = (file, a, m) => stamps.set(file, m);
    Mod.FS.analyzePath = file => ({exists: stamps.has(file), object: {mtime: stamps.get(file)}});
    addOwnTimes(path, 100);
  `);
  return tab;
}

test('a quick calculator copy survives without either database write, with its own disk changes', () => {
  for (const cut of ['close', 'next note', 'already stored', 'another tab', 'bad block', 'quota']) {
    const {run} = saved42();
    run(`
      configureEngine('emu48');
      C.model = () => 'Q';
      const image = SD_DIR + '/work.img', slot = checkpointKey(EMU, '50g');
      Mod._emuSdCardImage = () => image;
      const base = new Uint8Array(BLOCK * 3).fill(7), changed = base.slice();
      changed[BLOCK] = 9;
      Mod.sessionFiles = { timeOf: file => file === image ? 100 : 0, imageAt: () => ({
        sum: cardSum(base), blocks: typeof imageBlocks === 'function' && imageBlocks(base)
      }) };
      const read = Mod.FS.readFile;
      Mod.FS.readFile = path => read(path).slice();
      Mod.FS.writeFile(image, changed);
      stamps.set(image, 200);
      const mode = '${cut}', put = localStorage.setItem;
      if (mode === 'quota') localStorage.setItem = (k,v) => {
        if (k.includes('follows') && v.length > 200) throw Error('full');
        put.call(localStorage, k, v);
      };
      writeCheckpoint(slot, Uint8Array.of(2), 200, '100:');
      const first = readPref(slot);
      if (mode === 'next note') {
        changed[BLOCK] = 10;
        writeCheckpoint(slot, Uint8Array.of(3), 300, '100:');
        writePref(slot, first); // interrupted after the note, before the calculator
      }
      if (mode === 'bad block') {
        const k = followsKey(slot);
        writePref(k, readPref(k).replace(checkpointData(changed.subarray(BLOCK, 2 * BLOCK)), 'AA=='));
      }
      const disk = base.slice();
      if (mode === 'already stored') disk[BLOCK] = 9;
      if (mode === 'another tab') disk[0] = 8;
      Mod.FS.writeFile(image, disk);
      let warning = '';
      askDialog = (_, text) => { warning = text; };
      restoreCheckpoints();
    `);
    assert.equal(run("Mod.FS.readFile(sessionPath('50g'))[0]"), 2, cut);
    const refused = ['another tab', 'bad block', 'quota'].includes(cut);
    assert.equal(run('Mod.FS.readFile(image)[0]'), cut === 'another tab' ? 8 : 7, cut);
    assert.equal(run('Mod.FS.readFile(image)[BLOCK]'), refused ? 7 : 9, cut);
    assert.equal(run('warning.includes("SD card")'), refused, cut);
  }
});

test('a second restore after a failed write keeps the only durable copy', async () => {
  const {run} = saved42();
  await run(`
    Mod.FS.syncfs = (_, done) => done(Error('quota'));
    Mod.sessionFiles = {timeOf: () => 100, fromElsewhere: async () => null};
    writeCheckpoint(key, Uint8Array.of(2), 200, '100');
  `);
  assert.equal(run('storedCheckpoint(key).timestamp'), 200);
  await run('restoreCheckpoints(); persistQueue');
  assert.equal(run('Mod.FS.readFile(path)[0]'), 2);
  assert.equal(run('storedCheckpoint(key).timestamp'), 200);
  await run(`
    currentModel = null;
    stageFiles = async () => 'ROM unavailable';
    loadFailed = () => false;
    startModel({modelId:'42S', kml:'42.kml'})
  `);
  assert.equal(run('storedCheckpoint(key)?.timestamp'), 200);
  await run(`
    stamps.set(path, 100);
    Mod.FS.writeFile(path, Uint8Array.of(1));
    Mod.FS.syncfs = (_, done) => done(null);
    restoreCheckpoints();
    persistQueue
  `);
  assert.equal(run('Mod.FS.readFile(path)[0]'), 2);
  assert.ok(!run('storedCheckpoint(key)'));
});

test('a proposed timestamp never gives a second tab ownership of a save', async () => {
  const path = '/persist/sessions/emu42-42S.e42';
  let stored;
  function open(value) {
    const {run, api, files} = saved42();
    // One record, with the index read before the speculative put. An abort
    // rolls back that put and the page retries in a new transaction.
    const db = {transaction() {
      const before = stored;
      let aborted = false;
      const tx = {abort() { aborted = true; }, objectStore() { return store; }};
      const store = {transaction: tx, index: () => ({getAllKeys(date) {
        const request = {result: +before.timestamp === +date ? [path] : []};
        queueMicrotask(() => request.onsuccess());
        return request;
      }})};
      setImmediate(() => {
        if (!aborted) return tx.oncomplete();
        stored = before;
        tx.onabort({type:'abort', preventDefault() {}, target:{error:null}});
      });
      return tx;
    }};
    const stamp = () => run('Mod.FS.stat(path).mtime');
    run(`idb => {
      Mod.sessionFiles = sessionFileSystem(idb);
      Mod.FS.syncfs = (populate, done) => Mod.sessionFiles.syncfs({mountpoint:PERSIST}, populate, done);
      Mod.FS.syncfs(true, () => {});
    }`)({
      syncfs: (_, pop, done) => done(null),
      getDB: (_, done) => done(null, db),
      getLocalSet: (_, done) => done(null, {entries:{[path]:{timestamp:stamp()}}}),
      loadLocalEntry: (p, done) => done(null, {timestamp:stamp(), contents:files.get(p)}),
      storeLocalEntry: (p, entry, done) => { files.set(p, entry.contents); done(null); },
      loadRemoteEntry: (_, p, done) => done(null, stored),
      storeRemoteEntry: (_, p, entry, done) => { stored=entry; done(null); }
    });
    api.native('fileSaveAs', f => { files.set(f, Uint8Array.of(value)); return 1; });
    return clock => run('Date.now = () => ' + clock + '; saveSession()');
  }
  for (const [one, two] of [[200,201], [200,200], [80,90]]) {
    stored = {timestamp:new Date(100), contents:Uint8Array.of(1)};
    const first = open(2), second = open(3);
    assert.equal(await first(one), true);
    assert.equal(await second(two), false, 'clocks ' + [one,two]);
    assert.equal(stored.contents[0], 2);
    assert.equal(await first(one + 10), true);
  }
});

function wirePointer(tab) {
  const actions = new Map();
  Object.assign(tab.nodes.get('screen'), {focus() {}, setPointerCapture() {}, width:100, height:100,
    getBoundingClientRect: () => ({left:0, top:0, width:100, height:100}),
    addEventListener(name, fn) { if (!actions.has(name)) actions.set(name, fn); }});
  tab.api.wire();
  tab.run('const navigator = {}; Mod._emuIsButton = () => 1');
  return () => {
    const click = {pointerId:1, button:0, clientX:7, clientY:7, preventDefault() {}};
    actions.get('pointerdown')(click);
    actions.get('pointerup')(click);
  };
}

test('a click while another family downloads cannot be lost at close', async () => {
  const tab = saved42(), click = wirePointer(tab), {run} = tab;
  await run(`
    let live = 1, closed, saved, finish;
    Mod.FS.syncfs = (_, done) => { saved=Mod.FS.readFile(path)[0]; done(null); };
    C.fileSaveAs = f => { Mod.FS.writeFile(f, Uint8Array.of(live)); return 1; };
    C.buttonDown = () => { live=7; return 1; };
    Mod.ccall = name => { if (name==='emuFileClose') { closed=live; return 1; } };
    loadEngine = () => new Promise(resolve => { finish=resolve; });
    activateEngine = async () => configureEngine('emu48');
    startDefault = async () => true;
    syncMenus = () => {};
    const switching = switchEmulator('emu48','50g');
    persistQueue
  `);
  click();
  await run('finish({}); switching');
  run('clearTimeout(regularSave.timer)');
  assert.ok(run('closed'));
  assert.equal(run('closed'), run('saved'));
});

test('terminal keys, clickable hints and short keyboard pastes queue a save', async () => {
  const tab = fixture(), click = wirePointer(tab), {run, events} = tab;
  run(`
    Mod._emuIsAsleep = Mod._isDocumentAvailable = () => 1;
    Mod.sessionFiles = {fromElsewhere:async () => null};
    Mod.ccall = n => ['emuTerminalKeyDown', 'emuTerminalHintDown'].includes(n) ? 1 : 0;
    configureEngine('emu71');
    terminalFace = true; terminal.dos = 1;
    currentModel = {modelId:'71B', kml:'real71b-terminal.kml'};
    storageReady = true;
    let prompted = false;
    askDialog = async () => { prompted = true; return null; };
  `);
  function queued() {
    const changed = run('calculatorUsed && !!regularSave.timer');
    run('clearTimeout(regularSave.timer); regularSave.timer=0; calculatorUsed=false');
    return changed;
  }
  const key = {key:'1', keyCode:49, code:'Digit1', target:{}, preventDefault() {}, getModifierState:()=>false};
  events.get('keydown')(key);
  assert.ok(run('terminalHeld.has(49)'));
  events.get('keyup')(key);
  const replace = await run('mayReplace(currentModel, "other.e71", loadGen)');
  const dos = queued();
  click();
  const hint = queued();
  await run(`
    configureEngine('emu48'); currentModel = {modelId:'39G'};
    terminalFace = false;
    window.removeEventListener = () => {};
    Mod._emuButtonGeometry = () => '[[92,40,40,20,20]]';
    window.prompt = () => '1';
    $('b-paste').onclick()
  `);
  const paste = queued();
  assert.match(tab.api.status(), /pasted 1/);
  assert.deepEqual({dos,hint,paste}, {dos:true,hint:true,paste:true});
  assert.equal(replace, null);
  assert.ok(run('prompted'));
});

test('HP-IL keeps a Download warning through failed writes until a retry succeeds', async () => {
  const {run, api, document, files} = fixture();
  let writes = 0, saved;
  api.driveImage({mtime:new Date(100), size:131072});
  api.storage((_, done) => {
    if (++writes < 3) return done(Error('quota'));
    saved = files.get(run('diskPath')).slice();
    done(null);
  });
  const node = document.createElement;
  document.createElement = () => Object.defineProperty(Object.assign(node(), {add() {}}), 'id', {
    set(name) { document.getElementById(name).element = this; }
  });
  await run(`
    const Option = function() {};
    $('hpil-drives').replaceChildren = () => {};
    let diskPath = '';
    Mod.FS.readdir = () => diskPath ? ['work.DAT'] : [];
    Mod._emuDriveStatus = () => 1;
    Mod.ccall = (name, _, types, args) => {
      if (name !== 'emuDriveCreate') return;
      diskPath = args[1];
      Mod.FS.writeFile(diskPath, new Uint8Array(131072));
      return 1;
    };
    driveStatus = d => ({attached:d===0 && !!diskPath, defaultSectors:512, path:diskPath, sectors:512});
    textDialog = async () => 'work.DAT';
    hpilSizes = [];
    renderDrives();
    $('drive-create-0').element.onclick()
  `);
  await run('driveSync');
  const message = () => run("$('drive-message').textContent");
  assert.match(message(), /Download/);
  await run('persistDrives().then(tellDriveNews)');
  assert.match(message(), /Download/);
  await run('persistDrives().then(tellDriveNews)');
  assert.equal(writes, 3);
  assert.equal(saved.length, 131072);
  assert.equal(message(), '');
});

test('a drop belongs to the calculator that received it even before the signature arrives', async () => {
  const {run, api, document} = fixture();
  let drop, release;
  document.getElementById('face-frame').addEventListener = (type, fn) => { if (type === 'drop') drop = fn; };
  api.configureEngine('emu48');
  api.wire();
  run(`
    currentModel = {modelId:'48GX'};
    C.docAvail = () => true;
    let received;
    Mod.ccall = name => { if (name==='emuObjectLoad') { received=currentModel.modelId; return 1; } };
  `);
  const bytes = Buffer.from('HPHP48-R');
  const file = {name:'list.hp', size:bytes.length, arrayBuffer:async () => Uint8Array.from(bytes).buffer,
    slice:(start,end) => ({arrayBuffer:() => new Promise(resolve => {
      release = () => resolve(Uint8Array.from(bytes.slice(start,end)).buffer);
    })})};
  const event = {dataTransfer:{files:[file]}};
  const pending = drop(event);
  run("++loadGen; ++identityGen; currentModel={modelId:'48G'}");
  release();
  await pending;
  run('clearTimeout(regularSave.timer)');
  assert.equal(run('received'), undefined);
  file.slice = () => ({arrayBuffer:async () => { throw Error('read denied'); }});
  await drop(event);
  assert.match(api.status(), /read denied/);
});

test('Retry leaves other service workers on the same origin alone', async () => {
  const {run} = fixture();
  await run(`
    const removed = [], origin = 'https://example.org';
    const registration = (path, script) => ({scope:origin+path, active:{scriptURL:origin+path+script},
      unregister:async () => removed.push(path+script)});
    const regs = [registration('/notes/','offline.js'), registration('/emu/','coi-sw.js')];
    const navigator = {serviceWorker:{getRegistrations:async () => regs}};
    Object.assign(location,{href:origin+'/emu/?build=threads', pathname:'/emu/', search:'?build=threads',
      hash:'', replace() {}});
    retryIsolation()
  `);
  assert.equal(run('removed.join()'), '/emu/coi-sw.js');
  await run("regs[1] = registration('/emu/', 'other.js'); retryIsolation()");
  assert.equal(run('removed.join()'), '/emu/coi-sw.js');
});

test('SD import preserves a full-length image name and still fits the suffix on collision', async () => {
  const {run, api, files} = fixture();
  api.configureEngine('emu48');
  api.storage((_, done) => done(null));
  await run(`
    C.docAvail = () => true;
    C.model = () => 'Q';
    Mod._emuSdCardImage = () => '';
    Mod.ccall = () => 1;
    const Option = function(label,value) { this.value = value; };
    Object.assign($('sd-image'), {replaceChildren(o) { this.options=[o]; }, add(o) { this.options.push(o); }});
    $('sddlg').open = true;
    const name = 'x'.repeat(60)+'.img';
    $('f-sd').files = [{name, size:16*SD_MIB, arrayBuffer:async () => new ArrayBuffer(1)}];
    wireSdCards();
    $('f-sd').onchange()
  `);
  assert.ok(files.has(run('SD_DIR + "/" + name')));
  run("sdLibrary = () => [name]");
  const second = run("freeSdName(name.slice(0,-4))");
  assert.match(second, /^x{58}-2\.img$/);
});

test('a missed END LINE on the 95th character of the last line is reported', async () => {
  const {run} = fixture();
  const result = await run(`
    configureEngine('emu71');
    C.displayOn = C.docAvail = () => true;
    Mod._emuDbgRegs = () => 0;
    Mod.HEAPU8 = new Uint8Array(1024);
    let text, display = '>', cursor = 1;
    Mod.ccall = (name, _, types, args) => {
      if (name === 'emuMemRead') {
        const [address, count] = args;
        let data = address === 0x2F47E ? String.fromCharCode(cursor)
          : address === 0x2F479 ? String.fromCharCode(0)
          : display.padEnd(96).slice((address - 0x2F480) / 2);
        return [...data.slice(0, count / 2)].map(c => c.charCodeAt(0).toString(16)
          .padStart(2,'0').split('').reverse().join('')).join('');
      }
      if (name === 'emuSetPasteText') text = args[0];
      if (name === 'emuStackPaste') { display = '>' + text; cursor = Math.min(95, display.length); }
    };
    tapEndLine71 = async () => {
      if (text.length < 95) { display = '>'; cursor = 1; }
      return 'rests';
    };
    rest71 = beginLoad = async () => true;
    endLoad = loadReportClosed = async () => {};
    canvas.focus = $('loaddlg').showModal = () => {};
    paste71('10 REM FIRST\\n20 REM ' + 'Y'.repeat(88))
  `);
  assert.equal(result, false);
  assert.match(run("$('load-report').textContent"), /stopped at line 2/);
  assert.equal(run('shown71()'), '>20 REM ' + 'Y'.repeat(88));
});
