// targets/emu71/emu-web-hpildisk.c for the cooperative build (see coop-bridge.c): the exports that may
// wait for the calculator publish their value through coop_ret() too.
// SPDX-License-Identifier: GPL-2.0-or-later
#include "coop.h"
#define emuDriveStatus coopImpl_emuDriveStatus
#define emuDriveAttach coopImpl_emuDriveAttach
#define emuDriveCreate coopImpl_emuDriveCreate
#include "emu-web-hpildisk.c"
#undef emuDriveStatus
#undef emuDriveAttach
#undef emuDriveCreate
EMSCRIPTEN_KEEPALIVE int emuDriveStatus(int drive) { return coop_ret(coopImpl_emuDriveStatus(drive)); }
EMSCRIPTEN_KEEPALIVE int emuDriveAttach(int drive, const char *path, int ro, int sectors) { return coop_ret(coopImpl_emuDriveAttach(drive, path, ro, sectors)); }
EMSCRIPTEN_KEEPALIVE int emuDriveCreate(int drive, const char *path, int sectors) { return coop_ret(coopImpl_emuDriveCreate(drive, path, sectors)); }
