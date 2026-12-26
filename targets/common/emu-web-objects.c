// Load Object and Save Object for the web page (GPL-2.0-or-later).
//
// The same steps as the native Emu28, Emu42 and Emu48 applications: switch the calculator on if it is off, wait until its CPU
// sleeps (WaitForSleepState, 1.5 s, else "The emulator is busy."), then the
// core's own LoadObject() puts the file's object on the stack, or
// SaveObject() writes the object in level 1 to a file. After a load, ON is
// pressed and released so the calculator shows the new stack, as upstream
// does. The page passes a file in the Emscripten file system.
//
// Differences from upstream: each "wait until the CPU sleeps" loop has a
// 3 s limit (upstream waits forever, which would freeze the page), and
// Windows' one-time "the calculator should be idle" warning is left to the
// page. Return values: 1 done, 0 not done (the core reported why through
// InfoMessage/AbortMessage, which the page shows in its status line).
#include "core/pch.h"
#include "emu.h"
#include "core/io.h"
#include <emscripten.h>
#include <stdio.h>
#include <string.h>
#include "../../shim/emscripten/run-state.h"
#include "emscripten/coop.h"   // EMUWEB_RET

static BOOL waitShutdn(DWORD ms)
{
	DWORD t0 = timeGetTime();
	while (!Chipset.Shutdn && timeGetTime() - t0 < ms) Sleep(0);
	return Chipset.Shutdn;
}

static void pressOn(void)
{
	KeyboardEvent(TRUE, 0, 0x8000);
	Sleep(dwWakeupDelay);
	KeyboardEvent(FALSE, 0, 0x8000);
}

static BOOL loadWebObject(const char *filename)
{
#if EMUXX == 28 || EMUXX == 42
#if EMUXX == 28
	const char *header = BINARYHEADER28C;
#else
	const char *header = BINARYHEADER28S;
#endif
	// The native loader assumes its buffer can hold an eight-byte header.
	// Use the same decoder with a padded buffer for very short input.
	FILE *file = fopen(filename, "rb");
	if (!file) return FALSE;
	BYTE data[22] = {0};
	size_t length = fread(data, 1, 11, file);
	BOOL readOK = !ferror(file);
	fclose(file);
	if (!readOK) return FALSE;
	if (length < 11) {
		if (!memcmp(data, header, 8)) {
			AbortMessage(_T("This isn't a valid binary file."));
			return FALSE;
		}
		memmove(data + length, data, length);
		memset(data + 2 * length, 0, sizeof data - 2 * length);
		if (WriteStack(1, data, (DWORD)length) == S_ERR_NO) return TRUE;
		AbortMessage(_T("The calculator does not have enough free memory to load this text file."));
		return FALSE;
	}
#endif
	return LoadObject(filename);
}

EMSCRIPTEN_KEEPALIVE int emuObjectLoad(const char *filename)
{
	int ok = 0;
	if (!bDocumentAvail || HeldByDebugger()) EMUWEB_RET(0);
#if EMUXX == 42
	if (cCurrentRomType != 'O') EMUWEB_RET(0);  // HP 28S
#endif
	SuspendDebugger();
	bDbgAutoStateCtrl = FALSE;

#if EMUXX == 28
	BOOL displayOn = (Chipset.IORamM[DSPCTL] & DON) != 0;
#elif EMUXX == 42
	BOOL displayOn = (Chipset.IORam[DSPCTL] & DON) != 0;
#else
	BOOL displayOn = (Chipset.IORam[BITOFFSET] & DON) != 0;
#endif
	if (!displayOn)
	{
		pressOn();
		waitShutdn(3000);
	}
	if (nState != SM_RUN)
	{
		InfoMessage(_T("The emulator must be running to load an object."));
		goto cancel;
	}
	if (WaitForSleepState())
	{
		InfoMessage(_T("The emulator is busy."));
		goto cancel;
	}
	if (!loadWebObject(filename))
	{
		SwitchToState(SM_RUN);
		goto cancel;
	}
	SwitchToState(SM_RUN);
	{
		DWORD t0 = timeGetTime();
		while (nState != nNextState && timeGetTime() - t0 < 3000) Sleep(0);
	}
	pressOn();
	waitShutdn(3000);
	ok = 1;

cancel:
	bDbgAutoStateCtrl = TRUE;
	ResumeDebugger();
	EMUWEB_RET(ok);
}

EMSCRIPTEN_KEEPALIVE int emuObjectSave(const char *filename)
{
	int ok;
	if (!bDocumentAvail || HeldByDebugger()) EMUWEB_RET(0);
#if EMUXX == 42
	if (cCurrentRomType != 'O') EMUWEB_RET(0);  // HP 28S
#endif
	if (nState != SM_RUN)
	{
		InfoMessage(_T("The emulator must be running to save an object."));
		EMUWEB_RET(0);
	}
	if (WaitForSleepState())
	{
		InfoMessage(_T("The emulator is busy."));
		EMUWEB_RET(0);
	}
	ok = SaveObject(filename) ? 1 : 0;
	SwitchToState(SM_RUN);
	{
		// wait until running again, so a following call sees SM_RUN
		DWORD t0 = timeGetTime();
		while (nState != nNextState && timeGetTime() - t0 < 3000) Sleep(0);
	}
	EMUWEB_RET(ok);
}
