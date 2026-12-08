// The page side of Load Program (LOADPROG.C): the dialogs of the Windows
// program are the page's. LOADPROG.C runs unchanged otherwise.
// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef EMU_WEB_LOADPROG_H
#define EMU_WEB_LOADPROG_H
void LoadHostBegin(const char *name, unsigned lines);	// the lines of name go into the calculator
void LoadHostStep(unsigned line);
void LoadHostEnd(void);
void LoadHostReport(const char *report, unsigned taken, int fault);
int LoadHostAsk(const char *question);		// 1 = Yes; the page answers No unless the user says Yes
#endif
