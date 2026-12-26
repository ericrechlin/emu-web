// The file system of the page for IMGFILE.C: the image of a HP-IL drive and
// its journal are files of the in-memory file system, under /persist/hpil in
// IndexedDB (the page runs FS.syncfs). It stands where IMGFILEW.C stands on
// Windows and has the same meaning for every call.
// SPDX-License-Identifier: GPL-2.0-or-later
#include "core/pch.h"
#include "core/imgfile.h"
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <errno.h>

static int Denied(int error)
{
	return error == ENOENT || error == ENOTDIR ? IMGFILE_ENOENT : IMGFILE_EDENIED;
}

static int WebOpen(void *os, const void *path, int mode, uint64_t *size, void **file)
{
	struct stat info;
	int fd;

	(void) os;
	fd = open((const char *) path, mode == IMGFILE_RO ? O_RDONLY : mode == IMGFILE_CREATE ? (O_RDWR | O_CREAT) : O_RDWR, 0666);
	if (fd < 0) return Denied(errno);
	if (fstat(fd, &info))
	{
		close(fd);
		return IMGFILE_EIO;
	}
	*size = (uint64_t) info.st_size;
	*file = (void *) (intptr_t) (fd + 1);		// 0 is no handle
	return IMGFILE_OK;
}

#define FD(file) ((int) (intptr_t) (file) - 1)

static int WebRead(void *file, uint64_t pos, void *buf, uint32_t len)
{
	while (len > 0)
	{
		ssize_t done = pread(FD(file), buf, len, (off_t) pos);

		if (done <= 0) return IMGFILE_EIO;
		buf = (uint8_t *) buf + done;
		pos += (uint64_t) done;
		len -= (uint32_t) done;
	}
	return IMGFILE_OK;
}

static int WebWrite(void *file, uint64_t pos, const void *buf, uint32_t len)
{
	while (len > 0)
	{
		ssize_t done = pwrite(FD(file), buf, len, (off_t) pos);

		if (done <= 0) return IMGFILE_EIO;
		buf = (const uint8_t *) buf + done;
		pos += (uint64_t) done;
		len -= (uint32_t) done;
	}
	return IMGFILE_OK;
}

static int WebFlush(void *file)
{
	// pwrite() has already updated the memory filesystem; persistDrives stores
	// it in IndexedDB. Not fsync(): it answers only when the page is idle, and
	// the page may be waiting for this drive, which is held during the call.
	struct stat info;
	return fstat(FD(file), &info) == 0 ? IMGFILE_OK : IMGFILE_EIO;
}

static int WebResize(void *file, uint64_t size) { return ftruncate(FD(file), (off_t) size) == 0 ? IMGFILE_OK : IMGFILE_EIO; }
static void WebClose(void *file) { close(FD(file)); }

static int WebErase(void *os, const void *path)
{
	(void) os;
	return unlink((const char *) path) == 0 || errno == ENOENT ? IMGFILE_OK : IMGFILE_EIO;
}

// The journal of another image gets a name of its own, never that of a file that
// exists. Both names are in one folder, so the next FS.syncfs stores the image
// and the renamed journal in one transaction.
static int WebKeep(void *os, const void *path, unsigned number)
{
	size_t size = strlen((const char *) path) + 16;
	char *to = malloc(size);
	int rc;

	(void) os;
	if (!to) return IMGFILE_ENOMEM;
	if (number > 1) snprintf(to, size, "%s.old%u", (const char *) path, number);
	else snprintf(to, size, "%s.old", (const char *) path);
	if (access(to, F_OK) == 0) rc = IMGFILE_EEXIST;
	else rc = errno == ENOENT && rename((const char *) path, to) == 0 ? IMGFILE_OK : IMGFILE_EIO;
	free(to);
	return rc;
}

static void *WebDupPath(const void *path) { return strdup((const char *) path); }
static void WebFreePath(void *path) { free(path); }

// The name is the Windows one: hpildisk.c names it
const IMGFILE_OPS ImgFileWin32 = { NULL, WebOpen, WebRead, WebWrite, WebFlush, WebResize, WebClose, WebErase, WebDupPath, WebFreePath, WebKeep };
