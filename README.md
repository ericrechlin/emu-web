# emu-web 1.1

WebAssembly ports of Christoph Gießelink's HP calculator emulators —
**Emu28** (HP-28C), **Emu42** (Pioneer series: HP-10B, HP-14B, HP-17B, HP 17BII, HP 19BII,
HP-20S, HP-21S, HP-22S, HP-27S, HP-28S, HP-32S, HP 32SII, HP-42S),
**Emu48** (HP 38G, HP 39G, HP 40G, HP 48SX,
HP 48G, HP 48GX, HP 49G and the ARM-based HP 39g+, HP 39gs, HP 40gs, HP 48gII, HP 49g+,
HP 50g family) and **Emu71** (HP-71B) — with a web front-end modeled on Régis Cosnier's Android ports.

The four Windows “+” cores run in WebAssembly. Eric Rechlin’s Adaptive faceplates open by default. The Faceplate menu groups the optional Photo set separately and downloads each picture when selected. Each model keeps its last selection. The larger display and landscape choices use the Windows face artwork and button geometry.

`docs/UPSTREAM.md` lists the four source revisions, licenses and rendering details. Open About to see the emu-web and emulator versions.

## HP-71B: Large Screen, HP-IL drives and Load program

**Large Screen.** Choose *Eric's Real HP-71B, Large Screen*. The glass shows the screen of the HP-IL video device. Select it on the calculator with `DISPLAY IS DISPLAY`. The glass is the display of an HP-IL loop, so a calculator with this face always has the HP-IL interface: a new one starts with it in Port 1, and a calculator that gets the face from the skin list, or a saved one without the interface, gets it in its first free port (the HP-71B then shows "Module Pulled" until the next key). **Large Screen** in Appearance has every item of the Large Screen menu of Emu71+ for Windows: screen size (40 x 25 to 80 x 60), keyboard (full, partially collapsed, collapsed), key hints, the Emu71/DOS keyboard, **Show internal screen** (on by default: the last row of the screen shows the display line of the HP-71B in a color of its own, as Emu71/DOS does, and the HP-IL display has the rows above it, 24 of 25), the font (Spleen, Terminus, Inconsolata, JetBrains Mono, Emu71 Terminal Code, or a TrueType or OpenType file of your own) and the HP-IL display order. The zoom menu and the resize handle work as on the other faces, with the zoom steps of Emu71+ for Windows: half steps of the font's own size (1/2×, 1×, 3/2×, 2×…), at which a bitmap font stays sharp. **Fit (Smart)**, the default, takes the largest step that fits the window; **Fit** takes any size that fits; the face keeps its own zoom, apart from the other faces. **Copy screen text**, in Files, puts the glass on the clipboard. What the glass shows is saved with the calculator: after **Save state as** and **Resume state**, or when the page resumes a model, the screen is as it was, cursor included.

**Load program.** *Load program (LIF, LEX, BIN, BASIC, hex)…* in the Files panel (it offers HP-71B Files: `*.dat;*.lif;*.bin;*.b71;*.lex;*.txt`), or files dropped on the calculator, put programs into the HP-71B with the code of the Windows program: LIF volumes (including those with the directory in sector 1 that the PIL-Box makes), transfer files, hex dumps with checksums, BASIC text and module images. It says what went in. A single program goes into RAM if it fits. A disk with several files, or with a program that will not fit, can be mounted read-only and is then kept with the HP-IL drive images. Use the drive named in the report. For example, for `:HDRIVE1` use `CAT :HDRIVE1` and `COPY name:HDRIVE1`. Nothing changes when a file is bad, too large, or the calculator is running a program, and the replace questions answer No unless you choose Yes. Its messages are titled by what they are: Information, Question, Warning.

**HP-IL drives** (Files). The two drives of the loop, `:HDRIVE1` and `:HDRIVE2`, take LIF images that this browser keeps: upload, create (128 KB to 16 MB), attach, detach, read-only, download, delete. The checks are those of the Windows program. When a drive or Doslink joins or leaves the loop, the calculator addresses the loop again by itself before its next HP-IL command, so `CAT :HDRIVE1` works right after Attach, with no `RESET HPIL`. **Doslink** serves a file of your computer to the HP-71B and keeps what the HP-71B sends: choose the input file, switch Doslink on, and then `COPY :DOSLINK TO name` reads the file and `COPY name TO :DOSLINK` fills the output file, which you download. **Clear input** takes the input file away; choosing a file again, the same one too, starts it from its beginning. **Clear pointer** does what the C button of ILDoslink (and `CLEAR :DOSLINK`) does: the next read starts the input file from its beginning again, and the next write starts the output file over; both files stay chosen. `COPY` clears Doslink by itself; Clear pointer matters for `ENTER` and for `PRINT` with `PRINTER IS :DOSLINK`.

**Ports.** *Ports…* plugs modules into ports 0 to 5, as the Port Configuration of Emu71 does: nineteen included modules, listed by name (HP 5061-7246 Diagnostic ROM, HP 5953-5622 Demonstration ROM, HP 82401A HP-IL Interface, HP 82441A FORTH/Assembler ROM, HP 82479A Data Acquisition Pac, HP 82480A Math Pac, HP 82481A Circuit Analysis Pac, HP 82482A Finance Pac, HP 82483A Surveying Pac, HP 82484A Curve Fitting Pac, HP 82485A Text Editor, HP 82488A Data Communications Pac, HP 82489A AMPI Statistics Library, HP 82490A HP-41 Translator Pac, CMT Tools, Zengrange Zenwand, JPC ROM Version F, Joe Horn's Symbolix ROM and Scott Adams's Pirate Adventure ROM). The HP-IL Interface, FORTH/Assembler ROM and Math Pac images are from hpcalc.org's `rom71.zip`; the other HP modules, CMT Tools and Zengrange Zenwand are from Sylvain Côté's HP-71 Compendium (the Diagnostic ROM goes in Port 1, where it replaces the system ROM and shows its SELECT TEST menu; empty Port 1 and press ON to get the HP-71B back); the JPC ROM, Symbolix and Pirate Adventure are from [J-F Garnier's site](https://www.jeffcalc.hp41.eu/emu71/index.html); RAM from 512 bytes to 192K; a module file you upload, once in the list, with a ROM or HRD choice beside it (a hard-wired ROM at 00000 or E0000); the number of chips, Auto or 1 to 8. **Remove** takes an uploaded file out of this browser; a file that a port holds stays until that port is emptied. Apply switches the calculator off, changes the modules and switches it on again. The HP-IL interface module must be in a port; the Large Screen calculator has it.

## Model bookmarks

The calculator picker updates the bookmark for the running model. Open a
model directly by adding its hash to the app URL, for example `#48gx`,
`#42s` or `#49gplus`. A bare URL opens the last calculator used in this
browser, or the HP 50g on a first visit. The test tools also open a family
or model with `?emu=` and `?model=`.

## HP 82240B printer

The **Printer** panel opens with Eric Rechlin’s 82240B photo and the paper
at the slot. Drag the corner to resize the printer and double-click the corner
to fit it again. Click the triangle to feed one pass (eight dot rows). Click the exposed paper and confirm to tear off the tape. **Paper advance** feeds the same printer in either view. Clear
**Real printer** to see the full tape and decoded text. **Save PNG** downloads
the full plain tape in either view.

The character set menu defaults to **Auto** and selects the printer character
set when you switch calculators. **Authentic** starts in Roman-8 and follows
the calculator's printer commands. Choose **Always 82240A** or **Always 82240B**
to keep a fixed character set.

On the HP 39g+, enter `PRHISTORY` in HOME to print the calculation history.

On the HP 48gII, HP 49g+ and HP 50g, open **APPS › I/O functions › Print** on the
calculator and set **Port** to **Infrared**. In RPN mode, run `-34 CF`.
Then print normally (for example, `PR1` prints stack level 1).

## ROM images — bundled, user ROMs override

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
is deleted. A ROM dropped on the calculator
(size/extension caps, packed and nibble-expanded
formats, asset-name collision rejection) is stored in IndexedDB and always
takes precedence over the bundled one; the KML list marks that model's
entries `(your ROM)`. The `local-roms/` channel (gitignored,
served at `/roms/`) still feeds the acceptance self-tests.

The browser tab uses the running calculator’s skin icon — the Icon line of its KML, listed as `icon`
in the catalog and loaded with the skin's other files — or, for a skin
without one, a small rendering of its faceplate. With no calculator running
it is the icon of Eric's Real 48GX (Large Full), which `index.html` names.

Each model opens in **Fit (Smart)** until you choose a zoom. On Adaptive faces,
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
  Appearance, Reset and Settings dialogs, and side panels (several at once, resizable)
  with Stack (state and stack operations as applicable per model),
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
