// Load Program on the page: LOADPROG.C is the code of the Windows program,
// compiled unchanged but for its dialogs. The page stages the files it was
// given (the file input, a drop on the calculator) in the in-memory file
// system and starts the load here. The load runs on a thread of its own, as
// the calculator's window thread does on Windows, so the page keeps its
// events: it shows the progress, takes Cancel, and answers the questions the
// load asks (the replace questions, which default to No) with emuLoadAnswer().
// What the load has to say is reported through emuLoadPoll().
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
#include "core/pch.h"
#include "core/Emu71.h"
#include "core/loadprog.h"
#include "core/hpildisk.h"
#include "emu-web-hpildisk.h"
#include "emu-web-loadprog.h"
#include "../../shim/emscripten/run-state.h"
#include <emscripten.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include "emscripten/coop.h"

extern VOID LoadProgramCancel(VOID);

enum { LOAD_IDLE, LOAD_RUNNING, LOAD_ASKING, LOAD_DONE };

// The page owns the thread handle. The worker and the page share the
// progress fields, but never hold this lock across an event wait or join.
static pthread_mutex_t progressLock = PTHREAD_MUTEX_INITIALIZER;
static struct
{
	int phase;
	char name[128];
	unsigned line, lines;
	char question[1024];
	char report[8192];
	unsigned taken;
	int fault, answer;
	unsigned serial;						// counts the questions: the page answers the one it saw
	HANDLE answered;
	HANDLE thread;
	LPTSTR *paths;
	UINT nPaths;
} load;

void LoadHostBegin(const char *name, unsigned lines)
{
	pthread_mutex_lock(&progressLock);
	snprintf(load.name, sizeof(load.name), "%s", name);
	load.lines = lines;
	load.line = 0;
	pthread_mutex_unlock(&progressLock);
}

void LoadHostStep(unsigned line)
{
	pthread_mutex_lock(&progressLock);
	load.line = line;
	pthread_mutex_unlock(&progressLock);
}

void LoadHostEnd(void) { LoadHostStep(load.lines); }

void LoadHostReport(const char *report, unsigned taken, int fault)
{
	pthread_mutex_lock(&progressLock);
	snprintf(load.report, sizeof(load.report), "%s", report);
	load.taken = taken;
	load.fault = fault;
	pthread_mutex_unlock(&progressLock);
}

// A question before anything is changed: No unless the user says Yes
int LoadHostAsk(const char *question)
{
	int answer;

	ResetEvent(load.answered);
	pthread_mutex_lock(&progressLock);
	snprintf(load.question, sizeof(load.question), "%s", question);
	load.answer = 0;
	++load.serial;
	load.phase = LOAD_ASKING;
	pthread_mutex_unlock(&progressLock);
	WaitForSingleObject(load.answered, INFINITE);
	pthread_mutex_lock(&progressLock);
	load.phase = LOAD_RUNNING;
	answer = load.answer;
	pthread_mutex_unlock(&progressLock);
	return answer;
}

// Which image each drive holds: a LIF disk that Load program puts into a
// drive joins the loop, which the HP-IL module must address again
static void DriveImages(char paths[HPIL_DISK_DRIVES][MAX_PATH])
{
	UINT i;

	memset(paths, 0, sizeof(char[HPIL_DISK_DRIVES][MAX_PATH]));
	for (i = 0; i < HPIL_DISK_DRIVES; ++i)
	{
		BOOL attached = FALSE;

		if (!HpilDiskGetStatus(i, &attached, NULL, NULL, paths[i], MAX_PATH, NULL) || !attached) paths[i][0] = 0;
	}
}

static void FreePaths(void)
{
	for (UINT i = 0; i < load.nPaths; ++i) free(load.paths[i]);
	free(load.paths);
	load.paths = NULL;
	load.nPaths = 0;
}

static DWORD WINAPI LoadThread(LPVOID unused)
{
	char before[HPIL_DISK_DRIVES][MAX_PATH], after[HPIL_DISK_DRIVES][MAX_PATH];

	(void) unused;
	DriveImages(before);
	LoadProgramFiles((const LPCTSTR *) load.paths, load.nPaths);
	DriveImages(after);
	if (memcmp(before, after, sizeof(before)) != 0) WebLoopChanged();
	FreePaths();
	pthread_mutex_lock(&progressLock);
	load.phase = LOAD_DONE;
	pthread_mutex_unlock(&progressLock);
	return 0;
}

// LOAD_DONE publishes the report. ThreadStart still needs its handle until
// it returns, and joining also releases the stack in the cooperative build.
static BOOL FinishLoad(void)
{
	BOOL done;

	if (load.thread == NULL) return TRUE;
	pthread_mutex_lock(&progressLock);
	done = load.phase == LOAD_DONE;
	pthread_mutex_unlock(&progressLock);
	if (!done) return FALSE;
	WaitForSingleObject(load.thread, INFINITE);
	CloseHandle(load.thread);
	load.thread = NULL;
	load.phase = LOAD_IDLE;
	return TRUE;
}

// The files, one path to a line. 1 when the load began, 0 when one is going on
EMSCRIPTEN_KEEPALIVE int emuLoadStart(const char *paths)
{
	const char *at, *next;
	UINT n = 1;
	DWORD id;

	if (paths == NULL || !paths[0] || HeldByDebugger() || !FinishLoad()) return 0;
	if (load.answered == NULL) load.answered = CreateEvent(NULL, TRUE, FALSE, NULL);
	if (load.answered == NULL) return 0;
	for (at = paths; *at; ++at) if (*at == '\n') ++n;
	load.paths = (LPTSTR *) calloc(n, sizeof(LPTSTR));
	if (load.paths == NULL) return 0;
	for (at = paths; *at; at = next)
	{
		next = at + strcspn(at, "\n");
		if (next != at)
		{
			load.paths[load.nPaths] = strndup(at, next - at);
			if (load.paths[load.nPaths] == NULL) { FreePaths(); return 0; }
			++load.nPaths;
		}
		if (*next) ++next;
	}
	if (load.nPaths == 0) { FreePaths(); return 0; }
	load.name[0] = load.question[0] = load.report[0] = 0;
	load.line = load.lines = load.taken = 0;
	load.fault = 0;
	load.phase = LOAD_RUNNING;
	load.thread = CreateThread(NULL, 0, (LPTHREAD_START_ROUTINE) LoadThread, NULL, 0, &id);
	if (load.thread == NULL) { FreePaths(); load.phase = LOAD_IDLE; return 0; }
	return 1;
}

EMSCRIPTEN_KEEPALIVE void emuLoadAnswer(int yes)
{
	BOOL asking;

	pthread_mutex_lock(&progressLock);
	asking = load.phase == LOAD_ASKING;
	if (asking) load.answer = yes != 0;
	pthread_mutex_unlock(&progressLock);
	if (asking) SetEvent(load.answered);
}

// Cancel in the progress dialog: the line on its way still goes in
EMSCRIPTEN_KEEPALIVE void emuLoadCancel(void)
{
	LoadProgramCancel();
}

static void Escape(char *out, size_t size, const char *in)
{
	size_t at = 0;

	for (; *in && at + 8 < size; ++in)
	{
		unsigned char c = (unsigned char) *in;

		if (c == '"' || c == '\\') { out[at++] = '\\'; out[at++] = (char) c; }
		else if (c == '\n') { out[at++] = '\\'; out[at++] = 'n'; }
		else if (c >= 32 && c < 127) out[at++] = (char) c;
		else at += (size_t) snprintf(out + at, size - at, "\\u%04x", c);	// the HP-71B's characters beyond ASCII
	}
	out[at] = 0;
}

EMSCRIPTEN_KEEPALIVE const char *emuLoadPoll(void)
{
	static char json[24000];
	static const char *phases[] = { "idle", "running", "asking", "done" };
	char name[512], question[4096], report[24000 - 1024];
	int phase;

	pthread_mutex_lock(&progressLock);
	phase = load.phase;

	Escape(name, sizeof(name), load.name);
	Escape(question, sizeof(question), load.question);
	Escape(report, sizeof(report), phase == LOAD_DONE ? load.report : "");
	snprintf(json, sizeof(json),
	         "{\"phase\":\"%s\",\"name\":\"%s\",\"line\":%u,\"lines\":%u,\"question\":\"%s\",\"serial\":%u,"
	         "\"report\":\"%s\",\"taken\":%u,\"fault\":%d}",
	         phases[phase], name, load.line, load.lines, question, load.serial, report, load.taken, load.fault);
	pthread_mutex_unlock(&progressLock);
	return json;
}

// The page has the report: the next load may begin
EMSCRIPTEN_KEEPALIVE void emuLoadDone(void)
{
	(void) FinishLoad();
}
