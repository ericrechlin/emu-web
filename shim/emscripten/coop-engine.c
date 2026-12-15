// The core's engine.c, compiled for the cooperative (no-thread) build.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
//
// The upstream source is included unchanged. Its EvalOpcode() calls are
// routed through coopEvalOpcode(), which runs the opcode and periodically
// lets coop.c end the CPU thread's time slice. The HP-71B also checks its
// hardware timer on an opcode cadence independent of scheduler yields.
#include "coop.h"

#define EvalOpcode coopEvalOpcode
#include "engine.c"
#undef EvalOpcode

extern VOID EvalOpcode(LPBYTE I);
#if EMUXX == 71
extern void emu71CoopTimerPoll(void);
static unsigned timerOpcodes;
#endif

VOID coopEvalOpcode(LPBYTE I) {
	EvalOpcode(I);
#if EMUXX == 71
	if (++timerOpcodes == 32) {
		timerOpcodes = 0;
		emu71CoopTimerPoll();
	}
#endif
	if (--coopOpcodeBudget <= 0) coop_slice_check();
}
