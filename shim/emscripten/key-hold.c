// Key edges held in calculator time, for Emu42, Emu48 and Emu28
// (GPL-2.0-or-later).
//
// The cores hold every key edge with Sleep(dwKeyMinDelay), 50 ms of real time
// (KeyboardEvent in keyboard.c), and expect the CPU to scan the keyboard in
// that time. When the computer or the page starves the emulator, the
// calculator gets almost none of those 50 ms, and a key is lost: typing
// 9682473 on the 28C gave 968473 in a stress test with the page slowed 6x
// (tools/test_key_order.py), on the single-thread build. Emu71 already holds
// edges in calculator time (targets/emu71/emu-web-bridge.c, with its ROM's
// KEYSAV to see the edge); this is the same idea without a ROM-specific
// check, for the other three cores:
//
// While the page's thread holds a key edge, the hold lasts until BOTH
// dwKeyMinDelay of real time has passed (as before) AND the calculator has
// lived dwKeyMinDelay of its own time: CPU cycles at the core's authentic
// rate while it runs, real time while it sleeps with nothing pending, and
// nothing while it is starved (a wake-up is pending but the CPU has not
// run). Both are needed: these ROMs scan the keyboard from timer interrupts,
// and the cores run those timers on real time, so a hold measured in CPU
// cycles alone can end before any scan when the CPU catches up after a stall
// (it did: the acceptance test's "1 ENTER 2 +" then lost its 1 more often).
// In normal conditions the hold is the same 50 ms as before. 5 s of real
// time is the last resort, and a calculator that is not running gets the
// plain hold.
//
// Order: every key edge already reaches the core synchronously from the
// page's input handlers, in the order the browser delivered them, and the
// next edge cannot start until this hold returns, so a later key always
// waits until the earlier press or release has had its calculator time.
#include "core/pch.h"
#if EMUXX == 42
#include "core/Emu42.h"
#define CYCLES_PER_TICK (dwCyclesRate)       // follows the Lewis RATE register
#elif EMUXX == 48
#include "core/Emu48.h"
#define CYCLES_PER_TICK (dwT2Cycles)         // the current model's rate
#elif EMUXX == 28
#include "core/Emu28.h"
#define CYCLES_PER_TICK (dwSaturnCycles)
#endif
#include <emscripten.h>
#include <emscripten/threading.h>
#include "emscripten/coop.h"

#if EMUXX == 42 || EMUXX == 48 || EMUXX == 28

extern BOOL (*emuwebKeyHoldHook)(int ms);
static unsigned holdStats[4];               // holds, lived it out, real-time cap, max real ms

static BOOL onPageThread(void)
{
#ifdef EMUWEB_COOP
	return coop_is_main();
#else
	return emscripten_is_main_browser_thread();
#endif
}

static BOOL calculatorTimeHold(int ms)
{
	if (ms != (int) dwKeyMinDelay || !onPageThread() || nState != SM_RUN || !bDocumentAvail)
		return FALSE;                       // any other Sleep: the shim's own
	DWORD perTick = CYCLES_PER_TICK;
	if (perTick == 0 || perTick == 0xFFFFFFFF) return FALSE;   // rate not set up yet
	const double cyclesPerMs = perTick * 16.384;   // ticks of 1/16384 s
	BOOL (*hook)(int) = emuwebKeyHoldHook;
	emuwebKeyHoldHook = NULL;               // our own Sleep(1) below is a plain one
	DWORD started = timeGetTime(), last = started;
	DWORD lastCycles = (DWORD) Chipset.cycles;   // 32-bit deltas: the counter may be 32-bit
	double lived = 0;
	++holdStats[0];
	for (;;) {
		Sleep(1);
		DWORD now = timeGetTime();
		DWORD cycles = (DWORD) Chipset.cycles;
		if (cycles != lastCycles) lived += (double) (DWORD) (cycles - lastCycles) / cyclesPerMs;
		else if (Chipset.Shutdn && !Chipset.bShutdnWake) lived += (double) (now - last);
		lastCycles = cycles;
		last = now;
		if (nState != SM_RUN) break;
		if (lived >= ms && now - started >= (DWORD) ms) { ++holdStats[1]; break; }
		if (now - started >= 5000) { ++holdStats[2]; break; }
	}
	DWORD took = timeGetTime() - started;
	if (took > holdStats[3]) holdStats[3] = took;
	emuwebKeyHoldHook = hook;
	return TRUE;
}

// Off: the cores hold a key themselves (KeyboardHold). Measured: with this
// hook on, a key takes about 750 ms median, 1 s at most, from key down to the
// calculator reading it, against about 110 ms without. Build with
// -DEMUWEB_KEY_HOLD=1 to turn it on for investigation.
#ifndef EMUWEB_KEY_HOLD
#define EMUWEB_KEY_HOLD 0
#endif
__attribute__((constructor)) static void installKeyHold(void)
{
	if (EMUWEB_KEY_HOLD) emuwebKeyHoldHook = calculatorTimeHold;
}

// Diagnostics: holds, held for their full calculator time, hit the real-time
// cap, longest hold in real ms.
EMSCRIPTEN_KEEPALIVE unsigned emuKeyHoldStat(int i) { return i >= 0 && i < 4 ? holdStats[i] : 0; }

#endif
