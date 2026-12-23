#!/usr/bin/env python3
"""Sound works after the first click, in Chromium and Firefox: a firmware beep
on the HP 48GX leaves the audio session as an oscillating signal (peak level
and zero crossings read from an analyser tapped on the session's output node).
Firefox needs a sound server for that. Where none answers and pulseaudio is
installed, the test starts its own with a null output, and stops it at the end.
GPL-2.0-or-later."""
import contextlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from run_checks import SKIPPED

READY = "globalThis.__emuwebReady === true && C.docAvail()"
TAP = """() => {
  const a = globalThis.__emuwebAudio;
  if (!a || !a.ctx || !a.node) return 'no session';
  const an = a.ctx.createAnalyser(); an.fftSize = 2048;
  a.node.connect(an);
  window.__tap = { an, peak: 0, crossings: 0, last: 0, frames: 0, state: () => a.ctx.state };
  const buf = new Float32Array(an.fftSize);
  const poll = () => {
    an.getFloatTimeDomainData(buf);
    for (const v of buf) { window.__tap.peak = Math.max(window.__tap.peak, Math.abs(v));
      if ((v > 0.01 && window.__tap.last < -0.01) || (v < -0.01 && window.__tap.last > 0.01)) window.__tap.crossings++;
      if (Math.abs(v) > 0.01) window.__tap.last = v; }
    window.__tap.frames++; setTimeout(poll, 20);
  };
  poll(); return a.ctx.state;
}"""


def beep_level(page):
    page.evaluate("() => { window.__tap.peak = 0; window.__tap.crossings = 0; }")
    for key in ("Escape", "Escape", "Equal"):  # an error on an empty stack: the firmware beeps
        page.keyboard.press(key, delay=80)
        page.wait_for_timeout(250)
    page.wait_for_timeout(1500)
    return page.evaluate("() => [window.__tap.peak, window.__tap.crossings, window.__tap.state(), window.__tap.frames]")


def answers(path):
    with socket.socket(socket.AF_UNIX) as s:
        try:
            s.connect(str(path))
            return True
        except OSError:
            return False


@contextlib.contextmanager
def private_sound_server():
    """The environment for a browser that plays into a PulseAudio of this test, whose only output is a null sink;
    None where a sound server answers already (it stays untouched) or pulseaudio is not installed."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if os.environ.get("PULSE_SERVER") or answers(Path(runtime) / "pulse" / "native") or not shutil.which("pulseaudio"):
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="emu-sound-") as tmp:
        path = Path(tmp) / "native"
        own = {"XDG_RUNTIME_DIR": tmp, "PULSE_SERVER": f"unix:{path}"}
        # -n: no default script, so no module that looks for real devices.
        command = ["pulseaudio", "-n", "--daemonize=no", "--use-pid-file=no", "--exit-idle-time=-1", "--disable-shm=yes",
                   "-L", "module-null-sink sink_name=emuweb", "-L", f"module-native-protocol-unix auth-anonymous=1 socket={path}"]
        log = Path(tmp) / "log"
        with log.open("w") as output:
            server = subprocess.Popen(command, stdout=output, stderr=output,
                                      env={**os.environ, **own, "HOME": tmp, "XDG_CONFIG_HOME": tmp})
        try:
            end = time.monotonic() + 15
            while not answers(path):
                if server.poll() is not None or time.monotonic() > end:
                    raise AssertionError(f"pulseaudio is installed but does not start: {log.read_text()[-600:]}")
                time.sleep(0.1)
            yield {**os.environ, **own}
        finally:
            server.terminate()
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def main(base):
    with private_sound_server() as sound:
        return run(base, sound)


def run(base, sound):
    code = 0
    with sync_playwright() as p:
        for name in ("chromium", "firefox"):
            launch = {"chromium": dict(args=["--autoplay-policy=document-user-activation-required"])}.get(name, {"firefox_user_prefs": {"media.autoplay.default": 0, "media.autoplay.blocking_policy": 0,
                                                                          "media.cubeb.backend": "dummy", "media.cubeb.sandbox": False}})
            if name == "firefox" and sound:
                del launch["firefox_user_prefs"]["media.cubeb.backend"]     # its own choice: PulseAudio
                launch["env"] = sound
            browser = getattr(p, name).launch(**launch)
            page = browser.new_context().new_page()
            page.goto(f"{base}?model=48GX&build=coop" if False else f"{base}?model=48GX")
            page.wait_for_function(READY, timeout=120000)
            page.wait_for_timeout(2500)
            page.locator("#screen").click(position={"x": 8, "y": 8})   # the first click starts audio
            page.wait_for_timeout(1500)
            state = page.evaluate(TAP)
            assert state in ("running", "suspended"), f"{name}: {state}"
            page.locator("#screen").focus()
            page.keyboard.press("Escape", delay=80)
            peak, crossings, ctx_state, frames = beep_level(page)
            print(f"{name}: audio {ctx_state}, peak {peak:.3f}, zero crossings {crossings}, analyser reads {frames}", flush=True)
            assert ctx_state != "closed", f"{name}: the audio session was closed at start"
            if ctx_state != "running":
                # A browser without an audio device (Firefox on a machine with no sound
                # server) never leaves "suspended"; the oscillation cannot be read there.
                assert name != "chromium" and not sound, f"{name}: the audio context is {ctx_state} after the first click"
                print(f"SKIPPED the beep in {name}: no sound output for it here (context {ctx_state}); the session is open and untouched", flush=True)
                code = SKIPPED
                browser.close()
                continue
            assert peak > 0.05 and crossings > 20, f"{name}: no oscillating output (peak {peak}, crossings {crossings})"
            print(f"PASS {name}: a beep after the first click gives oscillating output", flush=True)
            browser.close()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
