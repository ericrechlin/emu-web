// targets/emu71/emu-web-ports.c for the cooperative build (see coop-bridge.c).
// SPDX-License-Identifier: GPL-2.0-or-later
#include "coop.h"
#define emuPortSet coopImpl_emuPortSet
#include "emu-web-ports.c"
#undef emuPortSet
EMSCRIPTEN_KEEPALIVE int emuPortSet(int port, const char *spec) { return coop_ret(coopImpl_emuPortSet(port, spec)); }
