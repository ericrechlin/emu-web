#!/usr/bin/env python3
"""A program that reads the keyboard itself gets a tap as long as it was.
GPL-2.0-or-later.

    python3 tools/test_program_reads_keys.py http://127.0.0.1:8000/ [--model 17bii]

A key may be held longer than it was pressed, until the ROM's key scan has
taken it. A game reads the keyboard once in a frame and makes no such scan:
its keys must not stay down, and must not queue up. Here a small machine-
language program, loaded through the debugger, reads the keyboard every 20 ms
of calculator time and stores what it read. A key is tapped 8 times, for 80 ms
every 200 ms. The program reads the key's row alone, then all rows at once, and
then its row by calling the ROM's routine for it, as many programs do.
"""
import argparse
import time

from playwright.sync_api import sync_playwright

from test_keyboard_symbols import Calculator

# The row of the 5 key, and all rows.
ROWS = {"17bii": (0x004, 0x3FF),
        "38g": (0x004, 0x1FF), "48gx": (0x004, 0x1FF),
        "28c": (0x008, 0x3FF)}
FRAME, TAPS, TAP, EVERY = 20, 8, 0.08, 0.2
LONGEST = 140  # ms: the tap, two frames, and some air for the browser
ENTRIES = 200  # five digits each: 0 and the four digits of C=IN
# Stops the calculator, finds RAM, loads the program and starts it.
START = """async ({head, tail}) => {
  const read = (at, n) => Mod.UTF8ToString(Mod._emuMemRead(at, n));
  const write = (at, hex) => cc("emuMemWrite", "number", ["number", "string"], [at, hex]);
  const stopped = () => JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())).stopped;
  const digits = n => [0, 4, 8, 12, 16].map(bit => (n >> bit & 15).toString(16).toUpperCase()).join("");
  Mod._emuDbgBreak();
  for (let i = 0; i < 400 && !stopped(); i++) await new Promise(done => setTimeout(done, 5));
  if (!stopped()) return -1;
  const fits = at => {  // the program, and room for what it stores
    for (const [from, n] of [[at, 100], [at + 100, 500], [at + 600, 500]]) {
      const was = read(from, n), pattern = "5A3C9".repeat(n / 5);
      write(from, pattern);
      if (read(from, n) !== pattern) { write(from, was); return false; }
    }
    return true;
  };
  let at = globalThis.programAt;
  for (let from = 0xFE000; at === undefined && from >= 0x10000; from -= 0x800) if (fits(from)) at = from;
  if (at === undefined) return -2;
  globalThis.programAt = at;
  write(at + 100, "F".repeat(500)); write(at + 600, "F".repeat(500));
  write(at, head + digits(at + 100) + tail);
  Mod._emuDbgSetReg(0, at);
  Mod._emuDbgRun();
  await new Promise(done => setTimeout(done, 30));
  Mod._emuDbgOff();
  return at;
}"""
# C=IN and RTN in the ROM. Only the HP-28C runs C=IN on an odd address as it should.
ROUTINE = """anywhere => {
  let rom = "";
  for (let from = 0; from < 0x20000; from += 1000) rom += Mod.UTF8ToString(Mod._emuMemRead(from, 1000));
  for (let at = rom.indexOf("80301"); at >= 0; at = rom.indexOf("80301", at + 1)) if (anywhere || at % 2 === 0) return at;
  return 0;
}"""
STORED = "() => Mod.UTF8ToString(Mod._emuMemRead(programAt + 100, 500)) + Mod.UTF8ToString(Mod._emuMemRead(programAt + 600, 500))"


def digits(value, count):
    """The Saturn stores the lowest digit first."""
    return "".join(f"{value >> 4 * place & 15:X}" for place in range(count))


def program(rows, wait, routine):
    head = "808F" "84F" "20" "1B"  # INTOFF; ST=0 15: no interrupts; P= 0; D0=(5) where to store
    loop = len(head) + 5
    # C=IN on an even address: on an odd one most of these chips run it again and again. Or GOSBVL to the ROM's.
    read = "8F" + digits(routine, 5) if routine else "803"
    tail = ("D2" "32" + digits(rows, 3) + "801" + read  # C=0 A; LC(3) rows; OUT=C
            + "144" "164"  # DAT0=C A; D0=D0+ 5
            + "34" + digits(wait, 5) + "CE" "5DF")  # LC(5) wait; C=C-1 A; GONC back to it
    assert (loop + 10) % 2 == 0
    return head, tail + "6" + digits((loop - (loop + len(tail)) - 1) & 0xFFF, 3)  # GOTO loop


def readings(page):
    stored = page.evaluate(STORED)
    entries = [stored[at:at + 5] for at in range(0, len(stored), 5)]
    return [entry for entry in entries if entry != "FFFFF"]


def start(page, rows, wait, routine):
    head, tail = program(rows, wait, routine)
    at = page.evaluate(START, {"head": head, "tail": tail})
    assert at > 0, "the calculator did not stop" if at == -1 else "no RAM found for the program"


def taps(page, rows, routine):
    """How long the program saw each tap, in ms of calculator time."""
    start(page, rows, 1000, routine)
    page.wait_for_timeout(300)
    first = len(readings(page))
    page.wait_for_timeout(300)
    count = len(readings(page)) - first
    assert 5 < count < ENTRIES - first, f"the program does not run: {count} readings"
    start(page, rows, round(1000 * FRAME * count / 300), routine)
    begin = time.monotonic()
    for tap in range(TAPS):
        time.sleep(max(0, begin + tap * EVERY - time.monotonic()))
        page.keyboard.down("5")
        time.sleep(max(0, begin + tap * EVERY + TAP - time.monotonic()))
        page.keyboard.up("5")
    page.wait_for_timeout(1200)
    seen, down = [], False
    for entry in readings(page):
        pressed = any(digit != "0" for digit in entry)
        if pressed and not down:
            seen.append(0)
        if pressed:
            seen[-1] += FRAME
        down = pressed
    return seen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--model", action="append", choices=tuple(ROWS))
    args = parser.parse_args()
    failures = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for model in args.model or ROWS:
            row, every = ROWS[model]
            for how, rows in (("its row", row), ("all rows", every), ("its row through the ROM", row)):
                for attempt in (1, 2):  # a busy computer can delay the browser's keys: a fault shows twice
                    calculator = Calculator(browser, args.base, model)
                    calculator.press("Escape", "Escape")
                    calculator.page.wait_for_timeout(500)
                    routine = calculator.page.evaluate(ROUTINE, model == "28c") if "ROM" in how else 0
                    assert routine or "ROM" not in how, f"{model}: the ROM has no such routine"
                    seen = taps(calculator.page, rows, routine)
                    calculator.page.close()
                    good = len(seen) == TAPS and max(seen) <= LONGEST
                    print(f"{'ok   ' if good else 'FAIL ' if attempt == 2 else 'again'} {model}, a program reading {how}: "
                          f"{len(seen)} of {TAPS} taps of {TAP * 1000:.0f} ms seen, for {seen} ms", flush=True)
                    if good:
                        break
                failures += not good
        browser.close()
    print(f"{failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
