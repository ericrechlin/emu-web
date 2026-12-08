/* HP-71B port (plug-in module) configuration — WebAssembly bridge.
 * GPL-2.0-or-later (see COPYING.GPL-2-PLUS.TXT).
 *
 * The Android port's Port Settings dialog drives the vendored
 * android-portcfg.c (LoadCurrPortConfig / SaveCurrPortConfig / Cleanup)
 * through JNI entry points in emu-jni.c, which the web build does not
 * compile. These two exports do the same steps for the browser main thread,
 * which plays the Android UI thread's role: stop the CPU thread, dismount
 * the ports, edit the configuration queue, write it back (which maps the
 * module files from the emulator directory and sets Chipset.HST MP,
 * "module pulled"), remount and resume.
 *
 * The state file stores each module's configuration and file name, not the
 * ROM bytes; opening a state maps the files again from the emulator
 * directory, exactly as on Windows and Android.
 */
#include <emscripten.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "core/pch.h"
#include "core/resource.h"
#include "core/Emu71.h"
#include "core/ops.h"
#include "core/io.h"
#include "android-portcfg.h"

extern PPORTCFG psPortCfg[];
extern VOID DelPort(UINT nPort);

#define NPORTS 6

static char describe_buf[4096];

static void append(char **p, const char *end, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(*p, end - *p, fmt, ap);
    va_end(ap);
    if (n > 0) *p += (n < end - *p) ? n : (end - *p) - 1;
}

static struct { BOOL shutdn, wake; int display; UINT state; DWORD pc, t; BYTE hstBefore, hstAfter; unsigned count; } portDiag;
EMSCRIPTEN_KEEPALIVE int emuDisplayOn(void);

EMSCRIPTEN_KEEPALIVE const char *emuPortDiag(void) {
    static char buf[320];
    snprintf(buf, sizeof buf, "{\"count\":%u,\"t\":%u,\"shutdn\":%d,\"wake\":%d,\"display\":%d,\"state\":%u,"
             "\"pc\":\"%05X\",\"hstBefore\":%u,\"hstAfter\":%u,\"hstNow\":%u,\"shutdnNow\":%d}",
             portDiag.count, portDiag.t, portDiag.shutdn, portDiag.wake, portDiag.display, portDiag.state,
             portDiag.pc, portDiag.hstBefore, portDiag.hstAfter, Chipset.HST, Chipset.Shutdn);
    return buf;
}

/* JSON: [[{"type":"ROM","size":bytes,"chips":n,"base":"E0000","file":"..."}...] x 6]
 * The HP-IL module is stored as an MM I/O entry followed by its ROM; it is
 * reported once, with the ROM's file and size. */
EMSCRIPTEN_KEEPALIVE const char *emuPortDescribe(void) {
    static const char *names[] = { "EMPTY", "RAM", "ROM", "HRD", "HPIL" };
    char *p = describe_buf, *end = describe_buf + sizeof(describe_buf);
    append(&p, end, "[");
    for (UINT i = 0; i < NPORTS; ++i) {
        append(&p, end, i ? ",[" : "[");
        int first = 1;
        for (PPORTDATA d = psExtPortData[i]; d != NULL; d = d->pNext) {
            UINT type = d->sInfo.nType;
            if (type == TYPE_HPIL && d->pNext) d = d->pNext;   /* report the ROM half */
            char base[8] = "";
            if (type == TYPE_HRD && d->psCfg) snprintf(base, sizeof(base), "%05X", (unsigned) d->psCfg[0].dwBase);
            append(&p, end, "%s{\"type\":\"%s\",\"size\":%u,\"chips\":%u,\"base\":\"%s\",\"file\":\"",
                   first ? "" : ",", type < 5 ? names[type] : "?",
                   (unsigned) (d->sInfo.dwSize / 2), (unsigned) d->sInfo.dwChips, base);
            for (const char *s = d->pszName ? d->pszName : ""; *s && p < end - 8; ++s) {
                if (*s == '"' || *s == '\\') *p++ = '\\';
                if ((unsigned char) *s >= 0x20) *p++ = *s;
            }
            append(&p, end, "\"}");
            first = 0;
        }
        append(&p, end, "]");
    }
    append(&p, end, "]");
    return describe_buf;
}

/* Replace the whole content of one port. spec: zero or more lines
 *   TYPE FILE [CHIPS [BASE]]     TYPE = ROM | HRD | HPIL, CHIPS 0 = auto,
 *                                BASE hex (HRD only: 00000 or E0000)
 *   RAM BYTES [CHIPS]            a RAM module of one of the sizes of the
 *                                Emu71 port dialog (512 to 196608 bytes)
 * Files are looked up in the emulator directory. "Auto" chips and the
 * check of the chip count are those of ApplyPort() in PORTCFG.C of Emu71+:
 * RAM of 32 KB chips (1 KB chips when the size is no multiple of 32 KB, one
 * chip below 1 KB), ROM/HRD/HPIL of 16 KB chips (or one chip); every chip a
 * power of two in size. Returns 1 on success; 0 (with the port left
 * unchanged) if a line is malformed, a file is missing or a size or chip
 * count is impossible. */
EMSCRIPTEN_KEEPALIVE int emuPortSet(int port, const char *spec) {
    if (port < 0 || port >= NPORTS || spec == NULL) return 0;

    typedef struct { UINT type; char file[MAX_PATH]; DWORD chips, base, size; } Mod;
    Mod mods[8];
    int n = 0;
    const char *s = spec;
    while (*s) {
        const char *eol = strchr(s, '\n');
        size_t len = eol ? (size_t) (eol - s) : strlen(s);
        char line[MAX_PATH + 64];
        if (len >= sizeof(line)) return 0;
        memcpy(line, s, len); line[len] = 0;
        s += len + (eol ? 1 : 0);
        char type[8], file[MAX_PATH];
        unsigned chips = 0, base = 0;
        int got = sscanf(line, "%7s %259s %u %x", type, file, &chips, &base);
        if (got <= 0) continue;                         /* blank line */
        if (got < 2 || n == (int) ARRAYSIZEOF(mods)) return 0;
        Mod *m = &mods[n];
        if (!strcmp(type, "ROM")) m->type = TYPE_ROM;
        else if (!strcmp(type, "HRD")) m->type = TYPE_HRD;
        else if (!strcmp(type, "HPIL")) m->type = TYPE_HPIL;
        else if (!strcmp(type, "RAM")) m->type = TYPE_RAM;
        else return 0;
        if (m->type == TYPE_RAM) {                       /* the sizes of the port dialog */
            static const unsigned kb[] = { 1, 2, 4, 8, 16, 32, 64, 96, 128, 160, 192 };
            char *endp;
            unsigned long bytes = strtoul(file, &endp, 10);
            int known = *endp == 0 && bytes == 512;
            for (size_t k = 0; k < ARRAYSIZEOF(kb) && !known; ++k)
                known = *endp == 0 && bytes == kb[k] * 1024UL;
            if (!known) return 0;
            m->file[0] = 0;                              /* no file: zeroed memory */
            m->base = 0;
            m->size = (DWORD) bytes * 2;                 /* nibbles */
        } else {
            strncpy(m->file, file, MAX_PATH - 1); m->file[MAX_PATH - 1] = 0;
            m->base = m->type == TYPE_HRD ? base : 0;
            if (m->type == TYPE_HRD && base != 0x00000 && base != 0xE0000) return 0;
            /* size in nibbles, as applyPort() in emu-jni.c computes it */
            if (!MapFile(m->file, NULL, &m->size) || m->size == 0) return 0;
        }
        if (chips > 8) return 0;                         /* the dialog offers Auto, 1 to 8 */
        if (chips == 0 && m->type == TYPE_RAM) {         /* "Auto" for RAM, as ApplyPort() */
            DWORD chip = (m->size % (32 * 2048)) == 0 ? 32 * 2048 : 1 * 2048;
            if (m->size < chip) chip = m->size;
            chips = m->size / chip;
        } else if (chips == 0)                           /* "Auto", as applyPort() */
            chips = (m->size % (16 * 2048)) == 0 ? m->size / (16 * 2048) : 1;
        DWORD single = m->size / chips;
        if (m->size % chips || single == 0 || (single & (single - 1))) return 0;
        m->chips = chips;
        ++n;
    }

    /* The Emu71 manual changes modules with the calculator off. The page
     * switches it off and waits for the display to go dark, but the CPU is
     * then still running its power-down code (seen in about 1 Apply in 25):
     * wait until it is asleep (SHUTDN) so that the change and the "module
     * pulled" flag (HST MP) meet a calculator that is really off. Bounded:
     * a calculator that is on (or busy) is changed as before. */
    for (DWORD t0 = timeGetTime(); nState == SM_RUN && !Chipset.Shutdn && !emuDisplayOn()
         && timeGetTime() - t0 < 2000; )
        Sleep(1);
    /* Diagnostics (emuPortDiag): where the CPU was when the ports changed. */
    portDiag.shutdn = Chipset.Shutdn; portDiag.wake = Chipset.bShutdnWake;
    portDiag.display = emuDisplayOn(); portDiag.state = nState;
    portDiag.pc = Chipset.pc; portDiag.hstBefore = Chipset.HST; portDiag.count++;
    portDiag.t = timeGetTime();
    UINT nOldState = SwitchToState(SM_INVALID);
    DismountPorts();
    LoadCurrPortConfig();
    DelPort(port);                                       /* drop the old queue */
    PPORTCFG *tail = &psPortCfg[port];
    for (int i = 0; i < n; ++i) {
        PPORTCFG c = (PPORTCFG) calloc(1, sizeof(*c));
        c->nIndex = (UINT) -1;                           /* new module */
        c->bApply = TRUE;
        c->nType = mods[i].type;
        c->dwBase = mods[i].base;
        c->dwSize = mods[i].size;
        c->dwChips = mods[i].chips;
        lstrcpyn(c->szFileName, mods[i].file, ARRAYSIZEOF(c->szFileName));
        if (c->nType == TYPE_HPIL) {                     /* Android dialog defaults */
            c->lpszAddrOut = strdup("localhost");
            c->wPortOut = 60001;
            c->wPortIn = 60000;
        }
        *tail = c;
        tail = &c->pNext;
    }
    bChanged[port] = TRUE;
    SaveCurrPortConfig();                                /* also sets Chipset.HST |= MP */
    portDiag.hstAfter = Chipset.HST;
    Cleanup();
    MountPorts();
    SwitchToState(nOldState);
    return 1;
}

/* 1 while the HP-71B display is on (the calculator is on), 0 when it is off.
 * Port changes follow the Emu71 manual: switch off, change, switch on. */
EMSCRIPTEN_KEEPALIVE int emuDisplayOn(void) {
    return (Chipset.dd[MASTER].IORam[DD1CTL & 0xFF] & DON) != 0;
}

/* Self-check: are the plug-in ROMs the emulator has mapped also active for
 * the firmware? The HP-71B ROM places each module chip on the bus with
 * CONFIG during its configuration; Emu71 keeps that per chip (configured
 * flag and base address, saved in the state file). For every ROM/HRD module
 * this reports each chip's flag and base, and whether the module's first
 * 16 nibbles read back through the CPU's memory map at that base. "ok" is
 * false when a mapped module has a chip that is unconfigured or does not
 * read back. (The ROM's own LEX tables in RAM are not decoded: their layout
 * is not documented here.) JSON; used by app.js after Resume and Apply. */
EMSCRIPTEN_KEEPALIVE const char *emuModuleCheck(void) {
    static char buf[4096];
    char *p = buf, *end = buf + sizeof buf;
    BOOL ok = TRUE, first = TRUE;
    append(&p, end, "{\"modules\":[");
    for (int port = 0; port < NPORTS; ++port) {
        for (PPORTDATA d = psExtPortData[port]; d != NULL; d = d->pNext) {
            if (d->sInfo.nType != TYPE_ROM && d->sInfo.nType != TYPE_HRD) continue;
            DWORD chips = d->sInfo.dwChips, chipSize = chips ? d->sInfo.dwSize / chips : 0;
            append(&p, end, "%s{\"port\":%d,\"type\":\"%s\",\"file\":\"%s\",\"chips\":[", first ? "" : ",", port,
                   d->sInfo.nType == TYPE_ROM ? "ROM" : "HRD", d->pszName ? d->pszName : "");
            first = FALSE;
            for (DWORD i = 0; i < chips; ++i) {
                BOOL cfg = d->psCfg && d->psCfg[i].bCfg;
                DWORD base = d->psCfg ? d->psCfg[i].dwBase : 0;
                BOOL readable = FALSE;
                if (cfg && d->pbyData && chipSize >= 16) {
                    BYTE nib[16];
                    Npeek(nib, base, sizeof nib);
                    readable = memcmp(nib, d->pbyData + i * chipSize, sizeof nib) == 0;
                }
                if (!cfg || !readable) ok = FALSE;
                append(&p, end, "%s{\"cfg\":%d,\"base\":\"%05X\",\"readable\":%d}", i ? "," : "", cfg ? 1 : 0, base, readable ? 1 : 0);
            }
            append(&p, end, "]}");
        }
    }
    append(&p, end, "],\"ok\":%s,\"shutdn\":%d,\"display\":%d,\"pc\":\"%05X\"}", ok ? "true" : "false",
           Chipset.Shutdn ? 1 : 0, emuDisplayOn(), Chipset.pc);
    return buf;
}

/* Diagnostics: n nibbles (at most 4096) at address a, as hex digits. */
EMSCRIPTEN_KEEPALIVE const char *emuPeekHex(int a, int n) {
    static char buf[4097];
    static BYTE nib[4096];
    if (n < 0) n = 0;
    if (n > 4096) n = 4096;
    Npeek(nib, (DWORD) a, (UINT) n);
    for (int i = 0; i < n; ++i) buf[i] = "0123456789ABCDEF"[nib[i] & 0xF];
    buf[n] = 0;
    return buf;
}
