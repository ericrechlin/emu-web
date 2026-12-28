# emu-web Lite 1.1

The Lite builder makes standalone calculator HTML files. Open them directly
from disk in a modern browser. Each file contains that calculator's engine,
firmware and default Real Adaptive face. Open `index.html` to choose a calculator.

In supported browsers, **On top** keeps the calculator above other windows.
Close the small window to return to the tab. Closing the tab closes both.

Build with the same Emscripten SDK and verified bundled firmware as emu-web.
Build all 30 pages, one for each of the 28 models of the site and for its 48S and 48G+ faceplates, with:

```sh
make lite
python3 lite/pack.py
python3 lite/replay.py build/lite --evidence build/lite/screenshots
```

The shell and toolbar are adapted from Nonpareil-Lite.
They are GPL-2.0-or-later, like the Emu cores and the face renderer, and so is
everything else in this folder.
Lite compiles a cooperative engine without the hosted debugger, KML log
or native PNG decoder. Its bundled calculator faces use the vector renderer,
and each page draws its tab icon from its own face at load.

The emulator, file formats, clipboard handling, and keyboard mappings use
emu-web. The HP-32S and HP 32SII show the RPN stack, lettered and indirect variables,
and statistics totals. The HP-22S shows its current value, variables and
statistics totals. The HP-42S shows the stack and numbered registers.
The HP-17B, HP 17BII, HP 19BII, HP-20S, HP-21S and HP-27S show numbered
registers alongside the current value. In RPN mode the HP 17BII and HP 19BII
show the stack.
The HP-10B and HP-14B show the numbered storage and time-value-of-money
registers. The HP-10B also shows its M register.
The HP-28S offers stack copy and paste. The HP-28C and the
RPL HP 48/49/50 models can load and save objects. The HP 48SX and 48GX show
both RAM cards. The HP 48G has 32 KB of internal RAM and a Stack panel with
object controls. The HP 49g+ and 50g offer SD card controls. The 49-series
state files retain their Port 2 flash. The HP 38G, 39, and 40 models use
their own HOME display for calculations and keep state controls in Settings.
The HP-71B includes its native program loader, LIF export, plug-in ports,
and the simulated HP-IL drives and Doslink. Open **Settings** to save and open state files.

## Keeping your work

Lite saves soon after you use the calculator and periodically while a program runs. The browser keeps these saves under the page’s current path. Before moving or renaming the HTML file, choose **Save state as** and check that the download finished. Use **Open state** in the new location.

If a state file would replace a calculator you’ve used or saved, choose **Save as a file** to download that calculator first. Check your downloads before choosing **Open the other file**. Choose **Cancel** to keep the current calculator.

If another tab saved this calculator, choose **Stay here**, then **Save state as** to keep this tab’s work. If 1.0 left two different saves, one opens automatically. In **Settings**, choose **Download copy from** followed by the date to keep the other one.

## Display and cards

If you see **Interrupted save**, check the files on your HP-71B disk or
HP 49g+ or 50g SD card before continuing. The last changes may be missing.

The calculator fits the window as it resizes. **Keyboard labels** shows
the computer keys on the face. In Settings, Compact switches to the
calculator's built-in compact face and remembers the choice for this HTML file.
On dot-matrix displays, **LCD pixel borders** are off by
default. Turn them on in **Settings**. Lite remembers your choice for
this file and leaves screen copies unchanged.

When you apply a RAM card change on the HP 48SX or 48GX, the page warns
you before a restart. Changing this card restarts the calculator and clears
the stack. If the card is merged with the calculator memory, your variables
can be lost too. If you still need them, cancel and save the calculator to a
file first. Before removing, replacing or write-protecting a merged card,
unmerge it with `FREE1` on the HP 48GX or `FREE` on the HP 48SX.

Scripts and license texts are stored compressed inside each page. The package
checks refuse a license text that is missing, altered, stored twice or stored
uncompressed, and a page larger than its limit in `tools/lite_size_limits.json`:

```sh
python3 tools/run_checks.py --tier lite --lite-package build/lite
```

Use `--model` with the packer or the Chromium replay to select a calculator.
Both commands list the model IDs in `--help`. The finished pages and the replay both work without a server.

A new calculator runs its bundled firmware from reset, using Maximum
until the native first screen and then **1× real time**. The calculator handles its
own recovery, memory-clear and language screens. The emulator's native clock
uses the host date and time. New calculator uses the same reset flow at the
selected speed, with a brief Maximum-speed run when the selection is **1× real time**.

When moving a calculator, keep the matching module files, HP-IL disk images and SD card images. The calculator state names its SD card. Download the
image separately to move it to another browser or computer.
