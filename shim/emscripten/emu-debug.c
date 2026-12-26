// emu-web debugger and memory bridge — the engine hooks of the Emu48-lineage
// Windows debugger (breakpoint table, run/step control, register and memory
// access) behind EMSCRIPTEN_KEEPALIVE exports for the side pane's Debugger
// and Memory tabs. Compiled into every family (SHIM_SRC wildcard) with the
// family's own headers, so the shared Saturn register names resolve per
// target.
//
// This file also re-homes the dgis android-layer.c UDP stubs and the
// breakpoint-list persistence that Emu48's core/files.c calls while saving
// and opening states; emu42/emu48/emu28 no longer compile that file (see
// the Makefile), and emu71's copies in targets/emu71/emu-web-layer.c and
// emu-web-bridge.c are gone. The implementations follow
// third_party/emu48android core/debugger.c and engine.c; nothing in
// third_party is modified.
//
// Cost when unused: none. engine.c only calls Debugger() — and with it
// CheckBreakpoint() — while nDbgState > DBG_OFF, and that flag moves only
// through the exports below, i.e. when the Debugger tab asks for it.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.

#include "core/pch.h"
#include "emu.h"
#include "core/debugger.h"
#include "core/kml.h"
#include "core/annunc.h"
#include "core/ops.h"          // FASTPTR (opcode peek for step over)
#include "win32-layer.h"
#include "run-state.h"
#include <emscripten.h>
#include <string.h>

// ---- dgis android-layer.c re-homed ---------------------------------------

TCHAR szUdpServer[1024] = _T("localhost");
WORD  wUdpPort = 5025;						// scpi-raw

VOID ResetUdp(VOID) {
	return;
}

BOOL SendByteUdp(BYTE byData) {
	sendByteUdp(byData);
	return FALSE;
}

LRESULT OnToolDebug(VOID) {					// the web pane opens itself
	return 0;
}

#define MAXBREAKPOINTS 256					// max. number of breakpoints

#if EMUXX != 28							// Emu28+ declares the table type in debugger.h
typedef struct {
	BOOL	bEnable;
	UINT	nType;
	DWORD	dwAddr;
} BP_T;
#endif

// The HP-71B's Large Screen follows this list, even when the list
// is empty (count 0, size 0xFFFF). Consume the header in Lite too.
static WORD ReadBreakpointCount(HANDLE file)
{
	DWORD got = 0;
	WORD count, size;
	if (!file) return 0;
	ReadFile(file, &count, sizeof(count), &got, NULL);
	if (got != sizeof(count) || count > MAXBREAKPOINTS) return 0;
	ReadFile(file, &size, sizeof(size), &got, NULL);
	if (got != sizeof(size) || size != sizeof(BP_T)) return 0;
	return count;
}

#ifdef EMUWEB_LITE
// State files can include a desktop breakpoint list. The calculator data
// precedes it, and Lite never runs or writes breakpoints.
BOOL CheckBreakpoint(DWORD address, DWORD range, UINT type) { return FALSE; }
VOID NotifyDebugger(INT type) {}
VOID DisableDebugger(VOID) { nDbgState = DBG_OFF; bInterrupt = TRUE; }
VOID LoadBreakpointList(HANDLE file) {
#if EMUXX == 71
	WORD count = ReadBreakpointCount(file);
	if (count) SetFilePointer(file, count * sizeof(BP_T), NULL, FILE_CURRENT);
#endif
}
BOOL SaveBreakpointList(HANDLE file) { return TRUE; }
VOID CreateBackupBreakpointList(VOID) {}
VOID RestoreBackupBreakpointList(VOID) {}
VOID HoldBackupBreakpointList(VOID) {}
VOID ReturnBackupBreakpointList(VOID) {}

int emuProgramCounter(void) { return Chipset.pc; }
BOOL DebuggerStopped(void) { return FALSE; }
VOID DebuggerStopKeep(VOID) {}
BOOL DebuggerStopRestore(VOID) { return FALSE; }
VOID DebuggerStopWait(VOID) {}
VOID DebuggerStopLeave(VOID) {}
BOOL HeldByDebugger(VOID) { return FALSE; }

#else
// ---- breakpoint table (debugger.c, verbatim semantics) --------------------

static WORD   wBreakpointCount = 0;			// number of breakpoints
static BP_T   sBreakpoint[MAXBREAKPOINTS];	// breakpoint table
static WORD   wBackupBreakpointCount = 0;	// number of backups
static BP_T   sBackupBreakpoint[MAXBREAKPOINTS]; // breakpoint table backup

static volatile int nDbgStopped = 0;		// CPU parked inside Debugger()

// hEventDebug is defined by engine.c but only the Windows dialog created it.
static void ensureDebugEvent(void) {
	if (!hEventDebug) hEventDebug = CreateEvent(NULL, FALSE, FALSE, NULL);
}

// check for breakpoints (debugger.c): enabled entry whose address lies in
// [dwAddr, dwAddr+dwRange) and whose type overlaps nType.
BOOL CheckBreakpoint(DWORD dwAddr, DWORD dwRange, UINT nType) {
	UINT i;

	for (i = 0; i < wBreakpointCount; ++i)	// scan all breakpoints
	{
		if (   sBreakpoint[i].bEnable
			&& sBreakpoint[i].dwAddr >= dwAddr && sBreakpoint[i].dwAddr < dwAddr + dwRange
			&& (sBreakpoint[i].nType & nType) != 0)
			return TRUE;
	}
	return FALSE;
}

// emulation stopped: the CPU thread is about to park on hEventDebug. No JS
// call from here — NotifyDebugger runs on the CPU thread; the front-end
// polls emuDbgDescribe() from its own frame loop while the tab is open.
VOID NotifyDebugger(INT nType) {
	UNREFERENCED_PARAMETER(nType);
	nDbgStopped = 1;
	return;
}

// The CPU is parked inside Debugger()
BOOL DebuggerStopped(void) { return nDbgStopped; }

// The place of a stop while the CPU thread is out of SM_RUN
static BOOL keptStop;
static DWORD keptPc, keptStopPC;
static unsigned long long keptCycles;

VOID DebuggerStopKeep(VOID) {
	if (nState != SM_RUN || !nDbgStopped) return;
	keptStop = TRUE;
	keptPc = Chipset.pc;
	keptCycles = Chipset.cycles;
}

BOOL DebuggerStopRestore(VOID) {
	const BOOL same = keptPc == Chipset.pc && keptCycles == Chipset.cycles;

	if (!keptStop) return FALSE;
	keptStop = FALSE;
	nDbgStopped = 0;
	// switched off meanwhile, or another calculator: that one runs
	if (nDbgState != DBG_SUSPEND) return FALSE;
	if (!same) {
		nDbgState = DBG_RUN;
		return FALSE;
	}
	// Step into stops before the next instruction; the step cursor also when
	// steps through interrupts are skipped.
	nDbgState = DBG_STEPINTO;
	keptStopPC = dwDbgStopPC;
	dwDbgStopPC = Chipset.pc;
	return TRUE;
}

VOID DebuggerStopWait(VOID) {
	const ULONGLONG start = GetTickCount64();

	while (!nDbgStopped && GetTickCount64() - start < 1000) Sleep(0);
	dwDbgStopPC = keptStopPC;
}

VOID DebuggerStopLeave(VOID) { nDbgStopped = 0; }

BOOL HeldByDebugger(VOID) {
	if (!nDbgStopped || Chipset.Shutdn) return FALSE;
	InfoMessage(_T("The debugger has stopped the calculator. Let it run, then try again."));
	return TRUE;
}

// disable debugger (release a parked CPU and return to plain emulation)
VOID DisableDebugger(VOID) {
	nDbgState = DBG_OFF;
	nDbgStopped = 0;
	bInterrupt = TRUE;
	if (hEventDebug) SetEvent(hEventDebug);
	return;
}

// ---- breakpoint list persistence (debugger.c, state files) ----------------

VOID LoadBreakpointList(HANDLE hFile)		// NULL = clear breakpoint list
{
	DWORD lBytesRead = 0;
	WORD count = ReadBreakpointCount(hFile);
	wBreakpointCount = 0;
	if (!count) return;

	// A full table is valid. Never enable a partially read list.
	ReadFile(hFile, sBreakpoint, count * sizeof(BP_T), &lBytesRead, NULL);
	if (lBytesRead == count * sizeof(BP_T)) wBreakpointCount = count;
}

BOOL SaveBreakpointList(HANDLE hFile)
{
	if (wBreakpointCount)					// defined breakpoints
	{
		DWORD lBytesWritten;

		WORD wBreakpointSize = sizeof(sBreakpoint[0]);

		_ASSERT(hFile);						// valid file pointer?

		// write number of breakpoints
		WriteFile(hFile, &wBreakpointCount, sizeof(wBreakpointCount), &lBytesWritten, NULL);
		_ASSERT(lBytesWritten == sizeof(wBreakpointCount));

		// write size of one breakpoint
		WriteFile(hFile, &wBreakpointSize, sizeof(wBreakpointSize), &lBytesWritten, NULL);
		_ASSERT(lBytesWritten == sizeof(wBreakpointSize));

		// write breakpoints
		WriteFile(hFile, sBreakpoint, wBreakpointCount * sizeof(sBreakpoint[0]), &lBytesWritten, NULL);
		_ASSERT(lBytesWritten == wBreakpointCount * sizeof(sBreakpoint[0]));
	}

	return TRUE;
}

// The backup's list is set aside while another document is opened, and comes
// back when that fails
static WORD wHeldBreakpointCount;
static BP_T sHeldBreakpoint[MAXBREAKPOINTS];

VOID HoldBackupBreakpointList(VOID)
{
	wHeldBreakpointCount = wBackupBreakpointCount;
	CopyMemory(sHeldBreakpoint, sBackupBreakpoint, sizeof(sHeldBreakpoint));
	return;
}

VOID ReturnBackupBreakpointList(VOID)
{
	wBackupBreakpointCount = wHeldBreakpointCount;
	CopyMemory(sBackupBreakpoint, sHeldBreakpoint, sizeof(sBackupBreakpoint));
	return;
}

VOID CreateBackupBreakpointList(VOID)
{
	_ASSERT(sizeof(sBackupBreakpoint) == sizeof(sBreakpoint));

	wBackupBreakpointCount = wBreakpointCount;

	if (wBreakpointCount > 0)				// list not empty
	{
		CopyMemory(sBackupBreakpoint, sBreakpoint, sizeof(sBackupBreakpoint));
	}
	return;
}

VOID RestoreBackupBreakpointList(VOID)
{
	_ASSERT(sizeof(sBackupBreakpoint) == sizeof(sBreakpoint));

	wBreakpointCount = wBackupBreakpointCount;

	if (wBreakpointCount > 0)				// list not empty
	{
		CopyMemory(sBreakpoint, sBackupBreakpoint, sizeof(sBreakpoint));
	}
	return;
}

// ---- register block --------------------------------------------------------
// One uint32 per field (nibble arrays expanded), so the JS side can read it
// with HEAPU32 at ptr/4 without packing concerns. Keep in sync with the
// DBG_REGS table in web/app.js.

#define DBG_NIB(x)	DBG_##x, DBG_##x##_last = DBG_##x + 15
enum {
	DBG_pc, DBG_d0, DBG_d1, DBG_rstkp,
	DBG_rstk, DBG_rstk_last = DBG_rstk + 7,
	DBG_NIB(A), DBG_NIB(B), DBG_NIB(C), DBG_NIB(D),
	DBG_NIB(R0), DBG_NIB(R1), DBG_NIB(R2), DBG_NIB(R3), DBG_NIB(R4),
	DBG_ST, DBG_ST_last = DBG_ST + 3,
	DBG_HST, DBG_P, DBG_out, DBG_in,
	DBG_carry, DBG_softint, DBG_shutdn, DBG_inte, DBG_intk, DBG_intd, DBG_mode_dec,
	DBG_cycles_lo, DBG_cycles_hi, DBG_bank_ff, DBG_t1, DBG_t2,
	DBG_state, DBG_stopped,
	DBG_WORDS
};

static DWORD aDbgRegs[DBG_WORDS];

EMSCRIPTEN_KEEPALIVE void *emuDbgRegs(void) {
	DWORD *r = aDbgRegs;
	memset(r, 0, sizeof aDbgRegs);
	r[DBG_pc] = Chipset.pc;
	r[DBG_d0] = Chipset.d0;
	r[DBG_d1] = Chipset.d1;
	r[DBG_rstkp] = Chipset.rstkp;
	for (int i = 0; i < 8; ++i) r[DBG_rstk + i] = Chipset.rstk[i];
	#define NIBS(x) for (int i = 0; i < 16; ++i) r[DBG_##x + i] = Chipset.x[i]
	NIBS(A); NIBS(B); NIBS(C); NIBS(D);
	NIBS(R0); NIBS(R1); NIBS(R2); NIBS(R3); NIBS(R4);
	#undef NIBS
	for (int i = 0; i < 4; ++i) r[DBG_ST + i] = Chipset.ST[i];
	r[DBG_HST] = Chipset.HST;
	r[DBG_P] = Chipset.P;
	r[DBG_out] = Chipset.out;
	r[DBG_in] = Chipset.in;
	r[DBG_carry] = Chipset.carry;
	r[DBG_softint] = Chipset.SoftInt;
	r[DBG_shutdn] = Chipset.Shutdn;
	r[DBG_inte] = Chipset.inte;
	r[DBG_intk] = Chipset.intk;
	r[DBG_intd] = Chipset.intd;
	r[DBG_mode_dec] = Chipset.mode_dec;
	r[DBG_cycles_lo] = (DWORD) Chipset.cycles;
	r[DBG_cycles_hi] = Chipset.cycles_reserved;
	#if EMUXX == 48
	r[DBG_bank_ff] = Chipset.Bank_FF;
	#endif
	#if EMUXX == 42 || EMUXX == 48
	r[DBG_t1] = Chipset.t1;
	r[DBG_t2] = Chipset.t2;
	#endif
	r[DBG_state] = (DWORD) nDbgState;
	r[DBG_stopped] = (DWORD) nDbgStopped;
	return r;
}

// Editable registers, as in the Windows debugger's register fields.
enum { DBGREG_PC, DBGREG_D0, DBGREG_D1, DBGREG_P, DBGREG_OUT };

EMSCRIPTEN_KEEPALIVE int emuDbgSetReg(int which, unsigned val) {
	switch (which) {
	case DBGREG_PC: Chipset.pc = val & 0xFFFFF; break;
	case DBGREG_D0: Chipset.d0 = val & 0xFFFFF; break;
	case DBGREG_D1: Chipset.d1 = val & 0xFFFFF; break;
	case DBGREG_P:  Chipset.P  = val & 0xF; break;
	case DBGREG_OUT: Chipset.out = val & 0xFFFF; break;
	default: return 0;
	}
	return 1;
}

// ---- run control (the Windows debugger's F5/F7/F8/F9/F11 handlers) --------

EMSCRIPTEN_KEEPALIVE void emuDbgRun(void) {			// F5 run
	ensureDebugEvent();
	nDbgStopped = 0;
	dwDbgStopPC = (DWORD) -1;				// no step cursor
	nDbgState = DBG_RUN;
	SetEvent(hEventDebug);					// run emulation
}

EMSCRIPTEN_KEEPALIVE void emuDbgBreak(void) {		// F11 break
	ensureDebugEvent();
	nDbgState = DBG_STEPINTO;				// state "step into"
	if (Chipset.Shutdn)						// cpu thread stopped
		SetEvent(hEventShutdn);				// goto debug session
}

EMSCRIPTEN_KEEPALIVE void emuDbgStepInto(void) {	// F7
	ensureDebugEvent();
	nDbgStopped = 0;
	nDbgState = DBG_STEPINTO;
	SetEvent(hEventDebug);					// run emulation
}

EMSCRIPTEN_KEEPALIVE void emuDbgStepOver(void) {	// F8
	ensureDebugEvent();
	nDbgStopped = 0;
	{
		LPBYTE I = FASTPTR(Chipset.pc);

		dwDbgRstkp = Chipset.rstkp;			// save stack level

		// GOSUB 7aaa, GOSUBL 8Eaaaa, GOSBVL 8Faaaaa
		if (I[0] == 0x7 || (I[0] == 0x8 && (I[1] == 0xE || I[1] == 0xF)))
			nDbgState = DBG_STEPOVER;		// state "step over"
		else
			nDbgState = DBG_STEPINTO;		// state "step into"
	}
	SetEvent(hEventDebug);					// run emulation
}

EMSCRIPTEN_KEEPALIVE void emuDbgStepOut(void) {		// F9
	ensureDebugEvent();
	nDbgStopped = 0;
	dwDbgRstkp = (Chipset.rstkp - 1) & 7;	// save stack data
	dwDbgRstk  = Chipset.rstk[dwDbgRstkp];
	nDbgState = DBG_STEPOUT;				// state "step out"
	SetEvent(hEventDebug);					// run emulation
}

EMSCRIPTEN_KEEPALIVE void emuDbgOff(void) {			// leave the debug session
	DisableDebugger();
}


// HP (0) or class (1) mnemonics — the Windows debugger's mode radio buttons.
EMSCRIPTEN_KEEPALIVE int emuDbgMode(int mode) {
	int old = disassembler_mode != FALSE;
	disassembler_mode = (mode != 0);
	return old;
}

// ---- breakpoints -----------------------------------------------------------

static void bpAppend(char **p, char *end) {
	UINT i;

	*(*p)++ = '[';
	for (i = 0; i < wBreakpointCount; ++i) {
		int n = snprintf(*p, end - *p, "%s{\"i\":%u,\"on\":%d,\"type\":%u,\"addr\":\"%05lX\"}",
		                 i ? "," : "", i, sBreakpoint[i].bEnable != FALSE,
		                 sBreakpoint[i].nType, (unsigned long) sBreakpoint[i].dwAddr);
		if (n > 0) *p += (n < end - *p) ? n : (end - *p) - 1;
	}
	*(*p)++ = ']';
}

EMSCRIPTEN_KEEPALIVE const char *emuDbgDescribe(void) {
	static char buf[512 + MAXBREAKPOINTS * 48];	// room for a full breakpoint table
	char *p = buf, *end = buf + sizeof buf - 1;
	int n = snprintf(p, end - p,
	                 "{\"state\":%d,\"stopped\":%d,\"pc\":\"%05lX\",\"d0\":\"%05lX\",\"d1\":\"%05lX\","
	                 "\"rstkp\":%lu,\"carry\":%d,\"shutdn\":%d,\"mode_dec\":%d,\"inte\":%d,\"intk\":%d,"
	                 "\"cycles_lo\":%lu,\"cycles_hi\":%lu,"
	                 #if EMUXX != 71						// no RPL on the HP-71B
	                 "\"rpl\":%d,"
	                 #endif
	                 "\"bps\":",
	                 nDbgState, nDbgStopped,
	                 (unsigned long) Chipset.pc, (unsigned long) Chipset.d0, (unsigned long) Chipset.d1,
	                 (unsigned long) Chipset.rstkp, Chipset.carry != FALSE, Chipset.Shutdn != FALSE,
	                 Chipset.mode_dec != FALSE, Chipset.inte != FALSE, Chipset.intk != FALSE,
	                 (unsigned long) Chipset.cycles, (unsigned long) Chipset.cycles_reserved
	                 #if EMUXX != 71
	                 , bDbgRPL != FALSE
	                 #endif
	                 );
	if (n > 0) p += (n < end - p) ? n : (end - p) - 1;
	bpAppend(&p, end);
	*p++ = '}';
	*p = 0;
	return buf;
}

// stop on the next RPL entry (the Windows debugger's RPL= checkbox);
// the HP-71B has no RPL, so its export is a no-op.
EMSCRIPTEN_KEEPALIVE int emuDbgRpl(int on) {
	#if EMUXX != 71
	int old = bDbgRPL != FALSE;
	if (on >= 0) bDbgRPL = on != 0;
	return old;
	#else
	(void) on;
	return 0;
	#endif
}

EMSCRIPTEN_KEEPALIVE int emuDbgBpAdd(int type, int addr) {
	UINT i;

	// like OnEnterBreakpoint's caller: same address and overlapping type
	// re-enables the existing entry instead of adding a duplicate
	for (i = 0; i < wBreakpointCount; ++i) {
		if (sBreakpoint[i].dwAddr == (DWORD) addr && (sBreakpoint[i].nType & type) != 0) {
			sBreakpoint[i].bEnable = TRUE;
			return (int) i;
		}
	}
	if (wBreakpointCount >= MAXBREAKPOINTS) return -1;
	sBreakpoint[wBreakpointCount].bEnable = TRUE;
	sBreakpoint[wBreakpointCount].nType = (UINT) type;
	sBreakpoint[wBreakpointCount].dwAddr = (DWORD) addr;
	return (int) wBreakpointCount++;
}

EMSCRIPTEN_KEEPALIVE int emuDbgBpSet(int index, int on) {
	if (index < 0 || (UINT) index >= wBreakpointCount) return 0;
	sBreakpoint[index].bEnable = on != 0;
	return 1;
}

EMSCRIPTEN_KEEPALIVE int emuDbgBpRemove(int index) {
	UINT i;

	if (index < 0 || (UINT) index >= wBreakpointCount) return 0;
	for (i = (UINT) index; i < wBreakpointCount - 1; ++i)
		sBreakpoint[i] = sBreakpoint[i + 1];
	--wBreakpointCount;
	return 1;
}

EMSCRIPTEN_KEEPALIVE void emuDbgBpClear(void) {
	wBreakpointCount = 0;
}

// ---- disassembly -----------------------------------------------------------

EMSCRIPTEN_KEEPALIVE const char *emuDbgDisasm(int from, int count, int mark) {
	static char buf[128 * 1024];
	TCHAR line[256];
	char *p = buf, *end = buf + sizeof buf - 1;
	enum MEM_MAPPING eMap = GetMemMapType();
	DWORD addr = (DWORD) from;

	if (count < 1) count = 1;
	if (count > 400) count = 400;
	SetMemMapType(MEM_MMU);					// disassemble in mapped mode
	while (count-- > 0) {
		DWORD next = disassemble(addr, line);
		int n = snprintf(p, end - p, "%05lX %c %s\n",
		                 (unsigned long) addr, addr == (DWORD) mark ? '>' : ' ', line);
		if (n < 0 || p + n >= end) break;
		p += n;
		addr = next;
	}
	SetMemMapType(eMap);					// switch back to old map mode
	*p = 0;
	return buf;
}

#endif

static DWORD dwDbgRefCycles;
// handle upper 32 bit of cpu cycle counter (debugger.c)
VOID UpdateDbgCycleCounter(VOID) {
	if (Chipset.cycles < dwDbgRefCycles) ++Chipset.cycles_reserved;
	dwDbgRefCycles = (DWORD) (Chipset.cycles & 0xFFFFFFFF);
	return;
}

#ifndef EMUWEB_LITE
// ---- memory ------------------------------------------------------------------

#if EMUXX == 48
static const char *const aMapNames[] = { "MMU", "NCE1", "NCE2", "CE1", "CE2", "NCE3" };
#elif EMUXX == 42
static const char *const aMapNames[] = { "MMU", "NCE1-M", "NCE2-M", "NCE3-M", "NCE1-S", "NCE2-S", "NCE3-S" };
#elif EMUXX == 28
static const char *const aMapNames[] = { "MMU", "ROM", "RAMM", "IOM", "RAMS", "IOS" };
#else
static const char *const aMapNames[] = { "MMU", "ROM" };
#endif

EMSCRIPTEN_KEEPALIVE const char *emuMemDescribe(void) {
	static char buf[1024];
	char *p = buf, *end = buf + sizeof buf - 1;
	UINT i, nMaps = (UINT) (sizeof aMapNames / sizeof aMapNames[0]);

	int n = snprintf(p, end - p, "{\"current\":%d,\"size\":%lu,\"maps\":[",
	                 (int) GetMemMapType(), (unsigned long) GetMemDataSize());
	if (n > 0) p += (n < end - p) ? n : (end - p) - 1;
	for (i = 0; i < nMaps; ++i) {
	#if EMUXX == 42 || EMUXX == 48
		int avail = GetMemAvail((enum MEM_MAPPING) i) ? 1 : 0;
	#else									// emu28/emu71 dismem has no probe
		int avail = 1;
	#endif
		n = snprintf(p, end - p, "%s{\"i\":%u,\"name\":\"%s\",\"avail\":%d}",
		             i ? "," : "", i, aMapNames[i], avail);
		if (n > 0) p += (n < end - p) ? n : (end - p) - 1;
	}
	n = snprintf(p, end - p, "]}");
	if (n > 0) p += (n < end - p) ? n : (end - p) - 1;
	*p = 0;
	return buf;
}

EMSCRIPTEN_KEEPALIVE int emuMemSetMap(int mode) {
	return SetMemMapType((enum MEM_MAPPING) mode) ? 1 : 0;
}

#endif

// n nibbles at addr through the current mapping (MMU resolves like the CPU).
EMSCRIPTEN_KEEPALIVE const char *emuMemRead(int addr, int n) {
	static char buf[1024 + 1];
	static BYTE nib[1024];

	if (n < 0) n = 0;
	if (n > 1024) n = 1024;
	GetMemPeek(nib, (DWORD) addr, (UINT) n);
	for (int i = 0; i < n; ++i) buf[i] = "0123456789ABCDEF"[nib[i] & 0xF];
	buf[n] = 0;
	return buf;
}

#ifndef EMUWEB_LITE
// Write hex nibbles through the MMU, as the CPU would (module views are
// read-only; the mapping is untouched).
EMSCRIPTEN_KEEPALIVE int emuMemWrite(int addr, const char *hex) {
	BYTE nib[1024];
	int n = 0;

	for (; hex[n] && n < 1024; ++n) {
		char c = hex[n];
		if (c >= '0' && c <= '9') nib[n] = (BYTE) (c - '0');
		else if (c >= 'A' && c <= 'F') nib[n] = (BYTE) (c - 'A' + 10);
		else if (c >= 'a' && c <= 'f') nib[n] = (BYTE) (c - 'a' + 10);
		else return -1;						// not a hex digit
	}
	if (n == 0) return -1;
	Nwrite(nib, (DWORD) addr, (UINT) n);
	return n;
}

#if EMUXX == 48
extern VOID PaintWebFaceAnnunciators(VOID);
#endif

// For the display checks: light every annunciator of the layout until the next
// repaint. Returns 1 when the layout places them relative to the LCD.
EMSCRIPTEN_KEEPALIVE int emuAnnunciatorForce(void) {
#if EMUXX == 42
	// A segment display draws its annunciators from display memory.
	if (nCurrentHardware == HDW_BERT) {
		__typeof__(Chipset.b) saved = Chipset.b;

		FillMemory(Chipset.b.DspRam, 0x34, 0xF);			// display registers 0x00-0x33
		Chipset.b.IORam[0x01] |= 0x08;					// display on
		UpdateMainDisplay();
		Chipset.b = saved;
		return 1;
	}
	if (nCurrentHardware != HDW_LEWIS) {
		BYTE saved[0x100];

		CopyMemory(saved, Chipset.IORam, sizeof(saved));
		FillMemory(Chipset.IORam, sizeof(saved), 0xF);
		UpdateMainDisplay();
		CopyMemory(Chipset.IORam, saved, sizeof(saved));
		return 1;
	}
#endif
	for (int i = 0; i < (int) ARRAYSIZEOF(pAnnunciator); ++i)
		if (pAnnunciator[i].nCx)
			DrawAnnunciatorFixed(i, TRUE, TRUE, 0);
	// Where the page paints them over the finished frame, paint them now.
#if EMUXX == 48
	if (FaceSkinActive()) {
#else
	if (WebFaceAnnunciators()) {
#endif
		EnterCriticalSection(&csGDILock);
		PaintWebFaceAnnunciators();
		LeaveCriticalSection(&csGDILock);
	}
	return 0;
}
#endif
