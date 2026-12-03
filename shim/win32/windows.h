#ifndef TRUNK_WINDOWS_H
#define TRUNK_WINDOWS_H

#include "../win32-layer.h"

typedef struct { LONG cx, cy; } SIZE;
typedef struct tagMINMAXINFO *LPMINMAXINFO;
#define FILE_ATTRIBUTE_DIRECTORY 0x10
#define FILE_APPEND_DATA 4
#define OPEN_ALWAYS 4
#define _tcsicmp strcasecmp
#define lstrlenA strlen
#define _tcsnicmp strncasecmp
#define DWLP_USER 8
#define CB_GETCOUNT 0x146
#define NOTSRCCOPY 0x330008
#define ERROR 0
#define FILE_SHARE_DELETE 4
#define CREATE_NEW 1
#define HighPart d.HiPart
typedef LARGE_INTEGER ULARGE_INTEGER;
#define CreateFileA CreateFile
#define lstrcpynA lstrcpyn
#define DeleteFileA DeleteFile
#define SetLastError(value) (errno = (value))
#include <errno.h>
BOOL IntersectRect(LPRECT out, const RECT *a, const RECT *b);
BOOL GetFileTime(HANDLE file, FILETIME *creation, FILETIME *access, FILETIME *writeTime);
LONG CompareFileTime(const FILETIME *a, const FILETIME *b);

DWORD GetFileAttributes(LPCTSTR path);

#endif //TRUNK_WINDOWS_H
