# emu-web 1.1

WebAssembly ports of Christoph Gießelink's HP calculator emulators —
**Emu28** (HP-28C), **Emu42** (Pioneer series: HP-10B, HP-14B, HP-17B, HP 17BII, HP 19BII,
HP-20S, HP-21S, HP-22S, HP-27S, HP-28S, HP-32S, HP 32SII, HP-42S),
**Emu48** (HP 38G, HP 39G, HP 40G, HP 48SX,
HP 48G, HP 48GX, HP 49G and the ARM-based HP 39g+, HP 39gs, HP 40gs, HP 48gII, HP 49g+,
HP 50g family) and **Emu71** (HP-71B) — with a web front-end modeled on Régis Cosnier's Android ports.

The website and [emu-web Lite](lite/README.md) use the same Windows emulators as 1.0. See [what changed in 1.1](CHANGELOG.md) and the [website guide](docs/RELEASE-README.md). **Help → About** lists the versions. [Upstream sources](docs/UPSTREAM.md) lists the licenses and source revisions.

## Getting started

In supported browsers, choose **On top** on the website or in Lite to keep the calculator above other windows. Close the small window to return to the tab. Closing the tab closes both.

Choose a model, then open **Appearance → Faceplate** to switch from Adaptive to Photo. The website downloads each photo when you select it and remembers your choice for that model. Lite uses Adaptive faceplates. On dot-matrix displays, turn on **LCD pixel borders** in **Settings** on the website and in Lite. The lines are off by default and don’t affect screen copies.

## Keeping your work

The browser saves soon after you use the calculator and periodically while a program runs. Use **Settings → Save state as** to download important work, especially before moving or renaming a Lite page. Check that the file arrived. Clearing browser data removes local saves.

- Opening or dropping a state file asks before replacing a saved calculator or one you’ve used. The website’s **Resume state** asks too. Check the model in the question. **Save as a File** downloads the calculator that would be replaced. Check your downloads before choosing **Open the Other File**. **Cancel** keeps your calculator.
- If another tab has saved the same model, choose **Stay here**, then **Save state as** to keep this tab’s work. If 1.0 left two saves, one opens and you can download the other in **Settings**.
- To use a custom ROM on the website, choose **Load ROM…** in **Appearance** (**Files** on the HP-71B). Reload the calculator after storing the ROM. **Use included ROM** removes your copy from this browser. Keep your original ROM file with any states that depend on it.

## HP-71B: Large Screen, HP-IL drives and Load program

**Large Screen.** Choose *Eric's Real HP-71B, Large Screen*. To send output to the HP-IL video display, enter `DISPLAY IS DISPLAY`. A new calculator with this faceplate has the HP-IL interface in Port 1. Selecting the faceplate on an existing calculator adds the interface to the first free port if needed. Press a key to clear “Module Pulled.”

In **Appearance → Large Screen**, choose the screen size (40 × 25 to 80 × 60), keyboard layout, key hints, font and HP-IL display order. You can use the Emu71/DOS keyboard and load your own TrueType or OpenType font. **Show internal screen** puts the calculator’s own display on the last row by default. **Fit (Smart)** uses the largest half-step of the font size that fits. **Fit** uses any size that fits. The faceplate remembers its zoom. **Files → Copy screen text** copies the display to the clipboard.

**Paste.** Wait for the blinking cursor. Paste one line at the cursor or several lines at an empty prompt. The calculator accepts up to 95 characters per line. If it’s busy, try again when the cursor returns.

**Load program.** In **Files**, choose **Load program (LIF, LEX, BIN, BASIC, hex)…** or drop the file on the calculator. A single program goes into RAM if it fits. You can mount a disk with several files or an oversized program as a read-only disk. Use the drive named in the report. For example, enter `CAT :HDRIVE1` and `COPY name:HDRIVE1`. If the page can’t save before loading a program or pasting several lines, it asks whether to continue. After an interruption, check the program before trying again.

**HP-IL drives.** In **Files**, create or import LIF disk images and attach them to `:HDRIVE1` and `:HDRIVE2`. You can create images from 128 KB to 16 MB. **Doslink** transfers a file between the calculator and your computer. **Ports…** lets you configure ports 0 through 5 with RAM, the 19 included modules or your own module files. See the [website guide](docs/RELEASE-README.md#calculator-features) for commands, module names and sources.

## Model bookmarks

The calculator picker updates the bookmark for the running model. Open a
model directly by adding its hash to the app URL, for example `#48gx`,
`#42s` or `#49gplus`. A bare URL opens the last calculator used in this
browser, or the HP 50g on a first visit.

## HP 82240B printer

In the **Printer** panel, **Real printer** shows the HP 82240B as an illustration with a moving printhead on Adaptive faceplates or as a photo on Photo faceplates. Drag the corner to resize the printer. Double-click the corner to fit it again. Click the exposed paper and confirm to tear it off. **Paper advance** feeds the paper. Clear **Real printer** to see the full tape and decoded text. **Save PNG** downloads the full tape in either view.

The character set menu defaults to **Auto** and selects the printer character
set when you switch calculators. **Authentic** starts in Roman-8 and follows
the calculator's printer commands. Choose **Always 82240A** or **Always 82240B**
to keep a fixed character set.

On the HP 39g+, enter `PRHISTORY` in HOME to print the calculation history.

On the HP 48gII, HP 49g+ and HP 50g, open **APPS › I/O functions › Print** on the
calculator and set **Port** to **Infrared**. In RPN mode, run `-34 CF`.
Then print normally (for example, `PR1` prints stack level 1).

## Included ROMs and custom ROM files

Release packages include the HP ROM image for every supported model, so
users do not need to upload anything. Apart from the five images inside the
vendored Emu48 for Android tree (`third_party/emu48android`), the ROM bytes
are not committed: `tools/bundled-roms.json` pins each one (source archive URL and SHA-256,
member, size, SHA-256), and `tools/fetch-bundled-roms.py` rebuilds the
gitignored `web/bundled-roms/<family>/` tree from those sources and writes
each family's `index.json`. Sources: hpcalc.org (`28crom-c.zip`,
`28srom.zip`, `rom71.zip`, `beta1196.zip`), the five images dgis ships inside the vendored
Emu48 for Android tree, `PioneerROMs.zip` (the HP Pioneer-series system
ROM images, no public URL), the HP-71B module images of Sylvain Côté's HP-71 Compendium
and J-F Garnier's `jpcromf.zip`, `symbolix.zip` and `pirate71.zip`. The
archives without a public URL (`tools/bundled-roms.json` names them) and
`rom-215.49g` go in `--archive-dir`. The HP 49G boots revision 1.19-6, the HP 48gII, 49g+ and 50g boot 2.15. The ROM images are copyright by HP, and HP has allowed their distribution for decades.
See [docs/BUNDLED-ROMS.md](docs/BUNDLED-ROMS.md). Release ZIPs
carry `ROMS-NOTICE.txt`.

```sh
python3 -I tools/fetch-bundled-roms.py --archive-dir /path/to/archives --download
python3 -I tools/fetch-bundled-roms.py --verify web/bundled-roms
```

The page fetches a bundled ROM only when a model needs it and checks its
size and SHA-256 against `index.json` first. Skins load the same way:
`tools/build-catalog.py` writes each family's `catalog.json` (per KML: its
dependency files, memory configuration, model) and `assets.json` (size and
SHA-256 of every skin file), so the page loads only the chosen KML's files
and keeps them, and the ROMs, in Cache Storage (secure origins) or
IndexedDB (plain http), current by hash: each listed file is requested by
its hash (`?sha=`), and a kept file the site no longer lists with that hash
is deleted. The website checks the size of a custom ROM and accepts packed or nibble-expanded files. A matching custom ROM in this browser takes precedence over the included one. Several models can share a ROM filename. See the [guide to ROM files](docs/RELEASE-README.md#roms-are-included).

The browser tab uses the running calculator’s skin icon — the Icon line of its KML, listed as `icon`
in the catalog and loaded with the skin's other files — or, for a skin
without one, a small rendering of its faceplate. With no calculator running
it is the icon of Eric's Real 48GX (Large Full), which `index.html` names.
The [installed website](docs/RELEASE-README.md#installing-the-website) uses
the same 48GX icon for its launcher.

The website starts in **Fit**. The HP-71B Large Screen starts in **Fit (Smart)**.
The site remembers your zoom for each model and faceplate type. On Adaptive faces,
**1×** maps each square LCD dot to one physical display pixel at the current
device pixel ratio. Rectangular LCD dots keep their proportions, so the
HP-71B's 7:9 face uses 7 by 9 device pixels per dot at 1×. **Fit (Smart)**
selects the largest preferred zoom that fits. Drag the corner handle to any
scale. Adaptive dot-matrix faces snap near a preferred level. Hold Ctrl to
drag to any proportions; a face with two orientations turns when the box passes
square, unless **Lock orientation** is set under Appearance. The HP-10B, HP-20S, and HP-21S offer quarter-step zoom levels.
The top bar's **Rotate** button switches orientations when the face supports it.

The HP 49g+ and 50g can create, mount and download FAT16 SD card images
through **SD card…** in the Stack panel. The browser keeps the images in
IndexedDB. Create 16, 32 or 64 MiB cards, or import an image of 16 to 64 MiB
in whole MiB. A state remembers the selected image by name. Download the
image separately when moving a state to another browser or computer.

Panels sit beside the calculator, and below it in narrow windows.

## Build & run

```sh
make            # emu42 + emu48 + emu28 + emu71 → build/<emu>/<emu>.{js,wasm}
make coop       # the same four targets without threads: build/<emu>/<emu>-coop.*
make serve      # http://127.0.0.1:8421/ (COOP+COEP headers for pthreads)
make node-smoke # headless Emu42 pipeline smoke test
make test       # public copy and frontend unit checks
make assets     # rebuild all four faceplate catalogs
```

Toolchain: Emscripten 7.0.0 (`docs/UPSTREAM.md`). Install it with emsdk
into `emsdk/` in the repository root (gitignored), or set `EMU_WEB_EMSDK` to
an activated SDK, in the environment or on the make command line
(`tools/emsdk-path.sh` lists the lookup order). The source ZIP includes the verified firmware in `web/bundled-roms`. From a Git checkout, populate that directory with the ROM fetch command above or copy the matching web package’s `bundled-roms/` directory into `web/`. After `make`, run `tools/package-release.sh VERSION /absolute/output/directory` from a clean Git checkout to create both ZIPs, per-file UTC timestamps, a firmware and patch manifest, and SHA-256 checksums.

The threaded builds need a cross-origin isolated page (SharedArrayBuffer for
the pthread-based shim). `tools/serve.py` sends the
`Cross-Origin-Opener-Policy`/`Cross-Origin-Embedder-Policy` headers; on
hosts without them, `web/coi-sw.js` adds them after one reload. When
isolation is impossible (plain http on a LAN address, a frame, blocked
service workers) the page runs the cooperative `-coop` build instead: the
same cores and shim with every Win32 thread as a fiber on the main thread
(see `docs/ARCHITECTURE.md`). Authentic speed is identical; maximum speed is
lower (about 40× a real HP 48GX instead of about 160× with threads), so
HTTPS with the two headers is optional and buys only that. `python3
tools/serve.py 8471 --bind <LAN address> --plain` serves the
plain-http case; `?build=coop|threads` forces a build. `file://` still
cannot work and the page explains that. Releases also carry `serve.py`,
`start-windows.cmd`/`serve.ps1` (Windows PowerShell, no install),
`.htaccess`, `_headers` and `web.config` from `release/`.
`python3 tools/test_hosting.py --package DIR --windows --apache` checks
each hosting path in Chromium and Firefox. Test runs write their evidence to
`docs/evidence/`, which is not tracked.

`third_party/` holds pinned upstream trees (see `docs/UPSTREAM.md`): cloned
at release tags with the commit verified, nested `.git` removed (no
gitlinks), and content re-verifiable via `tools/vendor-sources.sh` against
`third_party/VENDOR-MANIFEST.txt`.

## Layout

- `shim/` — shared Win32 portability layer (fork of dgis `win32-layer`,
  WASM adaptations under `__EMSCRIPTEN__`; NDK-compat headers in
  `shim/emscripten/`). `shim/FORK-BASE.txt` records the fork point.
- `targets/<emu>/` — per-family glue: `emu-web-app.c` (dgis `android-emu.c`
  + WASM guards), `emu-web-bridge.c` (WASM replacement for `emu-jni.c`).
- `web/` — front-end (`index.html`, `style.css`, `app.js`): Emulator / Model /
  KML menus from the parsed catalogs, per-model sessions, a top bar with
  Appearance and Reset dialogs, and resizable side panels
  with Settings, Stack (state and stack operations as applicable per model),
  Printer (82240B paper on IR models), Debugger and Memory (the cores' own
  Emu48-lineage engine: registers, breakpoints, step into/over/out,
  disassembly, memory-map views), Keyboard (the PC keys the KML maps, read
  from its script), KML log and About; canvas blitter
  over the shared RGBA screen buffer with a resize handle,
  skin pointer input (right-click and drag-off key holds), KMI-based
  physical keyboard mapping, ROM/state/clipboard flows, asset cache and
  IndexedDB persistence. The browser suites ([docs/TESTING.md](docs/TESTING.md))
  cover routing, sessions, the printer, hosting and the side pane’s debugger
  and memory bridge; `tools/measure_switch.py` and `tools/measure_speed.py`
  measure switching and speed.
- `shim/emscripten/emu-debug.c` — the shared debugger/memory bridge behind
  the Internal debugger panel: the Windows debugger's
  breakpoint table, run/step control (F5/F7/F8/F9/F11 semantics), register
  block and disassembly/memory exports, plus the dgis `android-layer.c`
  stubs it replaces.
- `docs/` — `UPSTREAM.md` (pinned versions, hashes, licenses),
  `ARCHITECTURE.md` (upstream analysis + port design).

## Licensing

The built emulators and the printer module are distributed under
**GPL-2.0-or-later**: the Emu4x cores (Carlier/Gießelink), the dgis Android
port layers (Cosnier) and the Nonpareil+ face renderer that every target
links (`third_party/emu*plus/core/face/`, `targets/printer/`) all allow GPL
version 2 or any later version. Each source file keeps the terms in its own
header. `COPYING.GPL-2-PLUS.TXT` at the root holds the
GPL version 2 text. `lodepng` inside the vendored cores is Zlib-licensed. KML skins and
faceplates keep their authors' credits in-file (`ASSET-NOTES.txt` per
family). HP ROM images are HP's copyright and not covered by the GPL; release
packages bundle them on the basis recorded in `docs/BUNDLED-ROMS.md`, and the
vendored emu48android tree keeps dgis's copies verbatim with their notices.

HP, Hewlett-Packard and their logos are trademarks of HP Inc or Hewlett Packard Enterprise Company.
