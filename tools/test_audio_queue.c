#define __EMSCRIPTEN__ 1
#define EMUWEB_AUDIO_TEST 1
#include "../shim/emscripten/webaudio.c"
#include <stdio.h>
#include <stdatomic.h>
#include <sched.h>
static struct WaveHeader concurrent[2000];
static atomic_int producer_done;
static HWAVEOUT concurrent_handle;
static void *producer(void *unused) {
 (void)unused;
 for(unsigned i=0;i<2000;i++) emuweb_audio_write(concurrent_handle,&concurrent[i]);
 atomic_store(&producer_done,1);return NULL;
}
static void *consumer(void *unused) {
 (void)unused;
 unsigned iterations=0;
 for (;;) {
   pthread_mutex_lock(&audioMutex);
   uint32_t position=writePosition,gen=audioGeneration;
   int done=atomic_load(&producer_done)&&!pendingCount;
   pthread_mutex_unlock(&audioMutex);
   if(done)break;
   if (++iterations % 17==0) emuweb_audio_reset(concurrent_handle);
   emuAudioDispatch(position,gen);sched_yield();
 }
 return NULL;
}
int main(void) {
 struct WaveOut handle={1}; HWAVEOUT h=&handle;
 WaveFormat f={1,8,8000};
 assert(emuweb_audio_open(h,&f)==0);
 emuAudioDispatch(2,-(int)audioGeneration);
 uint8_t *bytes=malloc(200000);for(unsigned i=0;i<200000;i++)bytes[i]=(uint8_t)i;
 struct WaveHeader a={(char*)bytes,100000,123,NULL},b={(char*)bytes,1000,456,NULL};
 assert(!emuweb_audio_write(h,&a));assert(writePosition==65536);
 assert(!emuweb_audio_write(h,&b));assert(pendingCount==2);
 uint32_t gen=audioGeneration;
 emuAudioDispatch(40000,gen);assert(!completed_count);assert(writePosition==101000);
 for(uint32_t i=40000;i<100000;i++) assert(audioRing[i&RING_MASK]==(uint8_t)i);
 emuAudioDispatch(100000,gen);assert(completed_count==1&&completed[0]==&a&&a.dwUser==123);
 emuAudioDispatch(101000,gen);assert(completed_count==2&&completed[1]==&b);
 assert(!emuweb_audio_write(h,&a));uint32_t oldwrite=writePosition;
 assert(!emuweb_audio_reset(h));assert(completed_count==3);
 assert(!emuweb_audio_write(h,&b));
 emuAudioDispatch(oldwrite,gen);assert(completed_count==3);
 emuAudioDispatch(writePosition,audioGeneration);assert(completed_count==4);
 /* Suspended startup/tab drains silently; future running audio works. */
 assert(!emuweb_audio_write(h,&a));
 emuAudioDispatch(1,-(int)audioGeneration);assert(completed_count==5);
 assert(!emuweb_audio_write(h,&b));assert(completed_count==6&&pendingCount==0);
 emuAudioDispatch(2,-(int)audioGeneration);
 unsigned failure_before=completed_count;
 /* Failure retires all accepted headers, future calls never block. */
 assert(!emuweb_audio_write(h,&a));emuAudioDispatch(0,-(int)audioGeneration);
 assert(completed_count==failure_before+1);assert(emuweb_audio_write(h,&b)==MMSYSERR_ERROR);assert(completed_count==failure_before+2);
 emuweb_audio_close(h);emuAudioDispatch(0,gen);
 assert(!emuweb_audio_open(h,&f));emuAudioDispatch(2,-(int)audioGeneration);
 struct WaveHeader many[21];for(int i=0;i<21;i++){many[i]=(struct WaveHeader){(char*)bytes,100000,0,NULL};assert(emuweb_audio_write(h,&many[i])==(i==20?MMSYSERR_ERROR:0));}
 assert(pendingCount==20);assert(!emuweb_audio_reset(h));assert(pendingCount==0);
 /* Unsigned ring wrap and signed completion comparisons. */
 readPosition=writePosition=UINT32_MAX-500;__atomic_store_n(pWriteOff,writePosition,__ATOMIC_RELEASE);
 assert(!emuweb_audio_write(h,&b));assert(writePosition==499);
 unsigned before=completed_count;emuAudioDispatch(499,audioGeneration);assert(completed_count==before+1);
 emuweb_audio_close(h);f.wBitsPerSample=16;assert(!emuweb_audio_open(h,&f));emuAudioDispatch(2,-(int)audioGeneration);
 b.dwBufferLength=3;assert(emuweb_audio_write(h,&b)==MMSYSERR_ERROR);
 b.dwBufferLength=0;assert(!emuweb_audio_write(h,&b));
 emuweb_audio_close(h);
 f.wBitsPerSample=8;assert(!emuweb_audio_open(h,&f));emuAudioDispatch(2,-(int)audioGeneration);concurrent_handle=h;
 before=completed_count;
 for(unsigned i=0;i<2000;i++)concurrent[i]=(struct WaveHeader){(char*)bytes,512,0,NULL};
 pthread_t writer,reader;assert(!pthread_create(&writer,NULL,producer,NULL));assert(!pthread_create(&reader,NULL,consumer,NULL));
 pthread_join(writer,NULL);pthread_join(reader,NULL);
 assert(completed_count==before+2000);
 unsigned seen[2000]={0};
 for(unsigned i=before;i<completed_count;i++){ptrdiff_t index=completed[i]-concurrent;assert(index>=0&&index<2000);assert(!seen[index]++);}
 emuweb_audio_close(h);free(bytes);
 puts("audio queue: partial rings, ordered completion, reset generation, suspended drain, failure, bounds, wrap, 2000 concurrent headers PASS");
}
