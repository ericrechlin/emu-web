#!/usr/bin/env python3
"""A key let go while the calculator redraws stays let go.

Compiles RefreshButtons() of shim/emscripten/web-kml.c as it is, for the build
with threads and the one without. The calculator's thread redraws, and in the
middle of it the page releases one key and presses another. Neither may come
back, or the next press of the first key is lost. The page's own redraw still
draws a tapped key as down.
GPL-2.0-or-later.
"""
import pathlib
import subprocess
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
source = (root / 'shim/emscripten/web-kml.c').read_text(encoding='latin-1')
start = source.find('static BOOL OnPageThread(')
if start < 0:
    start = source.index('VOID RefreshButtons(RECT *rc)')
body = source[start:source.index('EMSCRIPTEN_KEEPALIVE void emuEndTaps(')]

header = r'''
#include <stdio.h>
#define VOID void
#define ARRAYSIZEOF(a) (sizeof(a)/sizeof(a[0]))
typedef int BOOL; typedef unsigned UINT; typedef struct { int left; } RECT;
#define TRUE 1
#define FALSE 0
static struct { BOOL bDown; } pButton[4];
static UINT nButtons = 4;
static double tappedAt[4];
static int page, invalid, drawn[4];
int coop_is_main(void) { return page; }
int emscripten_is_main_browser_thread(void) { return page; }
void emuInvalidateScreen(void) { ++invalid; }
static VOID CoreRefreshButtons(RECT *rc) {
 (void)rc;
 for (UINT i = 0; i < nButtons; i++) drawn[i] = pButton[i].bDown;
 if (!page) { pButton[1].bDown = FALSE; pButton[2].bDown = TRUE; }	/* the page, meanwhile */
}
'''
tail = r'''
int main(void) {
 RECT rc = {0};
 int bad = 0;
 pButton[1].bDown = TRUE; tappedAt[3] = 1;
 RefreshButtons(&rc);
 if (pButton[1].bDown) { puts("FAIL the released key is down again"); bad = 1; }
 if (!pButton[2].bDown) { puts("FAIL the pressed key is up again"); bad = 1; }
 if (!drawn[1] || drawn[2]) { puts("FAIL the calculator's redraw lost a key that is down"); bad = 1; }
 if (!invalid) { puts("FAIL no frame follows for the tapped key"); bad = 1; }
 page = 1; pButton[1].bDown = TRUE; pButton[2].bDown = FALSE;
 RefreshButtons(&rc);
 if (!drawn[3] || !drawn[1] || drawn[2]) { puts("FAIL the page's redraw: the tapped key is not drawn as down"); bad = 1; }
 if (pButton[3].bDown || !pButton[1].bDown) { puts("FAIL the page's redraw changed a key"); bad = 1; }
 return bad;
}
'''

with tempfile.TemporaryDirectory() as folder:
    file, program = pathlib.Path(folder, 'redraw.c'), pathlib.Path(folder, 'redraw')
    file.write_text(header + body + tail)
    for name, flags in (('threads', []), ('without threads', ['-DEMUWEB_COOP'])):
        subprocess.run(['cc', '-std=gnu11', *flags, str(file), '-o', str(program)], check=True)
        subprocess.run([str(program)], check=True)
        print(f'PASS {name}: a redraw by the calculator leaves the keys as they are')
