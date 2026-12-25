// The browser scales the fixed KML surface and owns the window and menus.
// The plus renderer builds the LCD, key tiles and annunciators on that surface.
#include "core/pch.h"
#include "core/scalewin.h"
#include <sys/stat.h>
#include <unistd.h>

BOOL bAllowScaling = FALSE;
#if EMUXX != 71
// Emu71 shows its Large Screen face scaled (targets/emu71/emu-web-terminal.c);
// every other face is the fixed picture
BOOL ScaleIsActive(void) { return FALSE; }
BOOL ScaleKmlStart(LPCTSTR path, INT mul, INT div) { return FALSE; }
void ScaleKmlStop(void) {}
void ScaleDrawButton(UINT id, BOOL down) {}
void ScaleDrawAnnunciator(UINT id, BOOL set, BOOL lit, DWORD color) {}
BOOL ScaleHitKmlButton(UINT id, UINT x, UINT y) { return FALSE; }
BOOL ScaleKmlButtonRect(UINT id, RECT *rc) { return FALSE; }
void ScaleLcdChanged(void) {}
void ScaleLcdChangedRect(const RECT *rect) {}
void ScaleUpdateWindowStyle(void) {}
BOOL ScaleRefreshMaximized(void) { return FALSE; }
void ScaleResizeWindow(void) {}
void ScaleOnSize(int width, int height) {}
HCURSOR ScaleZoneCursor(INT x, INT y, HCURSOR arrow) { return arrow; }
void AdjustScaleWindowRect(LPRECT rect, DWORD style, BOOL menu) {}
#endif
void ScaleSkinSettingsKey(LPCTSTR filename, LPTSTR key) { key[0] = 0; }
BOOL IsZoomed(HWND window) { return FALSE; }

BOOL IntersectRect(LPRECT out, const RECT *a, const RECT *b) {
    RECT r = {max(a->left,b->left), max(a->top,b->top),
              min(a->right,b->right), min(a->bottom,b->bottom)};
    if (r.left >= r.right || r.top >= r.bottom) {
        memset(out, 0, sizeof(*out));
        return FALSE;
    }
    *out = r;
    return TRUE;
}
DWORD GetFileAttributes(LPCTSTR path) {
    struct stat info;
    if (stat(path, &info)) return INVALID_FILE_ATTRIBUTES;
    return S_ISDIR(info.st_mode) ? FILE_ATTRIBUTE_DIRECTORY : FILE_ATTRIBUTE_NORMAL;
}
// Tracing and the fallback next to a Windows executable have no browser path.
DWORD GetEnvironmentVariable(LPCTSTR key, LPTSTR out, DWORD size) { return 0; }
DWORD GetModuleFileName(HANDLE module, LPTSTR out, DWORD size) { return 0; }
LONG_PTR SetWindowLongPtr(HWND window, int index, LONG_PTR value) { return 0; }

BOOL EqualRect(const RECT *a, const RECT *b) { return !memcmp(a, b, sizeof(*a)); }
int SaveDC(HDC dc) {
    dc->savedClip = dc->clip;
    dc->savedClipActive = dc->clipActive;
    return 1;
}
int IntersectClipRect(HDC dc, int left, int top, int right, int bottom) {
    RECT bounds = {left, top, right, bottom};
    if (dc->clipActive) IntersectRect(&bounds, &dc->clip, &bounds);
    dc->clip = bounds;
    dc->clipActive = TRUE;
    return 2;
}
BOOL RestoreDC(HDC dc, int level) {
    dc->clip = dc->savedClip;
    dc->clipActive = dc->savedClipActive;
    return TRUE;
}
#if EMUXX == 42
INT nFaceLeft, nFaceTop;
#endif

BOOL GetFileTime(HANDLE file, FILETIME *creation, FILETIME *access, FILETIME *writeTime) {
    struct stat info;
    if (!file || file == INVALID_HANDLE_VALUE || fstat(file->fileDescriptor, &info)) return FALSE;
    if (writeTime) {
        uint64_t ticks = (info.st_mtime + 11644473600ULL) * 10000000 + info.st_mtim.tv_nsec / 100;
        writeTime->dwLowDateTime = (DWORD)ticks;
        writeTime->dwHighDateTime = (DWORD)(ticks >> 32);
    }
    return TRUE;
}
LONG CompareFileTime(const FILETIME *a, const FILETIME *b) {
    uint64_t x = ((uint64_t)a->dwHighDateTime << 32) | a->dwLowDateTime;
    uint64_t y = ((uint64_t)b->dwHighDateTime << 32) | b->dwLowDateTime;
    return (x > y) - (x < y);
}
BOOL FlushFileBuffers(HANDLE file) {
    if (!file || file == INVALID_HANDLE_VALUE) return FALSE;
#if defined(EMUWEB_COOP) || EMUXX == 71
    // write() is unbuffered in the memory filesystem. Emscripten's fsync()
    // answers only when the page is idle: the caller would be suspended before
    // the temporary disk can be renamed.
    // persistDrives queues the IndexedDB sync after the rename and attach.
    struct stat info;
    return fstat(file->fileDescriptor, &info) == 0;
#else
    return fsync(file->fileDescriptor) == 0;
#endif
}

BOOL DeleteFile(LPCTSTR path) { return unlink(path) == 0; }

// ---- file status, rename and interlocked access for the HP-IL drives ----
BOOL GetFileAttributesEx(LPCTSTR path, GET_FILEEX_INFO_LEVELS level, LPVOID out) {
    struct stat info;
    WIN32_FILE_ATTRIBUTE_DATA *data = (WIN32_FILE_ATTRIBUTE_DATA *)out;
    if (stat(path, &info)) return FALSE;
    memset(data, 0, sizeof(*data));
    data->dwFileAttributes = S_ISDIR(info.st_mode) ? FILE_ATTRIBUTE_DIRECTORY : FILE_ATTRIBUTE_NORMAL;
    if (!(info.st_mode & 0222)) data->dwFileAttributes |= FILE_ATTRIBUTE_READONLY;
    data->nFileSizeLow = (DWORD)info.st_size;
    data->nFileSizeHigh = (DWORD)((uint64_t)info.st_size >> 32);
    return TRUE;
}
// rename() replaces an existing file on the in-memory and IndexedDB file systems
BOOL MoveFileEx(LPCTSTR from, LPCTSTR to, DWORD flags) {
    if (!(flags & MOVEFILE_REPLACE_EXISTING) && access(to, F_OK) == 0) return FALSE;
    return rename(from, to) == 0;
}
LONG InterlockedExchange(volatile LONG *target, LONG value) {
    return __atomic_exchange_n(target, value, __ATOMIC_SEQ_CST);
}
LONG InterlockedCompareExchange(volatile LONG *target, LONG exchange, LONG comparand) {
    __atomic_compare_exchange_n(target, &comparand, exchange, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    return comparand;
}
