// The HP-IL drives (HDRIVE1 and HDRIVE2) on the page: where their images live
// and what the HP-IL tab does with them. The images are files of the
// in-memory file system, under /persist/hpil in IndexedDB; HPILDISK.C, LIF.C
// and IMGFILE.C are the code of the Windows program. The Windows program's
// Drives dialog is the page's HP-IL tab: Attach, Create, Detach, Read-only
// and the size of an image INITIALIZE makes.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
#include "core/pch.h"
#include "core/Emu71.h"
#include "core/hpildisk.h"
#include "core/hpil.h"
#include "emu-web-hpildisk.h"
#include <emscripten.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <errno.h>
#include "emscripten/coop.h"

#define IMAGE_DIR "/persist/hpil"

// The default images of a new Large Screen calculator: HDRIVE1.DAT and
// HDRIVE2.DAT in the folder of the page's storage, as the Windows program
// puts them in the data folder of the user
BOOL HpilDiskWebDataPath(LPCTSTR szName, TCHAR szPath[MAX_PATH])
{
	struct stat info;

	if (stat("/persist", &info) != 0 && mkdir("/persist", 0777) != 0 && errno != EEXIST) return FALSE;
	if (stat(IMAGE_DIR, &info) != 0 && mkdir(IMAGE_DIR, 0777) != 0 && errno != EEXIST) return FALSE;
	if (strlen(IMAGE_DIR) + 1 + strlen(szName) + 1 > MAX_PATH) return FALSE;
	sprintf(szPath, IMAGE_DIR "/%s", szName);
	return TRUE;
}

static const struct { DWORD sectors; const char *label; } sizes[] = {
	{ LIF_SECTORS_128K, "128 KB (HP 82161A Cassette)" },
	{ LIF_SECTORS_610K, "610 KB (HP 9114B Disc)" },
	{ LIF_SECTORS_640K, "640 KB (Emu71/DOS HDRIVE2)" },
	{ LIF_SECTORS_2M, "2 MB" },
	{ LIF_SECTORS_4M, "4 MB" },
	{ LIF_SECTORS_8M, "8 MB" },
	{ LIF_SECTORS_16M, "16 MB (Emu71/DOS HDRIVE1)" }
};

// The sizes of an image, as the Drives dialog lists them
EMSCRIPTEN_KEEPALIVE const char *emuDriveSizes(void)
{
	static char json[1024];
	int at = 0;
	unsigned i;

	at += snprintf(json + at, sizeof(json) - at, "[");
	for (i = 0; i < sizeof(sizes) / sizeof(sizes[0]); ++i)
		at += snprintf(json + at, sizeof(json) - at, "%s{\"sectors\":%lu,\"label\":\"%s\"}",
		               i ? "," : "", (unsigned long) sizes[i].sectors, sizes[i].label);
	snprintf(json + at, sizeof(json) - at, "]");
	return json;
}

static void JsonString(char *out, size_t size, const char *in)
{
	size_t at = 0;

	for (; *in && at + 7 < size; ++in)
	{
		if (*in == '"' || *in == '\\') out[at++] = '\\';
		if ((unsigned char) *in >= 32) out[at++] = *in;
	}
	out[at] = 0;
}

// The state of a drive for the tab, as JSON: whether it is on the loop, its
// image and what the volume on it holds (the status line of the Drives dialog)
static char json[1536];

// The text of the last status, for the call after: the call that may wait for a lock returns a number
EMSCRIPTEN_KEEPALIVE const char *emuDriveJson(void) { return json; }

EMSCRIPTEN_KEEPALIVE int emuDriveStatus(int drive)
{
	BOOL attached = FALSE, readOnly = FALSE;
	DWORD sectors = 0;
	TCHAR path[MAX_PATH];
	char esc[2 * MAX_PATH], label[32];
	LIFINFO info;

	path[0] = 0;
	memset(&info, 0, sizeof(info));
	if (drive < 0 || drive >= HPIL_DISK_DRIVES) { strcpy(json, "{}"); return 0; }
	HpilDiskGetStatus((UINT) drive, &attached, &readOnly, &sectors, path, ARRAYSIZEOF(path), &info);
	JsonString(esc, sizeof(esc), path);
	JsonString(label, sizeof(label), info.label);
	snprintf(json, sizeof(json),
	         "{\"attached\":%d,\"readOnly\":%d,\"sectors\":%lu,\"defaultSectors\":%lu,\"path\":\"%s\","
	         "\"medium\":%d,\"result\":%d,\"files\":%lu,\"free\":%lu,\"label\":\"%s\"}",
	         attached ? 1 : 0, readOnly ? 1 : 0, (unsigned long) sectors, (unsigned long) HpilDiskDefaultSize((UINT) drive),
	         esc, HpilDiskHasMedium((UINT) drive) ? 1 : 0, info.result, (unsigned long) info.files,
	         (unsigned long) info.free, label);
	return 1;
}

// The calculator must not use the drives while they change
static UINT Hold(void) { return bDocumentAvail ? SwitchToState(SM_INVALID) : SM_INVALID; }
static void Release(UINT state) { if (bDocumentAvail) SwitchToState(state); }

// A device joined or left the loop: the HP-IL module addresses the loop
// again before its next command, so CAT :HDRIVE1 finds the drive without a
// RESET HPIL. Emu71 for Android does the same (LoopChanged, android-loadprog.c)
void WebLoopChanged(void)
{
	UINT state;

	if (!bDocumentAvail) return;
	state = SwitchToState(SM_INVALID);
	HpilTopologyChanged();
	SwitchToState(state);
}

static char driveError[256];

// Attach an image file (a file of /persist/hpil or of the page's staging
// folder). The error text is empty when it worked
EMSCRIPTEN_KEEPALIVE const char *emuDriveError(void) { return driveError; }

// A disk image that is there but was not attached at the start, once. The core
// leaves such a drive empty without a word.
EMSCRIPTEN_KEEPALIVE const char *emuDriveNews(int drive)
{
	static const char *const keys[HPIL_DISK_DRIVES] = { "Drive1", "Drive2" };
	static TCHAR told[HPIL_DISK_DRIVES][MAX_PATH];
	static char news[2 * MAX_PATH];
	TCHAR path[MAX_PATH], full[MAX_PATH];
	struct stat info;
	BOOL attached = FALSE;
	const char *name;

	news[0] = 0;
	if (drive < 0 || drive >= HPIL_DISK_DRIVES) return news;
	HpilDiskGetStatus((UINT) drive, &attached, NULL, NULL, NULL, 0, NULL);
	ReadSettingsString("HPILDrives", keys[drive], "", path, ARRAYSIZEOF(path));
	if (attached || !path[0] || strcmp(path, told[drive]) == 0) return news;
	HpilDiskFullPath(path, full);
	if (stat(full, &info) != 0) return news;
	strcpy(told[drive], path);
	name = strrchr(path, '/');
	snprintf(news, sizeof(news), "Disk image %s could not be opened. The file is kept. Pending writes may have been applied.", name ? name + 1 : path);
	return news;
}

EMSCRIPTEN_KEEPALIVE int emuDriveAttach(int drive, const char *path, int readOnly, int defaultSectors)
{
	UINT state;
	BOOL ok;

	driveError[0] = 0;
	state = Hold();
	ok = HpilDiskAttach((UINT) drive, path, readOnly != 0, (DWORD) defaultSectors, driveError, sizeof(driveError));
	if (!ok && !driveError[0]) strcpy(driveError, "The image could not be attached.");
	if (ok && bDocumentAvail) HpilTopologyChanged();
	Release(state);
	return ok ? 1 : 0;
}

EMSCRIPTEN_KEEPALIVE int emuDriveCreate(int drive, const char *path, int sectors)
{
	UINT state;
	BOOL ok;

	driveError[0] = 0;
	state = Hold();
	ok = HpilDiskCreate((UINT) drive, path, (DWORD) sectors, drive == 0 ? "HDRIV1" : "HDRIV2", FALSE, driveError, sizeof(driveError));
	if (!ok && !driveError[0]) strcpy(driveError, "The image could not be created.");
	if (ok && bDocumentAvail) HpilTopologyChanged();
	Release(state);
	return ok ? 1 : 0;
}

EMSCRIPTEN_KEEPALIVE void emuDriveDetach(int drive)
{
	UINT state = Hold();

	HpilDiskDetach((UINT) drive);
	if (bDocumentAvail) HpilTopologyChanged();
	Release(state);
}

EMSCRIPTEN_KEEPALIVE void emuDriveSetSize(int drive, int sectors)
{
	HpilDiskSetDefaultSize((UINT) drive, (DWORD) sectors);
}

// Commit what the calculator wrote to the images, so the page can store them
EMSCRIPTEN_KEEPALIVE void emuDriveFlush(void)
{
	HpilDiskFlushAll();
}
