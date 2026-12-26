// Web document-owned flash storage (GPL-2.0-or-later).
#ifndef EMU_WEB_FLASH_H
#define EMU_WEB_FLASH_H

BOOL WebMapRom(LPCTSTR filename);
VOID WebUnmapRom(VOID);
BOOL WebFlashBegin(const char *filename);
VOID WebFlashEnd(VOID);
VOID WebFlashSelectRom(BOOL rollback);
BOOL WebFlashRomMismatch(VOID);
BOOL WebFlashFitsState(VOID);
BOOL WebFlashRestore(BOOL rollback);
VOID WebFlashFingerprint(VOID);
BOOL WebFlashSave(const char *filename, BOOL saveAs);

#endif
