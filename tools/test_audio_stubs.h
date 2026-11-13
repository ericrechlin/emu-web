#include <stdint.h>
#include <stddef.h>
#include <assert.h>
typedef uintptr_t WPARAM;
typedef intptr_t LPARAM;
typedef unsigned DWORD;
typedef int MMRESULT;
typedef struct WaveHeader { char *lpData; uint32_t dwBufferLength; uintptr_t dwUser; struct WaveHeader *lpNext; } *LPWAVEHDR;
typedef struct WaveOut { int dwCallback; } *HWAVEOUT;
typedef struct { int nChannels,wBitsPerSample,nSamplesPerSec; } WaveFormat;
typedef const WaveFormat *LPCWAVEFORMATEX;
#define MM_WOM_DONE 1
#define MMSYSERR_ERROR 1
#define MMSYSERR_NOERROR 0
#define EMSCRIPTEN_KEEPALIVE
#define EM_JS(ret,name,args,...) static ret name args {}
static LPWAVEHDR completed[4096];
static unsigned completed_count;
static void PostThreadMessage(int callback,int message,WPARAM w,LPARAM l) {
 (void)callback;(void)message;(void)w;assert(completed_count<4096);completed[completed_count++]=(LPWAVEHDR)l;
}
