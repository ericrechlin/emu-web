//
//   VC6CRYPT.H
//
//   The CryptoAPI of Windows as Visual C++ 6 sees it: its <wincrypt.h> declares nothing unless _WIN32_WINNT is
//   0x0400 or more, which the program does not set, so the types, the constants and the calls it needs for the
//   SHA-256 of a ROM (FILES.C) are given here. The calls are looked up in advapi32.dll when they are made, so
//   a Windows without them (95, NT 4) only fails the hash. FILES.C includes this file after <wincrypt.h> when
//   EMUPLUS_VC6 is set; a compiler whose header has CRYPT_VERIFYCONTEXT never sees any of it.
//
//   Free software, under the terms of the GNU General Public License as
//   published by the Free Software Foundation: version 2 of the License, or
//   (at your option) any later version.  It comes without any warranty.
//

#if !defined _VC6CRYPT_H
#define _VC6CRYPT_H

#if defined EMUPLUS_VC6 && !defined CRYPT_VERIFYCONTEXT

typedef ULONG_PTR HCRYPTPROV;
typedef ULONG_PTR HCRYPTHASH;

#define CRYPT_VERIFYCONTEXT 0xF0000000
#define ALG_CLASS_HASH (4 << 13)
#define ALG_TYPE_ANY (0)
#define HP_HASHVAL 0x0002
#ifndef PROV_RSA_AES
#define PROV_RSA_AES 24
#endif

typedef BOOL (WINAPI *COMPAT_CRYPTACQUIRE)(HCRYPTPROV *, LPCTSTR, LPCTSTR, DWORD, DWORD);
typedef BOOL (WINAPI *COMPAT_CRYPTCREATEHASH)(HCRYPTPROV, unsigned int, ULONG_PTR, DWORD, HCRYPTHASH *);
typedef BOOL (WINAPI *COMPAT_CRYPTHASHDATA)(HCRYPTHASH, const BYTE *, DWORD, DWORD);
typedef BOOL (WINAPI *COMPAT_CRYPTGETHASHPARAM)(HCRYPTHASH, DWORD, BYTE *, DWORD *, DWORD);
typedef BOOL (WINAPI *COMPAT_CRYPTDESTROYHASH)(HCRYPTHASH);
typedef BOOL (WINAPI *COMPAT_CRYPTRELEASE)(HCRYPTPROV, DWORD);

static FARPROC CompatAdvapi(const char *szName)
{
	HMODULE hLib = LoadLibrary(TEXT("advapi32.dll"));
	return (hLib != NULL) ? GetProcAddress(hLib, szName) : NULL;
}

static BOOL CompatCryptAcquireContext(HCRYPTPROV *phProv, LPCTSTR szContainer, LPCTSTR szProvider, DWORD dwType,
                                      DWORD dwFlags)
{
#if defined UNICODE
	COMPAT_CRYPTACQUIRE fn = (COMPAT_CRYPTACQUIRE) CompatAdvapi("CryptAcquireContextW");
#else
	COMPAT_CRYPTACQUIRE fn = (COMPAT_CRYPTACQUIRE) CompatAdvapi("CryptAcquireContextA");
#endif
	return (fn != NULL) ? fn(phProv, szContainer, szProvider, dwType, dwFlags) : FALSE;
}

static BOOL CompatCryptCreateHash(HCRYPTPROV hProv, unsigned int Algid, ULONG_PTR hKey, DWORD dwFlags,
                                  HCRYPTHASH *phHash)
{
	COMPAT_CRYPTCREATEHASH fn = (COMPAT_CRYPTCREATEHASH) CompatAdvapi("CryptCreateHash");
	return (fn != NULL) ? fn(hProv, Algid, hKey, dwFlags, phHash) : FALSE;
}

static BOOL CompatCryptHashData(HCRYPTHASH hHash, const BYTE *pbData, DWORD dwDataLen, DWORD dwFlags)
{
	COMPAT_CRYPTHASHDATA fn = (COMPAT_CRYPTHASHDATA) CompatAdvapi("CryptHashData");
	return (fn != NULL) ? fn(hHash, pbData, dwDataLen, dwFlags) : FALSE;
}

static BOOL CompatCryptGetHashParam(HCRYPTHASH hHash, DWORD dwParam, BYTE *pbData, DWORD *pdwDataLen, DWORD dwFlags)
{
	COMPAT_CRYPTGETHASHPARAM fn = (COMPAT_CRYPTGETHASHPARAM) CompatAdvapi("CryptGetHashParam");
	return (fn != NULL) ? fn(hHash, dwParam, pbData, pdwDataLen, dwFlags) : FALSE;
}

static BOOL CompatCryptDestroyHash(HCRYPTHASH hHash)
{
	COMPAT_CRYPTDESTROYHASH fn = (COMPAT_CRYPTDESTROYHASH) CompatAdvapi("CryptDestroyHash");
	return (fn != NULL) ? fn(hHash) : FALSE;
}

static BOOL CompatCryptReleaseContext(HCRYPTPROV hProv, DWORD dwFlags)
{
	COMPAT_CRYPTRELEASE fn = (COMPAT_CRYPTRELEASE) CompatAdvapi("CryptReleaseContext");
	return (fn != NULL) ? fn(hProv, dwFlags) : FALSE;
}

#undef CryptAcquireContext
#define CryptAcquireContext CompatCryptAcquireContext
#define CryptCreateHash CompatCryptCreateHash
#define CryptHashData CompatCryptHashData
#define CryptGetHashParam CompatCryptGetHashParam
#define CryptDestroyHash CompatCryptDestroyHash
#define CryptReleaseContext CompatCryptReleaseContext

#endif // EMUPLUS_VC6

#endif
