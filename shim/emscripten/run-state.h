// emu-debug.c: the debugger's stop and the core's run state, see run-state.c.
#pragma once
VOID DebuggerStopKeep(VOID);		// before the CPU thread leaves SM_RUN
BOOL DebuggerStopRestore(VOID);		// before it returns there: TRUE if it stops again
VOID DebuggerStopWait(VOID);		// until it has
BOOL DebuggerStopBusy(VOID);		// stopped, and not in SHUTDN
