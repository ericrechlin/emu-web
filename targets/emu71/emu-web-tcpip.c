/*
 *   emu-web-tcpip.c — WebAssembly replacement for core/tcpip.c (Emu71)
 *
 *   Emu71's virtual HP-IL loop is carried over raw TCP sockets. A browser
 *   page has no listening or raw TCP sockets, so this target provides the
 *   same interface (core/tcpip.h) with no transport: the loop is always
 *   open, exactly as the core behaves when its TCP/IP peer is unreachable
 *   (HpilController returns the unmodified frame with bLoopClosed FALSE).
 *   This is the same treatment the other targets give serial hardware.
 *   No HP-IL device exchange is claimed for the web build.
 *
 *   TcpInit is upstream's code unchanged. Copyright (C) 2010 Christoph
 *   Giesselink (Emu71, GPL-2.0-or-later); see COPYING.GPL-2-PLUS.TXT.
 */
#include "pch.h"
#include "Emu71.h"
#include "hpil.h"
#include "hpildisk.h"
#include "hpilvid.h"

VOID TcpInit(PTCPIP p)
{
	p->bLoopClosed = FALSE;					// interface loop isn't closed
	p->bOriginClient = FALSE;				// frame initiated by server

	p->bRealDevices = FALSE;				// no real IL hardware connected over Pilbox
	p->dwLoopTimeout = 500;					// standard timeout for virtual devices in ms

	p->dwConnectTimeout = 0xFFFFFFFF;		// blocked IO standard connect

	p->hWorkerThread = NULL;

	p->nNumSocks = 0;
	p->cfd = INVALID_SOCKET;

	p->sClient = SOCKET_ERROR;				// client socket
	return;
}

// No receive server is made: the loop is inside the program (see
// HpilController), so there is no port to hold and nothing to report.
BOOL TcpCreateSvr(PTCPIP p)
{
	p->hSvrEvent = NULL;
	p->hSvrAckEvent = NULL;
	p->bRunning = FALSE;
	return FALSE;
}

VOID TcpCloseSvr(PTCPIP p)
{
	p->hWorkerThread = NULL;
	return;
}

// Send IL frame as controller. A browser has no sockets, so the loop is the
// devices inside the program: the display of the Large Screen, the two
// drives and DOSLINK, in the order and with the rules of TCPIP.C for the
// internal devices (the position of a device is sampled once per frame; with
// no TCP/IP peer the local devices close the loop themselves).
typedef struct
{
	WORD (*frame)(WORD);
	int (*position)(void);
} InternalHpilDevice;

extern WORD HpilDoslinkFrame(WORD);
extern int HpilDoslinkOn(void);

static int Hdrive1Position(void) { return HpilDiskEnabled(0) ? HPIL_VIDEO_LAST : HPIL_VIDEO_OFF; }
static int Hdrive2Position(void) { return HpilDiskEnabled(1) ? HPIL_VIDEO_LAST : HPIL_VIDEO_OFF; }
static int DoslinkPosition(void) { return HpilDoslinkOn() ? HPIL_VIDEO_LAST : HPIL_VIDEO_OFF; }

static const InternalHpilDevice internalDevices[] = {
	{ HpilVideoFrame, HpilVideoGetOrder },
	{ HpilDiskFrame1, Hdrive1Position },
	{ HpilDiskFrame2, Hdrive2Position },
	{ HpilDoslinkFrame, DoslinkPosition },
};

WORD HpilController(PTCPIP p, WORD wFrame)
{
	int position[ARRAYSIZEOF(internalDevices)];
	BOOL local = FALSE;
	UINT i;

	for (i = 0; i < ARRAYSIZEOF(internalDevices); ++i)
	{
		position[i] = internalDevices[i].position();
		local |= position[i] != HPIL_VIDEO_OFF;
		if (position[i] == HPIL_VIDEO_FIRST) wFrame = internalDevices[i].frame(wFrame);
	}
	p->bOriginClient = FALSE;				// frame initiated by server
	p->bLoopClosed = local;					// the local devices can close the loop themselves
	if (p->bLoopClosed)
		for (i = 0; i < ARRAYSIZEOF(internalDevices); ++i)
			if (position[i] == HPIL_VIDEO_LAST) wFrame = internalDevices[i].frame(wFrame);
	return wFrame;
}

// Receive IL frame as device: no frame can arrive without a transport.
VOID HpilDevice(PTCPIP p, WORD wFrame)
{
	p->bLoopClosed = FALSE;
	(void) wFrame;
	return;
}

// The client connection of the controller: with no transport the peer is
// never reached, so the TCP/IP segment does not hold the address.
BOOL TcpConnectClient(PTCPIP p)
{
	(void) p;
	return FALSE;
}
