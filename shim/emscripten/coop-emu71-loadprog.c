// targets/emu71/emu-web-loadprog.c for the cooperative build (see coop-bridge.c): the exports that may
// wait for the calculator publish their value through coop_ret() too.
// SPDX-License-Identifier: GPL-2.0-or-later
#include "coop.h"
#define emuLoadStart coopImpl_emuLoadStart
#include "emu-web-loadprog.c"
#undef emuLoadStart
EMSCRIPTEN_KEEPALIVE int emuLoadStart(const char *paths) { return coop_ret(coopImpl_emuLoadStart(paths)); }
