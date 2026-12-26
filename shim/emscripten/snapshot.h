// See snapshot.c. HELD: write the file, then SnapshotEnd(). STOP: the caller stops
// the calculator with SwitchToState() instead. REFUSED: no file may be written now,
// one made here could lose the stack when it is opened.
#pragma once
enum { SNAPSHOT_REFUSED = -1, SNAPSHOT_STOP, SNAPSHOT_HELD };
int SnapshotBegin(void);
void SnapshotEnd(void);

// win32-layer.c: no timer callback runs between the two
void emuwebTimersHold(void);
void emuwebTimersRelease(void);
