// targets/emu71/emu-web-terminal.c for the cooperative build (see coop-bridge.c): the exports that may
// wait for the calculator publish their value through coop_ret() too.
// SPDX-License-Identifier: GPL-2.0-or-later
#include "coop.h"
#define emuTerminalFit coopImpl_emuTerminalFit
#define emuTerminalZoom coopImpl_emuTerminalZoom
#define emuTerminalCommand coopImpl_emuTerminalCommand
#define emuTerminalKeyDown coopImpl_emuTerminalKeyDown
#define emuTerminalKeyUp coopImpl_emuTerminalKeyUp
#define emuTerminalHintDown coopImpl_emuTerminalHintDown
#define emuTerminalHintUp coopImpl_emuTerminalHintUp
#include "emu-web-terminal.c"
#undef emuTerminalFit
#undef emuTerminalZoom
#undef emuTerminalCommand
#undef emuTerminalKeyDown
#undef emuTerminalKeyUp
#undef emuTerminalHintDown
#undef emuTerminalHintUp
EMSCRIPTEN_KEEPALIVE int emuTerminalFit(int w, int h) { return coop_ret(coopImpl_emuTerminalFit(w, h)); }
EMSCRIPTEN_KEEPALIVE int emuTerminalZoom(int mul, int div) { return coop_ret(coopImpl_emuTerminalZoom(mul, div)); }
EMSCRIPTEN_KEEPALIVE int emuTerminalCommand(int kind, int value, const char *path) { return coop_ret(coopImpl_emuTerminalCommand(kind, value, path)); }
EMSCRIPTEN_KEEPALIVE int emuTerminalKeyDown(int id, int key, int shift, int ctrl) { return coop_ret(coopImpl_emuTerminalKeyDown(id, key, shift, ctrl)); }
EMSCRIPTEN_KEEPALIVE int emuTerminalKeyUp(int id) { return coop_ret(coopImpl_emuTerminalKeyUp(id)); }
EMSCRIPTEN_KEEPALIVE int emuTerminalHintDown(int x, int y) { return coop_ret(coopImpl_emuTerminalHintDown(x, y)); }
EMSCRIPTEN_KEEPALIVE int emuTerminalHintUp(void) { return coop_ret(coopImpl_emuTerminalHintUp()); }
