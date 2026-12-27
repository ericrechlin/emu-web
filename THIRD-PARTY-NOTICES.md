# Third-party notices

emu-web combines the components below. Each keeps its license; the license
files and headers sit next to the code. The built emulator programs are
distributed under GPL-2.0-or-later (see README.md, Licensing).

| Component | Where | License |
|---|---|---|
| Emu28, Emu42, Emu48, Emu71 cores (Sébastien Carlier, Christoph Gießelink), as the Emu+ editions | `third_party/emu*plus/core` | GPL-2.0-or-later |
| Nonpareil+ face renderer | `third_party/emu*plus/core/face`, `targets/printer` | GPL-2.0-or-later |
| Emu Android ports and Win32 portability layer (Régis Cosnier) | `shim/`, `targets/`, `third_party/emu*android` | GPL-2.0-or-later (emu48android also carries MIT-licensed files, `LICENSE-MIT.TXT`) |
| ILPer, ILVideo80 and ILDoslink HP-IL devices (Jean-François Garnier; Christoph Gießelink) | `third_party/emu71plus/core/third_party/ilper`, `ilvideo80` | GPL-2.0-or-later |
| LodePNG (Lode Vandevenne) | `third_party/emu*plus/core/lodepng.*` | zlib |
| stb_truetype (Sean Barrett) | `third_party/emu*plus/core/third_party/stb` | public domain or MIT |
| Terminus font 4.49 (Dimitar Toshkov Zhekov) | `third_party/emu71plus/core/third_party/terminus` | SIL Open Font License 1.1 |
| Spleen font (Frederic Cambus) | `third_party/emu71plus/core/third_party/spleen` | BSD 2-Clause (`LICENSE`) |
| TeX Gyre Heros derivatives "Nonpareil Heros" (B. Jackowski, J. M. Nowacki) | `web/calculators/*/*-heros-*.ttf` | GUST Font License (LPPL 1.3c) |
| Jost derivatives "Bezel Sans", "Bezel Sans Italic" (The Jost Project Authors) | `web/calculators/emu48/` | SIL Open Font License 1.1 |
| Faceplates and keyboard maps (Eric Rechlin and the credited KML authors) | `web/calculators/` | credits in each file and `ASSET-NOTES.txt` |
| Website launcher icons, adapted from the Real 48GX icon | `web/calculators/emu48/48gx.ico` | same credits as the 48GX faceplate in `emu48/ASSET-NOTES.txt` |
| HP ROM images | release packages, `bundled-roms/` | HP copyright, not covered by the GPL; see `docs/BUNDLED-ROMS.md` |
