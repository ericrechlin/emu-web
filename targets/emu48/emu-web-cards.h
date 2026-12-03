#ifndef EMU_WEB_CARDS_H
#define EMU_WEB_CARDS_H

UINT PauseForCards(void);

/* The caller has already suspended the emulator. */
BOOL FlushCards(void);
BOOL ValidCard2(const char *file, char model);
void ConfigureCard2(const char *file, BOOL writable);
const char *Card1File(void);
void ConfigureCard1(const char *file);
BOOL MountCard2(void);

BOOL WebSdCardPathAllowed(const char *path);
void WebSdCardWritten(void);

#endif
