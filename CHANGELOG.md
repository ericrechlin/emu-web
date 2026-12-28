# Changelog

## [1.1]

- You can install the website and open emu-web in its own window without an address bar.

### Saving and opening calculators

- The website and Lite start saving after about a quarter of a second of quiet. Repeated saves can take longer, especially with large cards. They also save periodically while a program runs. This includes input from key hints, the terminal keyboard and keyboard pastes. A crash can still cost you recent work. Use **Save state as** to keep a file.
- When you open or drop a state file, the page asks before replacing a calculator you’ve used or saved. **Resume state** on the website asks too. The question names the model, even if a different one is on the screen. Choose **Save as a file**, check your downloads, then choose **Open the other file**.
- Opening a Windows state with a rotated faceplate no longer risks saving it under the previous model if you leave the page while it loads. The page waits for the new calculator before accepting input when you switch families.
- If another tab has saved the same calculator, this tab stops saving over it. The status line says so at once, and the page asks when you pause typing. Choose **Stay here**, then **Save state as** to keep your work. On the website, the browser also tries to keep a separate copy when you close or reload the tab.
- If 1.0 left two different saves for one calculator, one opens and you can download the other in **Settings**. On the website, you can also delete individual copies.
- Lite keeps your latest changes when the browser database can’t save and the clock is set back between visits.
- When you close the website with a large HP 48GX RAM card, the browser can start saving while the page makes its quick copy.
- On the website, **Save state as** keeps the previous **Resume state** copy if this tab hasn’t opened or saved it during this visit, or if **Resume state** couldn’t open it. You can download it in **Settings**, even if it needs a different ROM.
- When two tabs open together, the page checks whether the first is still running. During an HP-71B load, the second tab tells you to use **Save state as** to keep your changes.
- Where supported, the page asks the browser to protect saved calculators when storage runs low. The browser can decline. The page skips this request in Firefox to avoid a prompt.
- Following a link to the website’s diagnostic test can no longer replace your saved calculator.
- Lite downloads are smaller because only the HP-71B page carries its program loader and multiline Paste code.
- The browser tests check that a damaged disk leaves the previous drive alone, an empty state file is refused and cancelling a load shows a report.

### Faceplates, keyboard and display

- You can keep using the calculator while you change its speed or sound in the website’s **Settings** panel. Messages appear below the toolbar, clear of the keys and open tools.
- On the website and in Lite, choose **On top** to keep the calculator above other windows in browsers that support it. Close the small window to return to the tab. Closing the tab closes the calculator too. The small window opens with the calculator alone, and a panel you open there lies over it until you close it or press Esc. The tab's panels come back when it closes, with what you typed and with the result of anything that was still running.
- In Lite the calculator shows a focus outline only when you reach it with Tab or Shift+Tab. Switching back to the window leaves the outline off.
- **LCD pixel borders** are off by default on dot-matrix displays. Turn them on in **Settings** on the website and in Lite. The browser remembers your choice. Screen copies are unchanged.
- On the website, Fit keeps the whole calculator in a small window when you hide or show the toolbar.
- On the website, you can keep typing on the calculator after you click the arrow that hides or shows the toolbar.
- If the display changed just as you let go of a key, the next press of that key could be missed, rarely, as in 1.0. This no longer happens.
- At fractional zooms, strokes on the LCD keep an even weight with or without grid lines. Whole-pixel zooms stay sharp.
- On narrow screens the hint about pressing **No** on the HP 48GX appears below the toolbar.
- The save tests now listen for gaps in an HP 48GX tone in Firefox as well as Chromium.
- On the website, the HP-27S Photo faceplate fits its picture.
- At high contrast, the HP-28C now leaves a disabled display row blank in the right place.
- On the HP-22S, HP-32S and HP 32SII Adaptive faceplates, GRAD mode now shows GRAD instead of RAD. Flag 1 matches the other flags. The HP 48G, 48G+ and 48GX have a centered DEL label. Rounded faceplate corners no longer have a light rim.
- In landscape, the shading on the Pioneer models follows the bend above the keys and the trim joins smoothly in Compact. Compact no longer shows the triangle above the HP 38G name.
- Type a double quote on the HP-28C or HP-28S to start a string. On the HP-20S and HP-21S, the PC keys A through F press the six top keys, which have these letters on them. Shift+E enters an exponent.
- Lite’s register panel shows numbers and fractions as you type, preserves the digits of very small values such as `3e-324` and reads the HP-14B payment and future value from the correct registers.
- **Paste** recognizes symbols such as π and ≤ on the HP-28C, HP-28S, HP-42S and HP 48, 49 and 50 series. An unsupported character becomes one `?`. A complex number with mismatched separators, such as `(1.5;2.5)`, now stays text. In 1.0 it could become `(15,25)`. An exponent longer than three digits also leaves the entry as text.

### Memory, cards and files

- **HP-28C.** A new or reset calculator keeps its stack on the first save. If 1.0 saved part of memory in the wrong place, 1.1 keeps the original and offers it for download in **Settings**. It cannot recover missing entries.
- **HP 48S, 48SX, 48G, 48G+ and 48GX.** A second paste in Lite or a save right after a paste on the website could clear the stack. Saving now lets the paste finish.
- **HP 38G, 39, 40, 48, 49 and 50 series.** Saving during a clock read could clear the stack or history. The page lets the read finish before updating the clock, even when reopening a state saved at that point in 1.0. A later save made after a reset can’t restore lost entries. If the debugger stops during the read, the page warns you and keeps the last save. Run or step ahead and save again.
- These models also reject state files that lack main memory. If the damaged state is already in the browser, you can download it.
- **HP 48SX and 48GX.** **Apply** asks before a RAM card change restarts the calculator and clears the stack. **Cancel** leaves both ports alone. Renaming a card no longer restarts the calculator. Closing the page during a save no longer creates a duplicate RAM card.
- On the HP 48GX, the quick copy made when you leave uses less space for large RAM cards. If that copy is damaged, you can download the original text and keep saving the calculator. A very full card can still exceed the browser’s limit. Use **Save state as** to keep a file.
- Repeatedly changing Port 2 cards no longer uses up memory. Long SD card image names survive a transfer. Download the SD card image separately from the calculator state.
- The card test now lets the HP 48GX finish restarting after repeated saves before checking the last stack entry.
- On the HP 49g+ and 50g, the browser starts saving a changed SD card as soon as the calculator is idle.
- If the browser closes during a save, the calculator’s quick copy can also recover small changes to an SD card or HP-71B disk. If the changes don’t fit or the image has changed, the page warns you to check the files.
- When a program moves a file from an SD card or HP-71B disk into memory, the automatic drive save also keeps the calculator. A browser crash could previously leave the file missing from both places.
- If the calculator writes to a drive again while a save waits for the browser, that save now includes the later changes in memory too.
- The Lite test now waits for both the calculator and the SD card to finish saving, then checks the stack and recalls the stored value.
- If two tabs save different versions of a RAM card, SD card or HP-IL disk, a message identifies the separate copies.
- Opening an HP 49G, 50g or 48gII state no longer flashes a Port 1 error for internal memory.

### HP-71B

- If a disk can’t be opened, the message explains that the HP-71B may already have finished pending writes to the file.
- If the browser closes during **Paste** or **Load program**, the warning stays with the saved calculator until you read it.

- **Paste** enters multiple lines one at a time at an empty prompt, pressing END LINE after each. Each line can contain up to 95 characters. A single line goes at the cursor. The page identifies unsupported characters and lines the calculator refuses. A final `RUN` can start your program without a false warning.
- **Paste** and **Load program** wait for the blinking cursor and report when the calculator is busy. Before loading a program or pasting several lines, the page tries to save the calculator. If it can’t, it asks whether to continue. After an interruption, check the program before trying again.
- Automatic saves let a running program continue through `WAIT`. If you reopen a calculator saved during `WAIT`, the program can still stall. Press ON to stop it, then restart it.
- On the website, the cursor blinks and the clock runs at the right speed in browsers on Windows. In 1.0 both could run several times too slow, and so could `WAIT` and `ON TIMER`.
- Writing to an HP-IL disk image could freeze or crash the page and damage the disk. This is fixed. The page reports failed saves and names any image it can’t open at startup. A drive with a missing image joins the loop empty. Use `INITIALIZE` to create the disk.
- Downloading a mounted disk includes recent changes. LIF export keeps the SECURE and PRIVATE flags.

### Website

- **Load ROM…** checks the size of your ROM against the included one. **Use included ROM** removes your custom ROM from this browser and keeps your saved calculators.
- If you stop the calculator in the debugger, changing settings or faceplates no longer starts it again. Commands such as **Copy**, **Paste** and **Load object** tell you when you need to let it run first. Reopening a calculator restores up to 256 breakpoints.
- On the website and in Lite, the checkboxes in **Settings** line up, and buttons that wrap onto a new row keep their distance. Buttons and headings use the same capitalization throughout.
- Startup messages are readable in light mode and distinguish an interrupted download from a missing ROM.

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
