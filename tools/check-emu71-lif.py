#!/usr/bin/env python3
"""Verify that targets/emu71/emu-web-lif.c carries the reviewed Android LIF
snapshot code verbatim from the pinned emu71android tree."""
import sys
SRC = 'third_party/emu71android/app/src/main/cpp/android-lif.c'
WEB = 'targets/emu71/emu-web-lif.c'
src = open(SRC).read()
web = open(WEB).read()

def section(text, begin, end):
    a = text.index(begin) + len(begin)
    return text[a:text.index(end, a)]

pairs = [
    (src[src.index('#define MAX_FILES 512'):src.index('JNIEXPORT jobjectArray JNICALL Java_org_emulator_calculator_NativeLib_getObjectsToSave(')],
     section(web, '/* ---- verbatim from android-lif.c (snapshot) ---- */\n', '/* ---- end verbatim (snapshot) ---- */')),
]
for i, (want, got) in enumerate(pairs):
    if want != got:
        print(f'MISMATCH in verbatim section {i}', file=sys.stderr)
        sys.exit(1)
print('emu-web-lif.c verbatim sections match', SRC)
