// WebAudio backend for the Win32 waveOut surface (WASM target).
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
//
// Data flow: the emulation worker thread calls waveOutWrite() with PCM
// buffers; a bounded mutex-protected queue feeds a PCM ring in shared WASM
// heap. An AudioWorkletProcessor (created at waveOutOpen time, running at
// the ROM's native sample rate) drains the ring and reports absolute cursors
// to the main thread, which dispatches MM_WOM_DONE to the core's sound
// message thread exactly like the Android OpenSL ES bqPlayerCallback did.
#ifdef EMUWEB_AUDIO_TEST
#include "test_audio_stubs.h"
#else
#include "core/pch.h"
#include "win32-layer.h"
#include <emscripten.h>
#endif
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef __EMSCRIPTEN__

#define RING_SIZE (1 << 16)              // bytes, power of two
#define RING_MASK (RING_SIZE - 1)

/* Fixed lifetime: a disconnected worklet can finish a quantum after close.
 * Keeping this single bounded allocation avoids exposing freed WASM memory. */
static uint8_t *audioRing;
static uint32_t *pWriteOff, *pReadOff;
static pthread_mutex_t audioMutex = PTHREAD_MUTEX_INITIALIZER;
static uint32_t audioGeneration, readPosition, writePosition;
static int audioOpen, audioFailed, audioSuspended, audioBytesPerSample;
#define MAX_HEADERS 20
#define MAX_HEADER_BYTES (1024 * 1024)
typedef struct { LPWAVEHDR header; uint32_t copied, end; } AudioHeader;
static AudioHeader pending[MAX_HEADERS];
static unsigned pendingCount;
static HWAVEOUT gWaveOut;

// JS bootstrap: AudioContext at the ROM sample rate + AudioWorklet from a
// blob URL; the processor mirrors the ring read cursor locally and posts
// consumed byte counts back. wasmMemory.buffer is the SharedArrayBuffer.
HWAVEOUT GetCurrentWaveOut(void);

EM_JS(void, emuweb_audio_js_start, (int rate, int bytesPer,
                                    int ringOff, int writeOff, int readOff, int generation), {
	// AudioWorklet source built with plain concatenation: no template
	// literals inside EM_JS (acorn trips on nested backtick strings).
	var shared = typeof SharedArrayBuffer !== 'undefined' && wasmMemory.buffer instanceof SharedArrayBuffer;
	var session = { generation: generation, node: null, ctx: null, stopped: false, queue: [] };
	globalThis.__emuwebAudio = session;
	var SRC = [
		"class EmuOut extends AudioWorkletProcessor {",
		"  constructor(options) {",
		"    super();",
		"    var o = options.processorOptions;",
		// Threaded build: the ring lives in the shared WASM heap. Without
		// SharedArrayBuffer (cooperative build) the worklet keeps its own
		// ring and the producer posts each new PCM span to it.
		"    this.copy = !o.sab; this.w = 0;",
		"    this.i32 = this.copy ? null : new Int32Array(o.sab);",
		"    this.u8 = this.copy ? new Uint8Array(o.size) : new Uint8Array(o.sab);",
		"    this.wIdx = o.writeOff >> 2; this.rIdx = o.readOff >> 2;",
		"    this.ringOff = this.copy ? 0 : o.ringOff; this.size = o.size; this.mask = o.size - 1;",
		"    this.bps = o.bytesPer;",
		"    this.localRead = this.copy ? 0 : Atomics.load(this.i32, this.rIdx) >>> 0; this.generation = o.generation;",
		"    var self = this;",
		"    this.port.onmessage = function (e) {",
		"      if (e.data.pcm) {",
		"        var at = e.data.at >>> 0, pcm = e.data.pcm;",
		"        for (var k = 0; k < pcm.length; k++) self.u8[(at + k) & self.mask] = pcm[k];",
		"        self.w = (at + pcm.length) >>> 0; return;",
		"      }",
		"      self.localRead = e.data.position >>> 0; self.generation = e.data.generation;",
		"      if (self.copy) self.w = self.localRead;",
		"    };",
		"  }",
		"  process(inputs, outputs) {",
		"    var out = outputs[0][0];",
		"    var w = this.copy ? this.w : Atomics.load(this.i32, this.wIdx);",
		"    var avail = (w - this.localRead) >>> 0;",
		"    if (avail > this.size) avail = 0;",
		
		"    var played = 0;",
		"    for (var i = 0; i < out.length; i++) {",
		"      if (played + this.bps <= avail) {",
		"        var off = this.ringOff + (this.localRead & this.mask);",
		"        out[i] = this.bps === 2",
		"          ? (((this.u8[off] | (this.u8[this.ringOff + ((this.localRead + 1) & this.mask)] << 8)) << 16) >> 16) / 32768",
		"          : (this.u8[off] - 128) / 128;",
		"        this.localRead = (this.localRead + this.bps) >>> 0; played += this.bps;",
		"      } else { out[i] = 0; }",
		"    }",
		"    if (played > 0) this.port.postMessage({position:this.localRead,generation:this.generation});",
		"    return true;",
		"  }",
		"}",
		"registerProcessor('emuweb-out', EmuOut);",
	].join("\n");
	(function () {
		try {
			var AC = globalThis.AudioContext || globalThis.webkitAudioContext;
			var ctx = new AC({ sampleRate: rate, latencyHint: 'interactive' });
			session.ctx = ctx;
			var wire = function (node) {
				node.connect(ctx.destination);
				var resume = function () { ctx.resume().catch(function () {}); };
				resume();
				document.addEventListener('pointerdown', resume);
				document.addEventListener('keydown', resume);
				session.node = node; session.resume = resume;
				ctx.onstatechange = function () {
					if (!session.stopped) _emuAudioDispatch(ctx.state === "running" ? 2 : 1, -session.generation);
				};
				ctx.onstatechange();
				if (session.flush) node.port.postMessage(session.flush);
				session.queue.forEach(function (m) { node.port.postMessage(m); });
				session.queue = [];
			};
			if (!ctx.audioWorklet || globalThis.emuWebLite) {
				// No AudioWorklet: browsers offer it only in secure contexts, so
				// a plain-http page (cooperative build) gets here. A main-thread
				// ScriptProcessor plays the same ring, read straight from the
				// WASM heap, which this build does not share with any thread.
				var sp = ctx.createScriptProcessor(1024, 0, 1);
				var st = { localRead: HEAPU32[readOff >> 2] >>> 0, generation: session.generation };
				sp.port = { postMessage: function (m) {
					if (m.pcm) return;
					st.localRead = m.position >>> 0; st.generation = m.generation;
				} };
				sp.onaudioprocess = function (e) {
					var out = e.outputBuffer.getChannelData(0), mask = (1 << 16) - 1;
					var avail = ((HEAPU32[writeOff >> 2] >>> 0) - st.localRead) >>> 0;
					if (avail > (1 << 16)) avail = 0;
					var played = 0;
					for (var i = 0; i < out.length; i++) {
						if (played + bytesPer <= avail) {
							var off = ringOff + (st.localRead & mask);
							out[i] = bytesPer === 2
								? (((HEAPU8[off] | (HEAPU8[ringOff + ((st.localRead + 1) & mask)] << 8)) << 16) >> 16) / 32768
								: (HEAPU8[off] - 128) / 128;
							st.localRead = (st.localRead + bytesPer) >>> 0; played += bytesPer;
						} else out[i] = 0;
					}
					if (played > 0) { try { _emuAudioDispatch(st.localRead | 0, st.generation | 0); } catch (err) {} }
				};
				wire(sp);
				return;
			}
			var url = URL.createObjectURL(new Blob([SRC], { type: 'application/javascript' }));
			ctx.audioWorklet.addModule(url).then(function () {
				URL.revokeObjectURL(url);
				if (session.stopped) {
					// emuweb_audio_js_stop closed the context already; Firefox throws on a second close.
					if (ctx.state !== 'closed') ctx.close().catch(function () {});
					return;
				}
				var node = new AudioWorkletNode(ctx, 'emuweb-out', {
					numberOfInputs: 0, numberOfOutputs: 1, outputChannelCount: [1],
					processorOptions: {
						sab: shared ? wasmMemory.buffer : null, ringOff: ringOff, size: 1 << 16,
						writeOff: writeOff, readOff: readOff, bytesPer: bytesPer, generation: session.generation,
					},
				});
				node.port.onmessage = function (e) {
					try { _emuAudioDispatch(e.data.position | 0, e.data.generation | 0); } catch (err) {}
				};
				wire(node);
			}).catch(function (err) {
				console.warn('emu-web audio unavailable:', err);
				try { _emuAudioDispatch(0, -session.generation); } catch (e) {}
			});
		} catch (err) {
			console.warn('emu-web audio unavailable:', err);
			try { _emuAudioDispatch(0, -session.generation); } catch (e) {}
		}
	})();
});

EM_JS(void, emuweb_audio_js_flush, (int generation, int position), {
 const a = globalThis.__emuwebAudio;
 if (a) {
   a.generation = generation;
   a.flush = {generation:generation, position:position >>> 0};
   if (a.node) a.node.port.postMessage(a.flush);
 }
});
// Cooperative build: hand the bytes [from, to) of the ring to the worklet.
EM_JS(void, emuweb_audio_js_push, (int ringOff, int from, int to), {
 const a = globalThis.__emuwebAudio;
 if (!a || a.stopped) return;
 var n = (to - from) >>> 0, pcm = new Uint8Array(n), mask = (1 << 16) - 1;
 for (var k = 0; k < n; k++) pcm[k] = HEAPU8[ringOff + ((from + k) & mask)];
 var m = { pcm: pcm, at: from >>> 0 };
 if (a.node) a.node.port.postMessage(m, [pcm.buffer]); else a.queue.push(m);
});
EM_JS(void, emuweb_audio_js_stop, (), {
 const a = globalThis.__emuwebAudio;
 if (a) {
   a.stopped = true;
   if (a.resume) {
     document.removeEventListener('pointerdown', a.resume);
     document.removeEventListener('keydown', a.resume);
   }
   if (a.node) a.node.disconnect();
   if (a.ctx) a.ctx.close().catch(function () {});
   globalThis.__emuwebAudio = null;
 }
});

#if EMUXX == 71
// A firmware tone has its complete duration up front. Give Web Audio one
// continuous source and keep its render clock independent of PCM delivery.
void emuweb_audio_tone(unsigned hz, unsigned ms, unsigned level) {
 MAIN_THREAD_ASYNC_EM_ASM({
   const audio = globalThis.__emuwebAudio;
   if (!audio || audio.stopped) return;
   if (audio.tone) {
     audio.tone.stop(audio.ctx.currentTime);
     audio.tone = null;
   }
   const ctx = audio.ctx;
   if (!$0 || !$1 || ctx?.state !== "running") return;
   const tone = ctx.createOscillator();
   const gain = ctx.createGain();
   tone.type = "square";
   tone.frequency.value = $0;
   gain.gain.value = $2 / 256;
   tone.connect(gain).connect(ctx.destination);
   tone.onended = () => {
     tone.disconnect();
     gain.disconnect();
     if (audio.tone === tone) audio.tone = null;
   };
   audio.tone = tone;
   const start = ctx.currentTime;
   tone.start(start);
   tone.stop(start + $1 / 1000);
 }, hz, ms, level);
}
#endif

/* Called under audioMutex. No waits and no JS calls under this mutex. The
 * core owns headers until MM_WOM_DONE; never touch one after posting it. */
static void complete_header(HWAVEOUT hwo, LPWAVEHDR header) {
 PostThreadMessage(hwo->dwCallback, MM_WOM_DONE, (WPARAM)hwo, (LPARAM)header);
}
static void discard_headers(HWAVEOUT hwo) {
 for (unsigned i=0; i<pendingCount; ++i) complete_header(hwo,pending[i].header);
 pendingCount=0;
}
static void pump(void) {
#ifdef EMUWEB_COOP
 uint32_t pushedFrom=writePosition;
#endif
 for (unsigned i=0; i<pendingCount; ++i) {
   AudioHeader *p=&pending[i];
   if (p->copied==p->header->dwBufferLength) continue;
   uint32_t remaining=p->header->dwBufferLength-p->copied;
   uint32_t freeBytes=RING_SIZE-(uint32_t)(writePosition-readPosition);
   uint32_t count=remaining < freeBytes ? remaining : freeBytes;
   count -= count % audioBytesPerSample;
   for (uint32_t j=0;j<count;++j)
     audioRing[(writePosition+j)&RING_MASK]=((uint8_t*)p->header->lpData)[p->copied+j];
   p->copied+=count; writePosition+=count;
   if (p->copied==p->header->dwBufferLength) p->end=writePosition;
   else break;
 }
 __atomic_store_n(pWriteOff,writePosition,__ATOMIC_RELEASE);
#ifdef EMUWEB_COOP
 if (writePosition!=pushedFrom)
   emuweb_audio_js_push((int)(intptr_t)audioRing,(int)pushedFrom,(int)writePosition);
#endif
}
int emuweb_audio_open(HWAVEOUT hwo, LPCWAVEFORMATEX format) {
 if (!format || format->nChannels!=1 ||
     (format->wBitsPerSample!=8 && format->wBitsPerSample!=16)) return -1;
 pthread_mutex_lock(&audioMutex);
 if (audioOpen) { pthread_mutex_unlock(&audioMutex); return -1; }
 if (!audioRing) audioRing=calloc(1,RING_SIZE+8);
 if (!audioRing) { pthread_mutex_unlock(&audioMutex); return -1; }
 pWriteOff=(uint32_t*)(audioRing+RING_SIZE); pReadOff=pWriteOff+1;
 readPosition=writePosition=0; pendingCount=0;
 __atomic_store_n(pWriteOff,0,__ATOMIC_RELEASE);
 __atomic_store_n(pReadOff,0,__ATOMIC_RELEASE);
 audioBytesPerSample=format->wBitsPerSample/8;
 audioFailed=0; audioSuspended=1; audioOpen=1; gWaveOut=hwo;
 uint32_t generation=++audioGeneration;
 pthread_mutex_unlock(&audioMutex);
 emuweb_audio_js_start(format->nSamplesPerSec,audioBytesPerSample,
   (int)(intptr_t)audioRing,(int)(intptr_t)pWriteOff,(int)(intptr_t)pReadOff,generation);
 return 0;
}
void emuweb_audio_close(HWAVEOUT hwo) {
 pthread_mutex_lock(&audioMutex);
 if (!audioOpen || hwo!=gWaveOut) { pthread_mutex_unlock(&audioMutex); return; }
 audioOpen=0; ++audioGeneration;
 discard_headers(hwo); gWaveOut=NULL;
 pthread_mutex_unlock(&audioMutex);
 emuweb_audio_js_stop();
}
MMRESULT emuweb_audio_write(HWAVEOUT hwo, LPWAVEHDR header) {
 pthread_mutex_lock(&audioMutex);
 if (!audioOpen || hwo!=gWaveOut || audioFailed || pendingCount==MAX_HEADERS ||
     header->dwBufferLength>MAX_HEADER_BYTES ||
     header->dwBufferLength % audioBytesPerSample ||
     (header->dwBufferLength && !header->lpData)) {
   /* The upstream caller transfers ownership even on a backend error. */
   complete_header(hwo,header);
   pthread_mutex_unlock(&audioMutex); return MMSYSERR_ERROR;
 }
 if (audioSuspended || !header->dwBufferLength) complete_header(hwo,header);
 else { pending[pendingCount++]=(AudioHeader){header,0,0}; pump(); }
 pthread_mutex_unlock(&audioMutex);
 return MMSYSERR_NOERROR;
}
/* Negative generation tokens carry lifecycle controls:0=failed,1=suspended,
 * 2=running. Suspended audio is silently completed, never backpressures CPU.
 * Absolute byte positions and generation tokens make delayed reset/close
 * messages harmless. The worklet never writes the producer's cursors. */
EMSCRIPTEN_KEEPALIVE
void emuAudioDispatch(int position, int generation) {
 pthread_mutex_lock(&audioMutex);
 int failure=generation < 0;
 uint32_t token=failure ? (uint32_t)(-(int64_t)generation) : (uint32_t)generation;
 if (!audioOpen || token!=audioGeneration) {
   pthread_mutex_unlock(&audioMutex); return;
 }
 if (failure && position==2) {
   audioSuspended=0; pthread_mutex_unlock(&audioMutex); return;
 }
 if (failure && position==1) {
   audioSuspended=1; discard_headers(gWaveOut);
   readPosition=writePosition;
   __atomic_store_n(pReadOff,readPosition,__ATOMIC_RELEASE);
   uint32_t token=++audioGeneration, cursor=readPosition;
   pthread_mutex_unlock(&audioMutex);
   emuweb_audio_js_flush(token,cursor); return;
 }
 if (failure) {
   audioFailed=1; discard_headers(gWaveOut);
   pthread_mutex_unlock(&audioMutex); return;
 }
 uint32_t advance=(uint32_t)position-readPosition;
 if (advance > (uint32_t)(writePosition-readPosition)) {
   pthread_mutex_unlock(&audioMutex); return;
 }
 readPosition=(uint32_t)position;
 __atomic_store_n(pReadOff,readPosition,__ATOMIC_RELEASE);
 while (pendingCount && pending[0].copied==pending[0].header->dwBufferLength &&
        (int32_t)(readPosition-pending[0].end)>=0) {
   LPWAVEHDR header=pending[0].header;
   memmove(pending,pending+1,(--pendingCount)*sizeof pending[0]);
   complete_header(gWaveOut,header);
 }
 pump();
 pthread_mutex_unlock(&audioMutex);
}
MMRESULT emuweb_audio_reset(HWAVEOUT hwo) {
 pthread_mutex_lock(&audioMutex);
 if (!audioOpen || hwo!=gWaveOut) { pthread_mutex_unlock(&audioMutex); return MMSYSERR_ERROR; }
 discard_headers(hwo);
 readPosition=writePosition;
 __atomic_store_n(pReadOff,readPosition,__ATOMIC_RELEASE);
 uint32_t generation=++audioGeneration, position=readPosition;
 pthread_mutex_unlock(&audioMutex);
 emuweb_audio_js_flush(generation,position);
 return MMSYSERR_NOERROR;
}
void emuweb_audio_set_handle(HWAVEOUT hwo) {
 pthread_mutex_lock(&audioMutex); gWaveOut=hwo; pthread_mutex_unlock(&audioMutex);
}
HWAVEOUT GetCurrentWaveOut(void) {
 pthread_mutex_lock(&audioMutex); HWAVEOUT result=gWaveOut; pthread_mutex_unlock(&audioMutex); return result;
}
#endif
