// The web side of HPILDISK.C: where the images of the drives live.
// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef EMU_WEB_HPILDISK_H
#define EMU_WEB_HPILDISK_H
BOOL HpilDiskWebDataPath(LPCTSTR szName, TCHAR szPath[MAX_PATH]);
#ifdef __cplusplus
extern "C"
#endif
void WebLoopChanged(void);
#endif
