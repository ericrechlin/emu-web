# Architecture — upstream analysis and port design

## Upstream architecture (as adopted)

**Win32 originals (hp.giesselink.com, GPL-2.0+).** Emu28/42/48 are Win32 C
applications: a portable emulation core (CPU opcode interpreters, memory
bus, timers, keyboard/LCD drivers, KML skin parser, state file I/O) plus a
Win32 UI shell (`Emu4x.c`: WinMain, window, menus, dialogs, GDI).

**Android ports (github.com/dgis, Régis Cosnier).** The decisive precedent
for this project: the core sources are kept **untouched** above a thin
`win32-layer.c` — a Win32-emulation shim over Linux/NDK (file handles,
events, threads, critical sections, timers, a GDI-lite operating on byte
buffers, waveOut over OpenSL ES). Per family, `android-emu.c` rewrites the
app shell and `emu-jni.c` is the UI bridge to Java. `win32-layer.c/.h` are
**byte-identical across emu28android/emu42android/emu48android** and were
explicitly refactored for sharing with Emu71 — i.e. upstream already solved
"shared Win32 portability shim" and we follow the same shape.

## Port design (this repository)

```
third_party/<emu>plus/core/*.c      ← the cores of the Windows programs with
                                      the web changes (docs/CORES.md)
shim/win32-layer.{c,h}             ← fork of the dgis shared layer; WASM
                                      adaptations guarded by __EMSCRIPTEN__
shim/emscripten/android-compat.c   ← NDK-compat: AAssetManager→MEMFS FILE*,
                                      AndroidBitmap*→WebScreen RGBA buffer
shim/emscripten/android/*.h        ← NDK header stand-ins (bitmap, assets, log)
targets/<emu>/emu-web-app.c        ← dgis android-emu.c + __EMSCRIPTEN__ guards
targets/<emu>/emu-web-bridge.c     ← WASM replacement for emu-jni.c:
                                      EMSCRIPTEN_KEEPALIVE exports (start/stop,
                                      draw, buttons, keys, file new/open/save,
                                      clipboard) + EM_JS callbacks to the page
shim/emscripten/emu-debug.c        ← shared debugger/memory bridge: the
                                      Windows debugger's breakpoint table,
                                      run/step control, register block,
                                      disassembly and memory exports; also
                                      re-homes the dgis android-layer.c stubs
web/app.js                         ← UI thread: loads assets into MEMFS, model
                                      picker from catalog.json, rAF blit loop,
                                      pointer/KMI keyboard input, IDBFS persist,
                                      collapsible side pane (Stack/Files,
                                      Printer, Debugger, Memory, KML Log,
                                      About) polled only while visible

**Threading.** Upstream is multi-threaded (emulation worker, timer thread,
sound message thread) over pthread primitives; the shim implements Win32
threads/events/sections on pthreads. We compile with Emscripten `-pthread`
(SharedArrayBuffer, COOP+COEP headers required to serve). The browser main
thread plays the Android UI thread's role exactly: it calls
`draw()/buttonDown()/keyDown()` exports; emulation runs in pthread workers.
Sound goes through `shim/emscripten/webaudio.c` (an AudioWorklet reading a
PCM ring in the WASM heap).

**Cooperative build (no threads).** SharedArrayBuffer exists only on cross-
origin isolated pages, which need a secure context (https or localhost) and
two headers; plain http from a LAN address gets neither, and no service
worker either. Each target is therefore also built as
`build/<emu>/<emu>-coop.{js,wasm}` without `-pthread` and with Asyncify.
`shim/emscripten/coop.h` is force-included and renames the pthread calls the
shim makes to a green-thread library (`coop.c`) on Emscripten fibers: every
Win32 thread is a fiber on the browser main thread. Fiber 0 is the main
context and the scheduler; other fibers switch only back to it, when they
would block (mutex contention, condition or event waits, `Sleep`, joins) or
when their time slice ends. The page drives time with `coopRun(budget)`
from a MessageChannel/setTimeout pump (8 ms slices). When the UI side waits
inside an export (the cores spin on `Sleep(0)` until the CPU thread changes
state) it runs the other fibers in place, as a blocked main thread would in
the threaded build.

Two hooks keep the cores' sources untouched. `coop-engine.c` includes the
core's `engine.c` with its `EvalOpcode` calls routed through a wrapper that
checks the time slice every 256 opcodes; without it the CPU thread would
never return the main thread at maximum speed. And `QueryPerformanceCounter`
notices AdjustSpeed's authentic-speed busy-wait (several counter reads with
no opcode in between) and sleeps 1 ms instead; the core keeps its own time
reference, so it catches up on the next slice and the average rate is exact.
`coop-bridge.c` (and two Emu71 files) wrap value-returning exports, because
Asyncify loses the return value of an export whose call switched fibers;
the page reads it back through `coopLastRet()`. Audio without
SharedArrayBuffer posts PCM spans to the worklet, and on insecure origins
(no AudioWorklet) a ScriptProcessor reads the ring straight from the heap.
`web/sha256.js` replaces `crypto.subtle`, which insecure origins lack, for
the bundled-ROM integrity check.

Measured with `tools/measure_speed.py` (HP 48GX running a START…NEXT loop,
Chromium): authentic speed is 1.00× the core's target rate in both builds;
maximum speed is about 160× in the threaded build and about 40× in the
cooperative one. The page uses the threaded build whenever the page is
cross-origin isolated and the cooperative one otherwise.

**Rendering.** The shim's GDI-lite draws the KML faceplate + LCD into the
main screen "bitmap", which here is a `WebScreen` (malloc'd RGBA buffer in
the WASM heap). JS blits it to a `<canvas>` every animation frame — the same
full-repaint model as the Android `MainScreenView`.

**Files.** Win32 `CreateFile` etc. resolve through the shim to the
Emscripten VFS. Skins/KMLs are preloaded from the web server into MEMFS
under `/assets/calculators/` (the shim's `assets/` prefix handling and our
path-candidate resolution in `android-compat.c`); ROMs and states persist
in IndexedDB via IDBFS (`/persist`), rehydrated at boot.

The 49-series flash chip is backed by a read-only firmware file and a private
writable copy in the running calculator. The web bridge uses the core's dirty
page table to snapshot flash alongside RAM in browser sessions and downloaded
`.e48` states. The optional `EWFLASH1` footer follows the native breakpoint list.
It records the SHA-256 of the base ROM (one byte per nibble) and the count of
preceding page records. Each record contains a 16-bit little-endian page number
and 2 KiB of packed flash. A state without the footer opens with a fresh copy
of its selected ROM. States with flash pages require the matching base ROM.
**New** resets RAM and restores the selected ROM's original flash contents,
including whatever Port 2 data shipped in that ROM.

**Keyboard.** dgis `.kmi` files map scancodes to Win32 virtual keys; their
scancode space matches DOM `KeyboardEvent.keyCode` (13 Enter, 27 Esc, 65 A…),
so `web/app.js` parses the same files and feeds `keyDown/keyUp` with no
translation layer.

**Case-sensitivity.** The cores include `"Ops.h"`/`"opcodes.h"` while the
trees ship `ops.h`/`Opcodes.h` (Windows is case-insensitive). We add
one-line wrappers in `targets/<emu>/` rather than touching the cores.

## Deviations from upstream (complete list)

1. `shim/` fork of win32-layer: `__EMSCRIPTEN__` guards around OpenSL sound
   (stub device), the two JNI pixel-lock blocks (PatBlt/StretchBlt), the
   `<android/*>` includes, plus small additions (`u_long`, `FILE_MAP_ALL_ACCESS`,
   `<stdarg.h>`, `<limits.h>`, `<sys/select.h>` restores).
2. `targets/*/emu-web-app.c`: one JNI block guarded per family.
3. `targets/*/emu-web-bridge.c`: fresh WASM bridge (from emu-jni.c
   semantics), serial stubs, trace beacons.
4. KMI/KML/BMP assets copied verbatim; no ROMs.

## Emu71 (HP-71B, Saturn CPU)

The core is Emu71+ (`third_party/emu71plus`), as `docs/CORES.md` describes. The
LIF code comes from an Android port of Emu71, of which `third_party/emu71android`
has the files used here. The target has the same shape as the others, plus
target-local replacements:

- `emu-web-app.c`: the Android port's `android-emu.c` with the same single
  pixel-lock `__EMSCRIPTEN__` guard as Emu42.
- `emu-web-bridge.c`: the Emu42 bridge adapted to Emu71's `emu-jni.c`
  lifecycle. That means `csTLock`/`csBitLock`, cleared port data, a
  security error code, the LIF snapshot reset on New/Open/Close, view
  reset and speed. The engine-debugger hooks come from the shared `shim/emscripten/emu-debug.c` (side pane).
- `emu-web-lif.c`: the Android port's `android-lif.c` MAIN snapshot, verbatim, and
  the LIF volume Export LIF writes. `tools/check-emu71-lif.py` verifies the
  copy. The JNI entry points are replaced by
  `emuLifSnapshot/emuLifLabel/emuLifExport`. Files go into RAM through Load
  program (`emu-web-loadprog.c`).
- `emu-web-tcpip.c`: replaces `core/tcpip.c`. Browsers have no TCP
  sockets, so the HP-IL loop stays open, which is the core's own
  unreachable-peer behavior.
- `emu-web-layer.c`: takes the place of the Android port's `android-layer.c`.
  The debugger functions are in the shared `shim/emscripten/emu-debug.c`; its
  `SaveBreakpointList` returns BOOL (an empty list writes nothing and succeeds).

The shared shim has one Emu71-only part: `timeGetTime()` returns
monotonic milliseconds when `EMUXX == 71`, as in the Android port. Second-step
timestamps stall the HP-71 512 Hz timer scheduling. The other targets keep
the timestamps of the shim. The front-end adds Import/Export
LIF controls, a **Copy display** action (core `OnStackCopy` copies the
firmware display buffer as text) and `.e71` states. It hides the IR paper
panel, because the HP-71B has no IR port.

## ROMs

The release has the ROM of every model (`docs/BUNDLED-ROMS.md`); a ROM file of
the user's own takes its place. `tools/node-smoke.js` tests the loading with
synthetic images.
