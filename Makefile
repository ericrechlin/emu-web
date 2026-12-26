# emu-web — WebAssembly ports of Emu28/Emu42/Emu48/Emu71 (GPL-2.0-or-later)
# Shared shim: shim/ (dgis win32-layer fork with WASM adaptations).
# Per-target glue: targets/<emu>/. Core and face sources are pinned in docs/UPSTREAM.md.
# Toolchain: Emscripten, located by tools/emsdk-path.sh; EMU_WEB_EMSDK (from
# the environment or the make command line) or EMSDK=... selects another SDK.
# Concurrency: prefer single-job builds when the SDK is shared.

.DEFAULT_GOAL := all
EMSDK ?= $(if $(EMU_WEB_EMSDK),$(EMU_WEB_EMSDK),$(shell tools/emsdk-path.sh))
EMCC := $(EMSDK)/upstream/emscripten/emcc
EMXX := $(EMSDK)/upstream/emscripten/em++

SHIM_DEPS := shim/emu.h $(wildcard shim/win32/*.h) shim/win32-layer.h \
	$(wildcard shim/emscripten/*.h) $(wildcard shim/emscripten/*/*.h)

EXPORTS := _emuFaceActive,_emuSaveRefused,_emuDebuggerHolds,_emuLcdGrid,_emuLcdMatrix,_emuLcdPitch,_emuButtonGeometry,_emuTimerMetric,_start,_stop,_drawScreen,_emuTakeScreenDirty,_emuButtonDown,_emuButtonUp,_emuKeyDown,_emuKeyUp,_emuEndTaps,_isDocumentAvailable,_getState,_getCurrentModel,_getKMLLog,_getKMLTitle,_getCurrentFilename,_getCurrentKml,_setCurrentKml,_getEmuDirectory,_setEmuDirectory,_screenBuffer,_screenStride,_getScreenPositionX,_getScreenPositionY,_getScreenWidth,_getScreenHeight,_emuFileNew,_emuFileOpen,_emuFileSave,_emuFileSaveAs,_emuFileClose,_emuStackCopy,_emuStackPaste,_emuSetPasteText,_emuAudioDispatch,_emuPrinterDrain,_emuPrinterStaging,_emuSoundAvailable,_emuPrinterOverflow,_emuSetSpeed,_emuGetSpeed,_emuHasLcdDelay,_emuSetLcdDelay,_emuGetLcdDelay,_emuSetSound,_emuCycles,_emuIsAsleep,_emuChangeKml,_emuRightButtonDown,_emuIsButton,_emuDbgDescribe,_emuDbgRegs,_emuDbgSetReg,_emuDbgRun,_emuDbgBreak,_emuDbgStepInto,_emuDbgStepOver,_emuDbgStepOut,_emuDbgOff,_emuDbgMode,_emuDbgBpAdd,_emuDbgBpSet,_emuDbgBpRemove,_emuDbgBpClear,_emuDbgRpl,_emuDbgDisasm,_emuMemDescribe,_emuMemSetMap,_emuMemRead,_emuMemWrite,_emuViewReset
comma := ,
empty :=
space := $(empty) $(empty)
LITE_EXCLUDED_EXPORTS := _emuLcdGrid _getKMLLog _emuDbgDescribe _emuDbgRegs _emuDbgSetReg _emuDbgRun _emuDbgBreak _emuDbgStepInto _emuDbgStepOver _emuDbgStepOut _emuDbgOff _emuDbgMode _emuDbgBpAdd _emuDbgBpSet _emuDbgBpRemove _emuDbgBpClear _emuDbgRpl _emuDbgDisasm _emuMemDescribe _emuMemSetMap _emuMemWrite
LITE_EXPORTS := $(subst $(space),$(comma),$(filter-out $(LITE_EXCLUDED_EXPORTS),$(subst $(comma),$(space),$(EXPORTS))))

# The browser builds are a port of the Windows programs: the guards in the cores (docs/CORES.md).
PORT_FLAGS := -DEMUPLUS_PORT -DEMUPLUS_PORT_WEB -DNP_FACE_BACKGROUND_ALPHA
SHIM_SRC := shim/emscripten/web-kml.c shim/emscripten/web-window.c shim/emscripten/web-cache.c shim/win32-layer.c shim/emscripten/android-compat.c shim/emscripten/webaudio.c shim/emscripten/emu-settings.c shim/emscripten/key-hold.c shim/emscripten/run-state.c shim/emscripten/snapshot.c shim/emscripten/emu-debug.c
# Every change of the cores' run state passes shim/emscripten/run-state.c.
STATE_LINK := -Wl,--wrap=SwitchToState,--wrap=EvalOpcode,--wrap=WaitForSingleObject,--wrap=SetHP48Time,--wrap=SuspendDebugger,--wrap=WaitForSleepState
# Per-target additions to EXPORTS (empty for targets that define none).
emu42_EXTRA_EXPORTS := ,_emuObjectLoad,_emuObjectSave,_emuKeyHoldStat,_emuRegistersText,_emuRegistersShown
emu28_EXTRA_EXPORTS := ,_emuModulesMisplaced,_emuObjectLoad,_emuObjectSave,_emuKeyHoldStat
emu48_EXTRA_EXPORTS := ,_emuObjectLoad,_emuObjectSave,_emuCardsDescribe,_emuSetPort1,_emuSetPort2,_emuApplyCards,_emuCardIdleMs,_emuCardsFlush,_emuPort1Export,_emuPort1Attach,_emuCardsRename,_emuSdCardImage,_emuSdCardWrites,_emuSdCardCreate,_emuSdCardSelect,_emuKeyHoldStat
# Every key edge and every read of the keyboard passes targets/emu71/emu-web-bridge.c.
emu71_LINK := -Wl,--wrap=KeyboardEvent,--wrap=ScanKeyboard
emu71_EXTRA_EXPORTS := ,_emuPasteReady,_emuPortDescribe,_emuPortSet,_emuDisplayOn,_emuViewReset,_emuSetRealSpeed,_emuLifSnapshot,_emuLifLabel,_emuLifExport,_malloc,_free,_emuKeyWaitStat,_emuKeyTrace,_emuPortDiag,_emuModuleCheck,_emuPeekHex,_emuTerminalPollFrame,_emuTerminalFit,_emuTerminalZoom,_emuTerminalState,_emuTerminalCommand,_emuTerminalDosKeyboard,_emuTerminalKeyDown,_emuTerminalKeyUp,_emuTerminalReleaseKeys,_emuTerminalHintDown,_emuTerminalHintUp,_emuTerminalHintAt,_emuTerminalDosMap,_emuTerminalText,_emuDriveSizes,_emuDriveStatus,_emuDriveJson,_emuDriveError,_emuDriveNews,_emuDriveAttach,_emuDriveCreate,_emuDriveDetach,_emuDriveSetSize,_emuDriveFlush,_emuDriveCopy,_emuLoadStart,_emuLoadAnswer,_emuLoadCancel,_emuLoadPoll,_emuLoadDone,_emuSettingsDump,_emuSettingsLoad,_emuDoslinkEnable,_emuDoslinkEnabled,_emuDoslinkSetIn,_emuDoslinkSetOut,_emuDoslinkFlush,_emuDoslinkClear
# KML skin setup and the font rasterizer can share the main C stack.
STACK_KB = 256
WEB_STACK = -sSTACK_SIZE=$(STACK_KB)KB
# A function that takes more than 64 KB of the C stack is an error: the main
# stack, each thread and each fiber have 256 KB, and nothing stops one that needs more.
FRAME_BYTES = 65536
FRAME_LIMIT = -Wframe-larger-than=$(FRAME_BYTES) -Werror=frame-larger-than -DEMUWEB_STACK_KB=$(STACK_KB)
# imgfile.c, for the HP-71B's drives, has a buffer of 1 MB on the stack.
build/emu71/%: STACK_KB = 2560
build/emu71/%: FRAME_BYTES = 1126400
WEB_MODULE := -sMODULARIZE=1 -sEXPORT_NAME=makeEmuWeb
RUNTIME_METHODS := ccall,cwrap,FS,IDBFS,stringToUTF8,UTF8ToString,HEAPU8

COOP_EXPORTS := _coopRun,_coopLastRet,_coopTakeSwapped,_coopStat
COOP_DEPS := $(wildcard shim/emscripten/coop*.c) shim/emscripten/coop.h
COOP_REPLACED_emu71 := emu-web-ports.c emu-web-lif.c emu-web-terminal.c emu-web-hpildisk.c emu-web-loadprog.c
COOP_EXTRA_emu71 := shim/emscripten/coop-emu71-ports.c shim/emscripten/coop-emu71-lif.c shim/emscripten/coop-emu71-terminal.c shim/emscripten/coop-emu71-hpildisk.c shim/emscripten/coop-emu71-loadprog.c

# ---- per-target definitions ---------------------------------------------
# $(1): target name  $(2): EMUXX define  $(3): dgis tree
# $(4): active core .c files (core/ relative)  $(5): extra tree sources
# $(6): extra compiler flags  $(7): extra target-local sources (targets/<emu>/)
# $(8): C++ sources (compiled once for the threaded and once for the cooperative build)
define TARGET

$(1)_TREE := third_party/$(1)plus
$(1)_PORT := third_party/$(3)/app/src/main/cpp
$(1)_HEADERS := targets/common/emu-web-output.inc targets/common/emu-web-clipboard.inc targets/common/hp-symbols.h $(wildcard targets/$(1)/*.h \
	third_party/$(1)plus/core/*.h third_party/$(1)plus/core/*.H \
	third_party/$(1)plus/core/*/*.h third_party/$(1)plus/core/third_party/stb/*.h) \
	third_party/$(1)plus/core/kml.c third_party/$(1)plus/core/files.c $(wildcard third_party/$(1)plus/core/hpildisk.c)
# What a .face skin does in a KML script: Emu71+ has the web's version in its facewin.c, the others have it here.
$(1)_FACEWIN := $(if $(filter emu71,$(1)),third_party/$(1)plus/core/facewin.c,targets/$(1)/facewin_web.c)
$(1)_SRC := $(addprefix $$($(1)_TREE)/core/,$(addsuffix .c,$(4) face)) $$($(1)_FACEWIN) \
	$(addprefix $$($(1)_TREE)/core/,$(addsuffix .c,scale scalepix annunc face/np_face face/np_face_raster)) \
	$(addprefix $$($(1)_PORT)/,$(5)) $(SHIM_SRC) \
	targets/$(1)/emu-web-app.c targets/$(1)/emu-web-bridge.c \
	$(addprefix targets/$(1)/,$(7))

$(1)_CXX_SRC := $(8)
$(1)_CXX_MT := $$(patsubst %.cpp,build/$(1)/mt/%.o,$$($(1)_CXX_SRC))
$(1)_CXX_COOP := $$(patsubst %.cpp,build/$(1)/coop/%.o,$$($(1)_CXX_SRC))

# The two builds can include different headers. Keep the compiler's
# dependency list alongside each object.
-include $$($(1)_CXX_MT:.o=.d) $$($(1)_CXX_COOP:.o=.d)

build/$(1)/mt/%.o: %.cpp Makefile
	@mkdir -p $$(dir $$@)
	$$(EMXX) -std=c++17 -DEMUXX=$(2) $(PORT_FLAGS) $(6) -Ishim -Ishim/win32 -I$$($(1)_TREE)/core -fno-strict-aliasing -pthread -Wno-everything $$(FRAME_LIMIT) -O2 -MMD -MP -c $$< -o $$@

build/$(1)/coop/%.o: %.cpp Makefile
	@mkdir -p $$(dir $$@)
	$$(EMXX) -std=c++17 -DEMUXX=$(2) $(PORT_FLAGS) -DEMUWEB_COOP -DEMUPLUS_PORT_WEB_COOP $(6) -Ishim -Ishim/win32 -I$$($(1)_TREE)/core -fno-strict-aliasing -Wno-everything $$(FRAME_LIMIT) -O2 -MMD -MP -c $$< -o $$@

build/$(1)/$(1).js: $$($(1)_SRC) $$($(1)_CXX_MT) $(SHIM_DEPS) $$($(1)_HEADERS) Makefile
	@mkdir -p build/$(1)
	$$(EMCC) -DEMUXX=$(2) $(PORT_FLAGS) -DNP_FACE_EMBED -DNEW_WIN32_SOUND_ENGINE $(6) \
		-Ishim -Ishim/win32 -I$$($(1)_TREE) -I$$($(1)_TREE)/core -Itargets/$(1) -I$$($(1)_PORT) -I$$($(1)_TREE)/core/third_party/stb -ffp-contract=off -fno-strict-aliasing \
		-pthread -sPTHREAD_POOL_SIZE=6 -sALLOW_MEMORY_GROWTH=1 \
		-sINITIAL_MEMORY=64MB -sMAXIMUM_MEMORY=1GB $$(WEB_STACK) \
		-sEXPORTED_RUNTIME_METHODS=$(RUNTIME_METHODS) \
		-lidbfs.js -sEXPORTED_FUNCTIONS=$(EXPORTS)$$($(1)_EXTRA_EXPORTS) \
		-Wno-everything $$(FRAME_LIMIT) -O2 $(WEB_MODULE) \
		$(STATE_LINK) $$($(1)_LINK) $$($(1)_SRC) $$($(1)_CXX_MT) -o build/$(1)/$(1).js

build/$(1)/$(1)-node.js: $$($(1)_SRC) $$($(1)_CXX_MT) $(SHIM_DEPS) $$($(1)_HEADERS) Makefile
	@mkdir -p build/$(1)
	$$(EMCC) -DEMUXX=$(2) $(PORT_FLAGS) -DNP_FACE_EMBED -DNEW_WIN32_SOUND_ENGINE $(6) \
		-Ishim -Ishim/win32 -I$$($(1)_TREE) -I$$($(1)_TREE)/core -Itargets/$(1) -I$$($(1)_PORT) -I$$($(1)_TREE)/core/third_party/stb -ffp-contract=off -fno-strict-aliasing \
		-pthread -sPTHREAD_POOL_SIZE=6 -sALLOW_MEMORY_GROWTH=1 \
		-sINITIAL_MEMORY=64MB -sMAXIMUM_MEMORY=1GB $$(WEB_STACK) \
		-sEXPORTED_RUNTIME_METHODS=$(RUNTIME_METHODS) \
		-lidbfs.js -sEXPORTED_FUNCTIONS=$(EXPORTS)$$($(1)_EXTRA_EXPORTS) \
		-Wno-everything $$(FRAME_LIMIT) -O2 -sMODULARIZE=1 -sEXPORT_NAME=makeEmu -sENVIRONMENT=node \
		$(STATE_LINK) $$($(1)_LINK) $$($(1)_SRC) $$($(1)_CXX_MT) -o build/$(1)/$(1)-node.js

# Cooperative variant (no SharedArrayBuffer, no cross-origin isolation): the
# same sources with Win32 threads run as fibers on the browser main thread
# (shim/emscripten/coop.c). The core's engine.c and the bridges are compiled
# through thin wrappers that include them unchanged.
$(1)_COOP_SRC := $$(filter-out $$($(1)_TREE)/core/engine.c targets/$(1)/emu-web-bridge.c \
	$(addprefix targets/$(1)/,$(COOP_REPLACED_$(1))),$$($(1)_SRC)) \
	shim/emscripten/coop.c shim/emscripten/coop-engine.c shim/emscripten/coop-bridge.c \
	$(COOP_EXTRA_$(1))

$(1)_LITE_SRC := $$(filter-out %/lodepng.c %/pngcrc.c %/stegano.c,$$($(1)_COOP_SRC))
build/$(1)/$(1)-coop.js: private COOP_MODE_SRC = $(1)_COOP_SRC
build/$(1)/$(1)-coop.js: private COOP_MODE_EXPORTS = $(EXPORTS)
build/$(1)/$(1)-lite.js: private COOP_MODE_SRC = $(1)_LITE_SRC
build/$(1)/$(1)-lite.js: private COOP_MODE_EXPORTS = $(LITE_EXPORTS),_emuProgramCounter
build/$(1)/$(1)-lite.js: private COOP_MODE_FLAGS = -DEMUWEB_LITE -DEMUPLUS_PORT_WEB_LITE
build/$(1)/$(1)-coop.js build/$(1)/$(1)-lite.js: $$($(1)_SRC) $$($(1)_CXX_COOP) $(COOP_DEPS) $(SHIM_DEPS) $$($(1)_HEADERS) Makefile
	@mkdir -p build/$(1)
	$$(EMCC) -DEMUXX=$(2) $(PORT_FLAGS) -DNP_FACE_EMBED -DNEW_WIN32_SOUND_ENGINE -DEMUWEB_COOP -DEMUPLUS_PORT_WEB_COOP $(6) $$(COOP_MODE_FLAGS) \
		-include shim/emscripten/coop.h \
		-Ishim -Ishim/win32 -I$$($(1)_TREE) -I$$($(1)_TREE)/core -Itargets/$(1) -I$$($(1)_PORT) -I$$($(1)_TREE)/core/third_party/stb -ffp-contract=off -fno-strict-aliasing \
		-sASYNCIFY=1 -sALLOW_MEMORY_GROWTH=1 \
		-sINITIAL_MEMORY=64MB -sMAXIMUM_MEMORY=1GB $$(WEB_STACK) \
		-sEXPORTED_RUNTIME_METHODS=$(RUNTIME_METHODS) \
		-lidbfs.js -sEXPORTED_FUNCTIONS=$$(COOP_MODE_EXPORTS)$$($(1)_EXTRA_EXPORTS),$(COOP_EXPORTS) \
		-Wno-everything $$(FRAME_LIMIT) -O2 $(WEB_MODULE) \
		$(STATE_LINK) $$($(1)_LINK) $$($$(COOP_MODE_SRC)) $$($(1)_CXX_COOP) -o $$@

.PHONY: $(1) $(1)-coop
$(1): build/$(1)/$(1).js
$(1)-coop: build/$(1)/$(1)-coop.js
endef

$(eval $(call TARGET,emu42,42,emu42android,ddeserv disasm dismem display dispnum disrpl engine fetch files keyboard keymacro lodepng lowbat mops mru opcodes pngcrc pch redeye registers rpl settings sound stack stegano symbfile timer usrprg32 usrprg42,,-DLODEPNG_NO_COMPILE_CRC,../common/emu-web-objects.c))

$(eval $(call TARGET,emu48,48,emu48android,apple ddeserv disasm dismem disrpl engine fetch files i28f160 keyboard keymacro lodepng mops mru opcodes pch redeye romcrc rpl serial settings sound stack symbfile timer display pngcrc fat16 sdcard,,-DLODEPNG_NO_COMPILE_CRC,../common/emu-web-objects.c emu-web-cards.c emu-web-power.c emu-web-flash.c))

$(eval $(call TARGET,emu28,28,emu28android,ddeserv disasm dismem display dispnum disrpl document engine fetch files keyboard keymacro lodepng mops mru opcodes pngcrc pch redeye rpl settings sound stack stegano symbfile timer,,-DLODEPNG_NO_COMPILE_CRC,../common/emu-web-objects.c))

EMU71_CXX := targets/emu71/emu-web-doslink.cpp third_party/emu71plus/core/ilper/IldevBase.cpp third_party/emu71plus/core/ilper/Ildrive.cpp third_party/emu71plus/core/ilper/bridge.cpp third_party/emu71plus/core/ilvideo/Vid80Dev.cpp
$(eval $(call TARGET,emu71,71,emu71android,disasm dismem display engine fetch files hpil hpilbuf hpilcmd hpildev hp71file hpilvid imgfile lif loadprog terminal ilvideo/Vid80Display keyboard keymacro lodepng mops mru opcodes pch portmem satmem settings sound stack symbfile timer pngcrc,lif71.c,-DLODEPNG_NO_COMPILE_CRC -fexceptions -sDEFAULT_TO_CXX,emu-web-beep.c emu-web-portcfg.c emu-web-layer.c emu-web-lif.c emu-web-ports.c emu-web-tcpip.c emu-web-imgfile.c emu-web-disk-image.c emu-web-hpildisk.c emu-web-loadprog.c emu-web-terminal.c,$(EMU71_CXX)))

.PHONY: all coop lite serve assets clean node-smoke test check

all: emu42 emu48 emu28 emu71 coop build/printer/printer.js

PRINTER_SRC := $(wildcard targets/printer/*.cpp targets/printer/face/*.c)
PRINTER_C := $(patsubst targets/printer/face/%.c,build/printer/%.o,$(filter %.c,$(PRINTER_SRC)))
PRINTER_FLAGS := -O2 $(FRAME_LIMIT) -ffp-contract=off -DNP_FACE_EMBED -DNP_FACE_BACKGROUND_ALPHA -Ithird_party/emu48plus/core/third_party/stb
PRINTER_DEPS := $(wildcard targets/printer/*.h targets/printer/face/*.h targets/printer/Art/*.face)

build/printer/%.o: targets/printer/face/%.c $(PRINTER_DEPS) Makefile
	@mkdir -p build/printer
	$(EMCC) $(PRINTER_FLAGS) -c $< -o $@

build/printer/printer.js: $(filter %.cpp,$(PRINTER_SRC)) $(PRINTER_C) $(PRINTER_DEPS) Makefile
	@mkdir -p build/printer
	$(dir $(EMCC))em++ $(PRINTER_FLAGS) -sMODULARIZE=1 -sEXPORT_NAME=makePrinterFace \
		-sALLOW_MEMORY_GROWTH=1 -sEXPORTED_RUNTIME_METHODS=HEAPU8,UTF8ToString \
		--embed-file targets/printer/Art@/printer $(filter %.cpp,$(PRINTER_SRC)) $(PRINTER_C) -o $@

coop: emu42-coop emu48-coop emu28-coop emu71-coop

lite: $(foreach family,emu42 emu48 emu28 emu71,build/$(family)/$(family)-lite.js)

node-smoke:
	$(MAKE) build/emu42/emu42-node.js
	node tools/node-smoke.js build/emu42/emu42-node.js

assets:
	./tools/copy-assets.sh

serve:
	python3 tools/serve.py

clean:
	rm -rf build

# The HP-71B C bridge uses two headers from the Android port.
build/emu71/emu71.js build/emu71/emu71-coop.js build/emu71/emu71-node.js: \
	$(emu71_PORT)/android-portcfg.h $(emu71_PORT)/lif71.h

# Every check through one runner (docs/TESTING.md). TIER=static (default),
# smoke, browser, release (PACKAGE=the release .zip or its folder) or all;
# JOBS=N browser and release suites at a time (default 4). LIFE_DIR and REVERSI
# are the game files two HP-71B checks need, LITE_PACKAGE the Lite ZIP,
# ALLOW_SKIP="NAME ..." the checks that may leave something untested.
check:
	python3 tools/run_checks.py --tier $(or $(TIER),static) $(if $(PACKAGE),--package $(PACKAGE)) $(if $(JOBS),--jobs $(JOBS)) \
		$(if $(LITE_PACKAGE),--lite-package $(LITE_PACKAGE)) $(if $(LIFE_DIR),--life-dir $(LIFE_DIR)) \
		$(if $(REVERSI),--reversi $(REVERSI)) $(if $(ALLOW_SKIP),--allow-skip $(ALLOW_SKIP))

test:
	python3 tools/test_public_copy.py
	node --test tools/test_ui_races.cjs tools/test_printer82240.cjs
