# Changelog

## [1.1]

- Two tabs with the same calculator: a tab no longer writes its calculator over one that another tab has saved since. It keeps its own calculator, says that it is not saved, and offers to reload.
- A ROM file of the wrong size is refused, and the message names the right size. **Use included ROM** removes a ROM file of your own again; the saved calculators stay.
- HP-28C: a new or reset calculator no longer loses its stack when the page first saves it. A calculator or state file that 1.0 saved at that moment opens with its stack, unless the calculator had been reset after earlier use.
- The page's self test for developers no longer runs on a released page, where a link with `?selftest=1` replaced the saved calculator.
- HP 48G, 48G+ and 48GX: the DEL legend is centered on its key.
- The rounded corners of the photo-realistic faceplates no longer have a light rim. The pixels at the edge now have the color of the case.
- When the connection breaks while a calculator loads, the message says so. Before, the page could ask for a ROM file that the site has, or show the text of a programming error in Firefox.

## [1.0]

emu-web runs 28 HP calculators, from the HP-10B to the HP 50g, in a web browser. It is Christoph Gießelink's Emu28, Emu42, Emu48 and Emu71 in Eric Rechlin's extended versions Emu28+, Emu42+, Emu48+ and Emu71+, compiled to WebAssembly. There is nothing to install, and the ROM of every calculator is included.

### Two forms

- **The web site**, with every calculator and every feature below. It runs on any web server, also in a subfolder and without https, or on your own computer with the start script in the ZIP.
- **Lite pages**: 30 calculators, each a single HTML file. Save it on a computer, phone or tablet and open it offline.

### Every model

- **Business:** HP-10B, HP-14B, HP-17B, HP 17BII and HP 19BII.
- **Scientific:** HP-20S, 21S, 22S, 27S, 32S, 32SII and 42S.
- **Graphing and RPL:** HP-28C, 28S, 38G, 39G, 39g+, 39gs, 40G, 40gs, 48SX, 48G, 48GX, 48gII, 49G, 49g+ and 50g. The 48S and 48G+ are faceplates of the 48SX and 48GX, and Lite pages of their own.
- **BASIC computer:** HP-71B.

### New compared with the original emulators

- **The browser as platform.** Mouse, touch and PC keyboard all work, and each calculator continues where you left it. Its state can also be saved to a file and opened again.
- **Dynamic faceplates.** Every model has a photo-realistic faceplate drawn from vectors, sharp at any size, and a compact one for small screens. All models except the clamshells come in portrait and landscape. The zoom fits the window and prefers the sizes at which the display's pixels stay even.
- **More looks.** The 50th anniversary HP-14B and 32S, later color schemes of the HP-10B, HP 17BII and HP 32SII, the international HP 19BII, flush and recessed displays, the blue HP 50g, and photo faceplates as a choice.
- **Stack and registers** in a panel beside the calculator for every Emu42+ model except the 28S, with complex numbers on the HP-42S and fractions on the HP 32SII.
- **SD cards** in port 3 of the HP 49g+ and 50g: FAT16 images of up to 64 MB. RAM cards for the HP 48SX and 48GX are kept in the browser under names of your choice.
- **HP-71B with a large screen** of 40 × 25 to 80 × 60 characters, several fonts, a keyboard that can be hidden in part or completely, and the keys of Emu71/DOS if you want them.
- **HP-71B programs with one click:** LEX, BIN and hex files, BASIC as plain text, and LIF disks. Two HP-IL disk drives, Doslink and nineteen plug-in modules are built in, and programs can be exported to a LIF disk.
- **An HP 82240B printer** for 17 models that print. Tear off the paper, or save it as a picture.

### Also there

- Objects loaded onto the stack and saved from it on the HP 48, 49 and 50 series; copy and paste of numbers and text.
- The real calculator's speed, 2×, 4×, or as fast as your computer allows, and the beep.
- A debugger with breakpoints, disassembly, registers and memory.
- Your own faceplates and ROM files, and links to HP's manuals for each calculator.

emu-web is free software under the GNU General Public License, version 2 or later. The ROMs are HP's copyright. HP, Hewlett-Packard and their logos are trademarks of HP Inc or Hewlett Packard Enterprise Company.
