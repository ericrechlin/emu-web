// Saves a calculator without stopping it, shared by every target
// (GPL-2.0-or-later).
//
// SwitchToState(SM_INVALID) and back to SM_RUN sets the calculator's clock
// again, restarts its timers and leaves the shutdown event set when a key
// comes just then. None of that may happen at every regular save: the ROM can
// be reading the clock, or be in the middle of an operation.
//
// So the CPU thread is held where it stands: before its next instruction, or
// asleep in SHUTDN. The timers' callbacks wait meanwhile. The state machine
// does not move, and the emulator afterwards goes on as if nothing had been.
//
// Linked with --wrap=EvalOpcode, --wrap=WaitForSingleObject and
// --wrap=SetHP48Time (Makefile).
#include "core/pch.h"
#include "emu.h"
#include "core/debugger.h"
#include "core/ops.h"
#include "core/io.h"
#include "win32-layer.h"
#include "snapshot.h"
#include <emscripten.h>

#define SNAPSHOT_WAIT 2000					// ms; timeGetTime() has whole seconds here

extern VOID  __real_EvalOpcode(LPBYTE I);
extern DWORD __real_WaitForSingleObject(HANDLE hHandle, DWORD dwMilliseconds);

// Sequentially consistent: each side writes its own flag, then reads the other's.
static int wanted, held, waiting, atStop, parked;

#define GET(v)		__atomic_load_n(&(v),__ATOMIC_SEQ_CST)
#define SET(v,n)	__atomic_store_n(&(v),(n),__ATOMIC_SEQ_CST)

static void park(int *flag)					// returns with the flag cleared
{
	SET(parked,1);
	for (;;)
	{
		SET(*flag,1);
		while (GET(wanted)) Sleep(1);
		SET(*flag,0);
		if (!GET(wanted)) break;
	}
	SET(parked,0);
}

// The ROMs of the HP 38G to 50g read the clock and then its checksum. Opening a
// file sets the clock: one saved between the two would find another checksum
// and reset. So the CPU goes on to the first place where a file may be made.
// The ranges are those of the ROMs in the package, with the HP 49's own writing
// of the checksum; an interrupt leaves the place on the return stack.
static BOOL readsClock(void)
{
#if EMUXX == 48
	UINT i;

	for (i = 0; i <= ARRAYSIZEOF(Chipset.rstk); ++i)
	{
		const DWORD at = i ? Chipset.rstk[i - 1] : Chipset.pc;
		if ((at >= 0x01050 && at < 0x01084) || (at >= 0x01230 && at < 0x01280)) return TRUE;
	}
#endif
	return FALSE;
}

// A wake or an interrupt on its way is not in the file format: let it happen first.
static BOOL safePlace(void)
{
	return !Chipset.SoftInt && !Chipset.bShutdnWake && !readsClock();
}

#if EMUXX == 48
// The CPU thread sets the calculator's clock whenever it starts to run: after a
// setting, another faceplate, a card, Copy, Paste or an opened file. No other
// place does. Between the clock and its checksum it waits until the ROM has read both.
extern VOID __real_SetHP48Time(VOID);
static BOOL clockLate;						// CPU thread only

VOID __wrap_SetHP48Time(VOID)
{
	clockLate = readsClock();
	if (!clockLate) __real_SetHP48Time();
}

static VOID setLateClock(VOID)
{
	if (readsClock()) return;
	clockLate = FALSE;
	StopTimers();							// the clock is stored less the timer's value
	__real_SetHP48Time();
	StartTimers();
}
#endif

VOID __wrap_EvalOpcode(LPBYTE I)
{
#if EMUXX == 48
	if (__builtin_expect(clockLate,0)) setLateClock();
#endif
	if (__builtin_expect(__atomic_load_n(&wanted,__ATOMIC_RELAXED),0) && safePlace()) park(&held);
	__real_EvalOpcode(I);
}

DWORD __wrap_WaitForSingleObject(HANDLE hHandle, DWORD dwMilliseconds)
{
	DWORD result;

	if (hHandle == hEventDebug)				// a stop in Debugger()
	{
		SET(atStop,1);
		result = __real_WaitForSingleObject(hHandle,dwMilliseconds);
		SET(atStop,0);
		if (GET(wanted)) park(&held);		// a save that found it at the stop
		return result;
	}
	// only the CPU thread waits for this event, in SM_RUN only in SHUTDN
	if (hHandle != hEventShutdn || nState != SM_RUN)
		return __real_WaitForSingleObject(hHandle,dwMilliseconds);

	SET(waiting,1);
	result = __real_WaitForSingleObject(hHandle,dwMilliseconds);
	SET(waiting,0);
	if (GET(wanted)) park(&waiting);
	return result;
}

// A running timer's value is counted from its start and is not in the chipset.
// What StopTimers() would put there goes into the file only.
static DWORD timers[2];

static void timersToState(void)
{
#if EMUXX == 48
	timers[0] = Chipset.t2;
	if (Chipset.IORam[TIMER2_CTRL] & RUN) Chipset.t2 = ReadT2();
#elif EMUXX == 42
	const BOOL master = nCurrentHardware != HDW_BERT && (Chipset.IORam[TIMERCTL_2] & RUN);

	timers[0] = Chipset.t2;
	timers[1] = ChipsetS.t2;
	if (master && Chipset.bSlave && (ChipsetS.IORam[TIMERCTL_2] & RUN)) ChipsetS.t2 = ReadT2(SLAVE);
	if (master) Chipset.t2 = ReadT2(MASTER);
#elif EMUXX == 28
	const BOOL master = (Chipset.IORamM[DSPTEST] & IAM) && (Chipset.IORamM[TIMERCTL] & RUN);

	timers[0] = Chipset.tM;
	timers[1] = Chipset.tS;
	if (master && (Chipset.IORamS[TIMERCTL] & RUN)) Chipset.tS = ReadT(SLAVE);
	if (master) Chipset.tM = ReadT(MASTER);
#endif										// the HP-71B counts in its I/O memory
}

static void timersBack(void)
{
#if EMUXX == 48
	Chipset.t2 = timers[0];
#elif EMUXX == 42
	Chipset.t2 = timers[0];
	ChipsetS.t2 = timers[1];
#elif EMUXX == 28
	Chipset.tM = timers[0];
	Chipset.tS = timers[1];
#endif
}

extern BOOL DebuggerStopped(void);			// emu-debug.c

static BOOL active, stopped, staleSleep;

static void letGo(void)
{
	emuwebTimersRelease();
	SET(wanted,0);
}

static int refused;

// The last save was refused: no file can be made of the calculator where it stands
EMSCRIPTEN_KEEPALIVE int emuSaveRefused(void) { return refused; }

static int refuse(void)
{
	SET(wanted,0);
	refused = 1;
	return SNAPSHOT_REFUSED;
}

int SnapshotBegin(void)
{
	const double start = emscripten_get_now();

	refused = 0;
	stopped = FALSE;
	if (nState != SM_RUN || nNextState != SM_RUN || nDbgState == DBG_SUSPEND)
		return readsClock() ? refuse() : SNAPSHOT_STOP;
	do
	{
		SET(wanted,1);
		while (!GET(held) && !GET(waiting))
		{
			// At a stop of the debugger the timers stand and only the page
			// lets the CPU go on.
			if (GET(atStop) && DebuggerStopped())
			{
				if (!safePlace()) return refuse();
				active = stopped = TRUE;
				return SNAPSHOT_HELD;
			}
			if (emscripten_get_now() - start > SNAPSHOT_WAIT) goto late;
			Sleep(0);
		}
		emuwebTimersHold();
		timersToState();
		if (safePlace())
		{
			// The core can run on with the sleep flag still set. An open file
			// would take the calculator for one at rest.
			staleSleep = GET(held) && Chipset.Shutdn;
			if (staleSleep) Chipset.Shutdn = FALSE;
			active = TRUE;
			return SNAPSHOT_HELD;
		}
		timersBack();
		letGo();
		// the CPU must have gone on before it is asked again
		do Sleep(1); while (GET(parked) && emscripten_get_now() - start <= SNAPSHOT_WAIT);
	}
	while (emscripten_get_now() - start <= SNAPSHOT_WAIT);

late:
#if EMUXX == 48
	return refuse();						// stopping it anywhere could cost the stack
#else
	SET(wanted,0);
	return SNAPSHOT_STOP;
#endif
}

void SnapshotEnd(void)
{
	if (!active) return;
	active = FALSE;
	if (stopped)
	{
		SET(wanted,0);
		return;
	}
	if (staleSleep) Chipset.Shutdn = TRUE;
	timersBack();
	letGo();
}
