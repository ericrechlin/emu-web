# emu-web 1.1

emu-web runs the Windows Emu28+, Emu42+, Emu48+ and Emu71+ cores in WebAssembly. The browser portability layer derives from Régis Cosnier’s Android ports. About lists each core version and opens the local license and attribution index. The emulator programs are distributed under GPL-2.0-or-later. See [Licenses and credits](LICENSES/index.html) for the texts and `BUILD-INFO.txt` for the source commit and build checksums.

## ROMs are included

Choose a calculator to start it. The website checks each included HP ROM against the SHA-256 hash in `BUNDLED-ROMS.txt`, which also lists the sources. HP owns the ROMs and has allowed their distribution for decades. They are outside the GPL. See `ROMS-NOTICE.txt`.

To use a ROM of your own, start the model and choose **Load ROM…** in **Appearance** or, on the HP-71B, in **Files**. You can also drop the ROM on the calculator. Use a filename from the table or a file ending in `.rom`. If prompted, choose **Use that name** to match the model. The page checks the file size. Reload the calculator to use the new ROM.

| Calculator | ROM filename |
|---|---|
| HP-28C | `HP28C.ROM` |
| HP-10B through HP-42S in Emu42 | Model name without spaces or hyphens, such as `HP10B.ROM`, `HP32SII.ROM` or `HP42S.ROM` |
| HP 38G | `rom.38g` |
| HP 39G, 39g+, 39gs, 40G and 40gs | `rom.39g` |
| HP 48S and 48SX | `rom.48s` |
| HP 48G, 48G+ and 48GX | `rom.48g` |
| HP 48gII, 49G, 49g+ and 50g | `rom.49g` |
| HP-71B | `HP71B.ROM` |

The browser stores your ROM locally. Models that look for the same filename share your override. **Use included ROM** beside **Load ROM…** removes that override and reloads the page. Your saved calculators stay in the browser. Keep the original ROM with any state that needs it. With a custom Flash ROM on an HP 49G, 49g+ or 50g, reopening the calculator can clear the stack. Store important results in variables first.

## Installing the website

On HTTPS or localhost, use **Install** in Chrome for a window without an
address bar. On iPhone use Safari's **Share → Add to Home Screen** and turn
on **Open as Web App** if offered. Keep the server available. It should send
`.webmanifest` files as `application/manifest+json`.

In Chrome the app and a tab at the same site in the same profile share saves.
The first window to save keeps the main copy. Close one before you continue
in the other. An iPhone Home Screen app starts with its own storage.
Use **Save state as** in Safari and **Open state** in the app for each
calculator. Keep those files until you have checked your work. Where
**On top** is available, its small window keeps the browser's title bar
with the site name.

## Running it

**Easiest, on your own computer:** unzip, then

- **Windows:** double-click `start-windows.cmd`. It runs a small local
  server with the built-in Windows PowerShell (nothing to install) and
  opens the browser. Close its window to stop it.
- **macOS, Linux, or Windows with Python:** run `python3 serve.py` in the
  folder (`python serve.py` on some Windows installs).

Both open `http://127.0.0.1:8000/` (or the next free port). Opening
`index.html` directly from disk (`file://`) cannot work: browsers do not
let a `file://` page load the emulator files. The page says so and points
to these launchers.

**On a web server:** upload the folder anywhere, including a subdirectory.
Plain `http://` works, also from a network address or host name (for
example `http://192.0.2.20:8000/`).

Every emulator comes in two builds and the page picks one by itself:

- The **threaded** build runs the emulator on its own browser thread. It
  is the faster one at maximum speed (about 160 times a real HP 48GX in our
  measurement), but browsers allow it only on a "cross-origin isolated"
  page: https or `localhost`, plus two response headers.
- The **single-thread** build runs everywhere else, including plain http
  from a network address. Authentic speed is exactly the same; maximum
  speed is lower (about 40 times a real HP 48GX), because it shares the
  page's thread with the user interface.

To get the threaded build on your own server, serve the folder over https
with these two headers:

```
Cross-Origin-Opener-Policy: same-origin
Cross-Origin-Embedder-Policy: require-corp
```

- Apache: the included `.htaccess` sends them (needs `AllowOverride
  FileInfo` or `All`, and mod_headers).
- Netlify or Cloudflare Pages: the included `_headers` file.
- IIS: the included `web.config` (it also adds the MIME types IIS lacks).
- nginx: `add_header Cross-Origin-Opener-Policy same-origin always;` and
  `add_header Cross-Origin-Embedder-Policy require-corp always;`

If the server sends no headers, `coi-sw.js` (a small service worker) adds
them and the page reloads itself once on the first visit. That works over
https and on `localhost`, but not in browser windows that block service
workers (for example Firefox private windows).

Without them (or over plain http from a network address, where browsers
switch the threads off whatever the server sends) the page uses the
single-thread build. `?build=threads` or `?build=coop` in the address
forces one of them; a forced threaded build that cannot start explains why,
with a **Retry** button and a **Copy details** button for bug reports.

Tested hosting (Chromium and Firefox, real HP-71B firmware started from
the bundled ROM): `serve.py`, `start-windows.cmd` on Windows PowerShell
5.1, Apache with `.htaccess`, a plain static server on localhost in a
subdirectory, and https on a non-localhost name in a subdirectory, plus
the explanations for `file://`, LAN http, embedding in a frame and blocked
service workers. Safari, nginx, IIS and Netlify were not tested.

## Upgrading a hosted copy

Copy the new files into the same directory, keeping the old files for
open tabs, and replace `index.html` last. Configure the host to revalidate
the entry page on each visit, including directory URLs. The names of
scripts, engines, catalogs, faceplates and ROMs include the first 16 digits
of their SHA-256 so each page loads its own files. The full hashes are in
`SHA256SUMS`.

Reload the page to use the new version. If the old files have already
been removed and a calculator fails to start, reload the page in that tab.
Keeping the same origin preserves the browser's saved calculators, ROMs
and settings.

## Starting a calculator

The page starts a calculator by itself: on a first visit it opens the
HP 50g.

1. **Calculator model** lists all calculators with descriptive names. Choosing a
   model loads its engine automatically.
2. **Faceplate**, under the **Appearance** button, groups the model's Adaptive and Photo skins. Each calculator opens with its Adaptive faceplate until you choose a different one. Photo images download when selected. Use **Rotate** where the faceplate supplies an alternate orientation, or choose a compact entry. The browser scales the prepared Windows layout to fit the screen. Switching between compatible faceplates keeps the calculator's memory.

The browser keeps a separate calculator for each model. It saves soon after you use the calculator and periodically while a program runs. A crash can still cost you recent work. Use **Settings → Save state as** for important work.

The **Reset** button offers **Reset**, which presses the calculator’s reset button, and **Factory reset**. Both ask first. **Factory reset clears every program, variable and setting on every model.** Use **Save state as** first if you want to keep your work.

**The following list applies only to Reset.**

- The HP-10B, HP-20S, HP-21S and HP-71B lose everything in memory.
- The HP-28C, HP-28S, HP-32S, HP 32SII and HP 48, 49 and 50 series lose the stack. They keep programs, variables and settings.
- The HP 38G, 39 and 40 series lose the list of calculations. They keep programs, variables and settings.
- The HP-42S keeps its memory, including the stack.
- The HP-14B keeps stored numbers and settings. The HP-17B, 17BII, 19BII, 22S and 27S also keep equations.

The small triangle hides or restores the toolbar. If you opened the site
in a folder, its name links to the page above it. Choose a model, then
**Appearance** for the faceplate, **Lock orientation** or **Virtual LCD delay**
on Emu48. **Rotate**, **Zoom** and the model’s tools follow. Several panels
can be open at once. Drag the left edge of a panel to resize it.
The last group includes **Theme**, **Keyboard labels**, **Reset**,
**Internal debugger**, **On top** where supported, **Settings** and **Help**.

In **Settings**, you can use the calculator as you adjust **Speed**
(1× real time, 2×, 4× or Maximum) and **Play calculator beeps**. You can
also save and open states here.

Each model starts in **Fit** and remembers the zoom you
choose for Adaptive, Photo and the HP-71B Large Screen separately. On Adaptive faces, 1× maps
one square LCD dot to one device pixel, including on high-DPI displays.
An LCD with rectangular dots uses its smallest whole-pixel aspect ratio at
1×. The menu steps through whole multiples and includes smaller fractions
where an axis can stay at a whole-pixel pitch. The HP-10B, HP-20S, and HP-21S
offer quarter-step zoom levels. Adaptive dot-matrix faces snap near preferred
scales as you drag the resize handle. Hold Ctrl to drag to any proportions.

On dot-matrix screens, **LCD pixel borders** are off by
default. Turn them on in **Settings** to see fine gaps that scale with
the dots. This browser remembers your choice. Saved calculators and
screen copies are unchanged. The HP-10B, HP-20S and HP-21S
have segment displays and the HP-71B Large Screen uses a separate terminal,
so the option is hidden there.
Double-click the handle to return to **Fit (Smart)**,
which uses the largest preferred zoom that fits. The menu
includes preferred sizes up to twice the window dimensions for dot-matrix
faces. Seven-segment preferred sizes fit within the window. Drag the resize
handle to enlarge the face further and scroll to reach the rest. Photo zoom
is relative to the source bitmap, with quarter steps for seven-segment models.
Use **Rotate** in the top bar to switch the orientation of a supported face.

The **Printer** panel shows the HP 82240B on models that can print. With **Real printer** selected, an Adaptive faceplate shows a moving printhead under a translucent cover. A Photo faceplate shows the printer photograph. Drag the corner to resize the printer and double-click it to fit again. Click the power switch to turn the printer on or off, **Paper advance** to feed paper or the exposed paper to tear it off after confirmation. Clear **Real printer** to see the full tape and decoded text. **Save PNG** downloads the full tape in either view.

**Auto** selects the printer character set for the active calculator.
**Authentic** starts in Roman-8 and follows the calculator's printer commands.
**Always 82240A** and **Always 82240B** keep a fixed character set. The browser
remembers the selection.

On the HP 39g+, enter `PRHISTORY` in HOME to print the calculation history. On the HP 48gII, HP 49g+ and HP 50g, open **APPS → I/O functions → Print** on the calculator and set **Port** to **Infrared**. In RPN mode, run `-34 CF`. Then use `PR1` to print stack level 1.

Use the keyboard or click the calculator keys. On the HP-20S and HP-21S, A through F press the six top keys, which have these letters on them, and Shift+E enters an exponent. On the HP-28C and HP-28S, type a double quote to start a string. Right-click a key to hold it down, then click another key to release both. You can also hold a key by dragging off it before letting go. This works on touch screens too.

## Saving and opening calculators

**Save state as** starts a download. If the browser also stores a copy,
**Resume state** can reopen it. **Open state** reads a state file from
your device. You can also drop a state file on the calculator.

Before replacing a calculator you’ve used or saved, the page names the
model that would be replaced. For example, if you’re using an HP 50g and
open an HP 48GX file, the question is about your saved HP 48GX.

- **Save as a file** starts a download of the calculator named in the question. Check that the file is in your downloads, then choose **Open the other file**.
- **Open without saving** replaces that calculator without downloading it.
- **Cancel** leaves the calculator in place.

**Resume state** has one slot per emulator family. For example, the HP 48GX and HP 50g share one slot. If this tab hasn’t saved or opened the previous state, or if **Resume state** couldn’t open it, **Save state as** keeps the previous state too. You can download it in **Settings**. These copies use browser storage until you clear the site’s data.

If version 1.0 left two different saves of one calculator, the website
keeps both. One opens automatically. Find the other under **Settings** →
**Saved calculators**. Download it and use **Open state** to see it.
Each copy has a short code beside its date and in its filename. Downloading
leaves the copy in the browser until you choose **Delete…** and confirm.
If the browser cannot keep both, automatic saving pauses. Download the
other save from the status line and reload to try again.

If 1.0 saved part of an HP-28C’s memory in the wrong place, the stack or variables may be missing. Choose **Save as a file** to keep the original. If the browser could store it, you can also download it later from **Settings**. Version 1.1 prevents the problem on new saves but can’t reconstruct missing data.

On the HP 38G, 39, 40, 48, 49 and 50 series, a save during a clock read could clear the stack or history in 1.0. Version 1.1 lets the clock read finish. If the debugger stopped the calculator during that read, the page keeps the last save and warns you. Run or step ahead and save again. A state saved after a reset can’t bring back lost entries.

On the HP-71B, automatic saves let a program continue through `WAIT`. A program can still stall if you reopen a calculator saved during `WAIT`. Press ON to stop it, then restart it.

If the browser closes during a save, the calculator can also recover small
changes to an HP-71B disk or an HP 49g+ or 50g SD card. If you see
**Interrupted save**, check the files before continuing. The last changes
may be missing.

## Copy and paste

**Copy stack** (Emu71: **Copy display**) puts the text straight on the
clipboard. **Paste** reads the clipboard directly on https and localhost.
Over plain http browsers don't let a page read the clipboard, so there the
button says **Paste…** and asks for the text.

On the HP-28C, HP-28S, HP-42S and HP 48, 49 and 50 series, **Paste**
uses the calculator’s own symbols where possible. Each character above
U+00FF without a match becomes one `?`, even for an emoji. The HP-71B
checks all the text first. It names any unsupported character and leaves
the input line untouched.

On the HP-71B, wait for the blinking cursor before using **Paste** or **Load program**. Paste a single line at the cursor or several lines at an empty prompt. Each line can contain up to 95 characters. For multiple lines, the page presses END LINE after each one. If the page can’t save before loading a program or pasting multiple lines, it asks whether to continue.

## Troubleshooting

If the page ever hangs or crashes while it resumes a model's saved
calculator, the next load asks whether to start a new calculator instead;
the old one is set aside, not deleted, and can be downloaded from the
status line. Adding `?fresh` to the address skips all saved calculators
once.

## Calculator features

**Emu42.** as on the real calculators, holding ON and pressing the 4th or
5th key of the top row starts the built-in self-test (the 5th runs until
stopped, showing a blank or patterned display); hold ON and press the 3rd
key of the top row to end it.
The browser tab shows the running calculator: the icon of its faceplate,
or a small picture of the faceplate where it has none.

**Emu48.**

- **Load object…** puts a file on the stack, as Emu48's Edit ▸ Load Object:
  an HP binary object (`HPHP48-`/`HPHP49-` header) becomes that object, any
  other file a string. Dropping an HP binary on the calculator does the same.
- **Save object** saves the object in stack level 1 as `object.hp`.
- **Cards…** manages the RAM cards of the 48SX and 48GX. Every card is
  saved in this browser under a name, in one library that both ports
  share. Each port has the same controls: pick a saved card, create an
  empty one or import an Emu48 `.bin` image, then click **Apply** to
  insert it. **Remove** takes the card out and returns it to the lists, so
  a card that fits can go into either port; a card is in one port at a
  time. **Rename…** changes a saved card's name; it keeps its data and the
  port it is in. Clear **Write-enabled** and click **Apply** to
  write-protect an inserted card. Both ports on the 48SX and port 1 on the
  48GX take 32 KB and 128 KB cards. Port 2 on the 48GX takes 128 KB,
  256 KB, 512 KB, 1 MB, 2 MB, and 4 MB cards; each port's list only offers
  the saved cards that fit it. Browser sessions and downloaded states
  include the inserted cards, their names, data, and write protection. Use
  **Download** in the Cards dialog to get a standalone Emu48 `.bin` image.

  Changing a RAM card restarts the calculator and clears the stack. If the
  card is merged with the calculator memory, your variables can be lost too.
  If you still need them, cancel and save the calculator to a file first.
  Before removing, replacing or write-protecting a merged card, unmerge it
  with `FREE1` on the HP 48GX or `FREE` on the HP 48SX. Choose **Cancel**
  to leave both ports unchanged.

- **SD card…** opens Memory settings for port 3 on the HP 49g+ and 50g.
  Select a saved image, use **Browse…** to import one, or create a 16, 32 or
  64 MiB card. Click **Apply** to insert the selected card, or select **No
  card** and apply to eject it. FAT16 images are stored in IndexedDB. The
  browser caps imports at 64 MiB because it keeps an open image in memory.
  Imports must be at least 16 MiB and a whole number of MiB. A calculator
  state stores the image name. Use **Download** to back up the image
  separately or transfer it with the state.

**Emu71.**

- **Large Screen.** *Eric's Real HP-71B, Large Screen* shows the screen of
  the HP-IL video device on the glass (`DISPLAY IS DISPLAY`). The glass is
  the display of an HP-IL loop, so the calculator always has the HP-IL
  interface with this face: a new one starts with it in Port 1, and a
  calculator that gets the face from the skin list, or a saved one without
  the interface, gets it in its first free port (the HP-71B then shows
  "Module Pulled" until the next key). The **Large
  Screen** group in Appearance has every item of the Large Screen menu of Emu71+ for
  Windows: screen size (40 x 25 to 80 x 60), keyboard (full, partially
  collapsed, collapsed), key hints, the Emu71/DOS keyboard, **Show internal
  screen** (on by default: the last row of the screen shows the display
  line of the HP-71B in a color of its own, as Emu71/DOS does), the font
  (Spleen, Terminus, Inconsolata, JetBrains Mono, Emu71 Terminal Code, or a
  font file of your own) and the HP-IL display order. **Copy screen text**,
  in Files, puts the glass on the clipboard. What the glass shows is saved with the
  calculator: after **Save state as** and **Resume state**, or when the page
  resumes a model, the screen is as it was, cursor included. The zoom menu and the resize handle
  work as on the other faces, with the zoom steps of Emu71+ for Windows:
  half steps of the font's own size (1/2×, 1×, 3/2×, 2×…), at which a
  bitmap font stays sharp. **Fit (Smart)**, the default, takes the largest
  step that fits the window; **Fit** takes any size that fits. The Large
  Screen keeps its own zoom, apart from the other faces.
- **Load program (LIF, LEX, BIN, BASIC, hex)…** (Files panel, or drop
  files on the calculator) loads HP-71B Files
  (`*.dat;*.lif;*.bin;*.b71;*.lex;*.txt`) with the code of Emu71+ for
  Windows: LIF volumes (including those whose directory is in sector 1, as
  the PIL-Box makes them), transfer files, hex dumps with checksums, BASIC
  text and module images. It says what went in. A single program
  goes into RAM if it fits. A disk with several files, or with a program that
  will not fit, can be mounted read-only. Use the drive named in the report.
  For example, for `:HDRIVE1` use `CAT :HDRIVE1` and `COPY name:HDRIVE1`.
  The disk is then kept with the HP-IL drive images. Nothing
  changes when a file is bad, too large, or the calculator is running a
  program, and the replace questions answer No unless you choose Yes. Its
  messages are titled Information, Question or Warning.
- **HP-IL drives** (Files). Mount LIF images as `:HDRIVE1` and `:HDRIVE2` (upload,
  create, download, delete; read-only where Emu71+ for Windows is). The
  browser keeps the images. **Attach** says **Attached** while the chosen
  image is in its drive. When a drive or Doslink joins or leaves the loop,
  the calculator addresses the loop again before its next HP-IL command, as
  on Android, so `CAT :HDRIVE1` works without `RESET HPIL`. **Doslink** is
  in the same place (switch it on the loop): `COPY :DOSLINK TO
  name` reads the file you choose as input, `COPY name TO :DOSLINK` makes a
  file to download. **Clear input** takes the input file away; choosing a
  file again, the same one too, starts it from its beginning. **Clear
  pointer** does what the C button of ILDoslink (and `CLEAR :DOSLINK`)
  does: the next read starts the input file from its beginning again, and
  the next write starts the output file over; both files stay chosen.
  `COPY` clears Doslink by itself; Clear pointer matters for `ENTER` and
  for `PRINT` with `PRINTER IS :DOSLINK`.
- **Export LIF…** writes the files you select from MAIN RAM to a LIF
  volume.
- **Copy display** copies the display text.
- **Ports…** plugs modules into ports 0-5, set up as the Emu71 manual
  describes. Nineteen modules are included, listed by name:
  - from hpcalc.org (`rom71.zip`): HP 82401A HP-IL Interface
    (`Hpilrom.bin`), HP 82441A FORTH/Assembler ROM (`FORTHROM.BIN` +
    `HRDFORTH.BIN` at E0000) and HP 82480A Math Pac (`MATHROM.BIN`);
  - from Sylvain Côté's HP-71 Compendium: HP 5061-7246 Diagnostic ROM
    (Port 1 only: it replaces the system ROM and shows its SELECT TEST
    menu; empty Port 1 and press ON to get the HP-71B back), HP 5953-5622
    Demonstration ROM,
    HP 82479A Data Acquisition Pac, HP 82481A Circuit Analysis Pac, HP
    82482A Finance Pac, HP 82483A Surveying Pac, HP 82484A Curve Fitting
    Pac, HP 82485A Text Editor, HP 82488A Data Communications Pac, HP 82489A
    AMPI Statistics Library, HP 82490A HP-41 Translator Pac (with its HRD
    part at E0000), CMT Tools and Zengrange Zenwand;
  - from J-F Garnier's site (https://www.jeffcalc.hp41.eu/emu71/): JPC ROM
    Version F (revision F05), Joe Horn's Symbolix ROM and Scott Adams's
    Pirate Adventure ROM.

  Each module's file and source are in its tooltip and in
  `ROM-MANIFEST.txt`. Also: RAM from 512 bytes to 192K; or a module file you upload, listed once
  with a ROM or HRD choice beside it (a hard-wired ROM at 00000 or E0000).
  The number of chips is Auto or 1 to 8, as in the Port Configuration of
  Emu71. **Remove** takes an uploaded file out of this browser; a file
  that a port holds stays until that port is emptied (a saved calculator
  names its module files). **Apply** switches the calculator off,
  changes the modules and switches it on, as the manual requires. The
  module setup is saved in the calculator state, and uploaded module files
  are remembered by the browser. With the HP-IL module on a face other
  than the Large Screen one, press ATTN (Esc) after Apply: that calculator
  has no loop in the page, and the firmware waits for one.

## What has been tested

Tests used real ROMs, automated browser keyboard and pointer input, and
results read back from the emulated calculators. The tested models are:

- **Emu42**: all 13 supported models (HP-10B, HP-14B, HP-17B, HP 17BII, HP 19BII,
  HP-20S, HP-21S, HP-22S, HP-27S, HP-28S, HP-32S, HP 32SII and HP-42S).
  Coverage includes arithmetic, repeated state save/restore and, where the
  model has them, firmware printing and beep.
- **Emu28**: HP-28C.
- **Emu48**: HP 48SX, HP 48GX, HP 49G, HP 38G, HP 39G, HP 39g+, HP 39gs, HP 40G, HP 40gs, HP 48gII, HP 49g+
  and HP 50g. Each was checked for boot, keyboard and pointer arithmetic,
  and repeated state save/restore. Printing passed on the HP 48SX, HP 48GX,
  HP 48gII, HP 49g+ and HP 50g. Beep passed on the HP 48SX, HP 48GX, HP 49G,
  HP 48gII, HP 49g+ and HP 50g. The HP 39g+ passed a separate firmware IR
  printing test using `PRHISTORY`.
- **Emu71**: HP-71B. This covers the READY prompt, BASIC arithmetic and
  programs, state save, reopen and resume, and LIF import, export and RUN,
  the Large Screen (every Large Screen setting, the Emu71/DOS keyboard, Show internal
  screen), Load program (Game of Life, bad files, the replace question), a
  mounted LIF drive with `CAT :HDRIVE1`, a Doslink round trip with Clear
  input, and J-F Garnier's Reversi after a change to the Large Screen face.

## Known limits

- **Emu71 HP-IL stays inside the page.** Browsers cannot open the network
  sockets that Emu71's virtual HP-IL loop uses, so the loop has only the
  video display, `:HDRIVE1`, `:HDRIVE2` and Doslink; a printer or a
  PIL-Box cannot be reached. Of the plug-in modules, only the Math Pac has been
  checked against firmware behavior (GAMMA); Forth and HP-IL are checked
  only for their configuration.
  LIF import/export handles BASIC, LEX, BIN, KEY and FORTH files; record
  files (TEXT, DATA, SDATA) are rejected.
- **HP 48GX 4 MB cards.** The original firmware can report invalid card
  data for the last bank. [Emu48 FAQ](https://hp.giesselink.com/emu48faq.htm)
- **HP-14B and HP-22S keyboard:** Enter on the PC keyboard is the calculator's
  INPUT key and the space bar is its `=` key.
- No serial ports in any family.
- If the browser closes during **Load program** or a multiline **Paste** on
  the HP-71B, the calculator can reopen at the previous save. The warning
  stays with that save until you read it. Check the program before trying
  again, especially if you chose to continue without saving.
- **HP-71B, rare:** a plug-in module can be listed in Ports… but inactive
  after a state is opened (BASIC reports "Excess Chars" for its keywords).
  Removing it (Apply) and adding it again (Apply) should restore it. If the
  page shows **Module report**, please save it and send it with your report.
- Over plain http from a network address the faster threaded build is
  unavailable (see above). Each browser profile
  keeps its own custom ROMs and saved calculators.
- If two tabs use the same calculator, the first to save keeps the main
  save. In the other tab, choose **Stay here** and **Save state as** to
  download your work. When you close or reload the other tab, the website
  also tries to keep a separate copy under **Settings** → **Saved calculators**.
  A browser that runs out of space or stops suddenly may miss that last save.
- If two tabs save different versions of a RAM card, SD card or HP-IL disk, the page gives the second image its own name, such as `work-1.dat`. The message names both files. Select the copy in the card or drive settings to keep using it.

Please report problems with the browser name and version, the family and
model, and what you pressed.

HP, Hewlett-Packard and their logos are trademarks of HP Inc or Hewlett Packard Enterprise Company.
