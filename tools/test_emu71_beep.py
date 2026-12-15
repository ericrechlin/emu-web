#!/usr/bin/env python3
"""Measure the HP-71B firmware BEEP and its Web Audio output in Chromium."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import CHROME
from test_emu71 import Run
from test_emu71_main_ram import prompt


CALIBRATION = """() => Mod.UTF8ToString(Mod._emuMemRead(0x2f977, 5))"""

TRACE = """() => {
  const audio = globalThis.__emuwebAudio;
  const ctx = audio.ctx;
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 512;
  let source = audio.node;
  source.disconnect(ctx.destination);
  source.connect(analyser).connect(ctx.destination);
  const original = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function (target, ...args) {
    return original.call(this, target === ctx.destination ? analyser : target, ...args);
  };
  const samples = new Float32Array(analyser.fftSize);
  globalThis.toneWindows = [];
  let active = false;
  setInterval(() => {
    analyser.getFloatTimeDomainData(samples);
    const sounding = samples.some(value => Math.abs(value) > .015);
    if (sounding !== active) {
      active = sounding;
      toneWindows.push([performance.now(), sounding]);
    }
  }, 5);
}"""

DISPLAY = """() => Mod.UTF8ToString(Mod._emuMemRead(0x2f480,48)).match(/../g)
  .map(s => String.fromCharCode(parseInt(s[1]+s[0],16))).join("").replaceAll("\\0","").trim()"""


def enter_program(page, native):
    prompt(page)
    native.type("EDIT TBEEP\n", gap=.08)
    page.wait_for_function(f"() => ({DISPLAY})().startsWith('TBEEP')")
    page.keyboard.press("Escape", delay=110)
    for line in ("10 DISP 10", "20 BEEP 440,0", "30 DISP 11", "40 BEEP 440,5",
                 "50 DISP 12", "60 BEEP 1000,.1", "70 DISP 13", "80 END"):
        prompt(page)
        native.type(line, gap=.06)
        page.wait_for_function(f"line => ({DISPLAY})() === '>'+line", arg=line, timeout=4000)
        page.keyboard.press("Enter", delay=115)


def measured(page, native, enabled):
    prompt(page)
    native.type("RUN", gap=.08)
    page.wait_for_function(f"() => ({DISPLAY})() === '>RUN'")
    page.evaluate(f"""() => {{
      globalThis.marks = {{}};
      globalThis.toneWindows = [];
      const display = {DISPLAY};
      const probe = setInterval(() => {{
        const marker = display();
        if (/^1[0-3]$/.test(marker)) marks[marker] ??= performance.now();
        if (marker === "13") clearInterval(probe);
      }}, 5);
    }}""")
    page.keyboard.press("Enter", delay=120)
    page.wait_for_function("() => '13' in marks", timeout=13000)
    page.wait_for_timeout(160)
    timing = page.evaluate("""() => {
      const lead = marks[11] - marks[10];
      return {
        lead, elapsed: [marks[12] - marks[11] - lead, marks[13] - marks[12] - lead],
        audio: toneWindows.filter(([t]) => t > marks[11] - 80)
      };
    }""")
    print(f"sound {enabled}: zero/long/short marker timing (ms) {timing}", flush=True)
    long, short = timing["elapsed"]
    assert abs(long - 5000) <= 250, timing
    assert 0 < short < 250, timing
    if enabled:
        audio = timing["audio"]
        assert [on for _, on in audio] == [True, False, True, False], audio
        lengths = [audio[i + 1][0] - audio[i][0] for i in (0, 2)]
        print(f"  continuous waveform (ms) {lengths}", flush=True)
        assert abs(lengths[0] - 5000) <= 250 and abs(lengths[1] - 100) <= 25, lengths
    else:
        assert not timing["audio"], timing


def replay(browser, url, speed, matrix, program_state):
    print(url, "Authentic" if speed else "Maximum", flush=True)
    with browser.new_context(offline=url.startswith("file:"), viewport={"width": 1100, "height": 800}) as context:
        page = context.new_page()
        page.goto(url)
        page.wait_for_function("() => globalThis.__emuwebReady && EMU === 'emu71'", timeout=25000)
        page.evaluate("speed => cc('emuSetSpeed', null, ['number'], [speed])", speed)
        prompt(page)
        page.locator("#screen").focus()
        page.keyboard.press("Escape", delay=90)
        page.wait_for_function("() => globalThis.__emuwebAudio?.node && __emuwebAudio.ctx.state === 'running'")
        page.evaluate(TRACE)
        native = Run(page)
        if program_state is None:
            enter_program(page, native)
            prompt(page)
            program_state = bytes(page.evaluate("""() => {
              if (C.fileSaveAs('/tmp/beep-program.e71') !== 1) throw new Error("Save failed");
              return Array.from(Mod.FS.readFile('/tmp/beep-program.e71'));
            }"""))
        else:
            page.locator("#f-state").set_input_files({
                "name": "beep-program.e71", "mimeType": "application/octet-stream",
                "buffer": program_state,
            })
            page.wait_for_function("() => $('status').textContent === 'opened beep-program.e71'")
        measured(page, native, True)
        assert page.evaluate(CALIBRATION) == "00890"
        if matrix and speed:
            page.evaluate("() => cc('emuSetSound', 'number', ['number'], [0])")
            measured(page, native, False)
        if matrix:
            # A state from an earlier build can retain a bad calibration.
            got = page.evaluate("""() => {
              cc('emuMemWrite', 'number', ['number','string'], [0x2f977, '10000']);
              if (C.fileSaveAs('/tmp/beep-review.e71') !== 1) return 'save';
              if (C.fileOpen('/tmp/beep-review.e71', '') !== 1) return 'open';
              return Mod.UTF8ToString(Mod._emuMemRead(0x2f977, 5));
            }""")
            assert got == "00890", got
        return program_state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--matrix", action="store_true", help="also check threaded, Maximum and mute")
    args = parser.parse_args()
    if not (args.base or args.lite):
        parser.error("specify a test server or --lite")
    urls = []
    if args.lite:
        urls.append(args.lite.resolve().as_uri() + "?sessions=off")
    if args.base:
        builds = ("coop", "threads") if args.matrix else ("coop",)
        urls.extend(f"{args.base.rstrip('/')}/?build={build}&sessions=off#71b" for build in builds)
    with sync_playwright() as playwright, playwright.chromium.launch(executable_path=CHROME) as browser:
        program_state = None
        for url in urls:
            for speed in (1, 0) if args.matrix else (1,):
                program_state = replay(browser, url, speed, args.matrix, program_state)


if __name__ == "__main__":
    main()
