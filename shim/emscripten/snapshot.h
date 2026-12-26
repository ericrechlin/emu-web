// See snapshot.c. FALSE: the calculator could not be held (it does not run, or
// the debugger is on); the caller stops it with SwitchToState() instead.
#pragma once
BOOL SnapshotBegin(void);
void SnapshotEnd(void);

// win32-layer.c: no timer callback runs between the two
void emuwebTimersHold(void);
void emuwebTimersRelease(void);
