// The resolved KML button table includes vector keys without an Offset or Size.
#include <emscripten.h>
#include <emscripten/threading.h>

#define InitKML InitWindowsKML
#if EMUXX == 48
#define MapRom WebMapRom
#define UnmapRom WebUnmapRom
#endif
// Every button press and release passes through here (see the end of the file).
#define KeyboardEvent WebKeyboardEvent
#define RefreshButtons CoreRefreshButtons
#include "core/kml.c"
#undef RefreshButtons
#undef KeyboardEvent
#if EMUXX == 48
#undef MapRom
#undef UnmapRom
#include "../../targets/emu48/emu-web-flash.h"
#endif
#undef InitKML

// A custom KML upload is named `document:<dir>|<dir>/<file>`, an Android
// document URI that keeps the directory of its dependencies.
static BOOL InitDocumentKML(LPCTSTR name, BOOL quiet) {
    if (strncmp(name, "document:", 9)) return InitWindowsKML(name, quiet);
    const char *separator = strrchr(name + 9, '|');
    if (!separator || !separator[1]) return FALSE;
    if (separator[1] == '/') return InitWindowsKML(separator + 1, quiet);
    char path[MAX_PATH];
    int length = snprintf(path, sizeof(path), "%.*s/%s",
                          (int)(separator - name - 9), name + 9, separator + 1);
    return length > 0 && length < sizeof(path) && InitWindowsKML(path, quiet);
}

BOOL InitKML(LPCTSTR name, BOOL quiet) {
#if EMUXX == 48
    WebFlashSelectRom(quiet);
#endif
    BOOL loaded = InitDocumentKML(name, quiet);
#if EMUXX == 48
    WebFlashSelectRom(FALSE);
#endif
    if (!loaded) return FALSE;
#if EMUXX == 48
    if (!WebFlashRestore(quiet)) {
        KillKML();
        return FALSE;
    }
#endif
    return TRUE;
}

BOOL ScaleKmlButtonRect(UINT id, RECT *rc);   // a scaled face (Emu71 Large Screen)

const char *emuButtonGeometry(void) {
    static char json[ARRAYSIZEOF(pButton) * 64 + 3];   // a button takes 61 characters at most
    size_t used = 0;
    json[used++] = '[';
    for (UINT i = 0; i < nButtons; ++i) {
        const KmlButton *key = &pButton[i];
        if (!key->nCx || !key->nCy) continue;
        int x = key->nOx + key->nCx / 2 - nBackgroundX;
        int y = key->nOy + key->nCy / 2 - nBackgroundY;
        int w = key->nCx, h = key->nCy;
        RECT rc;
        if (ScaleKmlButtonRect(i, &rc)) {     // where the scaled face draws it
            w = rc.right - rc.left;
            h = rc.bottom - rc.top;
            x = rc.left + w / 2;
            y = rc.top + h / 2;
        }
        // [id, center x, center y, width, height] on the canvas
        used += snprintf(json + used, sizeof(json) - used, "%s[%u,%d,%d,%d,%d]",
                         used > 1 ? "," : "", key->nId, x, y, w, h);
    }
    strcpy(json + used, "]");
    return json;
}

// Canvas rectangles used by the annunciator blitter, for display registration checks.
EMSCRIPTEN_KEEPALIVE const char *emuAnnunciatorGeometry(void) {
    static char json[ARRAYSIZEOF(pAnnunciator) * 64 + 3];
    size_t used = 0;
    json[used++] = '[';
    for (UINT i = 0; i < ARRAYSIZEOF(pAnnunciator); ++i) {
        const KmlAnnunciator *ann = &pAnnunciator[i];
        if (!ann->nCx || !ann->nCy) continue;
        int x = ann->nOx - nBackgroundX, y = ann->nOy - nBackgroundY;
        used += snprintf(json + used, sizeof(json) - used, "%s[%u,%d,%d,%u,%u]",
                         used > 1 ? "," : "", i + 1, x, y, ann->nCx, ann->nCy);
    }
    strcpy(json + used, "]");
    return json;
}

// Some PC keys press and release a calculator key in one step of their KML
// script (the 17BII's "(" is Shift+9), too briefly for the pushed button to be
// painted. Such a button stays drawn pushed until emuEndTaps().
#define TAP_MS 150
static double pressedAt[ARRAYSIZEOF(pButton)], tappedAt[ARRAYSIZEOF(pButton)];

extern VOID KeyboardEvent(BOOL bPress, UINT out, UINT in);

VOID WebKeyboardEvent(BOOL bPress, UINT out, UINT in) {
    UINT i;
    // Holding an edge takes its time: a press is timed from when it was held.
    if (bPress) KeyboardEvent(bPress, out, in);
    for (i = 0; i < nButtons; i++) {
        if (pButton[i].nOut != out || pButton[i].nIn != in || pButton[i].bDown != bPress) continue;
        if (bPress) pressedAt[i] = emscripten_get_now();
        else if (pressedAt[i]) {
            if (bPcScript && emscripten_get_now() - pressedAt[i] < TAP_MS) {
                pButton[i].bDown = TRUE;
                DrawButton(i);
                pButton[i].bDown = FALSE;
                tappedAt[i] = emscripten_get_now();
            }
            pressedAt[i] = 0;
        }
    }
    if (bPress) return;
    KeyboardEvent(bPress, out, in);
    // Its time on show starts now: holding the release took some.
    for (i = 0; i < nButtons; i++)
        if (pButton[i].nOut == out && pButton[i].nIn == in && tappedAt[i]) tappedAt[i] = emscripten_get_now();
}

static BOOL OnPageThread(void) {
#ifdef EMUWEB_COOP
    return coop_is_main();
#else
    return emscripten_is_main_browser_thread();
#endif
}

// Each frame redraws the buttons that are down, the tapped ones among them.
// Only the page's thread, which presses and releases them, may change bDown for
// that: the calculator's own thread redraws at any moment, and would write back
// a key as down that was let go meanwhile. Its next press was then lost.
VOID RefreshButtons(RECT *rc) {
    BOOL was[ARRAYSIZEOF(pButton)];
    UINT i;
    if (!OnPageThread()) {
        CoreRefreshButtons(rc);
        for (i = 0; i < nButtons; i++)
            if (tappedAt[i]) { emuInvalidateScreen(); break; }      // the next frame draws them
        return;
    }
    for (i = 0; i < nButtons; i++) {
        was[i] = pButton[i].bDown;
        if (tappedAt[i]) pButton[i].bDown = TRUE;
    }
    CoreRefreshButtons(rc);
    for (i = 0; i < nButtons; i++) pButton[i].bDown = was[i];
}

EMSCRIPTEN_KEEPALIVE void emuEndTaps(void) {
    UINT i;
    for (i = 0; i < nButtons; i++)
        if (tappedAt[i] && emscripten_get_now() - tappedAt[i] >= TAP_MS - 10) {
            tappedAt[i] = 0;
            DrawButton(i);
        }
}

