#!/usr/bin/env python3
"""ASAN-check real shim thread-exit and CloseHandle thread-case ownership."""
import pathlib, subprocess, tempfile
root=pathlib.Path(__file__).resolve().parents[1]
s=(root/'shim/win32-layer.c').read_text()
import re
# ThreadStart returns void * since the cooperative build (a void pthread
# start routine traps in WebAssembly); accept either signature.
m=re.search(r'static void \*?ThreadStart\(',s)
if not m: raise SystemExit('shim/win32-layer.c: ThreadStart not found')
start=s[m.start():s.index('\nHANDLE CreateThread',m.start())]
a=s.index('case HANDLE_TYPE_THREAD:',s.index('BOOL WINAPI CloseHandle('))
case=s[a:s.index('case HANDLE_TYPE_COM:',a)]
caps_start=s.index('MMRESULT waveOutGetDevCaps(')
caps=s[caps_start:s.index('MMRESULT waveOutGetID(',caps_start)]
header=(root/'shim/win32-layer.h').read_text()
a=header.index('typedef struct tagWAVEOUTCAPS')
caps_type=header[a:header.index('\n#define WAVE_FORMAT_4M08',a)]
source=r'''
#include <assert.h>
#include <pthread.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
typedef uint16_t WORD; typedef uint32_t DWORD; typedef unsigned UINT,MMVERSION; typedef char TCHAR; typedef uintptr_t UINT_PTR; typedef int MMRESULT;
#define MAXPNAMELEN 32
#define WAVE_FORMAT_4M08 0x100
#define MMSYSERR_ERROR 1
#define MMSYSERR_NOERROR 0
CAPSTYPE
CAPSFUNCTION
#define TRUE 1
#define FALSE 0
#define HANDLE_TYPE_INVALID 0
#define HANDLE_TYPE_THREAD 1
#define HANDLE_TYPE_EVENT 2
#define THREAD_LOGD(...) ((void)0)
typedef void *LPVOID;
typedef struct Handle {
 int handleType,threadIndex;
 pthread_t threadId;
 pthread_mutex_t threadMessageLock;
 struct Handle *threadEventMessage;
 void (*threadStartAddress)(void*);
 void *threadParameter;
} *HANDLE;
static HANDLE threads[30];
static int freed_events,called;
static void jniDetachCurrentThread(void) {}
static int CloseHandle(HANDLE hObject) {
 switch(hObject->handleType) {
 CASE
 case HANDLE_TYPE_EVENT:++freed_events;free(hObject);return 1;
 default:abort();
 }
}
START
static void callback(void *p){assert(p==(void*)123);called++;}
int main(void){
 struct {WAVEOUTCAPS caps; unsigned guard;} wc;memset(&wc,0x5a,sizeof wc);
 assert(!waveOutGetDevCaps(0,&wc.caps,sizeof wc.caps));
 assert(wc.caps.dwFormats==WAVE_FORMAT_4M08&&wc.caps.wChannels==1&&wc.guard==0x5a5a5a5a);
 assert(waveOutGetDevCaps(0,NULL,0)==MMSYSERR_ERROR);
 HANDLE h=calloc(1,sizeof *h);h->handleType=HANDLE_TYPE_THREAD;
 h->threadStartAddress=callback;h->threadParameter=(void*)123;
 h->threadEventMessage=calloc(1,sizeof *h);h->threadEventMessage->handleType=HANDLE_TYPE_EVENT;
 pthread_mutex_init(&h->threadMessageLock,NULL);threads[0]=h;
 ThreadStart(h);
 assert(called==1&&!threads[0]&&freed_events==0);
 assert(CloseHandle(h));assert(freed_events==1);
}
'''.replace('CASE',case).replace('START',start).replace('CAPSTYPE',caps_type).replace('CAPSFUNCTION',caps)
with tempfile.TemporaryDirectory(prefix='emu-thread-owner-') as d:
 p=pathlib.Path(d)/'test.c';p.write_text(source);exe=pathlib.Path(d)/'test'
 subprocess.run(['cc','-g','-fsanitize=address,undefined','-pthread',str(p),'-o',str(exe)],check=True)
 subprocess.run([str(exe)],check=True)
print('real shim exit/close thread-event ownership and sound capability ASAN PASS')
