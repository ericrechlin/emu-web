// The target's emu-web-bridge.c, compiled for the cooperative build.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
//
// An export that makes the main context wait (it switches to the other
// threads) still finishes before control returns to JS, but Asyncify drops
// its return value at the JS boundary. These wrappers publish the value
// through coop_ret() as well; app.js reads it with coopLastRet().
#include "coop.h"

#define emuFileNew coopImpl_emuFileNew
#define emuFileOpen coopImpl_emuFileOpen
#define emuFileSave coopImpl_emuFileSave
#define emuFileSaveAs coopImpl_emuFileSaveAs
#define emuFileClose coopImpl_emuFileClose
#define emuButtonDown coopImpl_emuButtonDown
#include "emu-web-bridge.c"
#undef emuFileNew
#undef emuFileOpen
#undef emuFileSave
#undef emuFileSaveAs
#undef emuFileClose
#undef emuButtonDown

EMSCRIPTEN_KEEPALIVE int emuFileNew(const char *kml, const char *folder) { return coop_ret(coopImpl_emuFileNew(kml, folder)); }
#if EMUXX == 48
EMSCRIPTEN_KEEPALIVE int emuFileOpen(const char *state, const char *folder, const char *card, int writable) { return coop_ret(coopImpl_emuFileOpen(state, folder, card, writable)); }
#else
EMSCRIPTEN_KEEPALIVE int emuFileOpen(const char *state, const char *folder) { return coop_ret(coopImpl_emuFileOpen(state, folder)); }
#endif
EMSCRIPTEN_KEEPALIVE int emuFileSave(void) { return coop_ret(coopImpl_emuFileSave()); }
EMSCRIPTEN_KEEPALIVE int emuFileSaveAs(const char *name) { return coop_ret(coopImpl_emuFileSaveAs(name)); }
EMSCRIPTEN_KEEPALIVE int emuFileClose(void) { return coop_ret(coopImpl_emuFileClose()); }
EMSCRIPTEN_KEEPALIVE int emuButtonDown(int x, int y) { return coop_ret(coopImpl_emuButtonDown(x, y)); }
