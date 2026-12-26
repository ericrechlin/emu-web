// SPDX-License-Identifier: GPL-2.0-or-later
// The core's files.c, included unchanged. While a state is opened, the core keeps
// a guarded ROM patch when the ROM then has the fingerprint of the state. In the
// page the flash pages a calculator has written lie behind its state and come
// into the ROM later (WebFlashRestore), so the question is asked with them too.
#include <windows.h>
#include "emu-web-flash.h"

// The definition has VOID between its parentheses, the call has nothing.
#define IsRomOfState(none) ROM_OF_STATE_##none
#define ROM_OF_STATE_VOID CoreIsRomOfState(VOID)
#define ROM_OF_STATE_ (CoreIsRomOfState() || WebFlashFitsState())
#include "core/files.c"
#undef IsRomOfState

// An error here means that the core has renamed the function above.
static BOOL (*const coreQuestion)(VOID) __attribute__((unused)) = CoreIsRomOfState;
