#!/usr/bin/env python3
"""The web patches of the vendored Emu71+ core (see docs/UPSTREAM.md): the
cached unpacked ROM, the face resolved from the asset path, and the face
pixels cached across KML changes. CRLF files are patched in place."""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, 'third_party/emu71plus/core') + '/'

def patch(name, pairs):
    data = open(CORE + name, 'rb').read()
    for old, new in pairs:
        if data.count(old) != 1:
            sys.exit(f'{name}: expected exactly one match for {old!r}, found {data.count(old)}')
        data = data.replace(old, new)
    open(CORE + name, 'wb').write(data)
    print('patched', name)

patch('files.c', [
    (b'#include "pch.h"\r\n#include "hpildisk.h"\r\n',
     b'#include "pch.h"\r\n#ifdef __EMSCRIPTEN__\r\n#include "emscripten/web-cache.h"\r\n#endif\r\n#include "hpildisk.h"\r\n'),
    (b'\t\t\t// source start address\r\n\t\t\tLPBYTE pbySrc',
     b'#ifdef __EMSCRIPTEN__\r\n\t\t\temuUnpackRom(*ppbyData,dwFileSize);\r\n#else\r\n\t\t\t// source start address\r\n\t\t\tLPBYTE pbySrc'),
    (b'\t\t\t_ASSERT(pbySrc == *ppbyData);\r\n',
     b'\t\t\t_ASSERT(pbySrc == *ppbyData);\r\n#endif\r\n'),
    # the page has a Ports dialog, not the Edit menu
    (b'_T("Make room with the Edit,Port Configuration menu item, then add the HP-IL interface there.")',
     b'_T("Make room with the Ports dialog, then add the HP-IL interface there.")'),
])
patch('kml.c', [
    (b'\tif (!FaceApplyKML(szFilename,pButton,&nButtons,&nScaleMul,&nScaleDiv))\t// a face: the geometry and the picture of the script\r\n\t\tgoto quit;\r\n',
     b'#ifdef __EMSCRIPTEN__\r\n'
     b'\tif (!FaceApplyKML(szPath,pButton,&nButtons,&nScaleMul,&nScaleDiv))\t// a face: the geometry and the picture of the script\r\n'
     b'#else\r\n'
     b'\tif (!FaceApplyKML(szFilename,pButton,&nButtons,&nScaleMul,&nScaleDiv))\t// a face: the geometry and the picture of the script\r\n'
     b'#endif\r\n\t\tgoto quit;\r\n'),
])

# ---- the Windows adapters of the HP-IL devices and of Load Program, on the web ----
def crlf(s):                      # these files are LF; the name stays for the call sites
    return s.encode()

def patch_text(name, pairs):
    data = open(CORE + name, 'rb').read()
    lf = b'\r\n' not in data
    for old, new in pairs:
        old, new = old.encode(), new.encode()
        if not lf:
            old, new = old.replace(b'\n', b'\r\n'), new.replace(b'\n', b'\r\n')
        if data.count(old) != 1:
            sys.exit(f'{name}: expected exactly one match for {old[:60]!r}, found {data.count(old)}')
        data = data.replace(old, new)
    open(CORE + name, 'wb').write(data)
    print('patched', name)

# facewin.c: the face pixels cached across KML changes (the same cache as the other models)
patch_text('facewin.c', [
    ('#include "pch.h"\n#include "resource.h"\n',
     '#ifdef __EMSCRIPTEN__\n#include "emscripten/web-cache.h"\n#endif\n#include "pch.h"\n#include "resource.h"\n'),
    ('static BOOL BuildSkin(FaceSkin *skin, const KmlButton *script, UINT nButtons, INT scaleMul, INT scaleDiv)\n',
     'static BOOL BuildSkin(FaceSkin *skin, const KmlButton *script, UINT nButtons, INT scaleMul, INT scaleDiv, LPCTSTR filename)\n'),
    ('\t// The picture: the face, then the strip\n\tn = (UINT) nPicW * nPicH;\n',
     '#ifdef __EMSCRIPTEN__\n'
     '\t{\n'
     '\t\tZeroMemory(&bmi,sizeof(bmi));\n'
     '\t\tbmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);\n'
     '\t\tbmi.bmiHeader.biWidth = nPicW;\n'
     '\t\tbmi.bmiHeader.biHeight = nPicH;\n'
     '\t\tbmi.bmiHeader.biPlanes = 1;\n'
     '\t\tbmi.bmiHeader.biBitCount = 32;\n'
     '\t\tbmi.bmiHeader.biCompression = BI_RGB;\n'
     '\t\thBitmap = CreateDIBSection(hWindowDC,&bmi,DIB_RGB_COLORS,&pvBits,NULL,0);\n'
     '\t\tif (hBitmap == NULL || pvBits == NULL)\n'
     '\t\t{\n'
     '\t\t\tif (hBitmap != NULL) DeleteObject(hBitmap);\n'
     '\t\t\tKmlLog(_T("Cannot make the picture of the face."));\n'
     '\t\t\tgoto fail;\n'
     '\t\t}\n'
     '\t\tif (emuLoadFacePixels(filename,skin == other,nPicW,nPicH,pvBits))\n'
     '\t\t{\n'
     '\t\t\tskin->bitmap = hBitmap;\n'
     '\t\t\tskin->count = nButtons;\n'
     '\t\t\tnp_face_layout_free(&layout);\n'
     '\t\t\treturn TRUE;\n'
     '\t\t}\n'
     '\t}\n'
     '#endif\n'
     '\t// The picture: the face, then the strip\n\tn = (UINT) nPicW * nPicH;\n'),
    ('\t// A 32 bit DIB section, bottom up, as the main bitmap of the script\n\tZeroMemory(&bmi,sizeof(bmi));\n',
     '\t// A 32 bit DIB section, bottom up, as the main bitmap of the script\n'
     '#ifndef __EMSCRIPTEN__\n\tZeroMemory(&bmi,sizeof(bmi));\n'),
    ('\t\tKmlLog(_T("Cannot make the picture of the face."));\n\t\tgoto oom;\n\t}\n\tfor (y = 0; y < nPicH; ++y)',
     '\t\tKmlLog(_T("Cannot make the picture of the face."));\n\t\tgoto oom;\n\t}\n#endif\n\tfor (y = 0; y < nPicH; ++y)'),
    ('\tskin->bitmap = hBitmap;\n\n\tfree(pix);\n',
     '#ifdef __EMSCRIPTEN__\n\temuRememberFacePixels(filename,skin == other,nPicW,nPicH,pvBits);\n#endif\n\tskin->bitmap = hBitmap;\n\n\tfree(pix);\n'),
    ('BuildSkin(shown,buttons,*count,*mul,*div)', 'BuildSkin(shown,buttons,*count,*mul,*div,filename)'),
    ('BuildSkin(other,shown->button,shown->count,*mul,*div)', 'BuildSkin(other,shown->button,shown->count,*mul,*div,filename)'),
])

# ilvideo: the header is vendored under its lowercased name
for name in ('ilvideo/video.h', 'ilvideo/Vid80Display.c'):
    data = open(CORE + name, 'rb').read()
    assert data.count(b'../TERMINAL.H') == 1, name
    open(CORE + name, 'wb').write(data.replace(b'../TERMINAL.H', b'../terminal.h'))

# HPILVID.H: the page has its own window code, so the API is for the web as well
patch_text('hpilvid.h', [('#ifdef _WIN32\nenum { HPIL_VIDEO_OFF', '#if defined _WIN32 || defined __EMSCRIPTEN__\nenum { HPIL_VIDEO_OFF')])

# HPILVID.C: no one-time initialization object and no window messages on the web
patch_text('hpilvid.c', [
    ('static INIT_ONCE initVideo = INIT_ONCE_STATIC_INIT;\n',
     '#ifdef __EMSCRIPTEN__\n'
     'typedef PVOID PINIT_ONCE;\n'
     'static BOOL videoReady;\t\t\t\t\t\t// the first caller initializes the device\n'
     '#define InitOnceExecuteOnce(once,init,param,context) (videoReady ? (void) 0 : (void) (videoReady = TRUE, init(NULL,NULL,NULL)))\n'
     '#else\n'
     'static INIT_ONCE initVideo = INIT_ONCE_STATIC_INIT;\n'
     '#endif\n'),
    ('\tif (InterlockedCompareExchange(&videoPosted,1,0) == 0)\n\t\tif (!PostMessage(hWnd,WM_SCALE_VIDEO,0,0)) InterlockedExchange(&videoPosted,0);\n',
     '#ifdef __EMSCRIPTEN__\n'
     '\tInterlockedCompareExchange(&videoPosted,1,0);\t// the page asks HpilVideoPending() every frame and calls HpilVideoMessage()\n'
     '#else\n'
     '\tif (InterlockedCompareExchange(&videoPosted,1,0) == 0)\n\t\tif (!PostMessage(hWnd,WM_SCALE_VIDEO,0,0)) InterlockedExchange(&videoPosted,0);\n'
     '#endif\n'),
])

# HPILDISK.C: no shell folder, no Drives dialog
patch_text('hpildisk.c', [
    ('#include <shlobj.h>\n', '#ifndef __EMSCRIPTEN__\n#include <shlobj.h>\n#else\n#include "emu-web-hpildisk.h"\n#endif\n'),
    ('BOOL HpilDiskDataPath(LPCTSTR szName,TCHAR szPath[MAX_PATH])\n{\n\tstatic CONST TCHAR szSubdir[] = _T("\\\\Emu71+");\n\tDWORD dwAttrs;\n\n',
     'BOOL HpilDiskDataPath(LPCTSTR szName,TCHAR szPath[MAX_PATH])\n{\n\tstatic CONST TCHAR szSubdir[] = _T("\\\\Emu71+");\n\tDWORD dwAttrs;\n\n'
     '#ifdef __EMSCRIPTEN__\n'
     '\t// the web page keeps its images under /persist/hpil, in its IndexedDB (emu-web-hpildisk.h)\n'
     '\treturn HpilDiskWebDataPath(szName,szPath);\n'
     '#else\n'),
    ('\tlstrcat(szPath,_T("\\\\"));\n\tlstrcat(szPath,szName);\n\treturn TRUE;\n}\n',
     '\tlstrcat(szPath,_T("\\\\"));\n\tlstrcat(szPath,szName);\n\treturn TRUE;\n'
     '#endif\n}\n'),
])
data = open(CORE + 'hpildisk.c', 'rb').read()
marker = crlf('//#    HP-IL Drives Dialog\n')
at = data.index(marker)
# the comment banner starts two lines of //#### before the marker
start = data.rindex(crlf('//################\n'), 0, at)
open(CORE + 'hpildisk.c', 'wb').write(data[:start] + crlf('#ifndef __EMSCRIPTEN__\n') + data[start:] + crlf('#endif\n'))
print('patched hpildisk.c dialog')

# LOADPROG.C: the page owns the dialogs; the load itself is the same code
patch_text('loadprog.c', [
    ('\tif (addr <= A_RAMEND || addr + 2 > end || end > ramEnd || ramEnd > 0x40000) return FALSE;\n',
     '\t// MAIN can extend into port RAM. The firmware supplies the actual upper limit.\n'
     '\tif (addr <= A_RAMEND || addr + 2 > end || end > ramEnd) return FALSE;\n'),
    ('#include "loadprog.h"\n',
     '#include "loadprog.h"\n'
     '#ifdef __EMSCRIPTEN__\n'
     '#include "emu-web-loadprog.h"\n'
     '#endif\n'),
    ('// How the messages name the menu items, as EMU71.C names File,New\n'
     '#define MENU_OPEN\t\t"File,Open"\n'
     '#define MENU_PORTCFG\t"Edit,Port Configuration"\n'
     '#define MENU_DRIVES\t\t"Edit,HP-IL Drives"\n',
     '// How the messages name the menu items, as EMU71.C names File,New\n'
     '#ifdef __EMSCRIPTEN__\n'
     '#define MENU_OPEN\t\t"Stack/Files tab"\t\t\t// the page has no menus: its tabs and dialogs do\n'
     '#define MENU_PORTCFG\t"Ports dialog"\n'
     '#define MENU_DRIVES\t\t"HP-IL tab"\n'
     '#define UI_ITEM\t\t""\n'
     '#else\n'
     '#define MENU_OPEN\t\t"File,Open"\n'
     '#define MENU_PORTCFG\t"Edit,Port Configuration"\n'
     '#define MENU_DRIVES\t\t"Edit,HP-IL Drives"\n'
     '#define UI_ITEM\t\t" menu item"\n'
     '#endif\n'),
    ('\t\t\t   " menu item, "\n', '\t\t\t   UI_ITEM ", "\n'),                           # MENU_PORTCFG in MountVolume
    ('MENU_DRIVES " menu item, then load it again.\\n"', 'MENU_DRIVES UI_ITEM ", then load it again.\\n"'),
    ('"The " MENU_DRIVES " menu item removes the disk', '"The " MENU_DRIVES UI_ITEM " removes the disk'),
    ('MENU_PORTCFG " menu item.\\n"', 'MENU_PORTCFG UI_ITEM ".\\n"'),
    ('MENU_OPEN " menu item.\\n"', 'MENU_OPEN UI_ITEM ".\\n"'),
    ('\tif (bAsleep) CpuRun();\n'
     '\tTextFromAnsi(szQuestion,szText,ARRAYSIZEOF(szText));\n'
     '\tbYes = AppMessageBox(hWnd,szText,szTitle,MB_APPLMODAL|MB_YESNO|MB_DEFBUTTON2|MB_ICONQUESTION|MB_SETFOREGROUND) == IDYES;\n',
     '\tif (bAsleep) CpuRun();\n'
     '#ifdef __EMSCRIPTEN__\n'
     '\tbYes = LoadHostAsk(szQuestion);\t\t\t// the page asks; No until it says Yes\n'
     '#else\n'
     '\tTextFromAnsi(szQuestion,szText,ARRAYSIZEOF(szText));\n'
     '\tbYes = AppMessageBox(hWnd,szText,szTitle,MB_APPLMODAL|MB_YESNO|MB_DEFBUTTON2|MB_ICONQUESTION|MB_SETFOREGROUND) == IDYES;\n'
     '#endif\n'),
    ('static VOID PumpProgress(VOID)\n{\n\tMSG msg;\n\n',
     'static VOID PumpProgress(VOID)\n{\n#ifdef __EMSCRIPTEN__\n\treturn;\t\t\t\t\t\t\t\t// the page takes Cancel with emuLoadCancel()\n#else\n\tMSG msg;\n\n'),
    ('\t\tDispatchMessage(&msg);\n\t}\n\treturn;\n}\n',
     '\t\tDispatchMessage(&msg);\n\t}\n\treturn;\n#endif\n}\n'),
    ('static INT_PTR CALLBACK ProgressProc(HWND hDlg,UINT uMsg,WPARAM wParam,LPARAM lParam)\n',
     '#ifndef __EMSCRIPTEN__\nstatic INT_PTR CALLBACK ProgressProc(HWND hDlg,UINT uMsg,WPARAM wParam,LPARAM lParam)\n'),
    ('\treturn FALSE;\n}\n\nstatic VOID ProgressStep(UINT nLine)\n',
     '\treturn FALSE;\n}\n#endif\n\nstatic VOID ProgressStep(UINT nLine)\n'),
    ('\tif (hProgress == NULL) return;\n\tsprintf(szText,"%s goes into the HP-71B.\\nLine %lu of %lu.",szProgressName,\n',
     '\tif (hProgress == NULL) return;\n'
     '#ifdef __EMSCRIPTEN__\n'
     '\tLoadHostStep(nLine);\n'
     '#else\n'
     '\tsprintf(szText,"%s goes into the HP-71B.\\nLine %lu of %lu.",szProgressName,\n'),
    ('\t\t\t(unsigned long) nLine,(unsigned long) nProgressLines);\n\tSetDlgItemTextA(hProgress,IDC_LOADPROGRAM_TEXT,szText);\n\treturn;\n}\n',
     '\t\t\t(unsigned long) nLine,(unsigned long) nProgressLines);\n\tSetDlgItemTextA(hProgress,IDC_LOADPROGRAM_TEXT,szText);\n'
     '#endif\n\treturn;\n}\n'),
    ('\tnProgressLines = nLines;\n\thProgress = CreateDialog(hApp,MAKEINTRESOURCE(IDD_LOADPROGRAM),hWnd,ProgressProc);\n',
     '\tnProgressLines = nLines;\n'
     '#ifdef __EMSCRIPTEN__\n'
     '\thProgress = (HWND) 1;\t\t\t\t\t\t// the dialog of the page\n'
     '\tLoadHostBegin(szName,nLines);\n'
     '#else\n'
     '\thProgress = CreateDialog(hApp,MAKEINTRESOURCE(IDD_LOADPROGRAM),hWnd,ProgressProc);\n'),
    ('\tProgressStep(0);\n\tShowWindow(hProgress,SW_SHOW);\n\treturn;\n}\n',
     '\tProgressStep(0);\n\tShowWindow(hProgress,SW_SHOW);\n'
     '#endif\n\treturn;\n}\n'),
    ('static VOID ProgressEnd(VOID)\n{\n\tif (hProgress == NULL) return;\n',
     'static VOID ProgressEnd(VOID)\n{\n\tif (hProgress == NULL) return;\n'
     '#ifdef __EMSCRIPTEN__\n'
     '\thProgress = NULL;\n'
     '\tLoadHostEnd();\n'
     '#else\n'),
    ('\thProgress = NULL;\n\treturn;\n}\n\n// A question before anything is changed',
     '\thProgress = NULL;\n'
     '#endif\n\treturn;\n}\n\n// A question before anything is changed'),
    ('\tif (szReport[0] == 0) return;\n\tszText[0] = 0;\n',
     '\tif (szReport[0] == 0) return;\n'
     '#ifdef __EMSCRIPTEN__\n'
     '\tLoadHostReport(szReport,nTaken,bFault);\n'
     '#else\n'
     '\tszText[0] = 0;\n'),
    ('\t(void) AppMessageBox(hWnd,szText,szTitle,MB_APPLMODAL|MB_OK|(bFault ? MB_ICONEXCLAMATION : MB_ICONINFORMATION)|MB_SETFOREGROUND);\n',
     '\t(void) AppMessageBox(hWnd,szText,szTitle,MB_APPLMODAL|MB_OK|(bFault ? MB_ICONEXCLAMATION : MB_ICONINFORMATION)|MB_SETFOREGROUND);\n'
     '#endif\n'),
])
data = open(CORE + 'loadprog.c', 'rb').read()
at = data.index(crlf('// The files of the dialog as their whole paths: one file is its path, several\n'))
open(CORE + 'loadprog.c', 'wb').write(data[:at] + crlf('#ifndef __EMSCRIPTEN__\n') + data[at:] + crlf('#endif\n'))
print('patched loadprog.c entry points')

# the C++ side includes the header of the drives by its Windows name
patch_text('ilper/Ildrive.h', [('#include "../HPILDRIVE.H"', '#include "../hpildrive.h"')])

# the page asks every frame whether the video device changed its screen
patch_text('hpilvid.c', [
    ('void HpilVideoLock(void) { EnterCriticalSection(&videoLock); }\n',
     '#ifdef __EMSCRIPTEN__\n'
     'BOOL HpilVideoPending(void) { return InterlockedCompareExchange(&videoPosted,0,0) != 0; }\n'
     '#endif\n'
     'void HpilVideoLock(void) { EnterCriticalSection(&videoLock); }\n'),
])
patch_text('hpilvid.h', [('void HpilVideoMessage(void);\n', 'void HpilVideoMessage(void);\nBOOL HpilVideoPending(void);\t\t\t// the web page: the screen changed since HpilVideoMessage()\n')])

# the page's Cancel takes the line on its way and stops after it, as the dialog's does
patch_text('loadprog.c', [
    ('// What became of the files, in one message box\nstatic VOID ShowReport(VOID)\n',
     '#ifdef __EMSCRIPTEN__\nVOID LoadProgramCancel(VOID) { bCancelLoad = TRUE; }\n#endif\n\n// What became of the files, in one message box\nstatic VOID ShowReport(VOID)\n'),
])

# HPIL.C: a write to the mailbox waits for the I/O processor, as a read of the handshake nibble does
# (the thread of the I/O processor answers a browser's wake-up late: the ROM polls the mailbox
# status with a timeout counted in CPU cycles and, at Maximum speed, gives up before the answer)
patch('hpil.c', [
    (b'\t_ASSERT(((PHPILMEM) h)->hIoEvent != NULL);\r\n'
     b'\tSetEvent(((PHPILMEM) h)->hIoEvent);\t\t// wake up I/O processor thread\r\n',
     b'\t_ASSERT(((PHPILMEM) h)->hIoEvent != NULL);\r\n'
     b'#ifdef __EMSCRIPTEN__\r\n'
     b'\tif (((PHPILMEM) h)->hIoThread != NULL)\r\n'
     b'\t{\r\n'
     b'\t\tResetEvent(((PHPILMEM) h)->hAckEvent);\r\n'
     b'\t\tSetEvent(((PHPILMEM) h)->hIoEvent);\t\t// wake up I/O processor thread\r\n'
     b'\t\tVERIFY(WaitForSingleObject(((PHPILMEM) h)->hAckEvent,INFINITE) == WAIT_OBJECT_0);\r\n'
     b'\t\treturn;\r\n'
     b'\t}\r\n'
     b'#endif\r\n'
     b'\tSetEvent(((PHPILMEM) h)->hIoEvent);\t\t// wake up I/O processor thread\r\n'),
])

# facewin.c: the picture of the face on the web is what the page's canvas takes: premultiplied RGBA
# with its alpha (the transparent window of the LCD of an Adaptive face, the tiles of the pressed
# keys); Windows clears the alpha and keeps the order of a DIB
patch_text('facewin.c', [
    ('\t\t\tfor (n = 0; n < (UINT) box.w * box.h; ++n) tile[n] = (tile[n] & 0xfefefe) >> 1;\n',
     '#ifdef __EMSCRIPTEN__\n'
     '\t\t\tfor (n = 0; n < (UINT) box.w * box.h; ++n) tile[n] = (tile[n] & 0xff000000u) | ((tile[n] & 0xfefefeu) >> 1);\n'
     '#else\n'
     '\t\t\tfor (n = 0; n < (UINT) box.w * box.h; ++n) tile[n] = (tile[n] & 0xfefefe) >> 1;\n'
     '#endif\n'),
    ('\t\t\ttile[n] = (ScalePixel) (g * 0x010101);\n',
     '#ifdef __EMSCRIPTEN__\n'
     '\t\t\ttile[n] = 0xff000000u | (ScalePixel) (g * 0x010101);\n'
     '#else\n'
     '\t\t\ttile[n] = (ScalePixel) (g * 0x010101);\n'
     '#endif\n'),
    ('\tfor (n = 0; n < (UINT) nPicW * nPicH; ++n) pix[n] &= 0xFFFFFF;\t// opaque, as a pixel of a DIB\n',
     '#ifdef __EMSCRIPTEN__\n'
     '\tfor (n = 0; n < (UINT) nPicW * nPicH; ++n) pix[n] = (pix[n] & 0xff00ff00u) | ((pix[n] & 0xffu) << 16) | ((pix[n] >> 16) & 0xffu);\t// premultiplied RGBA, as the canvas takes it\n'
     '#else\n'
     '\tfor (n = 0; n < (UINT) nPicW * nPicH; ++n) pix[n] &= 0xFFFFFF;\t// opaque, as a pixel of a DIB\n'
     '#endif\n'),
])

# facewin.c: a 1:1 face (FacePixels 1 1) on the web is drawn near its design
# resolution. Windows scales the picture in its resizable window (SCALEWIN.C) and the page
# only shows the picture it is given, so a face of one pixel per dot would be a small, soft image
patch_text('facewin.c', [
    ('\tINT nPicW, nPicH, nFaceH, nZoomX, nZoomY, designW, designH;\n',
     '\tINT nPicW, nPicH, nFaceH, nZoomX, nZoomY, designW, designH, renderLevel = 1;\n'),
    ('\t\tscaleX = ScaleRatioMake(sPixelRatio.mul,nZoomX);\n\t\tscaleY = ScaleRatioMake(sPixelRatio.div,nZoomY);\n',
     '#ifdef __EMSCRIPTEN__\n'
     '\t\tif (sPixelRatio.mul == 1 && sPixelRatio.div == 1)\n'
     '\t\t\trenderLevel = max(nZoomX,nZoomY);\n'
     '#endif\n'
     '\t\tscaleX = ScaleRatioMake(renderLevel * sPixelRatio.mul,nZoomX);\n'
     '\t\tscaleY = ScaleRatioMake(renderLevel * sPixelRatio.div,nZoomY);\n'),
    ('\t\tINT level = ScaleMulDiv(1,nMul,nDiv);\n',
     '\t\tINT level = ScaleMulDiv(renderLevel,nMul,nDiv);\n'),
])


# A cooperative browser task can miss several HP-71B timer ticks.
patch_text('timer.c', [
    ('static DWORD dwRefTime = 0;', '#ifdef EMUWEB_COOP\n'
     '#include "emu-web-timer.h"\n'
     '#endif\n\nstatic DWORD dwRefTime = 0;'),
    ('\tbSReq = FALSE;', '#ifdef EMUWEB_COOP\n'
     '\tif (!Chipset.Shutdn || !WebTimerStep(TRUE,&bSReq,&bWke))\n'
     '\t\tgoto reschedule;\n'
     '#else\n\tbSReq = FALSE;'),
    ('\tChangeBit(&Chipset.SREQ,', '#endif\n\n\tChangeBit(&Chipset.SREQ,'),
    ('\tdwTime = timeGetTime();', '#ifdef EMUWEB_COOP\n'
     'reschedule:\n\tuDelay = 4;\t\t\t\t\t\t\t// elapsed ticks are applied in a batch\n'
     '#else\n\tdwTime = timeGetTime();'),
    ('\tVERIFY(timeSetEvent(uDelay,', '#endif\n\tVERIFY(timeSetEvent(uDelay,'),
    ('\twCnt = 0;', '#ifdef EMUWEB_COOP\n\tWebTimerStart();\n#endif\n\twCnt = 0;'),
])

# Re-anchor CPU pacing after the hardware BEEP has waited on its own deadline.
patch_text('engine.c', [
    ('#include "debugger.h"\n',
     '#include "debugger.h"\n#ifdef __EMSCRIPTEN__\n#include "emu-web-beep.h"\n#endif\n'),
    ('\t\t\tEvalOpcode(FASTPTR(Chipset.pc)); // execute opcode\n',
     '#ifdef __EMSCRIPTEN__\n'
     '\t\t\tif (emu71WebBeepOpcode(FASTPTR(Chipset.pc)))\n'
     '\t\t\t{\n'
     '\t\t\t\tEnterCriticalSection(&csSlowLock);\n'
     '\t\t\t\tdwOldCyc = (DWORD) (Chipset.cycles & 0xFFFFFFFF);\n'
     '\t\t\t\tQueryPerformanceCounter(&lDummyInt);\n'
     '\t\t\t\tdwSpeedRef = lDummyInt.LowPart;\n'
     '\t\t\t\tLeaveCriticalSection(&csSlowLock);\n'
     '\t\t\t}\n'
     '\t\t\telse\n'
     '#endif\n'
     '\t\t\tEvalOpcode(FASTPTR(Chipset.pc)); // execute opcode\n'),
])
