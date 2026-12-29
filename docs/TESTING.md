# Testing emu-web

`make check` runs the checks through `tools/run_checks.py` and prints one
table: PASS, FAIL or SKIPPED. Choose how much to run with `TIER`:

| Tier | Command | Needs |
|---|---|---|
| static | `make check` | Python 3, Node, a host C compiler with AddressSanitizer |
| smoke | `make check TIER=smoke` | Emscripten (`tools/emsdk-path.sh`) |
| browser | `make check TIER=browser` | `make all`, `web/bundled-roms` ([BUNDLED-ROMS.md](BUNDLED-ROMS.md)), Playwright with Chromium |
| release | `make check TIER=release PACKAGE=emu-web-VERSION.zip` | a packaged release (the ZIP or its folder), Playwright with Chromium |
| all | `make check TIER=all` | every tier: also `PACKAGE` and `LITE_PACKAGE`, without them NOT COMPLETE |

The static and smoke checks run one at a time. The browser and release suites
run four at a time, each in its own headless Chromium, the longest first;
`JOBS=N` changes that (`JOBS=1` runs them one by one). On a built tree,
a full run takes a good half hour.

A check that could not test something it is there for has not passed: it ends
with exit code 77 and a line `SKIPPED what: why`. The table shows it as SKIPPED,
the run names what was not tested, ends with NOT COMPLETE and fails. Where that is
meant, name the check: `make check ALLOW_SKIP=apache-headers` on a computer without
Apache, `ALLOW_SKIP=sound-output` where Firefox has no sound output.

Two HP-71B checks need files that are not in the repository. Keep them in a folder
of their own and give their place:
`make check TIER=browser LIFE_DIR=/path/life REVERSI=/path/reversi.b71`.

| File | From | SHA-256 |
|---|---|---|
| `LIFELEX.dat` | Joe Horn's Game of Life, <http://holyjoe.org/HP71/lexlist.htm> | `beb08659d4001a138b3753af9140ee3eb430e889b04bdab9b653f1b1d398437a` |
| `LIFEVID.dat` | the same page | `c4826b0d2e2e3a5a0bd2b0b95f2587e47fdbba9afe26252d4e22a6266df2a159` |
| `reversi.b71` | J-F Garnier's Reversi, <https://www.jeffcalc.hp41.eu/emu71/files/reversi71.zip> | `b9104a6dc16b921784df682a7960b82ba4204db9c5aaf599ec98fb7eec30b3f5` |

**Static** (a few seconds): the public-copy and vendored-source guards, the
Node unit tests (UI races, the printer), the Apache headers, the MIME types
of the IIS `web.config`, the audio
worklet, and the shim's thread and timer ownership under AddressSanitizer.

**Browser** (about three minutes): `tools/serve.py` starts once (port 8421, or
`--port`) and every suite gets the same base URL. Each suite samples a few
representative calculators rather than every model:

- `test_model_urls.py`: bookmarks and legacy links for one model per family
  (HP-28C, HP-42S, HP 49g+, HP-71B) and a few naming cases;
- `test_shared_rom_sessions.py`: models that share a ROM keep their own
  faceplate, orientation and firmware (one pair per shared ROM);
- `test_audit_regressions.py`: session, storage and loading races that lost
  or mixed up a calculator's state;
- `test_emu42_registers.py`: the Stack and registers text of the Emu42
  calculators, with a long HP-42S register list;
- `test_sidepane.py`: the side pane, and the debugger and memory bridge on a
  real HP 28S;
- `test_real_printer.py`: the paper, PNG export, the power switch, the
  Printer tab on a sample of models with and without a printer, and firmware
  prints from an HP 50g (infrared) and an HP-28C;
- `test_business_sign_key.py`: the sign key on the HP 17BII and HP 19BII
  (the HP-17B shares the 17BII's key map);
- `test_emu48_flash.py`: HP 50g flash-backed Port 2 and LCD contrast survive
  switching models. Run it with `--extended` for reload, state files, New,
  and the other 49-series models, or with `--build coop` for the cooperative build;
- `test_emu48_first_start.py`: on a first start the HP 48SX, 48GX, 48gII, 49G,
  49g+ and 50g leave the memory recovery question to the user;
- `test_emu48_card_apply.py`, `test_emu71.py` and `test_emu71_bigscreen.py`;
- `test_emu71_main_ram.py`, `test_emu71_beep.py` and `test_emu71_bracket_rollover.py`:
  a LEX file loaded into expanded RAM, the length and pitch of BEEP, and brackets
  typed with overlapping keys on the HP-71B;
- `test_keys_after_pause.py`: a key pressed or let go in the moment in which Copy, Save
  or Load has ended is taken, on one model of each calculator family, and a new calculator
  has no key down (the Lite tier runs it on the Lite pages);
- `test_emu71_first_start.py`: letters typed right after the first ON of a new HP-71B,
  while it is still starting, all arrive (also in the Lite tier);
- `test_emu71_start_time.py`: new HP-71Bs on a busy computer rest at their first prompt in
  time, and the CPU speed that the ROM measures at the start is the right one;
- `test_reset_memory.py`: Reset leaves a value, a program, a setting and the stack as
  its question says, on one model of each kind;
- `test_typing_order.py`: fast typing gives what slow typing gives (each speed once;
  run it by hand, ten times each, after a change to how keys are pressed);
- `test_make_deps.py`: a changed header rebuilds both variants (after `make all`).

**Release**: run it on every package before it is published
([RELEASING.md](RELEASING.md)). It serves the package with its own
`serve.py`, as users run it (on port 8422 when the browser tier runs too), and
runs `test_family_switch.py` (a Large Screen HP-71B switches to an HP-14B and an
HP 50g and back), `test_emu71_zoom.py` (the Large Screen zoom, and the face
that replaces it must fit the window, on a 1x and a 2x screen)
and `test_emu71_ports.py` (the HP-71B Ports dialog, which needs
`web/bundled-roms` in the source tree for its module files).

Every check that `tools/run_checks.py` starts runs under `tools/guard`: a browser
check fails on any uncaught page error or unhandled promise rejection, in Chromium
and in Firefox (`EMU_WEB_ALLOW_PAGE_ERRORS` is a regular expression of messages a
check expects; `context.expect_page_errors = True` leaves out one browser context, whose
errors the check then looks at itself). To get the same when you run a suite by hand, set
`EMU_WEB_PAGE_ERRORS=fail PYTHONPATH=tools/guard`. `page-error-guard` tests the guard,
`start-errors` starts and reloads one model of each family in both browsers, and
`sound-output` checks that a beep after the first click gives an oscillating signal
(in Firefox with a PulseAudio of its own and a null output, where `pulseaudio` is installed).

The keyboard, display-registration, compact-annunciator and annunciator-repaint checks
run every model in Chromium only where that tells models apart, and Firefox on one model
of each calculator family (`*-firefox` checks): what differs between browsers is the key
events and the canvas, not the model. `keyboard-maps` (static, no browser) runs every
model's keyboard map through the page's own `kbdRun` for each typed symbol and letter of
`test_keyboard_symbols.py` and compares the buttons with those of the calculator keys the
symbol stands for; it fails on a map with a scancode removed. The browser run of
`test_keyboard_symbols.py` then covers one model of each keyboard map family in Chromium
(28S, 17BII, 38G, 39G, 48GX, 49G+) and one of each group in Firefox: what the calculator
does with the keys.

Run one check with `python3 tools/run_checks.py --tier browser --only sidepane`.
`python3 tools/run_checks.py --list` lists every check and the suites run by
hand: the hosting matrix (`test_hosting.py --package DIR`), the update path
(`test_update_cache.py`), the
stress runs of the single-thread build (`test_coop_lock.py`,
`test_key_order.py`), SD cards (`test_emu48_sd_card.py`) and the Keyboard tab
(`test_keyboard_tab.py`). Run those when a change touches what they cover.

There is no hosted CI: run every tier before every release
(the checklist in [RELEASING.md](RELEASING.md)), and `make check` before
pushing. `make test` remains the quick subset: the public-copy guard and the
Node unit tests.

## Adding tests

Keep new tests targeted and fast: one behavior each, on a sample of models,
not every model, faceplate or zoom level. Prefer a case in an existing suite
to a new suite, and add a test for a fix only when it guards a crash, lost
data or a platform contract. Every test file belongs to a check of
`tools/run_checks.py` or to its list of suites run by hand; `test_run_checks.py`
fails otherwise.

The release-tier `package-notices` check compares each notice and About link
in the hosted package with its source. Pass `--lite-package DIR|ZIP` to
`tools/run_checks.py` to verify the original-byte downloads and readable
notices in every Lite page. The hosted packaging command also opens its
finished hosted and source ZIPs and checks their notice bytes.

The release-tier `package-privacy` check scans the finished archives,
including compressed Lite assets and downloadable notices. Use
`--source-package ZIP` and `--lite-package DIR|ZIP` to scan those artifacts
alongside the hosted ZIP. The hosted packaging command scans both ZIPs
before writing the release checksums. Both fail unless `NP_PRIVACY_TERMS` names a file of
private terms (one per line) kept outside the repository; without it the checker runs only its general
checks (home folders, user folders, tokens) and says so.

Run `python3 tools/run_checks.py --tier lite --lite-package DIR|ZIP` to
check that firmware counters on the 48GX, 42S, 50g and 71B keep counting
across a reload. This also reopens a 50g state saved with a physical key
held. To simulate hiding the tab and then crash its renderer, run
`python3 lite/test_running_session.py DIR|ZIP --action kill`.

## Keys right after a page action

Saving holds the calculator between two instructions, in its sleep or at a stop of the debugger, and lets it go on (`shim/emscripten/snapshot.c`); only when it cannot be held within two seconds does a save stop the emulator, and on the HP 38G to 50g there is none then. While the ROM is between the clock and its checksum, no file is made. Copy, Paste, Load and loading an object stop the emulator and start it again. The core sets the calculator's clock whenever it goes on; between the ROM's two reads of the clock and its checksum the shim waits with that (`__wrap_SetHP48Time`). Such an action ends only when the calculator runs again (`shim/emscripten/run-state.c`), so a key right after it is taken like any other, and a test needs no wait before it.
