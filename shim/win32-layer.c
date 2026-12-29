// This program is free software; you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation; either version 2 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License along
// with this program; if not, write to the Free Software Foundation, Inc.,
// 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.

#include "core/pch.h"
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <limits.h>
#include <sys/mman.h>
#include <pthread.h>
#include <semaphore.h>
#ifndef __EMSCRIPTEN__
 #include <android/bitmap.h>
#endif
#include <sys/socket.h>
#include "core/resource.h"
#include "win32-layer.h"
#include "emu.h"
#include "core/lodepng.h"


extern JavaVM *java_machine;
extern jobject bitmapMainScreen;
extern AndroidBitmapInfo androidBitmapInfo;
//extern RECT mainViewRectangleToUpdate;

extern HANDLE hWnd;
extern LPTSTR szTitle;
LPTSTR szCurrentAssetDirectory = NULL;
LPTSTR szCurrentContentDirectory = NULL;
AAssetManager *assetManager;
const TCHAR *assetsPrefix = _T("assets/");
size_t assetsPrefixLength;
const TCHAR *contentScheme = _T("content://");
size_t contentSchemeLength;
const TCHAR *documentScheme = _T("document:");
size_t documentSchemeLength;
const TCHAR *comPrefix = _T("\\\\.\\");
size_t comPrefixLength;
TCHAR szFilePathTmp[MAX_PATH];


DWORD GetLastError(VOID) {
	//TODO
	return errno;
}


static void initTimer();

#define MAX_FILE_MAPPING_HANDLE 10
static HANDLE fileMappingHandles[MAX_FILE_MAPPING_HANDLE];

HBITMAP rootBITMAP;

void win32Init() {
	initTimer();
	for (int i = 0; i < MAX_FILE_MAPPING_HANDLE; ++i) {
		fileMappingHandles[i] = NULL;
	}

	assetsPrefixLength = _tcslen(assetsPrefix);
	contentSchemeLength = _tcslen(contentScheme);
	documentSchemeLength = _tcslen(documentScheme);
	comPrefixLength = _tcslen(comPrefix);

	rootBITMAP = CreateCompatibleBitmap(NULL, 0, 0);
}

int abs(int i) {
	return i < 0 ? -i : i;
}


VOID OutputDebugString(LPCSTR lpOutputString) {
	LOGD("%s", lpOutputString);
}

DWORD GetCurrentDirectory(DWORD nBufferLength, LPTSTR lpBuffer) {
	if (getcwd(lpBuffer, nBufferLength)) {
		return nBufferLength;
	}
	return 0;
}

BOOL SetCurrentDirectory(LPCTSTR path) {
	// Set the current directory for the next calls to CreateFile() API with a relative path.

	szCurrentContentDirectory = NULL;
	szCurrentAssetDirectory = NULL;

	if (path == NULL)
		return FALSE;

	if (_tcsncmp(path, contentScheme, contentSchemeLength) == 0) {
		// Set the current directory with an URL with the scheme "content://".
		szCurrentContentDirectory = (LPTSTR) path;
		return TRUE;
	} else if (_tcsncmp(path, assetsPrefix, assetsPrefixLength) == 0) {
		// Set the current directory with a path to target the Android asset folders (embedded in the app).
		szCurrentAssetDirectory = (LPTSTR) (path + assetsPrefixLength * sizeof(TCHAR));
		return TRUE;
	} else
		// Set the current directory using the file system "chdir" API. Deprecated, not supported by Android >= 10.
		return (BOOL) chdir(path);
}

extern BOOL settingsPort2en;
extern BOOL settingsPort2wr;

#define MAX_CREATED_COMM 30
static HANDLE comms[MAX_CREATED_COMM];
static pthread_mutex_t commsLock;


HANDLE CreateFile(LPCTSTR lpFileName, DWORD dwDesiredAccess, DWORD dwShareMode,
                  LPVOID lpSecurityAttributes, DWORD dwCreationDisposition,
                  DWORD dwFlagsAndAttributes, LPVOID hTemplateFile) {
	FILE_LOGD("CreateFile(lpFileName: \"%s\", dwDesiredAccess: 0x%08x)", lpFileName, dwShareMode);

	BOOL foundCOMPrefix = _tcsncmp(lpFileName, comPrefix, comPrefixLength) == 0;
	if (foundCOMPrefix) {

		int serialPortId = openSerialPort(lpFileName);
		if (serialPortId > 0) {
			// We try to open a COM/Serial port
			HANDLE handle = malloc(sizeof(struct _HANDLE));
			memset(handle, 0, sizeof(struct _HANDLE));
			handle->handleType = HANDLE_TYPE_COM;
			handle->commEvent = CreateEvent(NULL, FALSE, FALSE, NULL);
			handle->commId = serialPortId;

			pthread_mutex_lock(&commsLock);
			handle->commIndex = -1;
			for (int i = 0; i < MAX_CREATED_COMM; i++) {
				if (comms[i] == NULL) {
					handle->commIndex = i;
					comms[handle->commIndex] = handle;
					break;
				}
			}
			pthread_mutex_unlock(&commsLock);

			SERIAL_LOGD("CreateFile(lpFileName: \"%s\", ...) commId: %d, commIndex: %d", lpFileName,
			            handle->commId, handle->commIndex);

			return handle;
		} else
			return (HANDLE) INVALID_HANDLE_VALUE;
	}

	BOOL forceNormalFile = FALSE;
	securityExceptionOccured = FALSE;
#if EMUXX == 48
	if (_tcscmp(lpFileName, szPort2Filename) == 0) {
		// Special case for Port2 filename
		forceNormalFile = TRUE;
		if (!settingsPort2wr && (dwDesiredAccess & GENERIC_WRITE))
			return (HANDLE) INVALID_HANDLE_VALUE;
	}
#endif

	BOOL foundDocumentScheme = _tcsncmp(lpFileName, documentScheme, documentSchemeLength) == 0;
	BOOL urlContentSchemeFound = _tcsncmp(lpFileName, contentScheme, contentSchemeLength) == 0;

	if (chooseCurrentKmlMode == ChooseKmlMode_FILE_OPEN ||
	    chooseCurrentKmlMode == ChooseKmlMode_FILE_OPEN_WITH_FOLDER ||
	    chooseCurrentKmlMode == ChooseKmlMode_FILE_NEW) {
		// A E48 state file can contain a path to the KML script.
		if (foundDocumentScheme) {
			// Keep for compatibility:
			// When the state file is created or saved with this Android version,
			// an URL like: document:content://<KMLFolderURL>|content://<KMLFileURL>
			// is created and saved in the state file.
			// Here we want to open a file (lpFileName) which contains the prefix "document:"
			// So, we are loading a KML script.
			// We extract the KML File URL with "content://" scheme (in the variable "filename"),
			// and we extract the folder URL with "content://" scheme (in the variable "szEmuDirectory"/"szRomDirectory" and "szCurrentContentDirectory")
			// which should contain the script and its dependencies like the includes, the images and the ROMs.
			_tcscpy(szFilePathTmp, lpFileName + _tcslen(documentScheme) * sizeof(TCHAR));
			TCHAR *filename = _tcschr(szFilePathTmp, _T('|'));
			if (filename)
				*filename = _T('\0');
			if (szFilePathTmp[0]) {
				// If szFilePathTmp is empty, this mean that the variable "szEmuDirectory", "szRomDirectory"
				// and "szCurrentContentDirectory" are set before that method, using the JSON settings embedded in the state file.
				_tcscpy(szEmuDirectory, szFilePathTmp);
#if EMUXX == 48
				_tcscpy(szRomDirectory, szFilePathTmp);
#endif
				SetCurrentDirectory(szFilePathTmp);
			}
		}
	}

	if (!forceNormalFile
	    && lpFileName[0] != '/' && (szCurrentAssetDirectory || _tcsncmp(lpFileName, assetsPrefix, assetsPrefixLength) == 0)
	    && !foundDocumentScheme
	    && !urlContentSchemeFound) {
		// Loading a file from the Android asset folders (embedded in the app)
		TCHAR szFileName[MAX_PATH];
		AAsset *asset = NULL;
		szFileName[0] = _T('\0');
		if (szCurrentAssetDirectory) {
			_tcscpy(szFileName, szCurrentAssetDirectory);
			_tcscat(szFileName, lpFileName);
			asset = AAssetManager_open(assetManager, szFileName, AASSET_MODE_STREAMING);
		} else {
			asset = AAssetManager_open(assetManager,
			                           lpFileName + assetsPrefixLength * sizeof(TCHAR),
			                           AASSET_MODE_STREAMING);
		}
		if (asset) {
			HANDLE handle = malloc(sizeof(struct _HANDLE));
			memset(handle, 0, sizeof(struct _HANDLE));
			handle->handleType = HANDLE_TYPE_FILE_ASSET;
			handle->fileAsset = asset;
			return handle;
		}
	} else {
		// Loading a "normal" file
		// * either a file with the scheme "content://"
		// * or a file with a simple name but within the current folder (szCurrentContentDirectory)
		// * or a file with the scheme "file://". Deprecated not supported by Android >= 10.
		BOOL useOpenFileFromContentResolver = FALSE;
		int flags = O_RDWR;
		int fd = -1;
		struct flock lock;
		mode_t perm = S_IRUSR | S_IWUSR;

		if (GENERIC_READ == dwDesiredAccess)
			flags = O_RDONLY;
		else {
			if (GENERIC_WRITE == dwDesiredAccess)
				flags = O_WRONLY;
			else if (0 != ((GENERIC_READ | GENERIC_WRITE) & dwDesiredAccess))
				flags = O_RDWR;

			if (dwCreationDisposition == CREATE_NEW) flags |= O_CREAT | O_EXCL;
			// OPEN_ALWAYS: the core's Save As opens its target this way, and the file may not exist yet.
			if (CREATE_ALWAYS == dwCreationDisposition || OPEN_ALWAYS == dwCreationDisposition)
				flags |= O_CREAT;
		}

		if (foundDocumentScheme) {
			TCHAR *filename = _tcsrchr(lpFileName, _T('|'));
			if (filename)
				lpFileName = filename + 1;
		}

		if (urlContentSchemeFound) {
			// Case of an absolute file with the scheme "content://".
			fd = openFileFromContentResolver(lpFileName, dwDesiredAccess);
			useOpenFileFromContentResolver = TRUE;
			if (fd == -2) {
				FILE_LOGD("CreateFile() openFileFromContentResolver() %d", errno);
				securityExceptionOccured = TRUE;
			}
		} else if (szCurrentContentDirectory) {
			// Case of a relative file to a folder with the scheme "content://".
			fd = openFileInFolderFromContentResolver(lpFileName, szCurrentContentDirectory,
			                                         dwDesiredAccess);
			useOpenFileFromContentResolver = TRUE;
			if (fd == -1) {
				FILE_LOGD("CreateFile() openFileFromContentResolver() %d", errno);
			}
		} else {
			// Case of an absolute file with the scheme "file://". Deprecated not supported by Android >= 10.
			TCHAR *urlFileSchemeFound = _tcsstr(lpFileName, _T("file://"));
			if (urlFileSchemeFound)
				lpFileName = urlFileSchemeFound + 7;
			fd = open(lpFileName, flags, perm);
			if (fd == -1) {
				FILE_LOGD("CreateFile() open() %d", errno);
			}
		}
		if (fd >= 0) {
			HANDLE handle = malloc(sizeof(struct _HANDLE));
			memset(handle, 0, sizeof(struct _HANDLE));
			handle->handleType = HANDLE_TYPE_FILE;
			handle->fileDescriptor = fd;
			handle->fileOpenFileFromContentResolver = useOpenFileFromContentResolver;
			return handle;
		}
	}
	FILE_LOGD("CreateFile() INVALID_HANDLE_VALUE");
	return (HANDLE) INVALID_HANDLE_VALUE;
}

char *dumpToHexAscii(char *buffer, int inputSize, int charWidth) {
	int numLines = 1 + inputSize / charWidth;
	char *hexAsciiDump = malloc(4 * inputSize + 3 * numLines + 10);
	unsigned char *pBuff = (unsigned char *) buffer;
	char *pDump = hexAsciiDump;
	for (int l = 0, n = 0; l < numLines; ++l) {
		*pDump++ = (char) '\t';
		for (int c = 0; c < charWidth && n + c < inputSize; ++c) {
			sprintf((char *const) pDump, "%02X ", pBuff[c]);
			pDump += 3;
		}
		for (int c = 0; c < charWidth && n + c < inputSize; ++c)
			*pDump++ = isprint(pBuff[c]) ? ((char *) pBuff)[c] : '.';
		*pDump++ = '\n';
		pBuff += charWidth;
		n += charWidth;
	}
	*pDump++ = '\0';
	return hexAsciiDump;
}

BOOL
ReadFile(HANDLE hFile, LPVOID lpBuffer, DWORD nNumberOfBytesToRead, LPDWORD lpNumberOfBytesRead,
         LPOVERLAPPED lpOverlapped) {
	FILE_LOGD("ReadFile(hFile: %p, lpBuffer: 0x%08x, nNumberOfBytesToRead: %d)", hFile, lpBuffer,
	          nNumberOfBytesToRead);
	DWORD readByteCount = 0;
	if (hFile->handleType == HANDLE_TYPE_FILE) {
		readByteCount = (DWORD) read(hFile->fileDescriptor, lpBuffer, nNumberOfBytesToRead);
	} else if (hFile->handleType == HANDLE_TYPE_FILE_ASSET) {
		readByteCount = (DWORD) AAsset_read(hFile->fileAsset, lpBuffer, nNumberOfBytesToRead);
	} else if (hFile->handleType == HANDLE_TYPE_COM) {
		readByteCount = (DWORD) readSerialPort(hFile->commId, lpBuffer, nNumberOfBytesToRead);
#if defined DEBUG_ANDROID_SERIAL
		char * hexAsciiDump = dumpToHexAscii(lpBuffer, readByteCount, 8);
		SERIAL_LOGD("ReadFile(hFile: %p, lpBuffer: 0x%08x, nNumberOfBytesToRead: %d) -> %d bytes\n%s", hFile, lpBuffer, nNumberOfBytesToRead, readByteCount, hexAsciiDump);
		free(hexAsciiDump);
#endif
	}
	if (lpNumberOfBytesRead)
		*lpNumberOfBytesRead = readByteCount;
	return readByteCount >= 0;
}

BOOL WriteFile(HANDLE hFile, LPCVOID lpBuffer, DWORD nNumberOfBytesToWrite,
               LPDWORD lpNumberOfBytesWritten, LPOVERLAPPED lpOverlapped) {
	FILE_LOGD("WriteFile(hFile: %p, lpBuffer: 0x%08x, nNumberOfBytesToWrite: %d)", hFile, lpBuffer,
	          nNumberOfBytesToWrite);
	if (hFile->handleType == HANDLE_TYPE_FILE) {
		ssize_t writenByteCount = write(hFile->fileDescriptor, lpBuffer, nNumberOfBytesToWrite);
		if (lpNumberOfBytesWritten)
			*lpNumberOfBytesWritten = (DWORD) writenByteCount;
		return writenByteCount >= 0;
	} else if (hFile->handleType == HANDLE_TYPE_COM) {
		ssize_t writenByteCount = writeSerialPort(hFile->commId, lpBuffer, nNumberOfBytesToWrite);
#if defined DEBUG_ANDROID_SERIAL
		char * hexAsciiDump = dumpToHexAscii(lpBuffer, writenByteCount, 8);
		SERIAL_LOGD("WriteFile(hFile: %p, lpBuffer: 0x%08x, nNumberOfBytesToWrite: %d) -> %d bytes\n%s", hFile, lpBuffer, nNumberOfBytesToWrite, writenByteCount, hexAsciiDump);
		free(hexAsciiDump);
#endif
		if (serialPortSlowDown)
			Sleep(4); // Seems to be needed else kermit/XSend packets do not fully reach the genuine calculator.
		if (lpNumberOfBytesWritten)
			*lpNumberOfBytesWritten = (DWORD) writenByteCount;
		return writenByteCount >= 0;
	}
	return FALSE;
}

DWORD
SetFilePointer(HANDLE hFile, LONG lDistanceToMove, PLONG lpDistanceToMoveHigh, DWORD dwMoveMethod) {
	FILE_LOGD("SetFilePointer(hFile: %p, lDistanceToMove: %d, dwMoveMethod: %d)", hFile,
	          lDistanceToMove, dwMoveMethod);
	int moveMode = FILE_BEGIN;
	if (dwMoveMethod == FILE_BEGIN)
		moveMode = SEEK_SET;
	else if (dwMoveMethod == FILE_CURRENT)
		moveMode = SEEK_CUR;
	else if (dwMoveMethod == FILE_END)
		moveMode = SEEK_END;
	int seekResult = -1;
	if (hFile->handleType == HANDLE_TYPE_FILE) {
		seekResult = (int) lseek(hFile->fileDescriptor, lDistanceToMove, moveMode);
	} else if (hFile->handleType == HANDLE_TYPE_FILE_ASSET) {
		seekResult = (int) AAsset_seek64(hFile->fileAsset, lDistanceToMove, moveMode);
	}
	return seekResult < 0 ? INVALID_SET_FILE_POINTER : seekResult;
}

BOOL SetEndOfFile(HANDLE hFile) {
	FILE_LOGD("SetEndOfFile(hFile: %p)", hFile);
	if (hFile->handleType == HANDLE_TYPE_FILE_ASSET)
		return FALSE;
	off_t currentPosition = lseek(hFile->fileDescriptor, 0, SEEK_CUR);
	int truncateResult = ftruncate(hFile->fileDescriptor, currentPosition);
	return truncateResult == 0;
}

DWORD GetFileSize(HANDLE hFile, LPDWORD lpFileSizeHigh) {
	FILE_LOGD("GetFileSize(hFile: %p)", hFile);
	if (lpFileSizeHigh)
		*lpFileSizeHigh = 0;
	if (hFile->handleType == HANDLE_TYPE_FILE) {
		off_t currentPosition = lseek(hFile->fileDescriptor, 0, SEEK_CUR);
		off_t fileLength = lseek(hFile->fileDescriptor, 0, SEEK_END); // + 1;
		lseek(hFile->fileDescriptor, currentPosition, SEEK_SET);
		return (DWORD) fileLength;
	} else if (hFile->handleType == HANDLE_TYPE_FILE_ASSET) {
		return (DWORD) AAsset_getLength64(hFile->fileAsset);
	}
	return 0;
}

//** https://www.ibm.com/developerworks/systems/library/es-MigratingWin32toLinux.html
//https://www.ibm.com/developerworks/systems/library/es-win32linux.html
//https://www.ibm.com/developerworks/systems/library/es-win32linux-sem.html
HANDLE
CreateFileMapping(HANDLE hFile, LPSECURITY_ATTRIBUTES lpFileMappingAttributes, DWORD flProtect,
                  DWORD dwMaximumSizeHigh, DWORD dwMaximumSizeLow, LPCSTR lpName) {
	FILE_LOGD("CreateFileMapping(hFile: %p, flProtect: 0x08x, dwMaximumSizeLow: %d)", hFile,
	          flProtect, dwMaximumSizeLow);
	HANDLE handle = malloc(sizeof(struct _HANDLE));
	if (!handle) return NULL;
	memset(handle, 0, sizeof(struct _HANDLE));
	if (hFile->handleType == HANDLE_TYPE_FILE) {
		if (hFile->fileOpenFileFromContentResolver)
			handle->handleType = HANDLE_TYPE_FILE_MAPPING_CONTENT;
		else
			handle->handleType = HANDLE_TYPE_FILE_MAPPING;
		handle->fileDescriptor = hFile->fileDescriptor;
	} else if (hFile->handleType == HANDLE_TYPE_FILE_ASSET) {
		handle->handleType = HANDLE_TYPE_FILE_MAPPING_ASSET;
		handle->fileAsset = hFile->fileAsset;
	}
	if (dwMaximumSizeHigh == 0 && dwMaximumSizeLow == 0) {
		dwMaximumSizeLow = GetFileSize(hFile, &dwMaximumSizeHigh);
	}
	handle->fileMappingSize = /*(dwMaximumSizeHigh << 32) |*/ dwMaximumSizeLow;
	handle->fileMappingAddress = NULL;
	handle->fileMappingProtect = flProtect;
	return handle;
}

//https://msdn.microsoft.com/en-us/library/Aa366761(v=VS.85).aspx
LPVOID MapViewOfFile(HANDLE hFileMappingObject, DWORD dwDesiredAccess, DWORD dwFileOffsetHigh,
                     DWORD dwFileOffsetLow, SIZE_T dwNumberOfBytesToMap) {
	FILE_LOGD("MapViewOfFile(hFileMappingObject: %p, dwDesiredAccess: 0x%08x, dwFileOffsetLow: %d)",
	          hFileMappingObject, dwDesiredAccess, dwFileOffsetLow);
	if (!hFileMappingObject || hFileMappingObject->fileMappingAddress ||
	    dwFileOffsetHigh || dwFileOffsetLow >= hFileMappingObject->fileMappingSize) return NULL;
	int slot = 0;
	while (slot < MAX_FILE_MAPPING_HANDLE && fileMappingHandles[slot]) ++slot;
	if (slot == MAX_FILE_MAPPING_HANDLE) return NULL;
	hFileMappingObject->fileMappingOffset = dwFileOffsetLow;
	if (hFileMappingObject->handleType == HANDLE_TYPE_FILE_MAPPING) {
		int prot = PROT_NONE;
		if (dwDesiredAccess & FILE_MAP_READ)
			prot |= PROT_READ;
		if (dwDesiredAccess & FILE_MAP_WRITE)
			prot |= PROT_WRITE;
		hFileMappingObject->fileMappingAddress = mmap(NULL, hFileMappingObject->fileMappingSize,
		                                              prot, MAP_PRIVATE,
		                                              hFileMappingObject->fileDescriptor,
		                                              hFileMappingObject->fileMappingOffset);
		if (hFileMappingObject->fileMappingAddress == MAP_FAILED)
			hFileMappingObject->fileMappingAddress = NULL;
	} else if (hFileMappingObject->handleType == HANDLE_TYPE_FILE_MAPPING_CONTENT) {
		size_t numberOfBytesToRead =
				hFileMappingObject->fileMappingSize - hFileMappingObject->fileMappingOffset;
		hFileMappingObject->fileMappingAddress = malloc(numberOfBytesToRead);
		if (!hFileMappingObject->fileMappingAddress) return NULL;
		off_t currentPosition = lseek(hFileMappingObject->fileDescriptor, 0, SEEK_CUR);
		lseek(hFileMappingObject->fileDescriptor, hFileMappingObject->fileMappingOffset, SEEK_SET);
		DWORD readByteCount = (DWORD) read(hFileMappingObject->fileDescriptor,
		                                   hFileMappingObject->fileMappingAddress,
		                                   numberOfBytesToRead);
		lseek(hFileMappingObject->fileDescriptor, currentPosition, SEEK_SET);
		if (readByteCount != numberOfBytesToRead) {
			free(hFileMappingObject->fileMappingAddress);
			hFileMappingObject->fileMappingAddress = NULL;
		}
	} else if (hFileMappingObject->handleType == HANDLE_TYPE_FILE_MAPPING_ASSET) {
		if (dwDesiredAccess & FILE_MAP_WRITE)
			return NULL;
		hFileMappingObject->fileMappingAddress = (LPVOID) (
				AAsset_getBuffer(hFileMappingObject->fileAsset) +
				hFileMappingObject->fileMappingOffset);
	}
	if (hFileMappingObject->fileMappingAddress) fileMappingHandles[slot] = hFileMappingObject;
	return hFileMappingObject->fileMappingAddress;
}

// https://msdn.microsoft.com/en-us/library/aa366882(v=vs.85).aspx
BOOL UnmapViewOfFile(LPCVOID lpBaseAddress) {
	FILE_LOGD("UnmapViewOfFile(lpBaseAddress: %p)", lpBaseAddress);
	for (int i = 0; i < MAX_FILE_MAPPING_HANDLE; ++i) {
		HANDLE fileMappingHandle = fileMappingHandles[i];
		if (fileMappingHandle && lpBaseAddress == fileMappingHandle->fileMappingAddress) {
			// Port 2 writes are explicit. Release only the storage we own,
			// never the asset manager's borrowed buffer.
			if (fileMappingHandle->handleType == HANDLE_TYPE_FILE_MAPPING) {
				if (munmap(fileMappingHandle->fileMappingAddress, fileMappingHandle->fileMappingSize))
					return FALSE;
			} else if (fileMappingHandle->handleType == HANDLE_TYPE_FILE_MAPPING_CONTENT) {
				free(fileMappingHandle->fileMappingAddress);
			}
			fileMappingHandle->fileMappingAddress = NULL;
			fileMappingHandles[i] = NULL;
			return TRUE;
		}
	}
	return FALSE;
}

// This is not a Win32 function
BOOL SaveMapViewToFile(LPCVOID lpBaseAddress) {
	FILE_LOGD("SaveMapViewToFile(lpBaseAddress: %p)", lpBaseAddress);
	int result = -1;
	for (int i = 0; i < MAX_FILE_MAPPING_HANDLE; ++i) {
		HANDLE fileMappingHandle = fileMappingHandles[i];
		if (fileMappingHandle && lpBaseAddress == fileMappingHandle->fileMappingAddress) {
			if (fileMappingHandle->handleType == HANDLE_TYPE_FILE_MAPPING
			    || fileMappingHandle->handleType == HANDLE_TYPE_FILE_MAPPING_CONTENT) {
				//size_t numberOfBytesToWrite = fileMappingHandle->fileMappingSize - fileMappingHandle->fileMappingOffset;
				size_t numberOfBytesToWrite = fileMappingHandle->fileMappingSize;
				if (numberOfBytesToWrite > 0) {
					off_t currentPosition = lseek(fileMappingHandle->fileDescriptor, 0, SEEK_CUR);
					//lseek(fileMappingHandle->fileDescriptor, fileMappingHandle->fileMappingOffset, SEEK_SET);
					lseek(fileMappingHandle->fileDescriptor, 0, SEEK_SET);
					ssize_t written = write(fileMappingHandle->fileDescriptor,
					                        fileMappingHandle->fileMappingAddress, numberOfBytesToWrite);
					if (written == (ssize_t) numberOfBytesToWrite) result = 0;
					lseek(fileMappingHandle->fileDescriptor, currentPosition, SEEK_SET);
				} else {
					// BUG
				}
			} else if (fileMappingHandle->handleType == HANDLE_TYPE_FILE_MAPPING_ASSET) {
				// No need to unmap
				result = 0;
			}
			break;
		}
	}

	return result == 0;
}

//https://github.com/neosmart/pevents/blob/master/src/pevents.cpp
HANDLE CreateEvent(LPVOID lpEventAttributes, BOOL bManualReset, BOOL bInitialState, LPCTSTR name) {
	HANDLE handle = malloc(sizeof(struct _HANDLE));
	memset(handle, 0, sizeof(struct _HANDLE));
	handle->handleType = HANDLE_TYPE_EVENT;

	int result = pthread_cond_init(&(handle->eventCVariable), 0);
	_ASSERT(result == 0);

	result = pthread_mutex_init(&(handle->eventMutex), 0);
	_ASSERT(result == 0);

	handle->eventState = FALSE;
	handle->eventAutoReset = bManualReset ? FALSE : TRUE;

	if (bInitialState) {
		result = SetEvent(handle);
		_ASSERT(result == 0);
	}

	return handle;
}

BOOL SetEvent(HANDLE hEvent) {
	int result = pthread_mutex_lock(&hEvent->eventMutex);
	_ASSERT(result == 0);

	hEvent->eventState = TRUE;

	//Depending on the event type, we either trigger everyone or only one
	if (hEvent->eventAutoReset) {
		//hEvent->eventState can be false if compiled with WFMO support
		if (hEvent->eventState) {
			result = pthread_mutex_unlock(&hEvent->eventMutex);
			_ASSERT(result == 0);
			result = pthread_cond_signal(&hEvent->eventCVariable);
			_ASSERT(result == 0);
			return 0;
		}
	} else {
		result = pthread_mutex_unlock(&hEvent->eventMutex);
		_ASSERT(result == 0);
		result = pthread_cond_broadcast(&hEvent->eventCVariable);
		_ASSERT(result == 0);
	}

	return 0;
}

BOOL ResetEvent(HANDLE hEvent) {
	if (hEvent) {
		int result = pthread_mutex_lock(&hEvent->eventMutex);
		_ASSERT(result == 0);

		hEvent->eventState = FALSE;

		result = pthread_mutex_unlock(&hEvent->eventMutex);
		_ASSERT(result == 0);

		return TRUE;
	}
	return FALSE;
}

int UnlockedWaitForEvent(HANDLE hHandle, uint64_t milliseconds) {
	int result = 0;
	if (!hHandle->eventState) {
		//Zero-timeout event state check optimization
		if (milliseconds == 0) {
			return WAIT_TIMEOUT;
		}

		struct timespec ts;
		if (milliseconds != (uint64_t) -1) {
			struct timeval tv;
			gettimeofday(&tv, NULL);

			uint64_t nanoseconds =
					((uint64_t) tv.tv_sec) * 1000 * 1000 * 1000 + milliseconds * 1000 * 1000 +
					((uint64_t) tv.tv_usec) * 1000;

			ts.tv_sec = nanoseconds / 1000 / 1000 / 1000;
			ts.tv_nsec = (nanoseconds - ((uint64_t) ts.tv_sec) * 1000 * 1000 * 1000);
		}

		do {
			//Regardless of whether it's an auto-reset or manual-reset event:
			//wait to obtain the event, then lock anyone else out
			if (milliseconds != (uint64_t) -1) {
				result = pthread_cond_timedwait(&hHandle->eventCVariable, &hHandle->eventMutex,
				                                &ts);
				THREAD_LOGD(
						"UnlockedWaitForEvent() pthread_cond_timedwait() for event %x return %d",
						hHandle, result);
				if (result == ETIMEDOUT)
					result = WAIT_TIMEOUT;
			} else {
				result = pthread_cond_wait(&hHandle->eventCVariable, &hHandle->eventMutex);
			}
		} while (result == 0 && !hHandle->eventState);

		if (result == 0 && hHandle->eventAutoReset) {
			//We've only accquired the event if the wait succeeded
			hHandle->eventState = FALSE;
		}
	} else if (hHandle->eventAutoReset) {
		//It's an auto-reset event that's currently available;
		//we need to stop anyone else from using it
		result = 0;
		hHandle->eventState = FALSE;
	}
	//Else we're trying to obtain a manual reset event with a signaled state;
	//don't do anything

	return result;
}

extern int jniDetachCurrentThread();

// Should be protected by mutex
#define MAX_CREATED_THREAD 30
static HANDLE threads[MAX_CREATED_THREAD];

// pthread start routine type: a void function would trap when the
// cooperative build (shim/emscripten/coop.c) starts it from WebAssembly.
static void *ThreadStart(LPVOID lpThreadParameter) {
	HANDLE handle = (HANDLE) lpThreadParameter;
	if (handle) {
		handle->threadStartAddress(handle->threadParameter);
	}

	threads[handle->threadIndex] = NULL;
	jniDetachCurrentThread();
	/* Event lifetime belongs to CloseHandle(thread), after the join. */
	return NULL;
}

HANDLE CreateThread(LPSECURITY_ATTRIBUTES lpThreadAttributes, SIZE_T dwStackSize,
                    LPTHREAD_START_ROUTINE lpStartAddress, LPVOID lpParameter,
                    DWORD dwCreationFlags, LPDWORD lpThreadId) {
	THREAD_LOGD("CreateThread()");
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	if (dwStackSize)
		pthread_attr_setstacksize(&attr, dwStackSize);

	HANDLE handle = malloc(sizeof(struct _HANDLE));
	memset(handle, 0, sizeof(struct _HANDLE));
	handle->handleType = HANDLE_TYPE_THREAD;
	handle->threadStartAddress = lpStartAddress;
	handle->threadParameter = lpParameter;
	handle->threadEventMessage = CreateEvent(NULL, FALSE, FALSE, NULL);
	pthread_mutex_init(&handle->threadMessageLock, NULL);
	for (int i = 0; i < MAX_CREATED_THREAD; i++) {
		if (threads[i] == NULL) {
			handle->threadIndex = i;
			threads[handle->threadIndex] = handle;
			break;
		}
	}

	//Suspended
	//https://stackoverflow.com/questions/3140867/suspend-pthreads-without-using-condition
	//https://stackoverflow.com/questions/7953917/create-thread-in-suspended-mode-using-pthreads
	//http://man7.org/linux/man-pages/man3/pthread_create.3.html
	int pthreadResult = pthread_create(&handle->threadId, &attr, (void *(*)(void *)) ThreadStart,
	                                   handle);
	if (pthreadResult == 0) {
		if (lpThreadId)
			*lpThreadId = (DWORD) handle->threadIndex; //handle->threadId;
		THREAD_LOGD("CreateThread() threadId: 0x%lx, threadIndex: %d", handle->threadId,
		            handle->threadIndex);
		return handle;
	} else {
		threads[handle->threadIndex] = NULL;
		if (handle->threadEventMessage)
			CloseHandle(handle->threadEventMessage);
		free(handle);
	}
	return NULL;
}

DWORD ResumeThread(HANDLE hThread) {
	THREAD_LOGD("ResumeThread()");
	//TODO
	return 0;
}

BOOL SetThreadPriority(HANDLE hThread, int nPriority) {
	THREAD_LOGD("SetThreadPriority()");
//	if(hThread->handleType == HANDLE_TYPE_THREAD) {
//		int policy;
//		struct sched_param param;
//		int result = pthread_getschedparam(hThread->threadId, &policy, &param);
//		if(nPriority == THREAD_PRIORITY_HIGHEST) {
//			param.sched_priority = sched_get_priority_min(policy);
//			param.sched_priority = sched_get_priority_max(policy);
//		}
//		result = pthread_setschedparam(hThread->threadId, policy, &param);
//      // THIS DOES NOT WORK WITH ANDROID!
//		return TRUE;
//	}
	return FALSE;
}


//https://docs.microsoft.com/en-us/windows/desktop/api/synchapi/nf-synchapi-waitforsingleobject
DWORD WaitForSingleObject(HANDLE hHandle, DWORD dwMilliseconds) {
	THREAD_LOGD("WaitForSingleObject()");
	if (hHandle->handleType == HANDLE_TYPE_THREAD) {
		_ASSERT(dwMilliseconds == INFINITE)
		if (dwMilliseconds == INFINITE) {
			pthread_join(hHandle->threadId, NULL);
		}
		//TODO for dwMilliseconds != INFINITE
		//https://stackoverflow.com/questions/2719580/waitforsingleobject-and-waitformultipleobjects-equivalent-in-linux
	} else if (hHandle->handleType == HANDLE_TYPE_EVENT) {

		int tempResult;
		if (dwMilliseconds == 0) {
			tempResult = pthread_mutex_trylock(&hHandle->eventMutex);
			if (tempResult == EBUSY) {
				return WAIT_TIMEOUT;
			}
		} else {
			tempResult = pthread_mutex_lock(&hHandle->eventMutex);
		}

		_ASSERT(tempResult == 0);

		int result = UnlockedWaitForEvent(hHandle, dwMilliseconds);

		tempResult = pthread_mutex_unlock(&hHandle->eventMutex);
		_ASSERT(tempResult == 0);

		return (DWORD) result;
	}

	DWORD result = WAIT_OBJECT_0;
	return result;
}

BOOL WINAPI CloseHandle(HANDLE hObject) {
	FILE_LOGD("CloseHandle(hObject: %p)", hObject);
	if (!hObject)
		return FALSE;
	//https://msdn.microsoft.com/en-us/9b84891d-62ca-4ddc-97b7-c4c79482abd9
	// Can be a thread/event/file handle!
	switch (hObject->handleType) {
		case HANDLE_TYPE_FILE: {
			FILE_LOGD("CloseHandle() HANDLE_TYPE_FILE");
			int closeResult;
			if (hObject->fileOpenFileFromContentResolver) {
				closeResult = closeFileFromContentResolver(hObject->fileDescriptor);
			} else {
				closeResult = close(hObject->fileDescriptor);
				if (closeResult == -1) {
					LOGD("close() %d", errno); //9 -> EBADF
				}
			}
			if (closeResult >= 0) {
				hObject->handleType = HANDLE_TYPE_INVALID;
				hObject->fileDescriptor = 0;
				free(hObject);
				return TRUE;
			}

			break;
		}
		case HANDLE_TYPE_FILE_ASSET: {
			FILE_LOGD("CloseHandle() HANDLE_TYPE_FILE_ASSET");
			AAsset_close(hObject->fileAsset);
			hObject->handleType = HANDLE_TYPE_INVALID;
			hObject->fileAsset = NULL;
			free(hObject);
			return TRUE;
		}
		case HANDLE_TYPE_FILE_MAPPING:
		case HANDLE_TYPE_FILE_MAPPING_CONTENT:
		case HANDLE_TYPE_FILE_MAPPING_ASSET: {
			FILE_LOGD("CloseHandle() HANDLE_TYPE_FILE_MAPPING");
			hObject->handleType = HANDLE_TYPE_INVALID;
			hObject->fileDescriptor = 0;
			hObject->fileAsset = NULL;
			hObject->fileMappingSize = 0;
			hObject->fileMappingAddress = NULL;
			free(hObject);
			return TRUE;
		}
		case HANDLE_TYPE_EVENT: {
			FILE_LOGD("CloseHandle() HANDLE_TYPE_EVENT");
			hObject->handleType = HANDLE_TYPE_INVALID;
			int result = 0;
			result = pthread_cond_destroy(&hObject->eventCVariable);
			_ASSERT(result == 0);
			result = pthread_mutex_destroy(&hObject->eventMutex);
			_ASSERT(result == 0);
			hObject->eventAutoReset = FALSE;
			hObject->eventState = FALSE;
			free(hObject);
			return TRUE;
		}
		case HANDLE_TYPE_THREAD:
			THREAD_LOGD("CloseHandle() THREAD 0x%lx", hObject->threadId);
			pthread_mutex_destroy(&hObject->threadMessageLock);
			if (hObject->threadEventMessage &&
			    hObject->threadEventMessage->handleType == HANDLE_TYPE_EVENT) {
				CloseHandle(hObject->threadEventMessage);
				hObject->threadEventMessage = NULL;
			}
			hObject->handleType = HANDLE_TYPE_INVALID;
			hObject->threadId = 0;
			hObject->threadStartAddress = NULL;
			hObject->threadParameter = NULL;
			free(hObject);
			return TRUE;
		case HANDLE_TYPE_COM: {
			SERIAL_LOGD("CloseHandle(hObject: %p) for HANDLE_TYPE_COM", hObject);

			closeSerialPort(hObject->commId);
			hObject->commId = 0;

			hObject->handleType = HANDLE_TYPE_INVALID;
			if (hObject->commState) {
				free(hObject->commState);
				hObject->commState = NULL;
			}
			if (hObject->commEvent) {
				CloseHandle(hObject->commEvent);
				hObject->commEvent = NULL;
			}
			if (hObject->commIndex != -1) {
				pthread_mutex_lock(&commsLock);
				comms[hObject->commIndex] = NULL;
				pthread_mutex_unlock(&commsLock);
			}
			free(hObject);
			return TRUE;
		}
		default:
			break;
	}
	return FALSE;
}

// A target may hold key edges in calculator time instead of real time
// (targets/emu71/emu-web-bridge.c): while it has set this hook, a Sleep made
// inside one of its input exports goes to the hook, which returns TRUE when
// it handled the wait (the core's KeyboardEvent "hold key state" Sleep).
BOOL (*emuwebKeyHoldHook)(int ms) = NULL;

void Sleep(int ms) {
	if (emuwebKeyHoldHook && emuwebKeyHoldHook(ms))
		return;
#ifdef EMUWEB_COOP
	coop_sleep_ms(ms);   // Sleep(0) yields to the other threads
	return;
#endif
	if (ms == 0) {
		// Because sched_yield() does not seem to work with Android, try to increase the pause duration,
		// hoping to switch to the others thread (WorkerThread).
		ms = 1;
	}
	sched_yield();
	time_t seconds = ms / 1000;
	long milliseconds = ms - 1000 * seconds;
	struct timespec timeOut, remains;
	timeOut.tv_sec = seconds;
	timeOut.tv_nsec = milliseconds * 1000000;
	nanosleep(&timeOut, &remains);
}

BOOL QueryPerformanceFrequency(PLARGE_INTEGER l) {
	//https://msdn.microsoft.com/en-us/library/windows/desktop/ms644904(v=vs.85).aspx
	l->QuadPart = 10000000; // Counts per second (here: 10MHz)
	return TRUE;
}

BOOL QueryPerformanceCounter(PLARGE_INTEGER l) {
#ifdef EMUWEB_COOP
	coop_qpc_poll();     // the authentic-speed wait sleeps instead of spinning
#endif
	struct timespec /*{
        time_t   tv_sec;
        long     tv_nsec;
    } */ time;
	clock_gettime(CLOCK_MONOTONIC, &time);
	l->QuadPart = (uint64_t) (time.tv_sec * 10000000ULL) + (uint64_t) (time.tv_nsec / 100ULL); // Number of counts
	return TRUE;
}

void InitializeCriticalSection(CRITICAL_SECTION *lpCriticalSection) {
	pthread_mutexattr_t Attr;
	pthread_mutexattr_init(&Attr);
	pthread_mutexattr_settype(&Attr, PTHREAD_MUTEX_RECURSIVE);
	pthread_mutex_init(lpCriticalSection, &Attr);
}

void DeleteCriticalSection(CRITICAL_SECTION *lpCriticalSection) {
	pthread_mutex_destroy(lpCriticalSection);
}

void EnterCriticalSection(CRITICAL_SECTION *lock) {
	pthread_mutex_lock(lock);
}

void LeaveCriticalSection(CRITICAL_SECTION *lock) {
	pthread_mutex_unlock(lock);
}

// Emu71's Large Screen and HP-IL drive settings are the only ones the page
// keeps (the other emulators' settings stay the defaults the page chooses):
// a small in-memory ini file the page saves and loads as text through
// emuSettingsDump() and emuSettingsLoad().
#if EMUXX == 71
#define INI_MAX 64
static struct { char section[24], key[24]; char *value; } iniEntry[INI_MAX];
static int iniCount;
static int iniKeeps(LPCTSTR section) {
	return section && (strcmp(section, "Large Screen") == 0 || strcmp(section, "HPILDrives") == 0);
}
static int iniFind(LPCTSTR section, LPCTSTR key) {
	for (int i = 0; i < iniCount; ++i)
		if (!strcmp(iniEntry[i].section, section) && !strcmp(iniEntry[i].key, key)) return i;
	return -1;
}
static void iniSet(LPCTSTR section, LPCTSTR key, LPCTSTR value) {
	int at = iniFind(section, key);
	if (!value) {
		if (at >= 0) { free(iniEntry[at].value); iniEntry[at] = iniEntry[--iniCount]; }
		return;
	}
	if (at < 0) {
		if (iniCount >= INI_MAX || strlen(section) >= sizeof(iniEntry[0].section) || strlen(key) >= sizeof(iniEntry[0].key)) return;
		at = iniCount++;
		strcpy(iniEntry[at].section, section);
		strcpy(iniEntry[at].key, key);
		iniEntry[at].value = NULL;
	}
	free(iniEntry[at].value);
	iniEntry[at].value = strdup(value);
}
#include <emscripten.h>
// The settings as lines "section<TAB>key<TAB>value"
EMSCRIPTEN_KEEPALIVE const char *emuSettingsDump(void) {
	static char text[8192];
	size_t at = 0;
	text[0] = 0;
	for (int i = 0; i < iniCount; ++i)
		at += snprintf(text + at, sizeof(text) - at, "%s\t%s\t%s\n", iniEntry[i].section, iniEntry[i].key, iniEntry[i].value);
	return text;
}
EMSCRIPTEN_KEEPALIVE void emuSettingsLoad(const char *text) {
	char *copy = strdup(text ? text : ""), *line = copy, *next;
	while (line && *line) {
		next = strchr(line, '\n');
		if (next) *next++ = 0;
		char *key = strchr(line, '\t'), *value = key ? strchr(key + 1, '\t') : NULL;
		if (value) {
			*key++ = 0;
			*value++ = 0;
			if (iniKeeps(line)) iniSet(line, key, value);
		}
		line = next;
	}
	free(copy);
}
#endif

DWORD GetPrivateProfileString(LPCTSTR lpAppName, LPCTSTR lpKeyName, LPCTSTR lpDefault,
                              LPTSTR lpReturnedString, DWORD nSize, LPCTSTR lpFileName) {
#if EMUXX == 71
	if (iniKeeps(lpAppName) && lpKeyName) {
		int at = iniFind(lpAppName, lpKeyName);
		if (at >= 0) { strncpy(lpReturnedString, iniEntry[at].value, nSize); if (nSize) lpReturnedString[nSize - 1] = 0; return strlen(lpReturnedString); }
	}
#endif
	//TODO
#ifdef UNICODE
	wcsncpy(lpReturnedString, lpDefault, nSize);
#else
	strncpy(lpReturnedString, lpDefault, nSize);
#endif
	return 0;
}

UINT GetPrivateProfileInt(LPCTSTR lpAppName, LPCTSTR lpKeyName, INT nDefault, LPCTSTR lpFileName) {
#if EMUXX == 71
	if (iniKeeps(lpAppName) && lpKeyName) {
		int at = iniFind(lpAppName, lpKeyName);
		if (at >= 0) return (UINT) atoi(iniEntry[at].value);
	}
#endif
	//TODO
	return (UINT) nDefault;
}

BOOL WritePrivateProfileString(LPCTSTR lpAppName, LPCTSTR lpKeyName, LPCTSTR lpString,
                               LPCTSTR lpFileName) {
#if EMUXX == 71
	if (iniKeeps(lpAppName) && lpKeyName) { iniSet(lpAppName, lpKeyName, lpString); return 1; }
#endif
	//TODO
	return 0;
}

HGLOBAL WINAPI GlobalAlloc(UINT uFlags, SIZE_T dwBytes) {
	return malloc(dwBytes);
}

LPVOID WINAPI GlobalLock(HGLOBAL hMem) {
	return hMem;
}

BOOL WINAPI GlobalUnlock(HGLOBAL hMem) {
	return TRUE;
}

HGLOBAL WINAPI GlobalFree(HGLOBAL hMem) {
	free(hMem);
	return NULL;
}

BOOL GetOpenFileName(LPOPENFILENAME openFilename) {
	if (openFilename) {
		if (currentDialogBoxMode == DialogBoxMode_OPEN_MACRO) {
			openFilename->nMaxFile = MAX_PATH;
			openFilename->nFileExtension = 1;
			//openFilename->lpstrFile = getSaveObjectFilenameResult;
			_tcsncpy(openFilename->lpstrFile, getSaveObjectFilenameResult, openFilename->nMaxFile);
			return TRUE;
		}
	}
	return FALSE;
}

TCHAR getSaveObjectFilenameResult[MAX_PATH];

BOOL GetSaveFileName(LPOPENFILENAME openFilename) {
	if (openFilename) {
		if (currentDialogBoxMode == DialogBoxMode_SET_USRPRG32
		    || currentDialogBoxMode == DialogBoxMode_SET_USRPRG42
		    || currentDialogBoxMode == DialogBoxMode_SAVE_MACRO) {
			openFilename->nMaxFile = MAX_PATH;
			openFilename->nFileExtension = 1;
			//openFilename->lpstrFile = getSaveObjectFilenameResult;
			_tcsncpy(openFilename->lpstrFile, getSaveObjectFilenameResult, openFilename->nMaxFile);
			return TRUE;
		}
	}
	return FALSE;
}

// Almost the same function as the private core function DibNumColors()
static __inline WORD DibNumColors(BITMAPINFOHEADER CONST *lpbi) {
	if (lpbi->biClrUsed != 0) return (WORD) lpbi->biClrUsed;

	/* a 24 bitcount DIB has no color table */
	return (lpbi->biBitCount <= 8) ? (1 << lpbi->biBitCount) : 0;
}

static HBITMAP DecodeBMPIcon(LPBYTE imageBuffer, size_t imageSize) {
	// size of bitmap header information
	DWORD dwFileSize = sizeof(BITMAPINFOHEADER);
	if (imageSize < dwFileSize)
		return NULL;

	LPBITMAPINFO pBmi = (LPBITMAPINFO) imageBuffer;

	// size with color table
	if (pBmi->bmiHeader.biCompression == BI_BITFIELDS)
		dwFileSize += 3 * sizeof(DWORD);
	else
		dwFileSize += DibNumColors(&pBmi->bmiHeader) * sizeof(RGBQUAD);

	pBmi->bmiHeader.biHeight /= 2;

	DWORD stride = (((pBmi->bmiHeader.biWidth * (DWORD) pBmi->bmiHeader.biBitCount) + 31) / 32 * 4);
	DWORD height = (DWORD) abs(pBmi->bmiHeader.biHeight);

	// size with bitmap data
	if (pBmi->bmiHeader.biCompression != BI_RGB)
		dwFileSize += pBmi->bmiHeader.biSizeImage;
	else {
		pBmi->bmiHeader.biSizeImage = stride * height;
		dwFileSize += pBmi->bmiHeader.biSizeImage;
	}
	if (imageSize < dwFileSize)
		return NULL;

	HBITMAP hBitmap = CreateDIBitmap(hWindowDC, &pBmi->bmiHeader, CBM_INIT, imageBuffer, pBmi,
	                                 DIB_RGB_COLORS);
	if (hBitmap) {
		// Inverse the height
		BYTE *source = imageBuffer + dwFileSize - stride;
		BYTE *destination = hBitmap->bitmapBits;
		DWORD width = pBmi->bmiHeader.biWidth;
		for (unsigned int y = 0; y < height; ++y) {
			for (unsigned int x = 0; x < width; ++x) {
				BYTE *sourcePixel = source + (x << 2);
				BYTE *destinationPixel = destination + (x << 2);
				destinationPixel[0] = sourcePixel[2];
				destinationPixel[1] = sourcePixel[1];
				destinationPixel[2] = sourcePixel[0];
				destinationPixel[3] = sourcePixel[3];
			}
			source -= stride;
			destination += stride;
		}
	}
	// Only support 32bits RGBA BMP for now.
	return hBitmap;
}

#ifndef EMUWEB_LITE
static HBITMAP DecodePNGIcon(LPBYTE imageBuffer, size_t imageSize) {
	HBITMAP hBitmap = NULL;
	UINT uWidth, uHeight;
	LPBYTE pbyImage = NULL;
	UINT uError = lodepng_decode_memory(&pbyImage, &uWidth, &uHeight, imageBuffer, imageSize,
	                                    LCT_RGBA, 8);
	if (uError == 0) {
		BITMAPINFO bmi;
		ZeroMemory(&bmi, sizeof(bmi));            // init bitmap info
		bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
		bmi.bmiHeader.biWidth = (LONG) uWidth;
		bmi.bmiHeader.biHeight = (LONG) uHeight;
		bmi.bmiHeader.biPlanes = 1;
		bmi.bmiHeader.biBitCount = 32;            // create a true color DIB
		bmi.bmiHeader.biCompression = BI_RGB;

		// bitmap dimensions
		LONG stride = (((bmi.bmiHeader.biWidth * bmi.bmiHeader.biBitCount) + 31) / 32 * 4);
		bmi.bmiHeader.biSizeImage = (DWORD) (stride * bmi.bmiHeader.biHeight);

		// allocate buffer for pixels
		LPBYTE pbyPixels;                        // BMP buffer
		hBitmap = CreateDIBSection(hWindowDC, &bmi, DIB_RGB_COLORS, (VOID **) &pbyPixels, NULL, 0);
		if (hBitmap)
			memcpy(pbyPixels, pbyImage, bmi.bmiHeader.biSizeImage);
	}

	if (pbyImage != NULL)
		free(pbyImage);
	return hBitmap;
}
#endif

// ICO (file format) https://en.wikipedia.org/wiki/ICO_(file_format)
// https://docs.microsoft.com/en-us/previous-versions/ms997538(v=msdn.10)
typedef struct {
	WORD idReserved;
	WORD idType;
	WORD idCount;
} ICONDIR, *LPICONDIR;
typedef struct ICONDIRENTRY {
	BYTE bWidth; // Specifies image width in pixels. Can be any number between 0 and 255. Value 0 means image width is 256 pixels.
	BYTE bHeight; // Specifies image height in pixels. Can be any number between 0 and 255. Value 0 means image height is 256 pixels.
	BYTE bColorCount; // Specifies number of colors in the color palette. Should be 0 if the image does not use a color palette.
	BYTE bReserved; // Reserved. Should be 0.
	WORD wPlanes; // In ICO format: Specifies color planes. Should be 0 or 1.
	WORD wBitCount; // In ICO format: Specifies bits per pixel.
	DWORD dwBytesInRes; // Specifies the size of the image's data in bytes
	DWORD dwImageOffset; // Specifies the offset of BMP or PNG data from the beginning of the ICO/CUR file
} ICONDIRENTRY, *LPICONDIRENTRY;

typedef struct {
	BITMAPINFOHEADER icHeader;      // DIB header
	RGBQUAD icColors[1];   // Color table
	BYTE icXOR[1];      // DIB bits for XOR mask
	BYTE icAND[1];      // DIB bits for AND mask
} ICONIMAGE, *LPICONIMAGE;

HANDLE LoadImage(HINSTANCE hInst, LPCSTR name, UINT type, int cx, int cy, UINT fuLoad) {

	HANDLE hIconFile = CreateFile(name, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0,
	                              NULL);
	if (hIconFile == INVALID_HANDLE_VALUE)
		return NULL;

	ICONDIR fileHeader;
	DWORD nNumberOfBytesToRead = 0;
	if (ReadFile(hIconFile, &fileHeader, sizeof(ICONDIR), &nNumberOfBytesToRead, NULL) == FALSE ||
	    sizeof(ICONDIR) != nNumberOfBytesToRead) {
		CloseHandle(hIconFile);
		return NULL;
	}

	size_t iconsBufferSize = fileHeader.idCount * sizeof(ICONDIRENTRY);
	ICONDIRENTRY *iconHeaderArray = malloc(iconsBufferSize);
	nNumberOfBytesToRead = 0;
	if (ReadFile(hIconFile, iconHeaderArray, iconsBufferSize, &nNumberOfBytesToRead, NULL) ==
	    FALSE || iconsBufferSize != nNumberOfBytesToRead) {
		CloseHandle(hIconFile);
		return NULL;
	}

	int maxWidth = -1;
	int maxHeight = -1;
	int maxBitPerPixel = -1;
	int maxIconIndex = -1;
	for (int i = 0; i < fileHeader.idCount; ++i) {
		ICONDIRENTRY *iconHeader = &(iconHeaderArray[i]);
		int width = iconHeader->bWidth == 0 ? 256 : iconHeader->bWidth;
		int height = iconHeader->bHeight == 0 ? 256 : iconHeader->bHeight;
		if (width >= maxWidth && height >= maxHeight && iconHeader->wBitCount > maxBitPerPixel) {
			maxWidth = width;
			maxHeight = height;
			maxBitPerPixel = iconHeader->wBitCount;
			maxIconIndex = i;
		}
	}
	maxIconIndex = 1; // To test BMP
	if (maxIconIndex == -1) {
		CloseHandle(hIconFile);
		return NULL;
	}

	DWORD dwBytesInRes = iconHeaderArray[maxIconIndex].dwBytesInRes;
	LPBYTE iconBuffer = malloc(dwBytesInRes);

	SetFilePointer(hIconFile, iconHeaderArray[maxIconIndex].dwImageOffset, 0, FILE_BEGIN);
	if (ReadFile(hIconFile, iconBuffer, dwBytesInRes, &nNumberOfBytesToRead, NULL) == FALSE ||
	    dwBytesInRes != nNumberOfBytesToRead) {
		CloseHandle(hIconFile);
		free(iconHeaderArray);
		free(iconBuffer);
		return NULL;
	}
	CloseHandle(hIconFile);

	HBITMAP icon = NULL;
	if (dwBytesInRes >= 8 && memcmp(iconBuffer, "\x89PNG\r\n\x1a\n", 8) == 0)
		// It is a PNG image
#ifdef EMUWEB_LITE
		icon = NULL;
#else
		icon = DecodePNGIcon(iconBuffer, dwBytesInRes);
#endif
	else
		// It is a BMP image
		icon = DecodeBMPIcon(iconBuffer, dwBytesInRes);


	free(iconHeaderArray);
	free(iconBuffer);

	if (!icon)
		return NULL;

	HANDLE handle = malloc(sizeof(struct _HANDLE));
	memset(handle, 0, sizeof(struct _HANDLE));
	handle->handleType = HANDLE_TYPE_ICON;
	handle->icon = icon;
	return handle;
}


LPARAM itemData[MAX_ITEMDATA];
TCHAR *itemString[MAX_ITEMDATA];
int itemDataCount = 0;
int selItemDataIndex[MAX_ITEMDATA];
int selItemDataCount = 0;
TCHAR labels[MAX_LABEL_SIZE];

LRESULT SendMessage(HWND hWnd, UINT Msg, WPARAM wParam, LPARAM lParam) {
	//TODO
	if (currentDialogBoxMode == DialogBoxMode_GET_USRPRG32
	    || currentDialogBoxMode == DialogBoxMode_GET_USRPRG42
	    || currentDialogBoxMode == DialogBoxMode_SET_USRPRG32
	    || currentDialogBoxMode == DialogBoxMode_SET_USRPRG42) {
		if (Msg == LB_ADDSTRING && itemDataCount < MAX_ITEMDATA) {
			itemString[itemDataCount] = (TCHAR *) lParam;
			return itemDataCount++;
		} else if (Msg == LB_SETITEMDATA && wParam < MAX_ITEMDATA) {
			itemData[wParam] = lParam;
		} else if (Msg == LB_GETITEMDATA && wParam < MAX_ITEMDATA) {
			return itemData[wParam];
		} else if (Msg == LB_GETCOUNT) {
			return itemDataCount;
		} else if (Msg == LB_GETSELCOUNT) {
			return selItemDataCount;
		} else if (Msg == LB_GETSEL && wParam < itemDataCount && wParam < MAX_ITEMDATA) {
			return selItemDataIndex[wParam];
		}
	}
	if (Msg == WM_SETICON && wParam == ICON_BIG) {
		if (lParam != NULL) {
			HANDLE hIcon = (HANDLE) lParam;
			if (hIcon->handleType == HANDLE_TYPE_ICON && hIcon->icon != NULL) {
				HBITMAP icon = hIcon->icon;
				if (icon && icon->bitmapInfoHeader && icon->bitmapBits)
					setKMLIcon(icon->bitmapInfoHeader->biWidth, icon->bitmapInfoHeader->biHeight,
					           icon->bitmapBits, icon->bitmapInfoHeader->biSizeImage);
			}
		} else {
			setKMLIcon(0, 0, NULL, 0);
		}
	}
	return NULL;
}

BOOL PostMessage(HWND handleWindow, UINT Msg, WPARAM wParam, LPARAM lParam) {
	//TODO
	if (handleWindow == hWnd && Msg == WM_COMMAND) {
		int menuCommand = (int) ((wParam & 0xffff) - 40000);
		LOGD("Menu Item %d", menuCommand);
		sendMenuItemCommand(menuCommand);
	}
	return NULL;
}


int MessageBox(HANDLE h, LPCTSTR szMessage, LPCTSTR title, int flags) {
	if (flags & MB_YESNO) {
		return IDOK;
	}

	return showAlert(szMessage, flags);
}

DWORD timeGetTime(void) {
#if defined(EMUXX) && EMUXX == 71
	// Emu71 (as in the pinned emu71android fork): WinMM timestamps are
	// monotonic milliseconds. One-second steps break the HP-71 512 Hz timer
	// scheduling (real-ROM traces stalled in DEBNCE). Other targets keep the
	// upstream behavior their frozen acceptance was recorded against.
	return (DWORD)GetTickCount64();
#else
	time_t t = time(NULL);
	return (DWORD) (t * 1000);
#endif
}

BOOL GetSystemPowerStatus(LPSYSTEM_POWER_STATUS status) {
	status->ACLineStatus = AC_LINE_ONLINE;
	return TRUE;
}


// Wave API

#ifdef __EMSCRIPTEN__
// WASM: bounded nonblocking WebAudio queue (shim/emscripten/webaudio.c).
// MM_WOM_DONE is dispatched from generation-tagged worklet read positions.
int emuweb_audio_open(HWAVEOUT hwo, LPCWAVEFORMATEX pwfx);
void emuweb_audio_close(HWAVEOUT hwo);
MMRESULT emuweb_audio_write(HWAVEOUT hwo, LPWAVEHDR pwh);
MMRESULT emuweb_audio_reset(HWAVEOUT hwo);
void emuweb_audio_set_handle(HWAVEOUT hwo);

MMRESULT waveOutPrepareHeader(HWAVEOUT hwo, LPWAVEHDR pwh, UINT cbwh) { (void)hwo; (void)pwh; (void)cbwh; return MMSYSERR_NOERROR; }
MMRESULT waveOutUnprepareHeader(HWAVEOUT hwo, LPWAVEHDR pwh, UINT cbwh) { (void)hwo; (void)pwh; (void)cbwh; return MMSYSERR_NOERROR; }
MMRESULT waveOutOpen(LPHWAVEOUT phwo, UINT uDeviceID, LPCWAVEFORMATEX pwfx, DWORD_PTR dwCallback,
                     DWORD_PTR dwInstance, DWORD fdwOpen) {
	(void)uDeviceID; (void)dwInstance; (void)fdwOpen;
	HWAVEOUT hwo = (HWAVEOUT) calloc(1, sizeof(struct _HWAVEOUT));
	if (!hwo) return MMSYSERR_ERROR;
	hwo->pwfx = (WAVEFORMATEX *) pwfx;
	hwo->uDeviceID = uDeviceID;
	hwo->dwCallback = dwCallback;
	pthread_mutex_init(&hwo->audioEngineLock, NULL);
	sem_init(&hwo->waveOutLock, 0, 20);           // bounded queue, as upstream
	if (emuweb_audio_open(hwo, pwfx) != 0) {
		sem_destroy(&hwo->waveOutLock);
		pthread_mutex_destroy(&hwo->audioEngineLock);
		free(hwo);
		return MMSYSERR_ERROR;
	}
	emuweb_audio_set_handle(hwo);
	if (phwo) *phwo = hwo;
	return MMSYSERR_NOERROR;
}
MMRESULT waveOutWrite(HWAVEOUT hwo, LPWAVEHDR pwh, UINT cbwh) { (void)cbwh; return emuweb_audio_write(hwo, pwh); }
MMRESULT waveOutGetDevCaps(UINT_PTR uDeviceID, LPWAVEOUTCAPS pwoc, UINT cbwoc) {
	(void)uDeviceID;
	if (!pwoc) return MMSYSERR_ERROR;
	WAVEOUTCAPS caps;
	memset(&caps, 0, sizeof caps);
	caps.dwFormats = WAVE_FORMAT_4M08; /* core SoundAvailable requires this */
	caps.wChannels = 1;
	memcpy(pwoc, &caps, cbwoc < sizeof caps ? cbwoc : sizeof caps);
	return MMSYSERR_NOERROR;
}
MMRESULT waveOutGetID(HWAVEOUT hwo, LPUINT puDeviceID) { (void)hwo; if (puDeviceID) *puDeviceID = 0; return MMSYSERR_NOERROR; }
MMRESULT waveOutReset(HWAVEOUT hwo) { return emuweb_audio_reset(hwo); }
MMRESULT waveOutClose(HWAVEOUT hwo) {
	emuweb_audio_close(hwo);
	sem_destroy(&hwo->waveOutLock);
	pthread_mutex_destroy(&hwo->audioEngineLock);
	free(hwo);
	return MMSYSERR_NOERROR;
}
#else

#if defined NEW_WIN32_SOUND_ENGINE
// this callback handler is called every time a buffer finishes playing
void bqPlayerCallback(SLAndroidSimpleBufferQueueItf bq, void *context) {
	WAVE_OUT_LOGD("waveOut bqPlayerCallback() bEnableSlow:%d, bKeySlow: %d, bSoundSlow: %d", bEnableSlow, bKeySlow, bSoundSlow);

	HWAVEOUT hwo = context;
	LPWAVEHDR pWaveHeaderNextToRead = NULL;

	pthread_mutex_lock(&hwo->audioEngineLock);
	if (hwo->pWaveHeaderNextToRead) {
		pWaveHeaderNextToRead = hwo->pWaveHeaderNextToRead;
		hwo->pWaveHeaderNextToRead = hwo->pWaveHeaderNextToRead->lpNext;
		if(!hwo->pWaveHeaderNextToRead) {
			hwo->pWaveHeaderNextToWrite = NULL;
		}
	}
	pthread_mutex_unlock(&hwo->audioEngineLock);

	if(pWaveHeaderNextToRead) {
		PostThreadMessage(hwo->dwCallback, MM_WOM_DONE, hwo, pWaveHeaderNextToRead);
	} else {
		WAVE_OUT_LOGD("waveOut bqPlayerCallback() Nothing to play?");
	}

	WAVE_OUT_LOGD("bqPlayerCallback() before sem_post() +1");
	sem_post(&hwo->waveOutLock); // Increment
	WAVE_OUT_LOGD("bqPlayerCallback() after sem_post() +1");
}
#else

void onPlayerDone(HWAVEOUT hwo) {
	WAVE_OUT_LOGD("waveOut onPlayerDone()");
	//PostThreadMessage(0, MM_WOM_DONE, hwo, hwo->pWaveHeaderNext);
	// Artificially replace the post message MM_WOM_DONE
	bSoundSlow = FALSE;            // no sound slow down
	bEnableSlow = TRUE;            // reenable CPU slow down possibility
}

// this callback handler is called every time a buffer finishes playing
void bqPlayerCallback(SLAndroidSimpleBufferQueueItf bq, void *context) {
	WAVE_OUT_LOGD("waveOut bqPlayerCallback()");
	HWAVEOUT hwo = context;
	if (hwo->pWaveHeaderNext != NULL) {
		LPWAVEHDR pWaveHeaderNext = hwo->pWaveHeaderNext->lpNext;
		free(hwo->pWaveHeaderNext->lpData);
		free(hwo->pWaveHeaderNext);
		hwo->pWaveHeaderNext = pWaveHeaderNext;
		if (pWaveHeaderNext != NULL) {
			WAVE_OUT_LOGD("waveOut bqPlayerCallback() bqPlayerBufferQueue->Enqueue");
			SLresult result = (*hwo->bqPlayerBufferQueue)->Enqueue(hwo->bqPlayerBufferQueue,
			                                                       pWaveHeaderNext->lpData,
			                                                       pWaveHeaderNext->dwBufferLength);
			if (SL_RESULT_SUCCESS != result) {
				WAVE_OUT_LOGD("waveOut bqPlayerCallback() Enqueue Error %d", result);
				onPlayerDone(hwo);
				// Error
				//pthread_mutex_unlock(&hwo->audioEngineLock);
//                return;
			}
//            return;
		} else {
			WAVE_OUT_LOGD("waveOut bqPlayerCallback() Nothing next, so, this is the end");
			onPlayerDone(hwo);
		}
	} else {
		WAVE_OUT_LOGD("waveOut bqPlayerCallback() Nothing to play? So, this is the end");
		onPlayerDone(hwo);
	}
}

// Timer to replace the missing bqPlayerCallback
void onPlayerDoneTimerCallback(void *context) {
	WAVE_OUT_LOGD("waveOut onPlayerDoneTimerCallback()");
	HWAVEOUT hwo = context;
	onPlayerDone(hwo);

	//TODO May be needed if an attached occurs in the future
	//jniDetachCurrentThread();
}

#endif

MMRESULT waveOutOpen(LPHWAVEOUT phwo, UINT uDeviceID, LPCWAVEFORMATEX pwfx, DWORD_PTR dwCallback,
                     DWORD_PTR dwInstance, DWORD fdwOpen) {
	WAVE_OUT_LOGD("waveOutOpen()");

	HWAVEOUT handle = (HWAVEOUT) malloc(sizeof(struct _HWAVEOUT));
	memset(handle, 0, sizeof(struct _HWAVEOUT));
	handle->pwfx = (WAVEFORMATEX *) pwfx;
	handle->uDeviceID = uDeviceID;
	handle->dwCallback = dwCallback;

	SLresult result;

	// create engine
	result = slCreateEngine(&handle->engineObject, 0, NULL, 0, NULL, NULL);
	//_ASSERT(SL_RESULT_SUCCESS == result);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() slCreateEngine error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// realize the engine
	result = (*handle->engineObject)->Realize(handle->engineObject, SL_BOOLEAN_FALSE);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() engineObject->Realize error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// get the engine interface, which is needed in order to create other objects
	result = (*handle->engineObject)->GetInterface(handle->engineObject, SL_IID_ENGINE,
	                                               &handle->engineEngine);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() engineObject->GetInterface error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// create output mix, with environmental reverb specified as a non-required interface
	const SLInterfaceID ids[1] = {SL_IID_ENVIRONMENTALREVERB};
	const SLboolean req[1] = {SL_BOOLEAN_FALSE};
	result = (*handle->engineEngine)->CreateOutputMix(handle->engineEngine,
	                                                  &handle->outputMixObject, 1, ids, req);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() engineObject->CreateOutputMix error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}
	// realize the output mix
	result = (*handle->outputMixObject)->Realize(handle->outputMixObject, SL_BOOLEAN_FALSE);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() outputMixObject->Realize error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}
	// configure audio source
	SLDataLocator_AndroidSimpleBufferQueue loc_bufq = {
			SL_DATALOCATOR_ANDROIDSIMPLEBUFFERQUEUE,   // locatorType
#if defined NEW_WIN32_SOUND_ENGINE
			//1                                          // numBuffers
			//2                                          // numBuffers
			20                                          // numBuffers
#else
			20                                          // numBuffers
#endif
	};
	SLDataFormat_PCM format_pcm = {
			SL_DATAFORMAT_PCM,             // formatType
			1,                             // numChannels
			SL_SAMPLINGRATE_8,             // samplesPerSec
			SL_PCMSAMPLEFORMAT_FIXED_16,   // bitsPerSample
			SL_PCMSAMPLEFORMAT_FIXED_16,   // containerSize
			SL_SPEAKER_FRONT_CENTER,       // channelMask
			SL_BYTEORDER_LITTLEENDIAN      // endianness
	};
	/*
	 * Enable Fast Audio when possible:  once we set the same rate to be the native, fast audio path
	 * will be triggered
	 */
	format_pcm.samplesPerSec = pwfx->nSamplesPerSec * 1000;       //sample rate in mili second
	format_pcm.bitsPerSample = pwfx->wBitsPerSample;
	format_pcm.containerSize = pwfx->wBitsPerSample;
	format_pcm.numChannels = pwfx->nChannels;

	SLDataSource audioSrc = {
			&loc_bufq,   // pLocator
			&format_pcm  // pFormat
	};

	// configure audio sink
	SLDataLocator_OutputMix loc_outmix = {
			SL_DATALOCATOR_OUTPUTMIX, // locatorType
			handle->outputMixObject           // outputMix
	};
	SLDataSink audioSnk = {
			&loc_outmix,  // pLocator
			NULL          // pFormat
	};

	/*
	 * create audio player:
	 *     fast audio does not support when SL_IID_EFFECTSEND is required, skip it
	 *     for fast audio case
	 */
	const SLInterfaceID ids2[3] = {
			SL_IID_BUFFERQUEUE,
			SL_IID_VOLUME,
			//SL_IID_EFFECTSEND,
			//SL_IID_MUTESOLO,
	};
	const SLboolean req2[3] = {
			SL_BOOLEAN_TRUE,
			SL_BOOLEAN_TRUE,
			//SL_BOOLEAN_TRUE,
			//SL_BOOLEAN_TRUE,
	};

	result = (*handle->engineEngine)->CreateAudioPlayer(handle->engineEngine,
	                                                    &handle->bqPlayerObject, &audioSrc,
	                                                    &audioSnk, 2, ids2, req2);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() engineEngine->CreateAudioPlayer error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// realize the player
	result = (*handle->bqPlayerObject)->Realize(handle->bqPlayerObject, SL_BOOLEAN_FALSE);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() bqPlayerObject->Realize error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// get the play interface
	result = (*handle->bqPlayerObject)->GetInterface(handle->bqPlayerObject, SL_IID_PLAY,
	                                                 &handle->bqPlayerPlay);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() bqPlayerObject->GetInterface SL_IID_PLAY error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// get the buffer queue interface
	result = (*handle->bqPlayerObject)->GetInterface(handle->bqPlayerObject, SL_IID_BUFFERQUEUE,
	                                                 &handle->bqPlayerBufferQueue);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() bqPlayerObject->GetInterface SL_IID_BUFFERQUEUE error: %d",
		              result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// register callback on the buffer queue
	result = (*handle->bqPlayerBufferQueue)->RegisterCallback(handle->bqPlayerBufferQueue,
	                                                          bqPlayerCallback, handle);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() bqPlayerBufferQueue->RegisterCallback error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// get the volume interface
	result = (*handle->bqPlayerObject)->GetInterface(handle->bqPlayerObject, SL_IID_VOLUME,
	                                                 &handle->bqPlayerVolume);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() bqPlayerObject->GetInterface SL_IID_VOLUME error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

	// set the player's state to playing
	result = (*handle->bqPlayerPlay)->SetPlayState(handle->bqPlayerPlay, SL_PLAYSTATE_PLAYING);
	if (result != SL_RESULT_SUCCESS) {
		WAVE_OUT_LOGD("waveOutOpen() bqPlayerObject->SetPlayState error: %d", result);
		waveOutClose(handle);
		return MMSYSERR_ERROR;
	}

#if defined NEW_WIN32_SOUND_ENGINE
	sem_init(&handle->waveOutLock, 0, 20);
#else
	struct sigevent sev;
	sev.sigev_notify = SIGEV_THREAD;
	sev.sigev_notify_function = (void (*)(
			sigval_t)) onPlayerDoneTimerCallback; //this function will be called when timer expires
	sev.sigev_value.sival_ptr = handle; //this argument will be passed to cbf
	sev.sigev_notify_attributes = NULL;
	timer_t *timer = &(handle->playerDoneTimer);
	if (timer_create(CLOCK_MONOTONIC, &sev, timer) == -1) {
		WAVE_OUT_LOGD("waveOutOpen() ERROR in timer_create");
		return NULL;
	}

	long delayInMilliseconds = 1000; // msecs
	handle->playerDoneTimerSetTimes.it_value.tv_sec = delayInMilliseconds / 1000;
	handle->playerDoneTimerSetTimes.it_value.tv_nsec = (delayInMilliseconds % 1000) * 1000000;
	handle->playerDoneTimerSetTimes.it_interval.tv_sec = 0;
	handle->playerDoneTimerSetTimes.it_interval.tv_nsec = 0;
#endif

	*phwo = handle;
	return MMSYSERR_NOERROR;
}

MMRESULT waveOutReset(HWAVEOUT hwo) {
	WAVE_OUT_LOGD("waveOutReset()");
	//TODO
	return 0;
}

MMRESULT waveOutClose(HWAVEOUT handle) {
	WAVE_OUT_LOGD("waveOutClose()");

	// destroy buffer queue audio player object, and invalidate all associated interfaces
	if (handle->bqPlayerObject != NULL) {
		(*handle->bqPlayerObject)->Destroy(handle->bqPlayerObject);
		handle->bqPlayerObject = NULL;
		handle->bqPlayerPlay = NULL;
		handle->bqPlayerBufferQueue = NULL;
		handle->bqPlayerVolume = NULL;
	}

	// destroy output mix object, and invalidate all associated interfaces
	if (handle->outputMixObject != NULL) {
		(*handle->outputMixObject)->Destroy(handle->outputMixObject);
		handle->outputMixObject = NULL;
	}

	// destroy engine object, and invalidate all associated interfaces
	if (handle->engineObject != NULL) {
		(*handle->engineObject)->Destroy(handle->engineObject);
		handle->engineObject = NULL;
		handle->engineEngine = NULL;
	}

	pthread_mutex_destroy(&handle->audioEngineLock);

#if defined NEW_WIN32_SOUND_ENGINE
	sem_destroy(&handle->waveOutLock);
#else
	onPlayerDone(handle);
	if (handle->playerDoneTimer)
		timer_delete(handle->playerDoneTimer);
#endif

	memset(handle, 0, sizeof(struct _HWAVEOUT));
	free(handle);
	return 0;
}

MMRESULT waveOutPrepareHeader(HWAVEOUT hwo, LPWAVEHDR pwh, UINT cbwh) {
	WAVE_OUT_LOGD("waveOutPrepareHeader()");
	//TODO
	return 0;
}

MMRESULT waveOutUnprepareHeader(HWAVEOUT hwo, LPWAVEHDR pwh, UINT cbwh) {
	WAVE_OUT_LOGD("waveOutUnprepareHeader()");
	//TODO
	return 0;
}

MMRESULT waveOutWrite(HWAVEOUT hwo, LPWAVEHDR pwh, UINT cbwh) {
	WAVE_OUT_LOGD("waveOutWrite()");

#if defined NEW_WIN32_SOUND_ENGINE

	WAVE_OUT_LOGD("waveOutWrite() before sem_wait() -1");
	sem_wait(&hwo->waveOutLock); // Decrement, lock if 0
	WAVE_OUT_LOGD("waveOutWrite() after sem_wait() -1");


	LPWAVEHDR pWaveHeaderNextToWriteBackup = hwo->pWaveHeaderNextToWrite;

	pthread_mutex_lock(&hwo->audioEngineLock);
	if(hwo->pWaveHeaderNextToWrite) {
		hwo->pWaveHeaderNextToWrite->lpNext = pwh;
	} else {
		hwo->pWaveHeaderNextToRead = pwh;
	}
	hwo->pWaveHeaderNextToWrite = pwh;
	pwh->lpNext = NULL;
	pthread_mutex_unlock(&hwo->audioEngineLock);

	WAVE_OUT_LOGD("waveOutWrite() bqPlayerBufferQueue->Enqueue() play right now");
	SLresult result = (*hwo->bqPlayerBufferQueue)->Enqueue(hwo->bqPlayerBufferQueue, pwh->lpData, pwh->dwBufferLength);
	if (SL_RESULT_SUCCESS != result) {
		WAVE_OUT_LOGD("waveOutWrite() bqPlayerBufferQueue->Enqueue() error: %d (SL_RESULT_BUFFER_INSUFFICIENT=7)", result);

		pthread_mutex_lock(&hwo->audioEngineLock);
		if(pWaveHeaderNextToWriteBackup) {
			hwo->pWaveHeaderNextToWrite = pWaveHeaderNextToWriteBackup;
			hwo->pWaveHeaderNextToWrite->lpNext = NULL;
			if(hwo->pWaveHeaderNextToRead == pwh) {
				hwo->pWaveHeaderNextToRead = pWaveHeaderNextToWriteBackup;
			}
		} else {
			hwo->pWaveHeaderNextToWrite = NULL;
			hwo->pWaveHeaderNextToRead = NULL;
		}
		pthread_mutex_unlock(&hwo->audioEngineLock);

		PostThreadMessage(hwo->dwCallback, MM_WOM_DONE, hwo, pwh);

		sem_post(&hwo->waveOutLock);

		return MMSYSERR_ERROR;
	}

#else

	pwh->lpNext = NULL;
	if (hwo->pWaveHeaderNext == NULL) {
		hwo->pWaveHeaderNext = pwh;
		WAVE_OUT_LOGD("waveOutWrite() bqPlayerBufferQueue->Enqueue() play right now");
		SLresult result = (*hwo->bqPlayerBufferQueue)->Enqueue(hwo->bqPlayerBufferQueue,
		                                                       pwh->lpData, pwh->dwBufferLength);
		if (SL_RESULT_SUCCESS != result) {
			WAVE_OUT_LOGD(
					"waveOutWrite() bqPlayerBufferQueue->Enqueue() error: %d (SL_RESULT_BUFFER_INSUFFICIENT=7)",
					result);
			//onPlayerDone(hwo);
			//pthread_mutex_unlock(&hwo->audioEngineLock);
			return MMSYSERR_ERROR;
		}
	} else {
		LPWAVEHDR pWaveHeaderNext = hwo->pWaveHeaderNext;
		while (pWaveHeaderNext->lpNext)
			pWaveHeaderNext = pWaveHeaderNext->lpNext;
		WAVE_OUT_LOGD("waveOutWrite() play when finishing the current one");
		pWaveHeaderNext->lpNext = pwh;
	}

	if (timer_settime(hwo->playerDoneTimer, 0, &(hwo->playerDoneTimerSetTimes), NULL) == -1) {
		WAVE_OUT_LOGD("waveOutWrite() ERROR in timer_settime (playerDoneTimerSetTimes)");
	}

#endif

	return MMSYSERR_NOERROR;
}


MMRESULT waveOutGetDevCaps(UINT_PTR uDeviceID, LPWAVEOUTCAPS pwoc, UINT cbwoc) {
	WAVE_OUT_LOGD("waveOutGetDevCaps()");
	if (pwoc) {
		pwoc->dwFormats = WAVE_FORMAT_4M08;
	}
	return MMSYSERR_NOERROR;
}

MMRESULT waveOutGetID(HWAVEOUT hwo, LPUINT puDeviceID) {
	WAVE_OUT_LOGD("waveOutGetID()");
	//TODO
	return 0;
}


#endif // __EMSCRIPTEN__

BOOL GetMessage(LPMSG lpMsg, HWND hWnd, UINT wMsgFilterMin, UINT wMsgFilterMax) {
	THREAD_LOGD("GetMessage()");
#if defined NEW_WIN32_SOUND_ENGINE
	pthread_t thId = pthread_self();
	for(int i = 0; i < MAX_CREATED_THREAD; i++) {
		HANDLE threadHandle = threads[i];
		if(threadHandle && threadHandle->threadId == thId) {
			while(TRUE) {
				pthread_mutex_lock(&threadHandle->threadMessageLock);
				if (threadHandle->threadMessageReadIndex != threadHandle->threadMessageWriteIndex) {
					if (lpMsg)
						memcpy(lpMsg, &threadHandle->threadMessages[threadHandle->threadMessageReadIndex], sizeof(MSG));
					threadHandle->threadMessageReadIndex = (threadHandle->threadMessageReadIndex + 1) % MAX_THREAD_MESSAGES;
					pthread_mutex_unlock(&threadHandle->threadMessageLock);

					if (lpMsg && lpMsg->message == WM_QUIT)
						return FALSE;
					return TRUE;
				}
				pthread_mutex_unlock(&threadHandle->threadMessageLock);

				THREAD_LOGD("GetMessage() -> WaitForSingleObject()");
				WaitForSingleObject(threadHandle->threadEventMessage, INFINITE);
			}
		}
	}

	return FALSE;
#else
	return FALSE;
#endif
}

BOOL PostThreadMessage(DWORD idThread, UINT Msg, WPARAM wParam, LPARAM lParam) {
	THREAD_LOGD("PostThreadMessage()");
#if defined NEW_WIN32_SOUND_ENGINE
	for(int i = 0; i < MAX_CREATED_THREAD; i++) {
		HANDLE threadHandle = threads[i];
		if(threadHandle && threadHandle->threadIndex == idThread) {
			pthread_mutex_lock(&threadHandle->threadMessageLock);
			int nextWriteIndex = (threadHandle->threadMessageWriteIndex + 1) % MAX_THREAD_MESSAGES;
			if (nextWriteIndex == threadHandle->threadMessageReadIndex) {
				THREAD_LOGD("PostThreadMessage() QUEUE FULL!");
				pthread_mutex_unlock(&threadHandle->threadMessageLock);
				return FALSE;
			}
			threadHandle->threadMessages[threadHandle->threadMessageWriteIndex].hwnd = NULL;
			threadHandle->threadMessages[threadHandle->threadMessageWriteIndex].message = Msg;
			threadHandle->threadMessages[threadHandle->threadMessageWriteIndex].wParam = wParam;
			threadHandle->threadMessages[threadHandle->threadMessageWriteIndex].lParam = lParam;
			threadHandle->threadMessageWriteIndex = nextWriteIndex;
			pthread_mutex_unlock(&threadHandle->threadMessageLock);

			THREAD_LOGD("PostThreadMessage() -> SetEvent()");
			SetEvent(threadHandle->threadEventMessage);
			return TRUE;
		}
	}
	return TRUE;
	//return FALSE;
#else
	return TRUE;
#endif
}

HWND CreateWindow() {
	HANDLE handle = malloc(sizeof(struct _HANDLE));
	memset(handle, 0, sizeof(struct _HANDLE));
	handle->handleType = HANDLE_TYPE_WINDOW;
	handle->windowDC = CreateCompatibleDC(NULL);
	return handle;
}

BOOL DestroyWindow(HWND hWnd) {
	memset(hWnd, 0, sizeof(struct _HANDLE));
	free(hWnd);
	return TRUE;
}

BOOL GetWindowPlacement(HWND hWnd, WINDOWPLACEMENT *lpwndpl) {
	if (lpwndpl) {
		lpwndpl->rcNormalPosition.left = 0;
		lpwndpl->rcNormalPosition.top = 0;
	}
	return TRUE;
}

BOOL SetWindowPlacement(HWND hWnd, CONST WINDOWPLACEMENT *lpwndpl) { return 0; }

extern void draw();

BOOL InvalidateRect(HWND hWnd, CONST RECT *lpRect, BOOL bErase) {
	// Update when switch the screen off
	draw(); //TODO Need a true WM_PAINT event!
	return 0;
}

BOOL AdjustWindowRect(LPRECT lpRect, DWORD dwStyle, BOOL bMenu) { return 0; }

LONG GetWindowLong(HWND hWnd, int nIndex) { return 0; }

HMENU GetMenu(HWND hWnd) { return NULL; }

int GetMenuItemCount(HMENU hMenu) { return 0; }

UINT GetMenuItemID(HMENU hMenu, int nPos) { return 0; }

HMENU GetSubMenu(HMENU hMenu, int nPos) { return NULL; }

int GetMenuString(HMENU hMenu, UINT uIDItem, LPTSTR lpString, int cchMax, UINT flags) { return 0; }

BOOL DeleteMenu(HMENU hMenu, UINT uPosition, UINT uFlags) { return FALSE; }

BOOL InsertMenu(HMENU hMenu, UINT uPosition, UINT uFlags, UINT_PTR uIDNewItem,
                LPCTSTR lpNewItem) { return FALSE; }

BOOL SetWindowPos(HWND hWnd, HWND hWndInsertAfter, int X, int Y, int cx, int cy,
                  UINT uFlags) { return 0; }

BOOL WINAPI SetWindowOrgEx(HDC hdc, int x, int y, LPPOINT lppt) {
	if (lppt) {
		lppt->x = hdc->windowOriginX;
		lppt->y = hdc->windowOriginY;
	}
	hdc->windowOriginX = x;
	hdc->windowOriginY = y;
	return TRUE;
}

// GDI
HGDIOBJ SelectObject(HDC hdc, HGDIOBJ h) {
	if (h) {
		switch (h->handleType) {
			case HGDIOBJ_TYPE_PEN:
				break;
			case HGDIOBJ_TYPE_BRUSH: {
				HBRUSH oldSelectedBrushColor = hdc->selectedBrushColor;
				hdc->selectedBrushColor = h;
				return oldSelectedBrushColor;
			}
			case HGDIOBJ_TYPE_FONT:
				break;
			case HGDIOBJ_TYPE_BITMAP: {
				HBITMAP oldSelectedBitmap = hdc->selectedBitmap;
				hdc->selectedBitmap = h;
				return oldSelectedBitmap;
			}
			case HGDIOBJ_TYPE_REGION:
				break;
			case HGDIOBJ_TYPE_PALETTE: {
				HPALETTE oldSelectedPalette = hdc->selectedPalette;
				hdc->selectedPalette = h;
				return oldSelectedPalette;
			}
			default:
				break;
		}
	}
	return NULL;
}

int GetObject(HGDIOBJ h, int c, LPVOID pv) {
	if (h) {
		switch (h->handleType) {
			case HGDIOBJ_TYPE_PEN:
				break;
			case HGDIOBJ_TYPE_BRUSH:
				break;
			case HGDIOBJ_TYPE_FONT:
				break;
			case HGDIOBJ_TYPE_BITMAP:
				if (h && c == sizeof(BITMAP) && pv) {
					BITMAP *pBITMAP = (BITMAP *) pv;
					HBITMAP hBITMAP = (HBITMAP) h;
					pBITMAP->bmType = 0;
					pBITMAP->bmWidth = hBITMAP->bitmapInfoHeader->biWidth;
					pBITMAP->bmHeight = abs(hBITMAP->bitmapInfoHeader->biHeight);
					pBITMAP->bmWidthBytes = (4 * ((hBITMAP->bitmapInfoHeader->biWidth *
					                               hBITMAP->bitmapInfoHeader->biBitCount + 31) /
					                              32));
					pBITMAP->bmPlanes = hBITMAP->bitmapInfoHeader->biPlanes;
					pBITMAP->bmBitsPixel = hBITMAP->bitmapInfoHeader->biBitCount;
					pBITMAP->bmBits = (LPVOID) hBITMAP->bitmapBits;
					return sizeof(BITMAP);
				}
				break;
			case HGDIOBJ_TYPE_REGION:
				break;
			case HGDIOBJ_TYPE_PALETTE:
				break;
			default:
				break;
		}
	}
	return 0;
}

HGDIOBJ GetCurrentObject(HDC hdc, UINT type) {
	if (hdc)
		return hdc->selectedBitmap;
	return NULL;
}

BOOL DeleteObject(HGDIOBJ ho) {
	PAINT_LOGD("PAINT DeleteObject(ho: %p)", ho);
	if (ho) {
		switch (ho->handleType) {
			case HGDIOBJ_TYPE_PALETTE: {
				PAINT_LOGD("PAINT DeleteObject() HGDIOBJ_TYPE_PALETTE");
				ho->handleType = HGDIOBJ_TYPE_INVALID;
				if (ho->paletteLog)
					free(ho->paletteLog);
				ho->paletteLog = NULL;
				free(ho);
				return TRUE;
			}
			case HGDIOBJ_TYPE_BITMAP: {
				PAINT_LOGD("PAINT DeleteObject() HGDIOBJ_TYPE_BITMAP");
				if (ho == rootBITMAP)
					return FALSE;
				ho->handleType = HGDIOBJ_TYPE_INVALID;
				if (ho->bitmapInfo)
					free((void *) ho->bitmapInfo);
				ho->bitmapInfo = NULL;
				ho->bitmapInfoHeader = NULL;
				if (ho->bitmapBits)
					free((void *) ho->bitmapBits);
				ho->bitmapBits = NULL;
				free(ho);
				return TRUE;
			}
			case HGDIOBJ_TYPE_BRUSH: {
				PAINT_LOGD("PAINT DeleteObject() HGDIOBJ_TYPE_BRUSH");
				ho->handleType = HGDIOBJ_TYPE_INVALID;
				ho->brushColor = 0;
				free(ho);
				return TRUE;
			}
			default:
				break;
		}
	}
	return FALSE;
}

HGDIOBJ GetStockObject(int i) {
	//TODO
	return NULL;
}

HPALETTE CreatePalette(CONST LOGPALETTE *plpal) {
	HGDIOBJ handle = (HGDIOBJ) malloc(sizeof(_HGDIOBJ));
	memset(handle, 0, sizeof(_HGDIOBJ));
	handle->handleType = HGDIOBJ_TYPE_PALETTE;
	if (plpal && plpal->palNumEntries >= 0 && plpal->palNumEntries <= 256) {
		size_t structSize =
				sizeof(LOGPALETTE) + sizeof(PALETTEENTRY) * (size_t) (plpal->palNumEntries - 1);
		handle->paletteLog = malloc(structSize);
		memcpy(handle->paletteLog, plpal, structSize);
	}
	return handle;
}

HPALETTE SelectPalette(HDC hdc, HPALETTE hPal, BOOL bForceBkgd) {
	if (!hdc)
		return NULL;
	HPALETTE hOldPal = hdc->selectedPalette;
	hdc->selectedPalette = hPal;
	return hOldPal;
}

UINT RealizePalette(HDC hdc) {
	if (hdc && hdc->selectedPalette) {
		PLOGPALETTE paletteLog = hdc->selectedPalette->paletteLog;
		if (paletteLog) {
			HPALETTE oldRealizedPalette = hdc->realizedPalette;
			hdc->realizedPalette = CreatePalette(paletteLog);
			if (oldRealizedPalette)
				DeleteObject(oldRealizedPalette);
		}
	}
	return 0;
}

COLORREF SetBkColor(HDC hdc, COLORREF color) {
	COLORREF backgroundColorBackup = hdc->backgroundColor;
	hdc->backgroundColor = color;
	hdc->isBackgroundColorSet = TRUE;
	return backgroundColorBackup;
}

// DC

HDC CreateCompatibleDC(HDC hdc) {
	HDC handle = (HDC) malloc(sizeof(struct _HDC));
	memset(handle, 0, sizeof(struct _HDC));
	handle->handleType = HDC_TYPE_DC;
	handle->hdcCompatible = hdc;
	handle->selectedBitmap = rootBITMAP;
	return handle;
}

HDC GetDC(HWND hWnd) {
	if (!hWnd)
		return NULL;
	return hWnd->windowDC;
}

int ReleaseDC(HWND hWnd, HDC hDC) {
	if (!hWnd)
		return NULL;
	hWnd->windowDC = NULL; //?
	return TRUE;
}

BOOL DeleteDC(HDC hdc) {
	memset(hdc, 0, sizeof(struct _HDC));
	free(hdc);
	return TRUE;
}

HBRUSH  WINAPI CreateSolidBrush(COLORREF color) {
	HGDIOBJ handle = (HGDIOBJ) malloc(sizeof(_HGDIOBJ));
	memset(handle, 0, sizeof(_HGDIOBJ));
	handle->handleType = HGDIOBJ_TYPE_BRUSH;
	handle->brushColor = color;
	return handle;
}

BOOL MoveToEx(HDC hdc, int x, int y, LPPOINT lppt) {
	//TODO
	return 0;
}

BOOL LineTo(HDC hdc, int x, int y) {
	//TODO
	return 0;
}

BOOL PatBlt(HDC hdcDest, int x, int y, int w, int h, DWORD rop) {
	PAINT_LOGD("PAINT PatBlt(hdcDest: %p, x: %d, y: %d, w: %d, h: %d, rop: 0x%08x)", hdcDest, x, y,
	           w, h, rop);

	if ((hdcDest->selectedBitmap || hdcDest->hdcCompatible == NULL) && w && h) {
		HBITMAP hBitmapDestination = NULL;
		void *pixelsDestination = NULL;
		int destinationWidth = 0;
		int destinationHeight = 0;
		float destinationStride = 0;

		JNIEnv *jniEnv = NULL;

		if (hdcDest->hdcCompatible == NULL) {
			// We update the main window

#ifdef __EMSCRIPTEN__
			// WASM: the main screen is a WebScreen buffer; JNIEnv is unused.
			destinationWidth = androidBitmapInfo.width;
			destinationHeight = androidBitmapInfo.height;
			destinationStride = androidBitmapInfo.stride;
			if (AndroidBitmap_lockPixels(NULL, bitmapMainScreen, &pixelsDestination) < 0) {
				LOGD("AndroidBitmap_lockPixels() failed!");
				return FALSE;
			}
			jniEnv = (JNIEnv *) 1;		// marker: unlockPixels below must run
#else
			jint ret;
			BOOL needDetach = FALSE;
			ret = (*java_machine)->GetEnv(java_machine, (void **) &jniEnv, JNI_VERSION_1_6);
			if (ret == JNI_EDETACHED) {
				// GetEnv: not attached
				ret = (*java_machine)->AttachCurrentThread(java_machine, &jniEnv, NULL);
				if (ret == JNI_OK) {
					needDetach = TRUE;
				}
			}

			destinationWidth = androidBitmapInfo.width;
			destinationHeight = androidBitmapInfo.height;

			destinationStride = androidBitmapInfo.stride;

//	        RECT newRectangleToUpdate;
//	        newRectangleToUpdate.left = x;
//	        newRectangleToUpdate.top = y;
//	        newRectangleToUpdate.right = x + w;
//	        newRectangleToUpdate.bottom = y + h;
//	        UnionRect(&mainViewRectangleToUpdate, &mainViewRectangleToUpdate, &newRectangleToUpdate);

			if ((ret = AndroidBitmap_lockPixels(jniEnv, bitmapMainScreen, &pixelsDestination)) <
			    0) {
				LOGD("AndroidBitmap_lockPixels() failed ! error=%d", ret);
				return FALSE;
			}
#endif
		} else {
			hBitmapDestination = hdcDest->selectedBitmap;
			pixelsDestination = (void *) hBitmapDestination->bitmapBits;

			destinationWidth = hBitmapDestination->bitmapInfoHeader->biWidth;
			destinationHeight = abs(hBitmapDestination->bitmapInfoHeader->biHeight);

			destinationStride = (float) (4 * ((destinationWidth *
			                                   hBitmapDestination->bitmapInfoHeader->biBitCount +
			                                   31) / 32));
		}

		x -= hdcDest->windowOriginX;
		y -= hdcDest->windowOriginY;

		HPALETTE palette = hdcDest->realizedPalette;
		if (!palette)
			palette = hdcDest->selectedPalette;
		PALETTEENTRY *palPalEntry =
				palette && palette->paletteLog && palette->paletteLog->palPalEntry ?
				palette->paletteLog->palPalEntry : NULL;

		COLORREF brushColor = 0xFF000000; // 0xAABBGGRR
		if (hdcDest->selectedBrushColor) {
			brushColor = hdcDest->selectedBrushColor->brushColor;
		}

		// A positive-height DIB starts at the bottom. The screen starts at the top.
		BOOL bottomUp = hBitmapDestination && hBitmapDestination->bitmapInfoHeader->biHeight > 0;
		for (int currentY = y; currentY < y + h; currentY++) {
			int row = bottomUp ? destinationHeight - 1 - currentY : currentY;
			for (int currentX = x; currentX < x + w; currentX++) {
				BYTE *destinationPixel =
						pixelsDestination + (int) (destinationStride * row + 4.0 * currentX);

				// -> ARGB_8888
				switch (rop) {
					case DSTINVERT:
						destinationPixel[0] = (BYTE) (255 - destinationPixel[0]);
						destinationPixel[1] = (BYTE) (255 - destinationPixel[1]);
						destinationPixel[2] = (BYTE) (255 - destinationPixel[2]);
						destinationPixel[3] = 255;
						break;
					case BLACKNESS:
						destinationPixel[0] = palPalEntry[0].peRed;
						destinationPixel[1] = palPalEntry[0].peGreen;
						destinationPixel[2] = palPalEntry[0].peBlue;
						destinationPixel[3] = 255;
						break;
					case WHITENESS:
						destinationPixel[0] = 255; //palPalEntry[1].peRed;
						destinationPixel[1] = 255; //palPalEntry[1].peGreen;
						destinationPixel[2] = 255; //palPalEntry[1].peBlue;
						destinationPixel[3] = 255;
						break;
					case PATCOPY:
						// 0xAABBGGRR
						*((UINT *) destinationPixel) = brushColor;
						break;
					default:
						break;
				}
			}
		}

		if (jniEnv)
			AndroidBitmap_unlockPixels(jniEnv, bitmapMainScreen);
	}
	return 0;
}

#define ROP_PSDPxax 0x00B8074A                // ternary ROP
#define ROP_PDSPxax 0x00D80745

BOOL BitBlt(HDC hdc, int x, int y, int cx, int cy, HDC hdcSrc, int x1, int y1, DWORD rop) {
	if (hdcSrc && hdcSrc->selectedBitmap) {
		HBITMAP hBitmap = hdcSrc->selectedBitmap;
		int sourceWidth = hBitmap->bitmapInfoHeader->biWidth;
		int sourceHeight = abs(hBitmap->bitmapInfoHeader->biHeight);
		return StretchBlt(hdc, x, y, cx, cy, hdcSrc, x1, y1, min(cx, sourceWidth),
		                  min(cy, sourceHeight), rop);
	}
	return FALSE;
}

int SetStretchBltMode(HDC hdc, int mode) {
	//TODO
	return 0;
}

BOOL
StretchBlt(HDC hdcDest, int xDest, int yDest, int wDest, int hDest, HDC hdcSrc, int xSrc, int ySrc,
           int wSrc, int hSrc, DWORD rop) {
	PAINT_LOGD(
			"PAINT StretchBlt(hdcDest: %p, xDest: %d, yDest: %d, wDest: %d, hDest: %d, hdcSrc: %p, xSrc: %d, ySrc: %d, wSrc: %d, hSrc: %d, rop: 0x%08x)",
			hdcDest, xDest, yDest, wDest, hDest, hdcSrc, xSrc, ySrc, wSrc, hSrc, rop);

	if (hdcDest && hdcSrc
	    && (hdcDest->selectedBitmap || hdcDest->hdcCompatible == NULL)
	    && hdcSrc->selectedBitmap && hDest && hSrc) {

		HBITMAP hBitmapSource = hdcSrc->selectedBitmap;
		void *pixelsSource = (void *) hBitmapSource->bitmapBits;

		HBITMAP hBitmapDestination = NULL;
		void *pixelsDestination = NULL;
		int destinationBitCount = 8;

		BOOL sourceTopDown = hBitmapSource->bitmapInfoHeader->biHeight < 0;
		BOOL destinationTopDown = FALSE;

		int sourceWidth = hBitmapSource->bitmapInfoHeader->biWidth;
		int sourceHeight = abs(hBitmapSource->bitmapInfoHeader->biHeight); // Can be < 0
		int destinationWidth = 0;
		int destinationHeight = 0;

		UINT sourceBitCount = hBitmapSource->bitmapInfoHeader->biBitCount;
		int sourceStride =
				4 * ((sourceWidth * hBitmapSource->bitmapInfoHeader->biBitCount + 31) / 32);
		int destinationStride = 0;

		JNIEnv *jniEnv = NULL;
		jint ret;

		if (hdcDest->hdcCompatible == NULL) {
			// We update the main window
#ifdef __EMSCRIPTEN__
			// WASM: the main screen is a WebScreen buffer; JNIEnv is unused.
			destinationWidth = androidBitmapInfo.width;
			destinationHeight = androidBitmapInfo.height;
			destinationBitCount = 32;
			destinationStride = androidBitmapInfo.stride;

			destinationTopDown = TRUE;

			if (AndroidBitmap_lockPixels(NULL, bitmapMainScreen, &pixelsDestination) < 0) {
				LOGD("AndroidBitmap_lockPixels() failed!");
				return FALSE;
			}
			jniEnv = (JNIEnv *) 1;		// marker: unlockPixels below must run
#else
			BOOL needDetach = FALSE;
			ret = (*java_machine)->GetEnv(java_machine, (void **) &jniEnv, JNI_VERSION_1_6);
			if (ret == JNI_EDETACHED) {
				// GetEnv: not attached
				ret = (*java_machine)->AttachCurrentThread(java_machine, &jniEnv, NULL);
				if (ret == JNI_OK) {
					needDetach = TRUE;
				}
			}

			destinationWidth = androidBitmapInfo.width;
			destinationHeight = androidBitmapInfo.height;
			destinationBitCount = 32;
			destinationStride = androidBitmapInfo.stride;

			destinationTopDown = TRUE;

//	        RECT newRectangleToUpdate;
//	        newRectangleToUpdate.left = xDest;
//	        newRectangleToUpdate.top = yDest;
//	        newRectangleToUpdate.right = xDest + wDest;
//	        newRectangleToUpdate.bottom = yDest + hDest;
//	        UnionRect(&mainViewRectangleToUpdate, &mainViewRectangleToUpdate, &newRectangleToUpdate);

			if ((ret = AndroidBitmap_lockPixels(jniEnv, bitmapMainScreen, &pixelsDestination)) <
			    0) {
				LOGD("AndroidBitmap_lockPixels() failed ! error=%d", ret);
				return FALSE;
			}
#endif
		} else {
			hBitmapDestination = hdcDest->selectedBitmap;
			pixelsDestination = (void *) hBitmapDestination->bitmapBits;

			destinationWidth = hBitmapDestination->bitmapInfoHeader->biWidth;
			destinationHeight = abs(hBitmapDestination->bitmapInfoHeader->biHeight);
			destinationTopDown = hBitmapDestination->bitmapInfoHeader->biHeight < 0;
			destinationBitCount = hBitmapDestination->bitmapInfoHeader->biBitCount;
			destinationStride = 4 * ((destinationWidth *
			                          hBitmapDestination->bitmapInfoHeader->biBitCount + 31) / 32);
		}

		xDest -= hdcDest->windowOriginX;
		yDest -= hdcDest->windowOriginY;

		//LOGD("StretchBlt(%p, x:%d, y:%d, w:%d, h:%d, %08x, x:%d, y:%d, w:%d, h:%d) -> sourceBitCount: %d", hdcDest->hdcCompatible, xDest, yDest, wDest, hDest, hdcSrc, xSrc, ySrc, wSrc, hSrc, sourceBitCount);

		HPALETTE palette = hdcSrc->realizedPalette;
		if (!palette)
			palette = hdcSrc->selectedPalette;
		PALETTEENTRY *palPalEntry =
				palette && palette->paletteLog && palette->paletteLog->palPalEntry ?
				palette->paletteLog->palPalEntry : NULL;
		if (!palPalEntry && sourceBitCount <= 8 && hBitmapSource->bitmapInfoHeader->biClrUsed > 0) {
			palPalEntry = (PALETTEENTRY *) hBitmapSource->bitmapInfo->bmiColors;
		}
		COLORREF brushColor = 0xFF000000; // 0xAABBGGRR
		if (hdcDest->selectedBrushColor) {
			brushColor = hdcDest->selectedBrushColor->brushColor;
		}
		COLORREF backgroundColor = 0xFF000000; // 0xAABBGGRR
		if (sourceBitCount > 1 && destinationBitCount == 1 && hdcSrc->isBackgroundColorSet) {
			backgroundColor = hdcSrc->backgroundColor;
		} else if (sourceBitCount == 1 && destinationBitCount > 1 &&
		           hdcDest->isBackgroundColorSet) {
			backgroundColor = hdcDest->backgroundColor;
		}

		if (hdcDest->clipActive && wDest > 0 && hDest > 0) {
            RECT dest = {xDest, yDest, xDest + wDest, yDest + hDest}, visible;
            if (!IntersectRect(&visible, &dest, &hdcDest->clip)) {
                if (jniEnv) AndroidBitmap_unlockPixels(jniEnv, bitmapMainScreen);
                return TRUE;
            }
            int right = xSrc + (visible.right - xDest) * wSrc / wDest;
            int bottom = ySrc + (visible.bottom - yDest) * hSrc / hDest;
            xSrc += (visible.left - xDest) * wSrc / wDest;
            ySrc += (visible.top - yDest) * hSrc / hDest;
            wSrc = right - xSrc; hSrc = bottom - ySrc;
            xDest = visible.left; yDest = visible.top;
            wDest = visible.right - xDest; hDest = visible.bottom - yDest;
        }
        BOOL changed = StretchBltInternal(xDest, yDest, wDest, hDest,
		                   pixelsDestination, destinationBitCount, destinationStride,
		                   destinationWidth, destinationHeight,
		                   xSrc, ySrc, wSrc, hSrc,
		                   pixelsSource, sourceBitCount, sourceStride, sourceWidth, sourceHeight,
		                   rop, sourceTopDown, destinationTopDown, palPalEntry, brushColor,
		                   backgroundColor);

		if (jniEnv && hdcDest->hdcCompatible == NULL &&
#ifdef __EMSCRIPTEN__
            changed &&
#endif
		    (ret = AndroidBitmap_unlockPixels(jniEnv, bitmapMainScreen)) < 0) {
			LOGD("AndroidBitmap_unlockPixels() failed ! error=%d", ret);
			return FALSE;
		}

		return TRUE;
	}
	return FALSE;
}

BOOL StretchBltInternal(int xDest, int yDest, int wDest, int hDest,
                        const void *pixelsDestination, int destinationBitCount,
                        int destinationStride, int destinationWidth, int destinationHeight,
                        int xSrc, int ySrc, int wSrc, int hSrc,
                        const void *pixelsSource, UINT sourceBitCount, int sourceStride,
                        int sourceWidth, int sourceHeight,
                        DWORD rop, BOOL sourceTopDown, BOOL destinationTopDown,
                        const PALETTEENTRY *palPalEntry, COLORREF brushColor,
                        COLORREF backgroundColor) {
	// Adaptive artwork and pressed keys are already RGBA. Copy equal-size
	// regions by row, preserving the DIB's bottom-up storage order.
	if (rop == SRCCOPY && sourceBitCount == 32 && destinationBitCount == 32 &&
	    pixelsSource != pixelsDestination && wDest == wSrc && hDest == hSrc &&
	    wDest > 0 && hDest > 0 &&
	    xDest >= 0 && yDest >= 0 && xSrc >= 0 && ySrc >= 0 &&
	    wDest <= destinationWidth - xDest && hDest <= destinationHeight - yDest &&
	    wSrc <= sourceWidth - xSrc && hSrc <= sourceHeight - ySrc) {
		BOOL changed = FALSE;
#ifdef __EMSCRIPTEN__
		BOOL compare = emuScreenCompareRows();
#else
		BOOL compare = FALSE;
#endif
		for (int row = 0; row < hDest; row++) {
			int from = sourceTopDown ? ySrc + row : sourceHeight - 1 - ySrc - row;
			int to = destinationTopDown ? yDest + row : destinationHeight - 1 - yDest - row;
			BYTE *dest = (BYTE *)pixelsDestination + (size_t)to * destinationStride + xDest * 4;
			const BYTE *source = (const BYTE *)pixelsSource + (size_t)from * sourceStride + xSrc * 4;
			size_t bytes = (size_t)wDest * 4;
			if (compare && !changed && !memcmp(dest,source,bytes)) continue;
			memcpy(dest,source,bytes);
			changed = TRUE;
		}
		return changed;
	}

	int dst_maxx = xDest + wDest;
	int dst_maxy = yDest + hDest;

	if (xDest < 0) {
		wDest += xDest;
		xDest = 0;
	}
	if (yDest < 0) {
		hDest += yDest;
		yDest = 0;
	}
	if (dst_maxx > destinationWidth)
		dst_maxx = destinationWidth;
	if (dst_maxy > destinationHeight)
		dst_maxy = destinationHeight;

	int src_cury, dst_cury;
	for (int y = yDest; y < dst_maxy; y++) {
		if (sourceTopDown)
			src_cury = ySrc + (y - yDest) * hSrc / hDest; // Source top-down
		else
			src_cury = sourceHeight - 1 - (ySrc + (y - yDest) * hSrc / hDest); // Source bottom-up
		if (src_cury < 0 || src_cury >= sourceHeight)
			continue;
		if (destinationTopDown)
			dst_cury = y; // Destination top-down
		else
			dst_cury = destinationHeight - 1 - y; // Destination bottom-up

		BYTE parity = (BYTE) xSrc;
		for (int x = xDest; x < dst_maxx; x++, parity++) {
			int src_curx = xSrc + (x - xDest) * wSrc / wDest;
			if (src_curx < 0 || src_curx >= sourceWidth)
				continue;

			BYTE *sourcePixelBase = pixelsSource + sourceStride * src_cury;
			BYTE *destinationPixelBase = pixelsDestination + destinationStride * dst_cury;

			COLORREF sourceColor = 0xFF000000;
			BYTE *sourceColorPointer = (BYTE *) &sourceColor;

			switch (sourceBitCount) {
				case 1: {
					//TODO https://devblogs.microsoft.com/oldnewthing/?p=29013
					// When blitting from a monochrome DC to a color DC,
					// the color black in the source turns into the destination’s text color,
					// and the color white in the source turns into the destination’s background
					// color.
					BYTE *sourcePixel = sourcePixelBase + ((UINT) src_curx >> (UINT) 3);
					UINT bitNumber = (UINT) (7 - (src_curx % 8));
					if (*sourcePixel & ((UINT) 1 << bitNumber)) {
						// Monochrome 1=White
						sourceColorPointer[0] = 255;
						sourceColorPointer[1] = 255;
						sourceColorPointer[2] = 255;
					} else {
						// Monochrome 0=Black
						sourceColorPointer[0] = 0;
						sourceColorPointer[1] = 0;
						sourceColorPointer[2] = 0;
					}
					sourceColorPointer[3] = 255;
					break;
				}
				case 4: {
					int currentXBytes = ((sourceBitCount >> (UINT) 2) * src_curx) >> (UINT) 1;
					BYTE *sourcePixel = sourcePixelBase + currentXBytes;
					BYTE colorIndex = (parity & (BYTE) 0x1 ? sourcePixel[0] & (BYTE) 0x0F :
					                   sourcePixel[0] >> (UINT) 4);
					if (palPalEntry) {
						sourceColorPointer[0] = palPalEntry[colorIndex].peBlue;
						sourceColorPointer[1] = palPalEntry[colorIndex].peGreen;
						sourceColorPointer[2] = palPalEntry[colorIndex].peRed;
						sourceColorPointer[3] = 255;
					} else {
						sourceColorPointer[0] = colorIndex;
						sourceColorPointer[1] = colorIndex;
						sourceColorPointer[2] = colorIndex;
						sourceColorPointer[3] = 255;
					}
					break;
				}
				case 8: {
					BYTE *sourcePixel = sourcePixelBase + src_curx;
					BYTE colorIndex = sourcePixel[0];
					if (palPalEntry) {
						sourceColorPointer[0] = palPalEntry[colorIndex].peBlue;
						sourceColorPointer[1] = palPalEntry[colorIndex].peGreen;
						sourceColorPointer[2] = palPalEntry[colorIndex].peRed;
						sourceColorPointer[3] = 255;
					} else {
						sourceColorPointer[0] = colorIndex;
						sourceColorPointer[1] = colorIndex;
						sourceColorPointer[2] = colorIndex;
						sourceColorPointer[3] = 255;
					}
					break;
				}
				case 24: {
					BYTE *sourcePixel = sourcePixelBase + 3 * src_curx;
					sourceColorPointer[0] = sourcePixel[2];
					sourceColorPointer[1] = sourcePixel[1];
					sourceColorPointer[2] = sourcePixel[0];
					sourceColorPointer[3] = 255;
					break;
				}
				case 32: {
					BYTE *sourcePixel = sourcePixelBase + 4 * src_curx;
					memcpy(sourceColorPointer, sourcePixel, 4);
					break;
				}
				default:
					break;
			}

			switch (destinationBitCount) {
				case 1: {
					//TODO https://devblogs.microsoft.com/oldnewthing/?p=29013
					// If you blit from a color DC to a monochrome DC,
					// then all pixels in the source that are equal to the background color
					// will turn white, and all other pixels will turn black.
					// In other words, GDI considers a monochrome bitmap to be
					// black pixels on a white background.
					BYTE *destinationPixel = destinationPixelBase + (x >> 3);
					UINT bitNumber = (UINT) (7 - (x % 8));
					if ((backgroundColor & 0xFFFFFF) == (sourceColor & 0xFFFFFF)) {
						*destinationPixel |= (1 << bitNumber); // 1 White
					} else {
						*destinationPixel &= ~(1 << bitNumber); // 0 Black
					}
					break;
				}
				case 4: {
					//TODO
					break;
				}
				case 8: {
					//TODO
					break;
				}
				case 24: {
					BYTE *destinationPixel = destinationPixelBase + 3 * x;
					destinationPixel[0] = sourceColorPointer[0];
					destinationPixel[1] = sourceColorPointer[1];
					destinationPixel[2] = sourceColorPointer[2];
					break;
				}
				case 32: {
					BYTE *destinationPixel = destinationPixelBase + 4 * x;
					// https://docs.microsoft.com/en-us/windows/desktop/gdi/ternary-raster-operations
					// http://www.qnx.com/developers/docs/6.4.1/gf/dev_guide/api/gf_context_set_rop.html
					if (rop == ROP_PDSPxax) { // P ^ (D & (S ^ P))
						UINT destination = *((UINT *) destinationPixel);
						*((UINT *) destinationPixel) =
								(brushColor ^ (destination & (sourceColor ^ brushColor))) |
								0xFF000000;
					} else if (rop == ROP_PSDPxax) { // P ^ (S & (D ^ P))
						UINT destination = *((UINT *) destinationPixel);
						*((UINT *) destinationPixel) =
								(brushColor ^ (sourceColor & (destination ^ brushColor))) |
								0xFF000000;
					} else if (rop == SRCAND) { // dest = source AND dest
						UINT destination = *((UINT *) destinationPixel);
						*((UINT *) destinationPixel) = (sourceColor & destination) | 0xFF000000;
					} else
						*((UINT *) destinationPixel) = sourceColor;
					break;
				}
				default:
					break;
			}
		}
	}
	return TRUE;
}

UINT SetDIBColorTable(HDC hdc, UINT iStart, UINT cEntries, CONST RGBQUAD *prgbq) {
	if (!hdc || !prgbq) return 0;
	// Adaptive artwork uses a true-color background and needs no logical
	// palette. The indexed LCD still owns its DIB color table.
	HBITMAP bitmap = hdc->selectedBitmap;
	UINT copied = 0;
	if (bitmap && bitmap->bitmapInfo && bitmap->bitmapInfoHeader->biBitCount <= 8) {
		UINT count = bitmap->bitmapInfoHeader->biClrUsed;
		if (iStart < count) {
			copied = min(cEntries, count - iStart);
			memcpy(bitmap->bitmapInfo->bmiColors + iStart, prgbq, copied * sizeof(RGBQUAD));
		}
	}
	if (prgbq
	    && hdc && hdc->realizedPalette && hdc->realizedPalette->paletteLog &&
	    hdc->realizedPalette->paletteLog->palPalEntry
	    && hdc->realizedPalette->paletteLog->palNumEntries > 0 &&
	    iStart < hdc->realizedPalette->paletteLog->palNumEntries) {
		PALETTEENTRY *palPalEntry = hdc->realizedPalette->paletteLog->palPalEntry;
		UINT count = min(cEntries, hdc->realizedPalette->paletteLog->palNumEntries - iStart);
		for (UINT j = 0; j < count; j++) {
			UINT i = iStart + j;
			palPalEntry[i].peRed = prgbq[j].rgbRed;
			palPalEntry[i].peGreen = prgbq[j].rgbGreen;
			palPalEntry[i].peBlue = prgbq[j].rgbBlue;
			palPalEntry[i].peFlags = 0;
		}
	}
	return copied;
}

HBITMAP CreateBitmap(int nWidth, int nHeight, UINT nPlanes, UINT nBitCount, CONST VOID *lpBits) {
	PAINT_LOGD("PAINT CreateBitmap()");

	HGDIOBJ newHBITMAP = (HGDIOBJ) malloc(sizeof(_HGDIOBJ));
	memset(newHBITMAP, 0, sizeof(_HGDIOBJ));
	newHBITMAP->handleType = HGDIOBJ_TYPE_BITMAP;

	BITMAPINFO *newBitmapInfo = malloc(sizeof(BITMAPINFO));
	memset(newBitmapInfo, 0, sizeof(BITMAPINFO));
	newBitmapInfo->bmiHeader.biBitCount = (WORD) nBitCount;
	newBitmapInfo->bmiHeader.biClrUsed = 0;
	newBitmapInfo->bmiHeader.biWidth = nWidth;
	newBitmapInfo->bmiHeader.biHeight = nHeight;
	newBitmapInfo->bmiHeader.biPlanes = (WORD) nPlanes;
	newHBITMAP->bitmapInfo = newBitmapInfo;
	newHBITMAP->bitmapInfoHeader = (BITMAPINFOHEADER *) newBitmapInfo;

	size_t stride = (size_t) (4 * ((newBitmapInfo->bmiHeader.biWidth *
	                                newBitmapInfo->bmiHeader.biBitCount + 31) / 32));
	size_t size = abs(newBitmapInfo->bmiHeader.biHeight) * stride;
	newBitmapInfo->bmiHeader.biSizeImage = (DWORD) size;
	VOID *bitmapBits = malloc(size);
	memset(bitmapBits, 0, size);
	newHBITMAP->bitmapBits = bitmapBits;
	return newHBITMAP;
}

// RLE decode from Christoph Giesselink in FILES.C from Emu48forPocketPC v125
#define WIDTHBYTES(bits) ((((bits) + 31) / 32) * 4)

typedef struct _BmpFile {
	DWORD dwPos;                            // actual reading pos
	DWORD dwFileSize;                        // file size
	LPBYTE pbyFile;                            // buffer
} BMPFILE, FAR *LPBMPFILE, *PBMPFILE;

static BOOL ReadRleBmpByte(LPBMPFILE pBmp, BYTE *n) {
	// outside BMP file
	if (pBmp->dwPos >= pBmp->dwFileSize)
		return TRUE;

	*n = pBmp->pbyFile[pBmp->dwPos++];
	return FALSE;
}

static BOOL DecodeRleBmp(LPBYTE ppvBits, BITMAPINFOHEADER CONST *lpbi, LPBMPFILE pBmp) {
	BYTE byLength, byColorIndex;
	DWORD dwPos, dwRow, dwSizeImage, dwPixelPerLine;
	BOOL bDecoding;

	_ASSERT(ppvBits != NULL);                // destination
	_ASSERT(lpbi != NULL);                    // BITMAPINFOHEADER
	_ASSERT(pBmp != NULL);                    // bitmap data

	// valid bit count for RLE bitmaps
	_ASSERT(lpbi->biBitCount == 4 || lpbi->biBitCount == 8);

	// wrong bit count for compressed bitmap or top-down bitmap
	if ((lpbi->biBitCount != 4 && lpbi->biBitCount != 8) || lpbi->biHeight < 0)
		return TRUE;

	bDecoding = TRUE;                        // RLE decoder running
	dwPos = dwRow = 0;                        // reset absolute position and row counter

	// image size
	_ASSERT(lpbi->biHeight >= 0);
	dwSizeImage = WIDTHBYTES((DWORD) lpbi->biWidth * lpbi->biBitCount) * lpbi->biHeight;

	ZeroMemory(ppvBits, dwSizeImage);        // clear bitmap

	// image size in pixel
	dwSizeImage *= (8 / lpbi->biBitCount);

	// no. of pixels per line
	dwPixelPerLine = dwSizeImage / lpbi->biHeight;

	do {
		// length information is WORD aligned
		_ASSERT(((DWORD) &pBmp->pbyFile[pBmp->dwPos] % sizeof(WORD)) == 0);
		if (ReadRleBmpByte(pBmp, &byLength)) return TRUE;
		if (ReadRleBmpByte(pBmp, &byColorIndex)) return TRUE;

		if (byLength)                        // length information
		{
			// check for buffer overflow
			if (dwPos + byLength > dwSizeImage) {
				// write rest of data until buffer full
				byLength = (dwPos > dwSizeImage) ? 0 : (BYTE) (dwSizeImage - dwPos);
				bDecoding = FALSE;            // abort
			}

			if (lpbi->biBitCount == 4)        // RLE4
			{
				BYTE byColor[2];
				UINT s, d;

				// split into upper/lower nibble
				byColor[0] = byColorIndex >> 4;
				byColor[1] = byColorIndex & 0x0F;

				s = 0;                        // source nibble selector [0/1]
				d = (~dwPos & 1) * 4;        // destination shift [0/4]

				while (byLength-- > 0) {
					// write nibble to memory
					_ASSERT((byColor[s] & 0xF0) == 0);
					ppvBits[dwPos++ / 2] |= (byColor[s] << d);
					s ^= 1;                    // next source nibble
					d ^= 4;                    // next destination shift
				}
			} else                            // RLE8
			{
				while (byLength-- > 0)
					ppvBits[dwPos++] = byColorIndex;
			}
		} else                                // escape sequence
		{
			switch (byColorIndex) {
				case 0: // End of Line
					dwPos = ++dwRow * dwPixelPerLine;
					break;
				case 1: // End of Bitmap
					bDecoding = FALSE;
					break;
				case 2: // Delta
					// column offset
					if (ReadRleBmpByte(pBmp, &byColorIndex)) return TRUE;
					dwPos += byColorIndex;
					// row offset
					if (ReadRleBmpByte(pBmp, &byColorIndex)) return TRUE;
					dwRow += byColorIndex;
					dwPos += dwPixelPerLine * byColorIndex;
					break;
				default: // absolute mode
					// check for buffer overflow
					if (dwPos + byColorIndex > dwSizeImage) {
						// write rest of data until buffer full
						byColorIndex = (dwPos > dwSizeImage) ? 0 : (BYTE) (dwSizeImage - dwPos);
						bDecoding = FALSE;        // abort
					}

					if (lpbi->biBitCount == 4)    // RLE4
					{
						BYTE byColor, byColorPair;
						UINT s, d;

						d = (~dwPos & 1) * 4;    // destination shift [0/4]

						for (s = 0; s < byColorIndex; ++s) {
							if ((s & 1) == 0)    // upper nibble
							{
								// fetch color pair
								if (ReadRleBmpByte(pBmp, &byColorPair)) return TRUE;

								// get upper nibble
								byColor = (byColorPair >> 4);
							} else                // lower nibble
							{
								// get lower nibble
								byColor = (byColorPair & 0x0F);
							}

							// write nibble to memory
							_ASSERT((byColor & 0xF0) == 0);
							ppvBits[dwPos++ / 2] |= (byColor << d);
							d ^= 4;                // next destination shift
						}

						// for odd byte length detection
						byColorIndex = (++byColorIndex) >> 1;
					} else                        // RLE8
					{
						if (pBmp->dwPos + byColorIndex > pBmp->dwFileSize) return TRUE;
						CopyMemory(ppvBits + dwPos, &pBmp->pbyFile[pBmp->dwPos], byColorIndex);
						dwPos += byColorIndex;
						pBmp->dwPos += byColorIndex;
					}
					// word align on odd byte length
					if (byColorIndex & 1) ++pBmp->dwPos;
					break;
			}
		}
	} while (bDecoding);
	return FALSE;
}

HBITMAP CreateDIBitmap(HDC hdc, CONST BITMAPINFOHEADER *pbmih, DWORD flInit, CONST VOID *pjBits,
                       CONST BITMAPINFO *pbmi, UINT iUsage) {
	PAINT_LOGD("PAINT CreateDIBitmap()");

	HGDIOBJ newHBITMAP = (HGDIOBJ) malloc(sizeof(_HGDIOBJ));
	memset(newHBITMAP, 0, sizeof(_HGDIOBJ));
	newHBITMAP->handleType = HGDIOBJ_TYPE_BITMAP;

	size_t bitmapInfoSize = sizeof(BITMAPINFOHEADER) + sizeof(RGBQUAD) * DibNumColors(&pbmi->bmiHeader);
	BITMAPINFO *newBitmapInfo = malloc(bitmapInfoSize);
	memcpy(newBitmapInfo, pbmi, bitmapInfoSize);
	newHBITMAP->bitmapInfo = newBitmapInfo;
	newHBITMAP->bitmapInfoHeader = (BITMAPINFOHEADER *) newBitmapInfo;

	if (flInit == CBM_INIT && pjBits) {
		VOID *bitmapBits = NULL;
		if (iUsage == DIB_RGB_COLORS) {
			switch (pbmi->bmiHeader.biCompression) {
				case BI_RLE4:
				case BI_RLE8: {

					// Destination
					BOOL bErr;
					newBitmapInfo->bmiHeader.biCompression = BI_RGB;
					size_t stride = (size_t) (4 * ((newBitmapInfo->bmiHeader.biWidth *
					                                newBitmapInfo->bmiHeader.biBitCount + 31) /
					                               32));
					size_t size = abs(newBitmapInfo->bmiHeader.biHeight) * stride;
					bitmapBits = malloc(size);
					BMPFILE Bmp;
					int bitOffset = sizeof(BITMAPINFOHEADER) +
					                (pbmi->bmiHeader.biCompression == BI_BITFIELDS ? 3 *
					                                                                 sizeof(DWORD) :
					                 DibNumColors(&pbmi->bmiHeader) * sizeof(RGBQUAD));

					Bmp.pbyFile = ((LPBYTE) &pbmi->bmiHeader) + bitOffset;
					Bmp.dwPos = 0;
					Bmp.dwFileSize = -1; //size;

					bErr = DecodeRleBmp(
							/* Destination */ bitmapBits,
							/* Destination header */ &newBitmapInfo->bmiHeader,
							/* Source */ &Bmp);
					break;
				}
				case BI_RGB:
				case BI_BITFIELDS: {
					// We consider the source and destination dib with the same format
					size_t stride = (size_t) (4 * ((newBitmapInfo->bmiHeader.biWidth *
					                                newBitmapInfo->bmiHeader.biBitCount + 31) /
					                               32));
					size_t size = newBitmapInfo->bmiHeader.biSizeImage ?
					              newBitmapInfo->bmiHeader.biSizeImage :
					              abs(newBitmapInfo->bmiHeader.biHeight) * stride;
					bitmapBits = malloc(size);
					memcpy(bitmapBits, pjBits, size);
					break;
				}
			}
		}
		newHBITMAP->bitmapBits = bitmapBits;
	}
	return newHBITMAP;
}

HBITMAP
CreateDIBSection(HDC hdc, CONST BITMAPINFO *pbmi, UINT usage, VOID **ppvBits, HANDLE hSection,
                 DWORD offset) {
	PAINT_LOGD("PAINT CreateDIBSection()");

	HGDIOBJ newHBITMAP = (HGDIOBJ) malloc(sizeof(_HGDIOBJ));
	memset(newHBITMAP, 0, sizeof(_HGDIOBJ));
	newHBITMAP->handleType = HGDIOBJ_TYPE_BITMAP;

	size_t bitmapInfoSize = sizeof(BITMAPINFOHEADER) + sizeof(RGBQUAD) * DibNumColors(&pbmi->bmiHeader);
	BITMAPINFO *newBitmapInfo = malloc(bitmapInfoSize);
	memcpy(newBitmapInfo, pbmi, bitmapInfoSize);
	newHBITMAP->bitmapInfo = newBitmapInfo;
	newHBITMAP->bitmapInfoHeader = (BITMAPINFOHEADER *) newBitmapInfo;

	// For DIB_RGB_COLORS only
	size_t stride = (size_t) (4 * ((newBitmapInfo->bmiHeader.biWidth *
	                                newBitmapInfo->bmiHeader.biBitCount + 31) / 32));
	size_t size = newBitmapInfo->bmiHeader.biSizeImage ?
	              newBitmapInfo->bmiHeader.biSizeImage :
	              abs(newBitmapInfo->bmiHeader.biHeight) * stride;
	newHBITMAP->bitmapBits = malloc(size);

	memset((void *) newHBITMAP->bitmapBits, 0, size);
	*ppvBits = (void *) newHBITMAP->bitmapBits;
	return newHBITMAP;
}

HBITMAP CreateCompatibleBitmap(HDC hdc, int cx, int cy) {
	PAINT_LOGD("PAINT CreateCompatibleBitmap()");

	HGDIOBJ newHBITMAP = (HGDIOBJ) malloc(sizeof(_HGDIOBJ));
	memset(newHBITMAP, 0, sizeof(_HGDIOBJ));
	newHBITMAP->handleType = HGDIOBJ_TYPE_BITMAP;

	BITMAPINFO *newBitmapInfo = malloc(sizeof(BITMAPINFO));
	memset(newBitmapInfo, 0, sizeof(BITMAPINFO));
	newHBITMAP->bitmapInfo = newBitmapInfo;
	newHBITMAP->bitmapInfoHeader = (BITMAPINFOHEADER *) newBitmapInfo;

	newBitmapInfo->bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
	newBitmapInfo->bmiHeader.biWidth = cx;
	newBitmapInfo->bmiHeader.biHeight = cy;
	newBitmapInfo->bmiHeader.biBitCount = 32;

	size_t stride = (size_t) (4 * ((newBitmapInfo->bmiHeader.biWidth *
	                                newBitmapInfo->bmiHeader.biBitCount + 31) / 32));
	size_t size = abs(newBitmapInfo->bmiHeader.biHeight) * stride;
	newBitmapInfo->bmiHeader.biSizeImage = (DWORD) size;
	newHBITMAP->bitmapBits = malloc(size);
	memset((void *) newHBITMAP->bitmapBits, 0, size);
	return newHBITMAP;
}

int GetDIBits(HDC hdc, HBITMAP hbm, UINT start, UINT cLines, LPVOID lpvBits, LPBITMAPINFO lpbmi,
              UINT usage) {
	PAINT_LOGD("PAINT GetDIBits()");
	//TODO Not sure at all for this function
	if (hbm && lpbmi) {
		CONST BITMAPINFO *pbmi = hbm->bitmapInfo;
		if (!lpvBits) {
			size_t bitmapInfoSize = sizeof(BITMAPINFOHEADER);
			memcpy(lpbmi, pbmi, bitmapInfoSize);
		} else {
			// We consider the source and destination dib with the same format
			size_t stride = (size_t) (4 *
			                          ((pbmi->bmiHeader.biWidth * pbmi->bmiHeader.biBitCount + 31) /
			                           32));
			VOID *sourceDibBits = (VOID *) hbm->bitmapBits;
			VOID *destinationDibBits = lpvBits;
			for (int y = 0; y < cLines; y++) {
				size_t lineSize = (start + y) * stride;
				memcpy(destinationDibBits + lineSize, sourceDibBits + lineSize, stride);
			}
		}
	}
	return 0;
}

COLORREF GetPixel(HDC hdc, int x, int y) {
	HBITMAP hBitmapSource = hdc->selectedBitmap;
	void *pixelsSource = (void *) hBitmapSource->bitmapBits;

	BOOL reverseHeight = hBitmapSource->bitmapInfoHeader->biHeight < 0;

	int sourceWidth = hBitmapSource->bitmapInfoHeader->biWidth;
	int sourceHeight = abs(hBitmapSource->bitmapInfoHeader->biHeight); // Can be < 0

	int sourceBitCount = hBitmapSource->bitmapInfoHeader->biBitCount;
	int sourceStride = 4 * ((sourceWidth * hBitmapSource->bitmapInfoHeader->biBitCount + 31) / 32);

	x -= hdc->windowOriginX;
	y -= hdc->windowOriginY;

	if (!reverseHeight)
		y = sourceHeight - 1 - y;

	HPALETTE palette = hdc->realizedPalette;
	if (!palette)
		palette = hdc->selectedPalette;
	PALETTEENTRY *palPalEntry = palette && palette->paletteLog && palette->paletteLog->palPalEntry ?
	                            palette->paletteLog->palPalEntry : NULL;
	if (!palPalEntry && sourceBitCount <= 8 && hBitmapSource->bitmapInfoHeader->biClrUsed > 0) {
		palPalEntry = (PALETTEENTRY *) hBitmapSource->bitmapInfo->bmiColors;
	}
	COLORREF resultColor = CLR_INVALID; // 0xAABBGGRR

	if (x >= 0 && y >= 0 && x < sourceWidth && y < sourceHeight) {
		BYTE *sourcePixel = pixelsSource + sourceStride * y;

		// -> ARGB_8888
		switch (sourceBitCount) {
			case 1:
				//TODO
				break;
			case 4: {
				sourcePixel += x >> 2;
				BYTE colorIndex = (x & 0x1 ? sourcePixel[0] & (BYTE) 0x0F : sourcePixel[0] >> 4);
				if (palPalEntry) {
					resultColor = 0xFF000000 | RGB(palPalEntry[colorIndex].peRed,
					                               palPalEntry[colorIndex].peGreen,
					                               palPalEntry[colorIndex].peBlue);
				} else {
					resultColor = 0xFF000000 | RGB(colorIndex, colorIndex, colorIndex);
				}
				break;
			}
			case 8: {
				sourcePixel += x;
				BYTE colorIndex = sourcePixel[0];
				if (palPalEntry) {
					resultColor = 0xFF000000 | RGB(palPalEntry[colorIndex].peRed,
					                               palPalEntry[colorIndex].peGreen,
					                               palPalEntry[colorIndex].peBlue);
				} else {
					resultColor = 0xFF000000 | RGB(sourcePixel[0], sourcePixel[0], sourcePixel[0]);
				}
				break;
			}
			case 24:
				sourcePixel += 3 * x;
				resultColor = 0xFF000000 | RGB(sourcePixel[2], sourcePixel[1], sourcePixel[0]);
				break;
			case 32:
				sourcePixel += 4 * x;
				resultColor = 0xFF000000 | RGB(sourcePixel[2], sourcePixel[1], sourcePixel[0]);
				break;
			default:
				break;
		}
	}

	return resultColor;
}

BOOL SetRect(LPRECT lprc, int xLeft, int yTop, int xRight, int yBottom) {
	if (!lprc) return FALSE;
	lprc->left = xLeft;
	lprc->right = xRight;
	lprc->top = yTop;
	lprc->bottom = yBottom;
	return TRUE;
}

BOOL SetRectEmpty(LPRECT lprc) {
	if (lprc) {
		lprc->top = 0;
		lprc->bottom = 0;
		lprc->left = 0;
		lprc->right = 0;
		return TRUE;
	}
	return FALSE;
}

BOOL IsRectEmpty(CONST RECT *lprc) {
	if (!lprc)
		return TRUE;
	return lprc->left >= lprc->right || lprc->top >= lprc->bottom;
}

// This comes from Wine source code
BOOL UnionRect(LPRECT dest, CONST RECT *src1, CONST RECT *src2) {
	if (!dest) return FALSE;
	if (IsRectEmpty(src1)) {
		if (IsRectEmpty(src2)) {
			SetRectEmpty(dest);
			return FALSE;
		} else *dest = *src2;
	} else {
		if (IsRectEmpty(src2)) *dest = *src1;
		else {
			dest->left = min(src1->left, src2->left);
			dest->right = max(src1->right, src2->right);
			dest->top = min(src1->top, src2->top);
			dest->bottom = max(src1->bottom, src2->bottom);
		}
	}
	return TRUE;
}

int SetWindowRgn(HWND hWnd, HRGN hRgn, BOOL bRedraw) {
	//TODO
	return 0;
}

HRGN ExtCreateRegion(CONST XFORM *lpx, DWORD nCount, CONST RGNDATA *lpData) {
	//TODO
	return NULL;
}

BOOL GdiFlush(void) {
	mainViewUpdateCallback();
	return 0;
}

HDC BeginPaint(HWND hWnd, LPPAINTSTRUCT lpPaint) {
	if (lpPaint) {
		memset(lpPaint, 0, sizeof(PAINTSTRUCT));
		lpPaint->fErase = TRUE;
		lpPaint->hdc = CreateCompatibleDC(NULL); //hWnd->windowDC);
		lpPaint->rcPaint.right = (short) nBackgroundW;
		lpPaint->rcPaint.bottom = (short) nBackgroundH;
		return lpPaint->hdc;
	}
	return NULL;
}

BOOL EndPaint(HWND hWnd, CONST PAINTSTRUCT *lpPaint) {
	//mainViewUpdateCallback(); //TODO May be not needed
	DeleteDC(lpPaint->hdc);
	return 0;
}

// Window

BOOL WINAPI MessageBeep(UINT uType) {
	//TODO System beep
	return 1;
}

BOOL WINAPI OpenClipboard(HWND hWndNewOwner) {
	return TRUE;
}

BOOL WINAPI CloseClipboard(VOID) {
	//TODO
	return 0;
}

BOOL WINAPI EmptyClipboard(VOID) {
	return TRUE;
}

HANDLE WINAPI SetClipboardData(UINT uFormat, HANDLE hMem) {
	if (CF_TEXT) {
		clipboardCopyText((const TCHAR *) hMem);
	}
	GlobalFree(hMem);
	return NULL;
}

BOOL WINAPI IsClipboardFormatAvailable(UINT format) {
	// The text belongs to the bridge (emuSetPasteText): it is not freed here.
	return clipboardPasteText() != NULL;
}

HANDLE WINAPI GetClipboardData(UINT uFormat) {
	TCHAR *szText = clipboardPasteText();
	return szText;
}

struct timerEvent {
	int timerId;
	UINT uDelay;
	UINT uResolution;
	LPTIMECALLBACK fptc;
	DWORD_PTR dwUser;
	UINT fuEvent;

	ULONGLONG triggerTime;

	struct timerEvent *next;
	struct timerEvent *prev;
};
static struct timerEvent timersList;
static int lastTimerId;
static pthread_mutex_t timerEventsLock;
static pthread_t timerThreadId;
static BOOL timerThreadToEnd;
/* Cumulative lifecycle evidence: created, exited, detached, failures. */
static unsigned int timerLifecycle[4];
unsigned int emuTimerMetric(unsigned int index) {
	return index < 4 ? __atomic_load_n(&timerLifecycle[index], __ATOMIC_ACQUIRE) : 0;
}

static void initTimer() {
	timersList.next = &timersList;
	timersList.prev = &timersList;
	timerThreadId = 0;
	timerThreadToEnd = TRUE;
	lastTimerId = 0;
}

static void dumpTimers() {
	TIMER_LOGD("dumpTimers()");
	for (struct timerEvent *nextTimer = timersList.next;
	     nextTimer != &timersList; nextTimer = nextTimer->next) {
		TIMER_LOGD("\ttimerId: %d (%x), uDelay: %d, dwUser: %d, fuEvent: %d, triggerTime: %ld)",
		           nextTimer->timerId, nextTimer, nextTimer->uDelay, nextTimer->dwUser,
		           nextTimer->fuEvent, nextTimer->triggerTime);
	}
}

MMRESULT timeKillEvent(UINT uTimerID) {
	TIMER_LOGD("timeKillEvent(uTimerID: [%d])", uTimerID);

	pthread_mutex_lock(&timerEventsLock);

	struct timerEvent *nextTimer, *timerToFree = NULL;
	// Search the timer by id
	for (nextTimer = timersList.next; nextTimer != &timersList; nextTimer = nextTimer->next) {
		if (uTimerID == nextTimer->timerId) {
			// Remove the timer
			nextTimer->next->prev = nextTimer->prev;
			nextTimer->prev->next = nextTimer->next;
			timerToFree = nextTimer;
			break;
		}
	}
#if defined(TIMER_LOGD)
	dumpTimers();
#endif
	if (timersList.next == &timersList) {
		// The list is empty
		// Leave the thread?
		timerThreadToEnd = TRUE;
		TIMER_LOGD("timeKillEvent(uTimerID: [%d]) timerThreadToEnd = TRUE ", uTimerID);
	}
	pthread_mutex_unlock(&timerEventsLock);

	if (timerToFree)
		free(timerToFree);

	return 0; //No error
}

static void insertTimer(struct timerEvent *newTimer) {
	struct timerEvent *nextTimer;
	// Search where to insert this new timer
	for (nextTimer = timersList.next; nextTimer != &timersList; nextTimer = nextTimer->next) {
		if (newTimer->triggerTime < nextTimer->triggerTime)
			break;
	}
	// Insert this new timer
	newTimer->next = nextTimer;
	newTimer->prev = nextTimer->prev;
	nextTimer->prev->next = newTimer;
	nextTimer->prev = newTimer;

#if defined(TIMER_LOGD)
	dumpTimers();
#endif
}

// Held while a callback runs, and by a save (shim/emscripten/snapshot.c).
static pthread_mutex_t timerCallLock = PTHREAD_MUTEX_INITIALIZER;
void emuwebTimersHold(void) { pthread_mutex_lock(&timerCallLock); }
void emuwebTimersRelease(void) { pthread_mutex_unlock(&timerCallLock); }

// The HP-71B's core counts one tick of its 512 Hz timer per callback and asks for
// the next one at least 1 ms after a late one. That needs waits of 1 or 2 ms. A
// browser may only wake every 4 to 16 ms, and the calculator's clock and cursor
// were then as much too slow. So each tick is due at its place in the timer's run,
// and a late thread delivers all that are due. The cooperative build batches the
// ticks itself (emu-web-timer.h); the other cores read the elapsed time.
#if EMUXX == 71 && !defined(EMUWEB_COOP)
#define TICKS_EACH_SECOND 512
#define TICKS_EACH_TURN 32		// then a pause
#define TICKS_AWAKE 15			// the ROM waits for changes of the timer's low digit: 16 would show none
#define TICKS_MEASURED 1		// while the ROM measures the CPU's speed
#define LATE_LIMIT 1000			// ms; after more the thread stood still: a new start, nothing is made up
#define DISPLAY_LATE_LIMIT 100	// ms; later pictures are left out
#define WAKE_PAUSES 10			// at most, for a woken calculator to take its wake
static DWORD_PTR tickRun;
static ULONGLONG tickStart, tickCount;

// The ROM measures the speed of its CPU with loops that count until the timer's low
// byte equals one certain value. Several ticks at once can jump over that value, and
// it only returns after half a second. The routine is found by its place in the ROM:
// this thread must not read the calculator's memory, which can wait for HP-IL.
#define MEASURE_FIRST 0x0E9F1
#define MEASURE_END 0x0EA5F

static int ticksAtOnce(void) {
	const DWORD pc = Chipset.pc;
	if (Chipset.Shutdn) return TICKS_EACH_TURN;
	return pc >= MEASURE_FIRST && pc < MEASURE_END ? TICKS_MEASURED : TICKS_AWAKE;
}

// Under timerEventsLock.
static ULONGLONG nextTick(DWORD_PTR run, UINT uDelay) {
	const ULONGLONG now = GetTickCount64();
	if (run != tickRun) {
		tickRun = run;
		tickStart = now + uDelay;
		tickCount = 0;
		return tickStart;
	}
	++tickCount;
	ULONGLONG due = tickStart + tickCount * 1000 / TICKS_EACH_SECOND;
	if (now > due + LATE_LIMIT) {
		tickStart = due = now;
		tickCount = 0;
	}
	return due;
}
#endif

static void *timerThreadStart(void *lpThreadParameter) {
	TIMER_LOGD("timerThreadStart() START");
	pthread_mutex_lock(&timerEventsLock);
#ifdef TICKS_EACH_TURN
	int pauses = 0;
#endif
	while (!timerThreadToEnd) {
#ifdef TICKS_EACH_TURN
		int ticks = 0;
		if (Chipset.Shutdn && Chipset.bShutdnWake && pauses < WAKE_PAUSES) {
			ticks = TICKS_EACH_TURN;
			++pauses;
		} else
			pauses = 0;
#endif
		TIMER_LOGD("timerThreadStart() %ld", GetTickCount64());

		int sleep_time;
		for (;;) {
			struct timerEvent *timer = (timersList.next == &timersList ? NULL : timersList.next);
			if (!timer) {
				sleep_time = -1;
				break;
			}

			sleep_time = timer->triggerTime - GetTickCount64();
			if (sleep_time > 0)
				break;
#ifdef TICKS_EACH_TURN
			if (timer->fuEvent == TIME_ONESHOT && ticks++ >= ticksAtOnce()) {
				sleep_time = 1;
				break;
			}
#endif

			// Remove this timer from the linked list
			timer->next->prev = timer->prev;
			timer->prev->next = timer->next;

			struct timerEvent *timerToFree;
			if (timer->fuEvent == TIME_PERIODIC) {
				timer->triggerTime += timer->uDelay;
#ifdef TICKS_EACH_TURN
				// The display's timer, the only periodic one here
				const ULONGLONG now = GetTickCount64();
				if (now > timer->triggerTime + DISPLAY_LATE_LIMIT) timer->triggerTime = now + timer->uDelay;
#endif
				/* Re-insert the timer */
				insertTimer(timer);
				timerToFree = NULL;
			} else
				timerToFree = timer;

			// Copy the timer data because we unlock the mutex!
			int timerId = timer->timerId;
			LPTIMECALLBACK fptc = timer->fptc;
			DWORD_PTR dwUser = timer->dwUser;

			pthread_mutex_unlock(&timerEventsLock);

			// Call the timer callback now!
			pthread_mutex_lock(&timerCallLock);
			fptc((UINT) timerId, 0, (DWORD) dwUser, 0, 0);
#ifdef TICKS_EACH_TURN
			// A tick that wakes the calculator: its program runs before the next one.
			if (Chipset.Shutdn && Chipset.bShutdnWake) ticks = TICKS_EACH_TURN;
#endif
			pthread_mutex_unlock(&timerCallLock);
#ifdef EMUWEB_COOP
			// Overdue callbacks must share the browser thread with input and painting.
			coop_yield_if_slice_ended();
#endif

			pthread_mutex_lock(&timerEventsLock);
			if (timerToFree)
				free(timerToFree);
		}

#if defined(TIMER_LOGD)
		dumpTimers();
#endif

		if (sleep_time < 0)
			break;
		if (sleep_time == 0)
			continue;

		pthread_mutex_unlock(&timerEventsLock);
		Sleep(sleep_time > 100 ? 100 : sleep_time);
		pthread_mutex_lock(&timerEventsLock);
	}
	timerThreadId = 0;
	pthread_mutex_unlock(&timerEventsLock);
	jniDetachCurrentThread();
	TIMER_LOGD("timerThreadStart() END");
	__atomic_fetch_add(&timerLifecycle[1], 1, __ATOMIC_RELEASE);
	return NULL;
}

MMRESULT
timeSetEvent(UINT uDelay, UINT uResolution, LPTIMECALLBACK fptc, DWORD_PTR dwUser, UINT fuEvent) {
	TIMER_LOGD("timeSetEvent(uDelay: %d, fuEvent: %d)", uDelay, fuEvent);

	struct timerEvent *newTimer = (struct timerEvent *) malloc(sizeof(struct timerEvent));
	if (!newTimer) return 0;

	pthread_mutex_lock(&timerEventsLock);

	newTimer->timerId = ++lastTimerId;
	newTimer->uDelay = uDelay; // In ms
	newTimer->uResolution = uResolution;
	newTimer->fptc = fptc;
	newTimer->dwUser = dwUser;
	newTimer->fuEvent = fuEvent; // TIME_ONESHOT / TIME_PERIODIC

	newTimer->triggerTime = GetTickCount64() + (ULONGLONG) uDelay;
#ifdef TICKS_EACH_TURN
	if (fuEvent == TIME_ONESHOT) newTimer->triggerTime = nextTick(dwUser, uDelay);
#endif

	timerThreadToEnd = FALSE;

	if (!timerThreadId) {
		// If not yet created, create the thread which will handle all the timers
		TIMER_LOGD("timeSetEvent() pthread_create");
		if (pthread_create(&timerThreadId, NULL, timerThreadStart, NULL) != 0) {
			TIMER_LOGD(
					"timeSetEvent() ERROR in pthread_create, errno: %d (EAGAIN 11 / EINVAL 22 / EPERM 1)",
					errno);
			//        EAGAIN Insufficient resources to create another thread.
			//        EINVAL Invalid settings in attr.
			//        ENOMEM No permission to set the scheduling policy and parameters specified in attr.
			timerThreadId = 0;
			timerThreadToEnd = TRUE;
			pthread_mutex_unlock(&timerEventsLock);
			free(newTimer);
			return 0;
		}
		/* No owner joins timer workers. Reclaim the pthread (and its WASM
		 * pool slot) when the last timer exits, including document reloads. */
		__atomic_fetch_add(&timerLifecycle[0], 1, __ATOMIC_RELEASE);
		int detached = pthread_detach(timerThreadId);
		__atomic_fetch_add(&timerLifecycle[detached ? 3 : 2], 1, __ATOMIC_RELEASE);
	}

	/* The worker takes timerEventsLock before reading the list. Publish
	 * only after it exists so a failed timer cannot fire on a later call. */
	insertTimer(newTimer);
	TIMER_LOGD("timeSetEvent() -> timerId: [%d]", newTimer->timerId);
	/* An immediate one-shot may free newTimer as soon as we unlock. */
	const MMRESULT timerId = (MMRESULT) newTimer->timerId;
	pthread_mutex_unlock(&timerEventsLock);
	return timerId; // No error
}

MMRESULT timeGetDevCaps(LPTIMECAPS ptc, UINT cbtc) {
	if (ptc) {
		ptc->wPeriodMin = 1; // ms
		ptc->wPeriodMax = 1000000; // ms -> 1000s
	}
	return 0; //No error
}

MMRESULT timeBeginPeriod(UINT uPeriod) {
	//TODO
	return 0; //No error
}

MMRESULT timeEndPeriod(UINT uPeriod) {
	//TODO
	return 0; //No error
}

VOID GetLocalTime(LPSYSTEMTIME lpSystemTime) {
	if (lpSystemTime) {
		struct timespec ts = {0, 0};
		struct tm tm = {};
		clock_gettime(CLOCK_REALTIME, &ts);
		time_t tim = ts.tv_sec;
		localtime_r(&tim, &tm);
		lpSystemTime->wYear = (WORD) (1900 + tm.tm_year);
		lpSystemTime->wMonth = (WORD) (1 + tm.tm_mon);
		lpSystemTime->wDayOfWeek = (WORD) (tm.tm_wday);
		lpSystemTime->wDay = (WORD) (tm.tm_mday);
		lpSystemTime->wHour = (WORD) (tm.tm_hour);
		lpSystemTime->wMinute = (WORD) (tm.tm_min);
		lpSystemTime->wSecond = (WORD) (tm.tm_sec);
		lpSystemTime->wMilliseconds = (WORD) (ts.tv_nsec / 1e6);
	}
}

ULONGLONG GetTickCount64(VOID) {
	struct timespec now;
	if (clock_gettime(CLOCK_MONOTONIC, &now))
		return 0;
	return (ULONGLONG) ((ULONGLONG) now.tv_sec * 1000UL + (ULONGLONG) now.tv_nsec / 1000000UL);
}

DWORD GetTickCount(VOID) {
	return (DWORD) GetTickCount64();
}

BOOL EnableWindow(HWND hWnd, BOOL bEnable) {
	//TODO
	return 0;
}

HWND GetDlgItem(HWND hDlg, int nIDDlgItem) {
	//TODO
	return NULL;
}

UINT GetDlgItemTextA(HWND hDlg, int nIDDlgItem, LPSTR lpString, int cchMax) {
	//TODO
	return 0;
}

#ifndef EMUWEB_LITE
extern TCHAR szKmlLog[10240];
#endif
extern TCHAR szKmlTitle[10240];

BOOL SetDlgItemText(HWND hDlg, int nIDDlgItem, LPCTSTR lpString) {
#ifndef EMUWEB_LITE
	if (nIDDlgItem == IDC_KMLLOG) {
		//LOGD("KML log:\r\n%s", lpString);
		_tcsncpy(szKmlLog, lpString, sizeof(szKmlLog) / sizeof(TCHAR));
	}
#endif
	if (nIDDlgItem == IDC_TITLE) {
		_tcsncpy(szKmlTitle, lpString, sizeof(szKmlTitle) / sizeof(TCHAR));
	}
	//TODO
	return 0;
}

LRESULT SendDlgItemMessage(HWND hDlg, int nIDDlgItem, UINT Msg, WPARAM wParam, LPARAM lParam) {
	//TODO
	return 0;
}

BOOL CheckDlgButton(HWND hDlg, int nIDButton, UINT uCheck) {
	//TODO
	return 0;
}

UINT IsDlgButtonChecked(HWND hDlg, int nIDButton) {
	//TODO
	return 0;
}

BOOL EndDialog(HWND hDlg, INT_PTR nResult) {
	//TODO
	if (currentDialogBoxMode == DialogBoxMode_GET_USRPRG32
	    || currentDialogBoxMode == DialogBoxMode_GET_USRPRG42
	    || currentDialogBoxMode == DialogBoxMode_SET_USRPRG32
	    || currentDialogBoxMode == DialogBoxMode_SET_USRPRG42) {
		itemDataCount = 0;
		selItemDataCount = 0;
	}
	return 0;
}

HANDLE FindFirstFileA(LPCSTR lpFileName, LPWIN32_FIND_DATAA lpFindFileData) {
	//TODO
	return INVALID_HANDLE_VALUE;
}

BOOL FindNextFileA(HANDLE hFindFile, LPWIN32_FIND_DATAA lpFindFileData) {
	//TODO
	return 0;
}

BOOL FindClose(HANDLE hFindFile) {
	//TODO
	return 0;
}

BOOL SHGetPathFromIDListA(PCIDLIST_ABSOLUTE pidl, LPSTR pszPath) {
	//TODO
	return 0;
}

HRESULT SHGetMalloc(IMalloc **ppMalloc) {
	//TODO
	return 0;
}

PIDLIST_ABSOLUTE SHBrowseForFolderA(LPBROWSEINFOA lpbi) {
	//TODO
	return NULL;
}

#ifndef IDD_USERCODE
#define IDD_USERCODE 121
#endif

INT_PTR
DialogBoxParam(HINSTANCE hInstance, LPCTSTR lpTemplateName, HWND hWndParent, DLGPROC lpDialogFunc,
               LPARAM dwInitParam) {
	if (lpTemplateName == MAKEINTRESOURCE(IDD_CHOOSEKML)) {
		if (chooseCurrentKmlMode == ChooseKmlMode_UNKNOWN) {
		} else if (chooseCurrentKmlMode == ChooseKmlMode_FILE_NEW) {
			lstrcpy((LPTSTR)dwInitParam, szChosenCurrentKml);
		} else if (chooseCurrentKmlMode == ChooseKmlMode_FILE_OPEN ||
		           chooseCurrentKmlMode == ChooseKmlMode_FILE_OPEN_WITH_FOLDER) {
			// We are here because we open a state file and the embedded KML path is not reachable.
			// So, we try to find a correct KML file in the current Custom KML scripts folder.
			if (!getFirstKMLFilenameForType(Chipset.type)) {
				kmlFileNotFound = TRUE;
				return -1;
			}
		}
		if ((chooseCurrentKmlMode == ChooseKmlMode_FILE_OPEN || chooseCurrentKmlMode == ChooseKmlMode_FILE_OPEN_WITH_FOLDER) && (LPTSTR)dwInitParam != szCurrentKml)
			lstrcpy((LPTSTR)dwInitParam, szCurrentKml);
	} else if (lpTemplateName == MAKEINTRESOURCE(IDD_KMLLOG)) {
		lpDialogFunc(NULL, WM_INITDIALOG, 0, 0);
	} else if (lpTemplateName == MAKEINTRESOURCE(IDD_USERCODE)) {
		if (currentDialogBoxMode == DialogBoxMode_GET_USRPRG32
		    || currentDialogBoxMode == DialogBoxMode_GET_USRPRG42) {
			itemDataCount = 0;
			selItemDataCount = 0;
			lpDialogFunc(NULL, WM_INITDIALOG, 0, 0);
			LPTSTR lpLabel = labels;
			for (int i = 0; i < itemDataCount; i++) {
				_tcscpy(lpLabel, itemString[i]);
				lpLabel += _tcslen(itemString[i]) * sizeof(TCHAR);
				*lpLabel = 9; // Separator (TAB)
				lpLabel++;
			}
			*lpLabel = 0; // End of string
			lpDialogFunc(NULL, WM_COMMAND, IDCANCEL, 0);
		} else if (currentDialogBoxMode == DialogBoxMode_SET_USRPRG32
		           || currentDialogBoxMode == DialogBoxMode_SET_USRPRG42) {
			itemDataCount = 0;
			lpDialogFunc(NULL, WM_INITDIALOG, 0, 0);
			lpDialogFunc(NULL, WM_COMMAND, IDOK, 0);
		}
	}
	return IDOK;
}

HCURSOR SetCursor(HCURSOR hCursor) {
	//TODO
	return NULL;
}

int MulDiv(int nNumber, int nNumerator, int nDenominator) {
	// Win32 MulDiv: nNumber * nNumerator / nDenominator with a 64-bit
	// intermediate and round-half-away-from-zero. Win32 returns -1 on a
	// zero denominator or overflow; every caller here (KML Scale in each
	// core's ResizeMainBitmap, the debugger) uses positive factors, so 0
	// stands in for the error cases instead. The previous stub returned 0
	// for everything, which collapsed every scaled coordinate to zero.
	if (nDenominator == 0)
		return 0;
	long long product = (long long) nNumber * (long long) nNumerator;
	long long denominator = nDenominator;
	long long quotient = product / denominator;
	long long remainder = product % denominator;
	if (remainder < 0)
		remainder = -remainder;
	if (remainder * 2 >= (denominator < 0 ? -denominator : denominator))
		quotient += ((product < 0) != (denominator < 0)) ? -1 : 1;
	if (quotient < INT_MIN || quotient > INT_MAX)
		return 0;
	return (int) quotient;
}

BOOL GetKeyboardLayoutName(LPSTR pwszKLID) {
	//TODO
	//Trick to bypass UnmapROM in KillKML
	if (pbyRom == NULL && pbyRomBackup)
		pbyRom = pbyRomBackup;
	return 0;
}

void DragAcceptFiles(HWND hWnd, BOOL fAccept) {
	//TODO
}

int GetLocaleInfo(LCID Locale, LCTYPE LCType, LPSTR lpLCData, int cchData) {
	//TODO
	return 0;
}


#ifdef UNICODE


	int WINAPI wvsprintf(LPWSTR, LPCWSTR, va_list arglist) {
		return vswprintf(arg1, MAX_PATH, arg2, arglist);
	}
	DWORD GetFullPathName(LPCWSTR lpFileName, DWORD nBufferLength, LPWSTR lpBuffer, LPWSTR* lpFilePart) { return 0; }
	LPWSTR lstrcpyn(LPWSTR lpString1, LPCWSTR lpString2,int iMaxLength) {
		return strcpy(lpString1, lpString2);
	}
	LPWSTR lstrcat(LPWSTR lpString1, LPCWSTR lpString2) {
		return NULL;
	}
	void __cdecl _wsplitpath(wchar_t const* _FullPath, wchar_t* _Drive, wchar_t* _Dir, wchar_t* _Filename, wchar_t* _Ext) {}
	int WINAPI lstrcmp(LPCWSTR lpString1, LPCWSTR lpString2) {
		return wcscmp(lpString1, lpString2);
	}
	int lstrcmpi(LPCWSTR lpString1, LPCWSTR lpString2) {
		return wcscasecmp(lpString1, lpString2);
	}
	void _wmakepath(wchar_t _Buffer, wchar_t const* _Drive, wchar_t const* _Dir, wchar_t const* _Filename, wchar_t const* _Ext)
	{
	}

#else

	int WINAPI wvsprintf(LPSTR arg1, LPCSTR arg2, va_list arglist) {
		return vsprintf(arg1, arg2, arglist);
	}
	const char pathSeparator =
#ifdef _WIN32
			'\\';
#else
			'/';
#endif

	DWORD
	GetFullPathName(LPCSTR lpFileName, DWORD nBufferLength, LPSTR lpBuffer, LPSTR *lpFilePart) {
		if (!lpFileName || !lpBuffer || !nBufferLength) return 0;
        int written = snprintf(lpBuffer, nBufferLength, "%s%s",
            !strncmp(lpFileName, "assets/", 7) ? "/" : "", lpFileName);
        if (written < 0 || written >= nBufferLength) return 0;
		if (lpFilePart != NULL) {
			*lpFilePart = strrchr(lpBuffer, pathSeparator);
			if (*lpFilePart != NULL)
				(*lpFilePart)++;
		}
		return lstrlen(lpBuffer);
	}
	LPSTR lstrcpyn(LPSTR lpString1, LPCSTR lpString2, int iMaxLength) {
		return strcpy(lpString1, lpString2);
	}
	LPSTR lstrcat(LPSTR lpString1, LPCSTR lpString2) {
		return strcat(lpString1, lpString2);
	}
	void __cdecl
	_splitpath(const char *_FullPath, char *_Drive, char *_Dir, char *_Filename, char *_Ext) {
		if (_Drive)
			_Drive[0] = 0;
		char *filePart = strrchr(_FullPath, pathSeparator);
		if (_Dir) {
			if (filePart != NULL) {
				strncpy(_Dir, _FullPath, (int) (filePart - _FullPath));
			} else
				_Dir[0] = 0;
		}
		if (_Filename) {
			if (filePart != NULL) {
				strcpy(_Filename, filePart + 1);
			} else
				_Filename[0] = 0;
		}
		if (_Ext) {
			_Ext[0] = 0;
			if (_Filename) {
				char *extPart = strrchr(_Filename, '.');
				if (extPart != NULL) {
					strcpy(_Ext, extPart + 1);
				}
			}
		}
	}
	int WINAPI lstrcmp(LPCSTR lpString1, LPCSTR lpString2) {
		return strcmp(lpString1, lpString2);
	}
	int lstrcmpi(LPCSTR lpString1, LPCSTR lpString2) {
		return strcasecmp(lpString1, lpString2);
	}

	void _makepath(char _Buffer, char const *_Drive, char const *_Dir, char const *_Filename,
	               char const *_Ext) {
	}

#endif // !UNICODE


	BOOL GetClientRect(HWND hWnd, LPRECT lpRect) {
		return 0;
	}

// IO

	BOOL
	GetOverlappedResult(HANDLE hFile, LPOVERLAPPED lpOverlapped, LPDWORD lpNumberOfBytesTransferred,
	                    BOOL bWait) {
		//TODO
		return FALSE;
	}

// This is not a win32 API
	void commEvent(int commId, int eventMask) {
		SERIAL_LOGD("commEvent(commId: %d, eventMask: 0x%08x)", commId, eventMask);

		HANDLE commHandleFound = NULL;
		pthread_mutex_lock(&commsLock);
		for (int i = 0; i < MAX_CREATED_COMM; i++) {
			HANDLE commHandle = comms[i];
			if (commHandle && commHandle->commId == commId) {
				commHandleFound = commHandle;
				break;
			}
		}
		pthread_mutex_unlock(&commsLock);
		if (commHandleFound) {
			commHandleFound->commEventMask = eventMask;
			SetEvent(commHandleFound->commEvent);
		}
	}

	BOOL WaitCommEvent(HANDLE hFile, LPDWORD lpEvtMask, LPOVERLAPPED lpOverlapped) {
		SERIAL_LOGD("WaitCommEvent(hFile: %p, lpEvtMask: %p)", hFile, lpEvtMask);
		if (hFile && hFile->handleType == HANDLE_TYPE_COM) {
			SERIAL_LOGD("WaitCommEvent(hFile: %p, lpEvtMask: %p) -> WaitForSingleObject locking",
			            hFile, lpEvtMask);
			WaitForSingleObject(hFile->commEvent, INFINITE);
			SERIAL_LOGD("WaitCommEvent(hFile: %p, lpEvtMask: %p) -> WaitForSingleObject unlocked",
			            hFile, lpEvtMask);
			pthread_mutex_lock(&commsLock);
			if (lpEvtMask && hFile->commEventMask) {
				*lpEvtMask = hFile->commEventMask; //EV_RXCHAR | EV_TXEMPTY | EV_ERR
				hFile->commEventMask = 0;
			}
			pthread_mutex_unlock(&commsLock);
			SERIAL_LOGD("WaitCommEvent(hFile: %p, lpEvtMask: %p) -> *lpEvtMask=%d", hFile,
			            lpEvtMask, *lpEvtMask);
			return TRUE;
		}
		return FALSE;
	}
	BOOL ClearCommError(HANDLE hFile, LPDWORD lpErrors, LPCOMSTAT lpStat) {
		SERIAL_LOGD("ClearCommError(hFile: %p, lpErrors: %p, lpStat: %p) TODO", hFile, lpErrors,
		            lpStat);
		//TODO
		return FALSE;
	}
	BOOL SetCommTimeouts(HANDLE hFile, LPCOMMTIMEOUTS lpCommTimeouts) {
		SERIAL_LOGD("SetCommTimeouts(hFile: %p, lpCommTimeouts: %p) TODO", hFile, lpCommTimeouts);
		//TODO
		return FALSE;
	}
	BOOL SetCommMask(HANDLE hFile, DWORD dwEvtMask) {
		SERIAL_LOGD("SetCommMask(hFile: %p, dwEvtMask: 0x%08X) TODO", hFile, dwEvtMask);
		//TODO
		if (hFile && hFile->handleType == HANDLE_TYPE_COM) {
			if (dwEvtMask == 0) {
				// When 0, clear all events and force WaitCommEvent to return.
				SERIAL_LOGD("SetCommMask(hFile: %p, dwEvtMask: 0x%08X) SetEvent(hEvent: %p)", hFile,
				            dwEvtMask, hFile->commEvent);
				SetEvent(hFile->commEvent);
				return TRUE;
			}
		}
		return FALSE;
	}
	BOOL SetCommState(HANDLE hFile, LPDCB lpDCB) {
		SERIAL_LOGD("SetCommState(hFile: %p, lpDCB: %p)", hFile, lpDCB);
		if (hFile && hFile->handleType == HANDLE_TYPE_COM && lpDCB) {
			int result = setSerialPortParameters(hFile->commId,
			                                     lpDCB->BaudRate); //TODO 2 stop bits?
			if (result > 0) {
				if (hFile->commState)
					free(hFile->commState);
				hFile->commState = malloc(sizeof(struct _DCB));
				memcpy(hFile->commState, lpDCB, sizeof(struct _DCB));
			}
			return TRUE;
		}
		return FALSE;
	}
	BOOL PurgeComm(HANDLE hFile, DWORD dwFlags) {
		SERIAL_LOGD("PurgeComm(hFile: %p, dwFlags: 0x%08X) TODO", hFile, dwFlags);
		if (hFile && hFile->handleType == HANDLE_TYPE_COM)
			return serialPortPurgeComm(hFile->commId, dwFlags);
		return FALSE;
	}
	BOOL SetCommBreak(HANDLE hFile) {
		SERIAL_LOGD("SetCommBreak(hFile: %p)", hFile);
		if (hFile && hFile->handleType == HANDLE_TYPE_COM)
			return serialPortSetBreak(hFile->commId);
		return FALSE;
	}
	BOOL ClearCommBreak(HANDLE hFile) {
		SERIAL_LOGD("ClearCommBreak(hFile: %p)", hFile);
		if (hFile && hFile->handleType == HANDLE_TYPE_COM)
			return serialPortClearBreak(hFile->commId);
		return FALSE;
	}


	int WSAGetLastError() {
		//TODO
		// Win9x break with WSAEINTR (a blocking socket call was canceled)
//    if(errno == ECANCELED)
//        return WSAEINTR;
		return 0;
	}

	int WSAStartup(WORD wVersionRequested, LPWSADATA lpWSAData) {
		return 0;
	}

	int WSACleanup() {
		return 0;
	}

	int closesocket(SOCKET s) {
		int err = shutdown(s, SHUT_RDWR);
		err = close(s);
	}

	int
	win32_select(int __fd_count, fd_set *__read_fds, fd_set *__write_fds, fd_set *__exception_fds,
	             struct timeval *__timeout) {
		struct timeval timeout;
		if (__timeout == NULL) {
			timeout.tv_sec = 1; //0;
			timeout.tv_usec = 0; //500000;
			__timeout = &timeout;
		}
		return select(__fd_count, __read_fds, __write_fds, __exception_fds, __timeout);
	}

	int win32_ioctlsocket(SOCKET s, long cmd, u_long FAR *argp) {
		//TODO
		return 0;
	}


/* DDE */

DWORD DdeQueryString(DWORD idInst, HSZ hsz, LPSTR psz, DWORD cchMax, int iCodePage) {
	//TODO
	return 0;
}

LPBYTE DdeAccessData(HDDEDATA hData, LPDWORD pcbDataSize) {
	//TODO
	return 0;
}

BOOL DdeUnaccessData(HDDEDATA hData) {
	//TODO
	return 0;
}

HDDEDATA DdeCreateDataHandle(DWORD idInst, LPBYTE pSrc, DWORD cb, DWORD cbOff, HSZ hszItem, UINT wFmt, UINT afCmd) {
	//TODO
	return 0;
}

UINT DdeInitialize(LPDWORD pidInst, PFNCALLBACK pfnCallback, DWORD afCmd, DWORD ulRes) {
	//TODO
	return 0;
}

UINT RegisterClipboardFormat(LPCSTR lpszFormat) {
	//TODO
	return 0;
}

HSZ DdeCreateStringHandle(DWORD idInst, LPCSTR psz, int iCodePage) {
	//TODO
	return 0;
}

HDDEDATA DdeNameService(DWORD idInst, HSZ hsz1, HSZ hsz2, UINT afCmd) {
	//TODO
	return 0;
}

