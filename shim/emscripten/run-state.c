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
// Linked with --wrap=SwitchToState (Makefile): every caller passes here.
#include "core/pch.h"
#include "core/scaleemu.h"

extern UINT __real_SwitchToState(UINT nNewState);

UINT __wrap_SwitchToState(UINT nNewState)
{
	const UINT nOldState = __real_SwitchToState(nNewState);

	if (nNewState == SM_RUN)
		while (nState != SM_RUN && nNextState == SM_RUN) Sleep(0);
	return nOldState;
}
