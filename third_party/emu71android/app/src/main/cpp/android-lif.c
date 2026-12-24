/* HP-71 MAIN file-chain snapshot and LIF interchange.
 * Copyright (C) 2026 Eric Rechlin. GPL-2.0-or-later; see COPYING.TXT.
 * MAINST/MAINEN: HP-71 mainframe system assignments (2F558/2F571).
 * The chain ends with a two-nibble zero name, included in MAINEN.
 */
#include <jni.h>
#include <android/log.h>
#define LIFLOG(...) __android_log_print(ANDROID_LOG_INFO,"Emu71LifNative",__VA_ARGS__)
#include <stdlib.h>
#include <string.h>
#include "core/pch.h"
#include "emu.h"
#include "core/ops.h"
#include "core/Opcodes.h"
#include "core/io.h"
#include "core/debugger.h"
#include "lif71.h"

#define MAX_FILES 512
#define MAINST 0x2f558
#define MAINEN 0x2f571

typedef struct {
    lif71_file_header header;
    DWORD length;
    BYTE *data;
} SavedFile;
#ifdef EMU71_TEST_HOOKS
// Debug APK only: instrumentation injects failure after real allocator/CONFIG
// activity, then verifies the real derived fields and page tables before resume.
static int lif_probe_mode, lif_probe_result, lif_probe_reached;
static BYTE lif_probe_original_p;
static LPBYTE lif_probe_rmap[1<<PAGE_BITS], lif_probe_wmap[1<<PAGE_BITS];
static BOOL lif_probe_hmap[1<<PAGE_BITS];
JNIEXPORT void JNICALL Java_org_emulator_calculator_LifAcceptanceTest_beginRollbackProbe(
        JNIEnv *env,jclass cls,jint mode) {
    lif_probe_mode=mode; lif_probe_result=0; lif_probe_reached=0;
}
JNIEXPORT jint JNICALL Java_org_emulator_calculator_LifAcceptanceTest_endRollbackProbe(
        JNIEnv *env,jclass cls) {
    lif_probe_mode=0; return lif_probe_result;
}
#endif

static SavedFile files[MAX_FILES];
static unsigned file_count;

void lif71_clear_snapshot(void) {
    for (unsigned i=0; i<file_count; ++i) free(files[i].data);
    memset(files, 0, sizeof files);
    file_count = 0;
}

/* SwitchToState(SM_RUN) resumes asynchronously. Serialize consecutive JNI
 * operations with a bounded wait, including the worker acknowledgement. */
static BOOL resume_cpu(void) {
    SwitchToState(SM_RUN);
    DWORD started=timeGetTime();
    while (nState!=SM_RUN && timeGetTime()-started<1500) Sleep(1);
    return nState==SM_RUN;
}

static BOOL stop_idle_cpu(void) {
    if (!bDocumentAvail || nDbgState!=DBG_OFF) return FALSE;
    DWORD started=timeGetTime();
    while (nState!=SM_RUN && nNextState==SM_RUN && timeGetTime()-started<1500) Sleep(1);
    if (nState!=SM_RUN) return FALSE;
    while (!Chipset.Shutdn && timeGetTime()-started<1500) Sleep(1);
    if (!Chipset.Shutdn) return FALSE;
    nNextState=SM_SLEEP;
    bInterrupt=TRUE;
    SetEvent(hEventShutdn);
    while (nState!=SM_SLEEP && timeGetTime()-started<1500) Sleep(1);
    if (nState!=SM_SLEEP) {
        nNextState=SM_RUN;
        SetEvent(hEventShutdn);
        return FALSE;
    }
    bInterrupt=FALSE;
    ResetEvent(hEventDebug);
    ResetEvent(hEventShutdn);
    return TRUE;
}

static BOOL snapshot_main(void) {
    lif71_clear_snapshot();
    if (!stop_idle_cpu()) return FALSE;
    BOOL ok = FALSE;
    DWORD start = Read5(MAINST), end = Read5(MAINEN), pos = start;
    if (start < 0x2f800 || end < start + 2 || end > 0xfffff) goto done;
    while (pos < end-2) {
        BYTE raw[37]; lif71_file_header header;
        if (file_count == MAX_FILES || end-2-pos < sizeof raw) goto done;
        Npeek(raw, pos, sizeof raw);
        if (lif71_decode_file_header(raw, &header)) goto done;
        for (unsigned j=0; j<8; ++j)
            if ((unsigned char)header.name[j] < 32 || (unsigned char)header.name[j] > 126) goto done;
        DWORD span = lif71_file_span(&header);
        if (span < sizeof raw || span > end-2-pos) goto done;
        // These formats have an exact nibble length on LIF media. Other
        // types require separate record/EOF translation, not block padding.
        if (header.type!=LIF71_TYPE_BASIC71 && header.type!=LIF71_TYPE_LEX71 &&
            header.type!=LIF71_TYPE_BIN71 && header.type!=LIF71_TYPE_KEY71 &&
            header.type!=LIF71_TYPE_FORTH71) { pos+=span; continue; }
        SavedFile *file = &files[file_count];
        file->header = header;
        file->length = span - sizeof raw;
        file->data = malloc(file->length ? file->length : 1);
        if (!file->data) goto done;
        ++file_count;
        Npeek(file->data, pos + sizeof raw, file->length);
        // BASIC's variable/cache pointers are invalidated on media. The
        // remaining subheader and token stream are part of the LIF payload.
        if (header.type == LIF71_TYPE_BASIC71) {
            if (file->length < 12) goto done;
            memset(file->data, 15, 10);
        }
        pos += span;
    }
    BYTE terminator[2];
    Npeek(terminator, pos, sizeof terminator);
    ok = pos == end-2 && terminator[0] == 0 && terminator[1] == 0;
done:
    if (!resume_cpu()) ok=FALSE;
    if (!ok) { LIFLOG("snapshot rejected start=%05X end=%05X pos=%05X",start,end,pos); lif71_clear_snapshot(); }
    return ok;
}

JNIEXPORT jobjectArray JNICALL Java_org_emulator_calculator_NativeLib_getObjectsToSave(
        JNIEnv *env, jobject self) {
    snapshot_main();
    jclass stringClass = (*env)->FindClass(env, "java/lang/String");
    if (!stringClass) return NULL;
    jobjectArray result = (*env)->NewObjectArray(env, file_count, stringClass, NULL);
    (*env)->DeleteLocalRef(env, stringClass);
    if (!result) return NULL;
    for (unsigned i=0; i<file_count; ++i) {
        char label[32];
        snprintf(label, sizeof label, "%.8s (%04X)", files[i].header.name, files[i].header.type);
        jstring name = (*env)->NewStringUTF(env, label);
        if (!name) return result;
        (*env)->SetObjectArrayElement(env, result, i, name);
        (*env)->DeleteLocalRef(env, name);
    }
    return result;
}

JNIEXPORT jint JNICALL Java_org_emulator_calculator_NativeLib_onObjectSave(
        JNIEnv *env, jobject self, jstring filename, jbooleanArray selection) {
    if (!filename || !selection || !file_count ||
            (*env)->GetArrayLength(env, selection) != file_count) return FALSE;
    jboolean chosen[MAX_FILES];
    (*env)->GetBooleanArrayRegion(env, selection, 0, file_count, chosen);
    if ((*env)->ExceptionCheck(env)) return FALSE;
    unsigned count=0;
    for (unsigned i=0; i<file_count; ++i) if (chosen[i]) ++count;
    if (!count) return FALSE;
    unsigned dirs = (count+1+7)/8, block = 2+dirs;
    size_t size = block*256;
    for (unsigned i=0; i<file_count; ++i)
        if (chosen[i]) size += ((files[i].length+511)/512)*256;
    BYTE *image = calloc(1, size);
    if (!image) return FALSE;
    lif71_volume_header(image, "EMU71 ", dirs);
    image[27] = 1; // one track
    image[31] = 1; // one surface
    unsigned volumeBlocks = size / 256;
    for (unsigned j=0; j<4; ++j) image[35-j] = (BYTE)(volumeBlocks >> (8*j));
    unsigned entry = 0;
    BOOL ok = FALSE;
    for (unsigned i=0; i<file_count; ++i) {
        if (!chosen[i]) continue;
        SavedFile *file = &files[i];
        BYTE *directory = image+512+32*entry;
        unsigned blocks = lif71_dir_entry(directory, file->header.name,
                file->header.type, block, file->length, 0, 0);
        // Case-folding for LIF must not silently create duplicate names.
        for (unsigned j=0; j<entry; ++j)
            if (!memcmp(directory, image+512+32*j, 10)) goto done;
        lif71_pack_nibbles(image+block*256, file->data, file->length);
        block += blocks;
        ++entry;
    }
    lif71_end_entry(image+512+32*entry);
    const char *path = (*env)->GetStringUTFChars(env, filename, NULL);
    if (!path) goto done;
    HANDLE h = CreateFile(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    (*env)->ReleaseStringUTFChars(env, filename, path);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written=0;
        ok = WriteFile(h, image, size, &written, NULL) && written == size;
        if (ok) ok = SetEndOfFile(h);
        if (!CloseHandle(h)) ok = FALSE;
    }
done:
    free(image);
    return ok;
}

static DWORD big_endian(const BYTE *p, unsigned n) {
    DWORD v=0;
    while (n--) v=(v<<8)|*p++;
    return v;
}

typedef struct {
    lif71_dir_entry_info entry;
    BYTE *nibbles;
} IncomingFile;

/* Parse everything before stopping or changing the calculator. Both full LIF
 * volumes and the directory-entry-plus-data format used by lifutils in71/out71
 * are accepted. Bounds are checked before every offset or allocation. */
static BOOL parse_image(const BYTE *image, size_t size, IncomingFile *incoming, unsigned *count) {
    *count=0;
    BOOL volume = size>=256 && image[0]==0x80 && image[1]==0;
    size_t directory=0, directory_end=32, data_min=32;
    if (volume) {
        DWORD first=big_endian(image+8,4), blocks=big_endian(image+16,4);
        if (first<2 || !blocks || first>size/256 || blocks>size/256-first) return FALSE;
        directory=(size_t)first*256;
        directory_end=directory+(size_t)blocks*256;
        data_min=directory_end;
    } else if (size<32) return FALSE;
    BOOL ended = !volume;
    for (size_t p=directory; p<directory_end; p+=32) {
        unsigned type=big_endian(image+p+10,2);
        if (type==0xffff) { ended=TRUE; break; }
        if (type==0) continue; // purged directory entry
        if (*count==MAX_FILES) return FALSE;
        IncomingFile *f=&incoming[*count];
        if (lif71_parse_dir_entry(image+p,&f->entry) != 0) return FALSE;
        // Start with the standard nibble-length formats. Refuse record
        // formats until their RAM headers and EOF rules are implemented.
        switch (f->entry.type) {
        case LIF71_TYPE_BASIC71: case LIF71_TYPE_LEX71:
        case LIF71_TYPE_BIN71: case LIF71_TYPE_KEY71: case LIF71_TYPE_FORTH71: break;
        default: return FALSE;
        }
        if (f->entry.name[8]!=' ' || f->entry.name[9]!=' ') return FALSE;
        BOOL padding=FALSE;
        for (unsigned j=0;j<8;++j) {
            unsigned char ch=f->entry.name[j];
            if (ch==' ') { padding=TRUE; continue; }
            if (padding || !((ch>='A'&&ch<='Z') || (j && ch>='0'&&ch<='9'))) return FALSE;
        }
        if (f->entry.name[0]==' ') return FALSE;
        for (unsigned j=0;j<*count;++j)
            if (!memcmp(f->entry.name,incoming[j].entry.name,8)) return FALSE;
        size_t nibs=f->entry.length_nibs, bytes=(nibs+1)/2;
        if (nibs>0xfffff-37 || !nibs ||
            (f->entry.type==LIF71_TYPE_BASIC71 && nibs<12) ||
            (f->entry.type==LIF71_TYPE_LEX71 && nibs<6)) return FALSE;
        if (f->entry.blocks != (bytes+255)/256) return FALSE;
        size_t offset=32;
        if (volume) {
            if (f->entry.start_block>size/256) return FALSE;
            offset=(size_t)f->entry.start_block*256;
            if (offset<data_min) return FALSE;
            for (unsigned j=0;j<*count;++j) {
                size_t a=incoming[j].entry.start_block*256,
                       b=a+incoming[j].entry.blocks*256;
                if (offset<b && a<offset+f->entry.blocks*256) return FALSE;
            }
        }
        if (offset>size || f->entry.blocks>(size-offset)/256) return FALSE;
        f->nibbles=malloc(bytes*2);
        if (!f->nibbles) return FALSE;
        lif71_unpack_nibbles(f->nibbles,image+offset,bytes);
        ++*count;
    }
    return ended && *count;
}

/* CRETF+ is a published mainframe entry point (HP-71 Software IDS vol.2,
 * 9.11, pp.9-11..9-13). It allocates the complete file span and calls RFADJ+
 * to update system, FIB and execution-stack pointers. Never emulate that
 * relocation by guessing at RAM fields. */
static BOOL firmware_call(DWORD entry, DWORD span, DWORD *address) {
    Chipset.P=0;
    PCHANGED;
    Chipset.mode_dec=FALSE;
    memset(Chipset.C,0,sizeof Chipset.C);
    memset(Chipset.D,0,sizeof Chipset.D); // D(S)=0: MAIN only
    Nunpack(Chipset.C,span,5);
    Chipset.pc=entry;
    Chipset.Shutdn=FALSE;
    Chipset.SoftInt=FALSE;
    Chipset.inte=FALSE; // synchronous subroutine; timers/worker are stopped
    rstkpush(0xfffff);
#ifdef EMU71_TEST_HOOKS
    if (lif_probe_mode==2 && entry==0x10ddf) {
        // Execute actual Saturn UNCNFG/CONFIG opcodes, as a configuration
        // poll can, then inject a failed LEXBF call. No fake page-table edits.
        DWORD base=Chipset.ir[0].sCfg[0].dwBase;
        BYTE unconfigure[]={8,0,4}, configure[]={8,0,5};
        Nunpack(Chipset.C,base,5); EvalOpcode(unconfigure);
        Nunpack(Chipset.C,base^0x10000,5); EvalOpcode(configure);
        lif_probe_reached=memcmp(lif_probe_rmap,RMap,sizeof lif_probe_rmap)!=0 ||
                          memcmp(lif_probe_wmap,WMap,sizeof lif_probe_wmap)!=0;
        return FALSE;
    }
#endif
    DWORD timer_cycles=Chipset.cycles, started=timeGetTime();
    for (unsigned steps=0; steps<1000000; ++steps) {
        if (!(steps & 1023) && timeGetTime()-started>250) return FALSE;
        if (Chipset.pc==0xfffff) {
            *address=Npack(Chipset.R1,5);
#ifdef EMU71_TEST_HOOKS
            if (lif_probe_mode==1 && entry==0x084c4 && Chipset.carry) lif_probe_reached=1;
#endif
            LIFLOG("CRETF returned carry=%d C=%05X R1=%05X steps=%u",Chipset.carry,Npack(Chipset.C,5),*address,steps);
            return entry==0x10ddf || !Chipset.carry;
        }
        // This documented mainframe routine must not execute imported code
        // or wander into RAM on corrupt state. Roll back on any such exit.
        if ((entry==0x084c4 && Chipset.pc>=0x20000) || Chipset.Shutdn) { LIFLOG("CRETF escaped PC=%05X shutdown=%d",Chipset.pc,Chipset.Shutdn); return FALSE; }
        EvalOpcode(FASTPTR(Chipset.pc));
        // WFTMDT reads the hardware clock. As in the engine debugger, advance
        // stopped timers from executed CPU cycles so its stable-clock read
        // can finish without starting any asynchronous worker/timer thread.
        while ((DWORD)(Chipset.cycles-timer_cycles) >= 32*T2CYCLES) {
            for (unsigned timer=0; timer<3; ++timer) {
                BYTE *value=&Chipset.dd[timer].IORam[TIMER1 & 0xff];
                Nunpack(value,(Npack(value,6)-1)&0xffffff,6);
            }
            timer_cycles+=32*T2CYCLES;
        }
    }
    LIFLOG("CRETF instruction limit PC=%05X D0=%05X D1=%05X",Chipset.pc,Chipset.d0,Chipset.d1);
    return FALSE;
}

static BOOL import_files(IncomingFile *incoming, unsigned count) {
    if (!stop_idle_cpu()) return FALSE;
    CHIPSET *before=malloc(sizeof *before);
    BOOL ok=FALSE;
    if (!before) { resume_cpu(); return FALSE; }
#ifdef EMU71_TEST_HOOKS
    if (lif_probe_mode) {
        lif_probe_original_p=Chipset.P;
        Chipset.P=7; PCHANGED;
        memcpy(lif_probe_rmap,RMap,sizeof lif_probe_rmap);
        memcpy(lif_probe_wmap,WMap,sizeof lif_probe_wmap);
        memcpy(lif_probe_hmap,HMap,sizeof lif_probe_hmap);
    }
#endif
    *before=Chipset;
    BOOL oldInterrupt=bInterrupt;
    BYTE scratch[32]; Npeek(scratch,0x2f901,sizeof scratch);
    DWORD start=Read5(MAINST), end=Read5(MAINEN), free_start=Read5(0x2f594), free_end=Read5(0x2f599);
    LIFLOG("import MAIN=%05X..%05X free=%05X..%05X", start,end,free_start,free_end);
    // Configuration polls can reach attached devices. They are outside the
    // built-in CHIPSET rollback, so imports require a standalone mainframe.
    for (unsigned port=0;port<NOEXTPORTS;++port) if (psExtPortData[port]) goto done;
    // Transaction rollback currently covers the built-in RAM only. Refuse
    // expanded MAIN memory rather than partially restoring an external module.
    if (start<0x2f800 || end<start+2 || free_start<end || free_end<free_start || free_end>0x38000) goto done;
    DWORD total=0;
    for (unsigned j=0;j<count;++j) {
        DWORD span=37+incoming[j].entry.length_nibs;
        if (span>free_end-free_start-total) goto done;
        total+=span;
        // Do not replace a live file silently. Walk the actual full chain,
        // including unsupported types, validating every link and terminator.
        DWORD pos=start;
        while (pos<end-2) {
            BYTE header[37];
            if (end-2-pos<37) goto done;
            Npeek(header,pos,37);
            DWORD length=32+Npack(header+32,5);
            if (length<37 || length>end-2-pos) goto done;
            char name[8];
            for (unsigned k=0;k<8;++k) name[k]=(char)(header[2*k]|header[2*k+1]<<4);
            if (!memcmp(name,incoming[j].entry.name,8)) goto done;
            pos+=length;
        }
        BYTE zero[2]; Npeek(zero,pos,2);
        if (pos!=end-2 || zero[0] || zero[1]) goto done;
    }
    DWORD importStarted=timeGetTime();
    for (unsigned j=0;j<count;++j) {
        if (timeGetTime()-importStarted>1000) goto done;
        DWORD address, old_end=Read5(MAINEN), span=37+incoming[j].entry.length_nibs;
        BOOL allocated=firmware_call(0x084c4,span,&address);
        LIFLOG("allocation ok=%d address=%05X expected=%05X end=%05X expected=%05X",allocated,address,old_end-2,Read5(MAINEN),old_end+span);
        if (!allocated || address!=old_end-2 || Read5(MAINEN)!=old_end+span) goto done;
        lif71_file_header header;
        BYTE raw[37]; Npeek(raw,address,37);
        memset(&header,0,sizeof header);
        memcpy(header.name,incoming[j].entry.name,8);
        header.type=incoming[j].entry.type;
        header.link_offset=span-32;
        // Keep the firmware-created date/time. LIF zero timestamps are legal.
        memcpy(header.time,raw+22,4);
        memcpy(header.date,raw+26,6);
        lif71_encode_file_header(raw,&header);
        Nwrite(raw,address,37);
        Nwrite(incoming[j].nibbles,address+37,incoming[j].entry.length_nibs);
        if (header.type==LIF71_TYPE_BASIC71) {
            BYTE invalid[10]={0}; // reset in-memory BASIC variable/cache pointers
            Nwrite(invalid,address+37,sizeof invalid);
        }
    }
    for (unsigned j=0;j<count;++j) {
        if (incoming[j].entry.type==LIF71_TYPE_LEX71) {
            DWORD ignored;
            // Published LEXBF+ rebuilds the language-extension table and
            // issues the normal configuration poll for the newly loaded LEX.
            if (!firmware_call(0x10ddf,0,&ignored)) goto done;
            break;
        }
    }
    Nwrite(scratch,0x2f901,sizeof scratch);
    // Keep allocator changes to RAM, but restore the suspended CPU, display
    // registers, timers, bus configuration and return stack exactly.
    for (unsigned j=0;j<3;++j) memcpy(before->dd[j].Ram,Chipset.dd[j].Ram,sizeof before->dd[j].Ram);
    for (unsigned j=0;j<4;++j) memcpy(before->ir[j].Ram,Chipset.ir[j].Ram,sizeof before->ir[j].Ram);
    ok=TRUE;
done:
    Chipset=*before;
    // PCHANGED fields and memory maps are derived globals outside CHIPSET.
    // CRETF/LEXBF may alter P and CONFIG state even when a transaction fails.
    PCHANGED;
    Map(0,ARRAYSIZEOF(RMap)-1);
#ifdef EMU71_TEST_HOOKS
    if (lif_probe_mode) {
        lif_probe_result=(!ok && lif_probe_reached ? 1:0) |
            (Chipset.P==7 && F_s[0]==7 && F_l[1]==8 ? 2:0) |
            (!memcmp(lif_probe_rmap,RMap,sizeof lif_probe_rmap) &&
             !memcmp(lif_probe_wmap,WMap,sizeof lif_probe_wmap) &&
             !memcmp(lif_probe_hmap,HMap,sizeof lif_probe_hmap) ? 4:0);
        Chipset.P=lif_probe_original_p; PCHANGED;
        lif_probe_mode=0;
    }
#endif
    bInterrupt=oldInterrupt;
    free(before);
    if (!resume_cpu()) ok=FALSE;
    if (ok) lif71_clear_snapshot();
    return ok;
}

JNIEXPORT jint JNICALL Java_org_emulator_calculator_NativeLib_onObjectLoad(
        JNIEnv *env, jobject self, jstring filename) {
    if (!filename) return FALSE;
    const char *path=(*env)->GetStringUTFChars(env,filename,NULL);
    if (!path) return FALSE;
    HANDLE h=CreateFile(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,0,NULL);
    (*env)->ReleaseStringUTFChars(env,filename,path);
    if (h==INVALID_HANDLE_VALUE) return FALSE;
    DWORD high=0, size=GetFileSize(h,&high), got=0;
    BOOL ok=FALSE;
    BYTE *image=NULL;
    IncomingFile *incoming=NULL;
    unsigned count=0;
    if (high || size<32 || size>2*1024*1024) goto done;
    image=malloc(size);
    incoming=calloc(MAX_FILES,sizeof *incoming);
    if (!image || !incoming || !ReadFile(h,image,size,&got,NULL) || got!=size) goto done;
    if (!parse_image(image,size,incoming,&count)) goto done;
    LIFLOG("parsed %u files",count);
    ok=import_files(incoming,count);
done:
    if (incoming) for (unsigned j=0;j<count;++j) free(incoming[j].nibbles);
    free(incoming); free(image);
    CloseHandle(h);
    return ok;
}
