#!/usr/bin/env python3
"""Record every presented LCD frame around a keypress in headless Chromium."""
import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from lite_pages import lite_pages


CAPTURE = """async ({key, duration, save}) => {
  const dims = lcdMatrix || {x: Mod._getScreenPositionX(), y: Mod._getScreenPositionY(),
    width: Mod._getScreenWidth(), height: Mod._getScreenHeight()};
  const output = document.createElement("canvas");
  output.width = 160;
  output.height = 32;
  const paint = output.getContext("2d", {willReadFrequently: true});
  const frames = [];
  const lcd = $("screen-lcd");
  const start = performance.now();
  let end = key ? Infinity : start + duration;
  const send = type => canvas.dispatchEvent(new KeyboardEvent(type, {bubbles: true, keyCode: key}));
  if (key) setTimeout(() => {
    if (EMU === "emu71") C.keyDown(key);
    else send("keydown");
    setTimeout(() => {
      if (EMU === "emu71") C.keyUp(key);
      else send("keyup");
      end = performance.now() + duration;
      if (save) setTimeout(saveSession, 450);
    }, 105);
  });
  await new Promise(resolve => {
    function frame(time) {
      if (lcd.hidden) paint.drawImage(canvas, dims.x, dims.y, dims.width, dims.height,
        0, 0, output.width, output.height);
      else paint.drawImage(lcd, 0, 0, output.width, output.height);
      const pixels = paint.getImageData(0, 0, output.width, output.height).data;
      let hash = 2166136261, dark = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        hash = Math.imul(hash ^ (pixels[i] | pixels[i+1] << 8 | pixels[i+2] << 16 | pixels[i+3] << 24), 16777619);
        if (pixels[i] + pixels[i+1] + pixels[i+2] < 190) dark++;
      }
      frames.push([Math.round(time - start), hash >>> 0, dark, Mod._emuIsAsleep()]);
      if (performance.now() < end) requestAnimationFrame(frame);
      else resolve();
    }
    requestAnimationFrame(frame);
  });
  return frames;
}"""


def boot(browser, url, model, speed):
    context = browser.new_context(offline=url.startswith("file:"), viewport={"width": 1000, "height": 780})
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded")
    for _ in range(240):
        if page.evaluate("() => globalThis.__emuwebReady && currentModel?.modelId === " + json.dumps(model)):
            break
        page.wait_for_timeout(100)
    else:
        raise AssertionError((url, page.locator("#status").text_content()))
    page.evaluate("""speed => {
      cc("emuSetSpeed", null, ["number"], [speed]);
      canvas.focus();
    }""", speed)
    if model == "48GX":
        page.evaluate("() => { C.buttonDown(...faceButtonRects().get(16)); setTimeout(() => C.buttonUp(0, 0), 150); }")
        page.wait_for_timeout(350)
    page.keyboard.press("Escape", delay=180)
    page.wait_for_timeout(350)
    if model == "42S":
        page.keyboard.press("1", delay=125)
        page.wait_for_timeout(700)
    if model == "71B":
        assert page.evaluate("""async () => {
          for (let tries = 0; tries < 6; tries++) {
            await pressKeys([27]);
            await pressKeys([65]);
            if (await waitUntil(() => Mod.UTF8ToString(Mod._emuMemRead(0x2f480, 4)) === "E314", 650))
              return true;
          }
          return false;
        }"""), f"HP-71B keyboard prompt did not settle at {url}"
    return context, page


def transitions(frames):
    return [frame for prev, frame in zip(frames, frames[1:]) if frame[1] != prev[1]]


def check_captures(captures, hosted_only=False):
    for label, capture in captures.items():
        active = [frame for frame in capture["after_key"] if frame[0] >= 300]
        if label.startswith("42S"):
            first_lit = next((i for i, frame in enumerate(active) if frame[2]), len(active))
            assert first_lit < len(active) and all(frame[2] for frame in active[first_lit:]), (
                label, transitions(active))
        elif label.startswith("71B"):
            edges = transitions([frame for frame in capture["idle"] if frame[0] >= 800])
            gaps = [b[0] - a[0] for a, b in zip(edges, edges[1:])]
            # Threaded Chromium is the reference. Under heavy load its
            # one-shot callbacks can also run late, so only require the
            # cooperative build to keep a half-second cadence.
            if "-threads-" in label:
                assert len(gaps) >= 4, (label, gaps)
            else:
                normal = [dt for dt in gaps if 300 <= dt <= 750]
                assert len(gaps) >= 8 and len(normal) >= .8 * len(gaps), (label, gaps)
        elif hosted_only:
            # A static lit value must not disappear and then come back
            # during save. Other models can also have blinking cursors.
            assert not any(a[2] and not b[2] and c[1] == a[1]
                           for a, b, c in zip(active, active[1:], active[2:])), (label, transitions(active))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="the hosted page: measure its two builds too")
    parser.add_argument("--lite", type=Path, required=True, help="the Lite package (ZIP or folder)")
    parser.add_argument("--capture", type=Path, help="write the frames to this file")
    parser.add_argument("--model", action="append")
    parser.add_argument("--hosted-save", action="store_true")
    parser.add_argument("--hosted-only", action="store_true", help="one post-save capture per additional hosted model")
    parser.add_argument("--probe", action="store_true", help="report baseline without asserting the fix")
    args = parser.parse_args()
    if not args.base and (args.hosted_only or args.hosted_save):
        parser.error("--hosted-only and --hosted-save need --base")
    with lite_pages(args.lite) as args.lite:
        run(args)


def run(args):
    captures = {}
    with sync_playwright() as p, p.chromium.launch() as browser:
        for model in args.model or ("42S", "28C", "48GX", "71B"):
            for build in ("threads",) if args.hosted_only else ("lite", "coop", "threads") if args.base else ("lite",):
                if model in ("28C", "48GX") and build != "lite" and not args.hosted_only:
                    continue
                query = "sessions=off" if model == "71B" else ""
                url = ((args.lite / f"{model.lower()}.html").resolve().as_uri() + f"?{query}" if build == "lite"
                       else f"{args.base}/?build={build}&{query}#{model.lower().replace('+', 'plus')}")
                for speed in (1, 0) if model in ("42S", "71B") and not args.hosted_only else (1,):
                    context, page = boot(browser, url, model, speed)
                    with context:
                        used = page.evaluate("() => __emuwebBuild.coop")
                        assert used == (build != "threads"), (build, used)
                        key = 66 if model == "71B" else 50
                        frames = page.evaluate(CAPTURE, {"key": key, "duration": 2000, "save": args.hosted_save and build != "lite" and model != "71B"})
                        idle = page.evaluate(CAPTURE, {"key": 0, "duration": 6800}) if model == "71B" else []
                        label = f"{model}-{build}-{'authentic' if speed else 'maximum'}"
                        captures[label] = {"after_key": frames, "idle": idle}
                        print(label, len(frames), "frames; after key", transitions(frames),
                              "idle", transitions(idle), flush=True)
    if args.capture:
        args.capture.write_text(json.dumps(captures, indent=0) + "\n")
    if not args.probe:
        check_captures(captures, args.hosted_only)



if __name__ == "__main__":
    main()
