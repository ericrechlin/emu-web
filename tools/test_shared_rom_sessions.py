#!/usr/bin/env python3
"""Exercise the installed model picker, native state loader, and skin memory."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

import topbar_controls
from browser_helpers import finish_memory_recovery, stack, stack_x, upload_state


ROM39 = ('39G', '40G', '39g+', '39gs', '40gs')
ROM49 = ('48gII', '49g+', '49G', '50g')
TYPES = dict.fromkeys(ROM39, 'E') | dict(zip(ROM49, '2QXQ')) | {'48SX': 'S', '48GX': 'G'}
# A sample: two models on each shared ROM, and the two that share none.
PAIRS = [('39G', '40gs'), ('49g+', '50g'), ('48SX', '48GX')]
# Saves the running calculator as if it had been saved with the faceplate KML; returns the file.
RENAMED = '''async ([id, kml]) => {
  if (!await saveSession()) throw Error('could not save ' + id);
  const current = Mod.FS.readFile(sessionPath(id));
  const length = new DataView(current.buffer, current.byteOffset).getUint32(16, true);
  const name = new TextEncoder().encode(kml);
  const bytes = new Uint8Array(current.length - length + name.length);
  bytes.set(current.subarray(0, 16));
  new DataView(bytes.buffer).setUint32(16, name.length, true);
  bytes.set(name, 20);
  bytes.set(current.subarray(20 + length), 20 + name.length);
  writePref('emu48:kml:' + id, kml);
  writePref('emu48:session:' + id, kml);
  if (!await persistBytes(`sessions/emu48-${id}.e48`, bytes)) throw Error('could not stage the session');
  return Array.from(bytes);
}'''


def ready(page, model):
    page.wait_for_function('''id => globalThis.__emuwebReady && C.docAvail() &&
      currentModel?.modelId === id && kmiScancodes && !emulatorSwitchPending && Mod._getState() === 0''', arg=model)


def pick(page, model):
    page.locator('#calc').select_option('emu48/' + model)
    ready(page, model)


def model_check(page, model, kml, landscape, reloaded=True):
    actual = page.evaluate(r'''() => {
      const log = C.kmlLog();
      return {
        kml: currentModel.kml, nativeKml: Mod.UTF8ToString(Mod._getCurrentKml()).split(/[|/]/).at(-1),
        model: C.model(), cls: Number(log.match(/Calculator Class : ([0-9]+)/)?.[1] || 0),
        ir: parseInt(cc('emuMemRead', 'string', ['number', 'number'], [0x11a, 1]), 16) & 8,
        landscape: canvas.width > canvas.height,
        variants: [...$('skin').options].map(o => catalog.find(e => e.kml === o.value)?.modelId),
        patch: (log.match(/Patch (hp49-[0-9]+\.gpatch) loaded\./) || [])[1],
        firmware: stagedFirmware.get(currentModel.rom),
      };
    }''')
    assert actual['kml'] == actual['nativeKml'] == kml, (model, actual)
    assert actual['model'] == TYPES[model], (model, actual)
    assert actual['landscape'] == landscape, (model, actual)
    assert set(actual['variants']) == {model}, (model, actual)
    if model in ROM39:
        class_ = 40 if model.startswith('40') else 39
        assert actual['cls'] == class_, (model, actual)
        page.wait_for_function('''bit =>
          (parseInt(cc('emuMemRead', 'string', ['number', 'number'], [0x11a, 1]), 16) & 8) === bit''',
                               arg=8 if class_ == 40 else 0)
    if model in ROM49:
        revision = '1196' if model == '49G' else '215'
        assert actual['firmware'] == f'rom-{revision}.49g', (model, actual)
        observed, expected = page.evaluate("""async name => [
          sha256HexSync(Mod.FS.readFile(ASSET_DIR + '/rom.49g')),
          (await bundledRomIndex())[name].sha256
        ]""", actual['firmware'])
        assert observed == expected, (model, actual, observed, expected)
        if reloaded:
            expected_patch = f'hp49-{revision}.gpatch'
            if revision == '215' and actual['patch'] == 'hp49-210.gpatch':
                # On reopening, the core tries the first patch that gives
                # the saved fingerprint. Require identical changes, down
                # to the last nibble, after the two different ROM digests.
                assert page.evaluate(r"""names => {
                    const records = names.map(name => Mod.FS.readFile(ASSET_DIR + '/' + name,
                        {encoding: 'utf8'}).split(/\r?\n/).slice(1).join('\n'));
                    return records[0].startsWith('@') && records[0] === records[1];
                }""", [actual['patch'], expected_patch]), (model, actual)
            else:
                assert actual['patch'] == expected_patch, (model, actual)
            print(f"{model}: {actual['firmware']} {observed}, {actual['patch']}", flush=True)


def matrix(page, base, build, output):
    page.goto(f'{base}/?build={build}#39g', wait_until='domcontentloaded')
    ready(page, '39G')
    remembered = {}
    for i, model in enumerate(m for pair in PAIRS for m in pair):
        pick(page, model)
        stem = 'real' + model.lower().replace('+', 'p')
        kml = stem + ('-adaptive-compact.kml' if i % 2 else '-adaptive.kml')
        topbar_controls.select(page, '#skin', kml)
        page.wait_for_function('kml => currentModel.kml === kml && kmiScancodes', arg=kml)
        landscape = i % 3 == 1
        if landscape:
            page.locator('#b-rotate').click()
        model_check(page, model, kml, landscape, reloaded=False)
        remembered[model] = kml, landscape
        if output and build == 'threads':
            page.locator('#face-frame').screenshot(path=output / f'{model}.png')
    for a, b in PAIRS:
        for model in (a, b, a, b):
            pick(page, model)
            model_check(page, model, *remembered[model])
        print(f'PASS {build} {a} ↔ {b}: native model, firmware, face, variants, and saved orientation', flush=True)
    page.reload(wait_until='domcontentloaded')
    ready(page, '48GX')
    model_check(page, '48GX', *remembered['48GX'])


def legacy(page, base, build, baseline=False):
    page.goto(f'{base}/?build={build}#40g', wait_until='domcontentloaded')
    ready(page, '40G')
    # The state file format itself is unchanged. Use a real 40G state and
    # restore the name of its compact Photo KML from the older catalog.
    page.evaluate(RENAMED, ['40G', 'real40g-lc.kml'])
    # Opening in a new page avoids saving the live calculator over the fixture.
    restored = page.context.new_page()
    restored.goto(f'{base}/?build={build}#39g', wait_until='domcontentloaded')
    ready(restored, '39G')
    if baseline:
        restored.locator('#calc').select_option('emu48/40G')
        restored.wait_for_function("$('status').textContent.includes('39G, Adaptive resumed')")
        model_check(restored, '39G', 'real39g-adaptive.kml', False)
        print(f'REPRODUCED {build}: 40G session with retired compact KML opened as 39G', flush=True)
        return
    pick(restored, '40G')
    model_check(restored, '40G', 'real40g-adaptive.kml', False)
    assert 'resumed' in restored.locator('#status').inner_text()
    pick(restored, '39G')
    model_check(restored, '39G', 'real39g-adaptive.kml', False)
    pick(restored, '40G')
    model_check(restored, '40G', 'real40g-adaptive.kml', False)
    print(f'PASS {build}: retired compact Photo KML resumes as 40G', flush=True)


FULL = 'real48gii-l.kml'


def kept(page, how):
    """The calculator of cropped() runs with the full photo and has everything on its stack."""
    model_check(page, '48gII', FULL, False, reloaded=False)
    page.wait_for_function('kmiScancodes && Mod._emuIsAsleep()')
    assert stack_x(page) == '42', (how, stack_x(page))


def cropped(browser, url, saved=None):
    """A 48gII saved with the cropped photo, which is no longer there: kept by the page or opened from a
    file, it comes with the full photo and its stack, and does so again once saved."""
    size = {'width': 1500, 'height': 1050}
    with browser.new_context(viewport=size) as context:
        page = context.new_page()
        page.goto(f'{url}#48gii', wait_until='domcontentloaded')
        ready(page, '48gII')
        assert page.evaluate("!catalog.some(e => e.kml === 'real48gii-lc.kml')")
        finish_memory_recovery(page, rpn=True)
        assert page.evaluate("loadObject(new File(['LOWER LEVEL'], 'text.txt'))")
        assert stack(page, ['4', '2', 'Enter']) == '42'
        topbar_controls.select(page, '#skin', FULL)
        page.wait_for_function('kml => currentModel.kml === kml && kmiScancodes', arg=FULL)
        made = page.evaluate(RENAMED, ['48gII', 'real48gii-lc.kml'])
        restored = context.new_page()
        restored.goto(f'{url}#39g', wait_until='domcontentloaded')
        ready(restored, '39G')
        pick(restored, '48gII')
        assert 'resumed' in restored.locator('#status').inner_text()
        kept(restored, 'kept by the page')
    with browser.new_context(viewport=size) as context:
        page = context.new_page()
        page.goto(f'{url}#39g', wait_until='domcontentloaded')
        ready(page, '39G')
        upload_state(page, 'cropped.e48', saved or bytes(made))
        page.wait_for_function("$('status').textContent === 'opened cropped.e48'")
        ready(page, '48gII')
        kept(page, 'opened from a file')
        assert page.evaluate('saveSession()')
        again = context.new_page()
        again.goto(f'{url}#39g', wait_until='domcontentloaded')
        ready(again, '39G')
        pick(again, '48gII')
        kept(again, 'saved again')
        again.locator('#screen').focus()
        again.keyboard.press('Backspace', delay=150)
        again.wait_for_function("Mod._emuIsAsleep()")
        assert 'LOWER LEVEL' in stack_x(again), stack_x(again)
    print(f'PASS {browser.browser_type.name}: a 48gII saved with the cropped photo opens with the full one, stack kept', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base')
    parser.add_argument('--build', choices=('threads', 'coop'), default='threads')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--cropped-state', type=Path, help='a 48gII file really saved with the cropped photo, 42 over a text')
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        with browser.new_context(viewport={'width': 1500, 'height': 1050}) as context:
            legacy(context.new_page(), args.base, args.build, args.baseline)
        if not args.baseline:
            with browser.new_context(viewport={'width': 1500, 'height': 1050}) as context:
                matrix(context.new_page(), args.base, args.build, args.output)
            saved = args.cropped_state and args.cropped_state.read_bytes()
            cropped(browser, f'{args.base}/?build={args.build}', saved)
            with playwright.firefox.launch() as firefox:
                cropped(firefox, f'{args.base}/?build={args.build}', saved)


if __name__ == '__main__':
    main()
