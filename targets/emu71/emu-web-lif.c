/* HP-71 MAIN file-chain snapshot and Export LIF — WebAssembly bridge.
 * Derived from app/src/main/cpp/android-lif.c of the pinned emu71android
 * tree (Copyright (C) 2026 Eric Rechlin, GPL-2.0-or-later; see
 * COPYING.GPL-2-PLUS.TXT). The snapshot below is copied verbatim
 * (tools/check-emu71-lif.py verifies this); only the JNI entry points are
 * replaced by C exports for the browser main thread, which plays the
 * Android UI thread's role. Files go into RAM through Load program
 * (emu-web-loadprog.c), which takes every kind of LIF disk.
 * MAINST/MAINEN: HP-71 mainframe system assignments (2F558/2F571).
 * The chain ends with a two-nibble zero name, included in MAINEN.
 */
#include <emscripten.h>
#include <stdio.h>
#define LIFLOG(...) do { fprintf(stdout, "[emu71-lif] " __VA_ARGS__); fprintf(stdout, "\n"); } while (0)
#include <stdlib.h>
#include <string.h>
#include "core/pch.h"
#include "emu.h"
#include "core/ops.h"
#include "core/Opcodes.h"
#include "core/io.h"
#include "core/debugger.h"
#include "lif71.h"
#include "../../shim/emscripten/run-state.h"

/* ---- verbatim from android-lif.c (snapshot) ---- */
#define MAX_FILES 512
#define MAINST 0x2f558
#define MAINEN 0x2f571

typedef struct {
    lif71_file_header header;
    DWORD length;
    BYTE *data;
} SavedFile;
#ifdef EMU71_TEST_HOOKS
// Debug APK only: instrumentation injects failure after real allocator/CONFIG
// activity, then verifies the real derived fields and page tables before resume.
static int lif_probe_mode, lif_probe_result, lif_probe_reached;
static BYTE lif_probe_original_p;
static LPBYTE lif_probe_rmap[1<<PAGE_BITS], lif_probe_wmap[1<<PAGE_BITS];
static BOOL lif_probe_hmap[1<<PAGE_BITS];
JNIEXPORT void JNICALL Java_org_emulator_calculator_LifAcceptanceTest_beginRollbackProbe(
        JNIEnv *env,jclass cls,jint mode) {
    lif_probe_mode=mode; lif_probe_result=0; lif_probe_reached=0;
}
JNIEXPORT jint JNICALL Java_org_emulator_calculator_LifAcceptanceTest_endRollbackProbe(
        JNIEnv *env,jclass cls) {
    lif_probe_mode=0; return lif_probe_result;
}
#endif

static SavedFile files[MAX_FILES];
static unsigned file_count;

void lif71_clear_snapshot(void) {
    for (unsigned i=0; i<file_count; ++i) free(files[i].data);
    memset(files, 0, sizeof files);
    file_count = 0;
}

/* SwitchToState(SM_RUN) resumes asynchronously. Serialize consecutive JNI
 * operations with a bounded wait, including the worker acknowledgement. */
static BOOL resume_cpu(void) {
    SwitchToState(SM_RUN);
    DWORD started=timeGetTime();
    while (nState!=SM_RUN && timeGetTime()-started<1500) Sleep(1);
    return nState==SM_RUN;
}

static BOOL stop_idle_cpu(void) {
    if (!bDocumentAvail || nDbgState!=DBG_OFF) return FALSE;
    DWORD started=timeGetTime();
    while (nState!=SM_RUN && nNextState==SM_RUN && timeGetTime()-started<1500) Sleep(1);
    if (nState!=SM_RUN) return FALSE;
    while (!Chipset.Shutdn && timeGetTime()-started<1500) Sleep(1);
    if (!Chipset.Shutdn) return FALSE;
    nNextState=SM_SLEEP;
    bInterrupt=TRUE;
    SetEvent(hEventShutdn);
    while (nState!=SM_SLEEP && timeGetTime()-started<1500) Sleep(1);
    if (nState!=SM_SLEEP) {
        nNextState=SM_RUN;
        SetEvent(hEventShutdn);
        return FALSE;
    }
    bInterrupt=FALSE;
    ResetEvent(hEventDebug);
    ResetEvent(hEventShutdn);
    return TRUE;
}

static BOOL snapshot_main(void) {
    lif71_clear_snapshot();
    if (!stop_idle_cpu()) return FALSE;
    BOOL ok = FALSE;
    DWORD start = Read5(MAINST), end = Read5(MAINEN), pos = start;
    if (start < 0x2f800 || end < start + 2 || end > 0xfffff) goto done;
    while (pos < end-2) {
        BYTE raw[37]; lif71_file_header header;
        if (file_count == MAX_FILES || end-2-pos < sizeof raw) goto done;
        Npeek(raw, pos, sizeof raw);
        if (lif71_decode_file_header(raw, &header)) goto done;
        for (unsigned j=0; j<8; ++j)
            if ((unsigned char)header.name[j] < 32 || (unsigned char)header.name[j] > 126) goto done;
        DWORD span = lif71_file_span(&header);
        if (span < sizeof raw || span > end-2-pos) goto done;
        // These formats have an exact nibble length on LIF media. Other
        // types require separate record/EOF translation, not block padding.
        if (header.type!=LIF71_TYPE_BASIC71 && header.type!=LIF71_TYPE_LEX71 &&
            header.type!=LIF71_TYPE_BIN71 && header.type!=LIF71_TYPE_KEY71 &&
            header.type!=LIF71_TYPE_FORTH71) { pos+=span; continue; }
        SavedFile *file = &files[file_count];
        file->header = header;
        file->length = span - sizeof raw;
        file->data = malloc(file->length ? file->length : 1);
        if (!file->data) goto done;
        ++file_count;
        Npeek(file->data, pos + sizeof raw, file->length);
        // BASIC's variable/cache pointers are invalidated on media. The
        // remaining subheader and token stream are part of the LIF payload.
        if (header.type == LIF71_TYPE_BASIC71) {
            if (file->length < 12) goto done;
            memset(file->data, 15, 10);
        }
        pos += span;
    }
    BYTE terminator[2];
    Npeek(terminator, pos, sizeof terminator);
    ok = pos == end-2 && terminator[0] == 0 && terminator[1] == 0;
done:
    if (!resume_cpu()) ok=FALSE;
    if (!ok) { LIFLOG("snapshot rejected start=%05X end=%05X pos=%05X",start,end,pos); lif71_clear_snapshot(); }
    return ok;
}

/* ---- end verbatim (snapshot) ---- */

/* ---- WebAssembly exports (replace the JNI entry points) ---- */

static char lif_label[32];

/* NativeLib.getObjectsToSave: snapshot MAIN, return the file count, or -1
 * when the calculator is not idle/running (snapshot rejected). */
EMSCRIPTEN_KEEPALIVE int emuLifSnapshot(void) {
    if (HeldByDebugger()) return -1;
    return snapshot_main() ? (int) file_count : -1;
}

/* Label of snapshot entry i, formatted exactly like the Android list. */
EMSCRIPTEN_KEEPALIVE const char *emuLifLabel(int i) {
    if (i < 0 || (unsigned) i >= file_count) return "";
    snprintf(lif_label, sizeof lif_label, "%.8s (%04X)", files[i].header.name, files[i].header.type);
    return lif_label;
}

/* NativeLib.onObjectSave: chosen[] holds file_count 0/1 bytes. The volume
 * construction is the Android code with the JNI array/string access removed. */
EMSCRIPTEN_KEEPALIVE int emuLifExport(const char *path, const unsigned char *selection, int count_in) {
    if (!path || !selection || !file_count || count_in != (int) file_count) return FALSE;
    unsigned char chosen[MAX_FILES];
    memcpy(chosen, selection, file_count);
    unsigned count=0;
    for (unsigned i=0; i<file_count; ++i) if (chosen[i]) ++count;
    if (!count) return FALSE;
    unsigned dirs = (count+1+7)/8, block = 2+dirs;
    size_t size = block*256;
    for (unsigned i=0; i<file_count; ++i)
        if (chosen[i]) size += ((files[i].length+511)/512)*256;
    BYTE *image = calloc(1, size);
    if (!image) return FALSE;
    lif71_volume_header(image, "EMU71 ", dirs);
    image[27] = 1; // one track
    image[31] = 1; // one surface
    unsigned volumeBlocks = size / 256;
    for (unsigned j=0; j<4; ++j) image[35-j] = (BYTE)(volumeBlocks >> (8*j));
    unsigned entry = 0;
    BOOL ok = FALSE;
    for (unsigned i=0; i<file_count; ++i) {
        if (!chosen[i]) continue;
        SavedFile *file = &files[i];
        BYTE *directory = image+512+32*entry;
        // MAIN stores SECURE and PRIVATE separately. On disk they occupy
        // the low two type bits, except for FORTH (as in LOADPROG.C).
        unsigned short type = file->header.type;
        if (type != LIF71_TYPE_FORTH71) type |= file->header.flags & 3;
        unsigned blocks = lif71_dir_entry(directory, file->header.name,
                type, block, file->length, 0, 0);
        // Case-folding for LIF must not silently create duplicate names.
        for (unsigned j=0; j<entry; ++j)
            if (!memcmp(directory, image+512+32*j, 10)) goto done;
        lif71_pack_nibbles(image+block*256, file->data, file->length);
        block += blocks;
        ++entry;
    }
    lif71_end_entry(image+512+32*entry);
    HANDLE h = CreateFile(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written=0;
        ok = WriteFile(h, image, size, &written, NULL) && written == size;
        if (ok) ok = SetEndOfFile(h);
        if (!CloseHandle(h)) ok = FALSE;
    }
done:
    free(image);
    return ok;
}
