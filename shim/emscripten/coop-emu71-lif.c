// targets/emu71/emu-web-lif.c for the cooperative build (see coop-bridge.c).
// SPDX-License-Identifier: GPL-2.0-or-later
#include "coop.h"
#define emuLifSnapshot coopImpl_emuLifSnapshot
#define emuLifExport coopImpl_emuLifExport
#include "emu-web-lif.c"
#undef emuLifSnapshot
#undef emuLifExport
EMSCRIPTEN_KEEPALIVE int emuLifSnapshot(void) { return coop_ret(coopImpl_emuLifSnapshot()); }
EMSCRIPTEN_KEEPALIVE int emuLifExport(const char *path, const unsigned char *selection, int count) { return coop_ret(coopImpl_emuLifExport(path, selection, count)); }
