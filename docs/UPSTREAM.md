# Upstream sources

The threaded and cooperative WebAssembly targets use the following Windows emulator sources and Eric Rechlin’s Adaptive and Photo faceplates.

| Emulator | Version | Source tree | Source commit |
|---|---|---|---|
| Emu28+ | 1.40.0.0 | emu28plus | `087e1ef34650f29996989606a40a14e97160ac17` (pinned in `cores/cores.ini`) |
| Emu42+ | 1.33.0.0 | emu42plus | `8dc82306639ba36b88a799db1834ed7eece37b7e` (pinned in `cores/cores.ini`; has the Stack and Registers text, `core/registers.c`, which the Stack and registers panel shows, including the HP-42S's complex numbers and a fraction as it is typed on the HP 32SII, and the HP-42S keyboard map that types letters through the ALPHA menus) |
| Emu48+ | 1.68.1.0 | emu48plus | `75bf0e7b3e3b2e1d78ab7993dfe3e961042bad8c` (pinned in `cores/cores.ini`) |
| Emu71+ | 1.20.0.0 | emu71plus | `84ff6e4764db7f0cc398f2723e8e8145be439810` (pinned in `cores/cores.ini`) |

The faceplates, icons, fonts and keyboard maps under `web/calculators` are those of `emuplus-faceplates` `272299c69e968b67f719c0af35284054e7b19d2c` (the `[faceplates]` pin in `cores/cores.ini`), which has the Adaptive and Photo sets of all four programs. `cores/*/faces.txt` lists which file each one is. The changes for the web are kept as patches in `cores/*/face-patches`; in addition the canvas outside the case is transparent in every `.face` file.

The face renderer files (`core/face/`) carry the GPL-2.0-or-later notice of the Nonpareil+ commit named in each `core/face/nonpareil-revision`. Apart from that line, they are as in the commits above.

The imported C sources are in `third_party/emu*plus/core` with case-sensitive include names. The build compiles the native Saturn engine, KML parser, display code, face resolver and rasterizer. Windows dialogs, files, drawing surfaces and timers use the web shim. Emu48+ uses the site's synchronous SHA-256 implementation for the guarded ROM patches. The face bitmap crosses the shim as opaque RGBA. Keyboard maps, face descriptions, PNGs and packaged font credits come from the corresponding emulator.

The Emu48+ core supports the HP 48G with KML `Model "G"` and `Class 32`. It uses `rom.48g` with 32 KB of internal RAM and zero expansion ports. The saved RAM size distinguishes it from the 128 KB GX and G+ configurations in the existing state format.

The fixed KML bitmap supplies the browser canvas. The native renderer resolves the display, key geometry, pressed artwork, compact layout and annunciators at the face's source resolution. The browser scales that surface to fit the display. Rotate switches between the prepared faces of an AlternateFace script in place. The chooser also lists the supplied landscape and portrait KML entries. Continuous vector re-layout at arbitrary window aspect ratios is a Windows feature.

## Emu71+ sources

The cores are kept as a pinned commit plus patch files, see [CORES.md](CORES.md). The web changes are the cached unpacked ROM, the face resolved from the asset path, the face pixels kept across KML changes, and the replacement of Windows dialogs and threads by the page: the Load Program dialogs, the HP-IL Drives dialog and the video device's window messages. The Large Screen, HP-IL drive, Load Program and DOSLINK code is the code of the Windows program, with the same detection, messages and checks:

| Part | Source |
|---|---|
| Load Program (`loadprog.c`, `hp71file.c`) | Emu71+ |
| LIF volumes and image files (`lif.c`, `imgfile.c`) | Emu71+ |
| HP-IL drives (`hpildisk.c`, `ilper/`) | Emu71+, from J-F Garnier's ILPer 2.11 and Christoph Gießelink's Visual C++ version |
| HP-IL video device (`hpilvid.c`, `ilvideo/`, `third_party/ilvideo80`) | Emu71+, from J-F Garnier's ILVideo80 |
| DOSLINK (`targets/emu71/emu-web-doslink.cpp`) | `DosLinkDev.cpp` of ILDoslink 1.06 (J-F Garnier; Christoph Gießelink), GPL-2.0-or-later, on the same `CIldevBase` |
| Large Screen frame (`targets/emu71/emu-web-terminal.c`) | the Large Screen part of Emu71+ `SCALEWIN.C` and `EMU71.C` |

The Large Screen fonts are Spleen (BSD-2-Clause) and Terminus (SIL OFL 1.1) in the core, and Inconsolata, JetBrains Mono and Emu71 Terminal Code, derived from Cascadia Code (all SIL OFL 1.1), in the skin files. Their license texts are beside them in `web/calculators/emu71`.

## Android port sources

The Win32 shim and application glue derive from Régis Cosnier’s Android ports. The HP-71B port and LIF bridge use the Emu71 Android port configuration and LIF utilities. The retained Android trees are the provenance of this code and of the five Emu48 firmware images.

| Repository | Revision name | Source commit | Upstream base |
|---|---|---|---|
| github.com/dgis/emu42android | Emu42ForAndroid_2.8 | ee1e48b298775fb5ade028363c601d97da21ec18 | Emu42 1.33 (2026-09-26 release) |
| github.com/dgis/emu48android | Emu48ForAndroid_3.2 | 0e5908bcbcb068019ac5ea7ec1b2f52bbe9eb809 | Emu48+ 1.67 lineage (per hpcalc.org/details/8988) + updates |
| github.com/dgis/emu28android | Emu28ForAndroid_2.0 | e7260ae4ad1dc89d71562ed30a26c5721bca7638 | Emu28 1.40 lineage |
| Emu71 Android port (vendored) | Pinned revision | 228834887289aacecac1de463d525df7da520bcb | dgis/emu71android `b5e006a` + 13 commits (input, LIF, timers, HP-IL); kept only here: the files the build and its check take from it; the copyright line of `android-lif.c` was changed here |

## Licenses and firmware

The Saturn emulator code and Android native shim are GPL-2.0-or-later. So is the Nonpareil+ face renderer (`core/face/`, and the printer face in `targets/printer/`), so every built program is GPL-2.0-or-later. LodePNG is zlib-licensed. The faceplates retain their creators’ credits and the fonts have their license notices alongside them.

HP firmware retains its own copyright. `tools/bundled-roms.json` records firmware sources and SHA-256 digests. The release includes each listed image, HP-71B modules, the HP 39G patch and the three guarded HP 49 ROM patches. See `docs/BUNDLED-ROMS.md` for the redistribution basis.

## Toolchain

The release uses Emscripten 7.0.0 (SDK revision `6afbd83493d647051772d491124187d4e9a0cda9`). Set `EMU_WEB_EMSDK` to the activated SDK directory. Use `make` to build all eight modules.
