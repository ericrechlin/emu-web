// Changes of the cores' run state, shared by every target (GPL-2.0-or-later).
//
// The core ignores a key while its CPU thread does not run. SwitchToState()
// (engine.c) waits until the CPU thread has made the change, except from
// SM_SLEEP to SM_RUN: there it only asks for it. Copy ends that way, and a key
// pressed up to 0.19 s after it was lost.
//
// So this step waits as the others do. The page gets no event while one of its
// calls is running: a key pressed meanwhile comes after it, to a calculator
// that runs.
//
// A calculator that the debugger has stopped stays stopped where it is: the core
// lets it run on after a setting, another faceplate or a card. Copy, Paste,
// objects, programs and modules wait for a calculator that sleeps, and some of
// them without an end. So each command of the page asks HeldByDebugger() first,
// and at a stop outside SHUTDN does nothing.
//
// Linked with --wrap=SwitchToState, --wrap=SuspendDebugger and
// --wrap=WaitForSleepState (Makefile): every caller outside engine.c passes here.
#include "core/pch.h"
#include "emu.h"
#include <emscripten.h>
#include "core/scaleemu.h"
#include "run-state.h"

extern UINT __real_SwitchToState(UINT nNewState);
extern VOID __real_SuspendDebugger(VOID);
extern BOOL __real_WaitForSleepState(VOID);

UINT __wrap_SwitchToState(UINT nNewState)
{
	UINT nOldState;
	BOOL bStop = FALSE;

	if (nNewState != SM_RUN) DebuggerStopKeep();
	else if (nState != SM_RUN) bStop = DebuggerStopRestore();

	nOldState = __real_SwitchToState(nNewState);

	if (nNewState == SM_RUN)
		while (nState != SM_RUN && nNextState == SM_RUN) Sleep(0);
	if (bStop) DebuggerStopWait();
	return nOldState;
}

VOID __wrap_SuspendDebugger(VOID)
{
	DebuggerStopLeave();
	__real_SuspendDebugger();
}

BOOL __wrap_WaitForSleepState(VOID)
{
	DebuggerStopLeave();
	return __real_WaitForSleepState();
}

EMSCRIPTEN_KEEPALIVE int emuDebuggerHolds(void)
{
	return HeldByDebugger();
}
