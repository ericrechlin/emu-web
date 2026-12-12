// SPDX-License-Identifier: GPL-2.0-or-later
// Include once in each family bridge, after its soundAvailable definition.
// redeye.c already checks parity and decodes the IR stream. The web
// printer consumes the data bytes directly through emuPrinterDrain.
#define PRINTER_RING (1 << 16)
static unsigned char printerRing[PRINTER_RING];
static unsigned char printerStaging[4096];
static volatile uint32_t printerWrite = 0, printerRead = 0;

static volatile uint32_t printerOverflow = 0;  // dropped bytes (reported)

// SPSC ring: only the CPU worker thread writes, only the browser main
// thread reads (emuPrinterDrain). Counters use acquire/release atomics —
// plain volatile would be a C data race across pthreads. On overflow the
// NEWEST byte is dropped and counted: never a silent loss, never an
// overwrite of unread paper.
void sendByteUdp(unsigned char byteSent) {
	uint32_t w = __atomic_load_n(&printerWrite, __ATOMIC_RELAXED);
	uint32_t r = __atomic_load_n(&printerRead, __ATOMIC_ACQUIRE);
	if (w - r >= PRINTER_RING) {
		__atomic_fetch_add(&printerOverflow, 1, __ATOMIC_RELAXED);
		return;
	}
	printerRing[w & (PRINTER_RING - 1)] = byteSent;
	__atomic_store_n(&printerWrite, w + 1, __ATOMIC_RELEASE);
}

EMSCRIPTEN_KEEPALIVE int emuPrinterDrain(void) {
	uint32_t w = __atomic_load_n(&printerWrite, __ATOMIC_ACQUIRE);
	uint32_t r = __atomic_load_n(&printerRead, __ATOMIC_RELAXED);
	uint32_t pending = w - r;
	if (!pending) return 0;
	if (pending > sizeof(printerStaging)) pending = sizeof(printerStaging);
	for (uint32_t i = 0; i < pending; i++)
		printerStaging[i] = printerRing[(r + i) & (PRINTER_RING - 1)];
	__atomic_store_n(&printerRead, r + pending, __ATOMIC_RELEASE);
	return (int) pending;
}

EMSCRIPTEN_KEEPALIVE void *emuPrinterStaging(void) { return printerStaging; }

EMSCRIPTEN_KEEPALIVE int emuSoundAvailable(void) { return soundAvailable ? 1 : 0; }

EMSCRIPTEN_KEEPALIVE unsigned int emuPrinterOverflow(void) { return __atomic_load_n(&printerOverflow, __ATOMIC_RELAXED); }
