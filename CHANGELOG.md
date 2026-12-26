# Changelog

## [1.1]

- On the website, **Appearance** now offers **Grid lines between the LCD's dots** for dot-matrix displays. It starts off. Screen copies look the same with either setting.
- The HP-28C, HP-28S, HP-42S and HP 48 and 49 families accept pasted calculator symbols such as π and ≤. An unsupported character becomes one `?`. For example, `12″` becomes `12?`. The HP-71B names an unsupported character before typing anything.
- On the HP-28C, HP-28S, HP 48S/SX, HP 48G/G+/GX and HP 49G, a second **Paste** could damage the stack, even after saving and reopening the calculator.
- The HP-22S, HP-32S and HP 32SII show which variables and sums have yet to be allocated. Both 32 models also show free memory.
- Lite shows numbers and fractions as you enter them and reads the HP-14B payment and future value from the correct registers.
- Opening a state file asks before it replaces a calculator. Each model has one saved calculator, and an opened state took its place without a word, also when it was the state of another model than the one on the screen. Now **Open state**, a dropped state file and **Resume state** ask, and **Save as a File** downloads the calculator that would be replaced first.
- A state file from Emu+ for Windows with a rotated faceplate loads a second faceplate. When the page was hidden or closed just then, the opened calculator was saved in the place of the one that ran before.
- The page saves a calculator soon after it was used. Before, it was saved when its tab was hidden or closed, so a browser that crashed or a computer that lost its power took everything since then. While a program runs, it is saved from time to time.
- On the HP 38G, 39G, 40G, 48, 49 and 50 series, saving while the calculator read its clock could clear the stack or calculation history. This could happen even while typing a digit with the clock hidden. Version 1.1 waits until the calculator sleeps to set its clock. A version 1.0 file saved during the clock read opens intact. A later save with an empty stack cannot restore lost entries.
- On the HP-71B, saving during `WAIT` could leave the program stuck. It now continues when the wait ends, even if you reopen a file saved during the wait in version 1.0. The clock catches up at the next command prompt. A pasted program that ends with `RUN` no longer reports that pasting stopped just because the program is still running.
- After the first successful save, the page asks the browser to protect saved calculators when disk space runs low. The browser can decline. Firefox would show a prompt, so the page omits the request there. Keep a file of important work with **Save state as**.
- Opening an HP 49G, 50g or 48gII file no longer briefly reports a Port 1 card error for the calculator's internal memory.
- Terminal keys, key hints and keyboard pastes now trigger automatic saves. During a switch to another family the page waits for the new calculator before accepting input.
- If another tab has saved the same calculator, its save stays in place. The website tries to keep this tab’s calculator as a separate copy when you close or reload the tab.
- If version 1.0 left two different saves for a calculator, one opens and the other is available for download in **Settings**. You can delete each extra copy separately.
- If two tabs change the same RAM card, SD card or HP-IL disk, the website keeps a separate copy and tells you both names. Closing the second tab used to lose one of the changes.
- On the HP 48SX and 48GX, **Apply** now asks before a RAM card change restarts the calculator and clears the stack. **Cancel** leaves both ports unchanged. Giving the same card a different name no longer causes a restart.
- HP 48SX and 48GX: a RAM card stays one card when the page is closed before the browser has stored the last save. The library could get a second, nearly equal card.
- HP-28C: a new or reset calculator no longer loses its stack when the page first saves it. A calculator that 1.0 saved in this state opens with its stack again. This does not work if it had been reset after earlier use. The page keeps the saved state as it was, and says under which name.
- HP 49G, 49g+ and 50g with a ROM file of your own: a calculator that belongs to it, for example from Emu48+ for Windows, keeps its stack when it is opened. Version 1.0 cleared the stack once.
- HP-71B, HP-IL drives: writing to a disk image (`INITIALIZE`, `COPY`, `CREATE DATA`) could stop or crash the page, show a wrong drive status, and leave a disk with which the HP-71B did not start again. It no longer does, and the HP-71B starts with such a disk.
- HP-71B: a disk image on which one file was not completely written, because the page stopped or was closed in the middle of it, can be used again. The missing part is blank, the other files are unchanged, and a message names the file.
- HP-71B: when a disk image cannot be opened at the start, a message now names it and says why. The file is kept as it is.
- HP-71B: an HP-IL drive whose disk image does not exist is now on the loop without a medium, as in Emu71+ for Windows, and `INITIALIZE` makes the disk. Before, the drive was refused.
- HP-71B: after an interrupted session, a disk image that had been replaced by another disk or an older copy got the old journal written into it. Such a journal is now not used: it is renamed to NAME.journal.old, and a message names the image and that file.
- HP-71B: ON and then **Paste** while a command writes to a disk broke the command off, and the disk could list a file that was not completely written. Paste now waits until the cursor blinks. When it does not, the page says that the calculator is busy and nothing is pasted.
- HP-71B: **Paste** takes a text of several lines, for example a BASIC program. Each line is typed and followed by END LINE; before, everything went into one line and the rest was cut off without a word. Pasting stops at a line that the calculator refuses, and the message names it. A text of one line goes into the display as before.
- Closing the page while **Load program** was typing an HP-71B program could leave a partial program in place of the original. The page now saves the calculator before loading or pasting several lines and suspends automatic saves until the operation ends. If the browser crashes, the calculator can reopen at that save without the interruption notice.
- HP-71B: a command that shows its result in steps, such as `CAT`, could stop at its first line until a key was pressed. It now goes on by itself.
- The HP-71B Large Screen starts faster. If a saved calculator ends partway through the screen, the calculator opens with a blank Large Screen. You can download the original file in **Settings**.
- The HP-71B keeps the SECURE and PRIVATE flags when exporting files to a LIF disk. A warning appears if the browser cannot save a disk.
- A ROM file of the wrong size is refused, and the message names the right size. **Use included ROM** removes a ROM file of your own again; the saved calculators stay.
- When the connection breaks while a calculator loads, the message says so. Before, the page could ask for a ROM file that the site has, or show the text of a programming error in Firefox.
- When emu-web cannot start, for example because the page was opened as a file, the message that says why can be read in the light color scheme too. Its text was dark on a dark background.
- HP 48G, 48G+ and 48GX: the DEL legend is centered on its key.
- The rounded corners of the photo-realistic faceplates no longer have a light rim. The pixels at the edge now have the color of the case.
- Your own faceplates: buttons whose scripts press or release each other no longer stop the page, a script with many buttons and very large numbers no longer overruns the button list, and a bitmap whose header does not fit its data is refused.
- Load object: a file with objects nested more than about 1,000 deep is refused instead of stopping the page.
- HP 50g: a damaged SD card, whose directory runs in a circle or names clusters outside the card, no longer stops the page or changes other files.
- HP 39g+, 48gII, 49g+ and 50g: a division by zero in one of the additional processor instructions gives 0 instead of stopping the page.
- HP 48 and 49 family: a damaged state file without main memory is refused.
- Changing Port 2 cards repeatedly no longer uses up memory. SD images with long names keep their names when you transfer a calculator.
- A saved calculator can reopen with all 256 breakpoints.
- The page's self test for developers no longer runs on a released page, where a link with `?selftest=1` replaced the saved calculator.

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
