# Emu71 LIF fixture

`workfile-android.lif` (1024 bytes, SHA-256
`db25eaa1c4f9d86e015979a3475cfcba32712de7f9e0a26b9464b9ee8f6d7e4e`) was
produced outside emu-web. The Android port of Emu71 created
it on an Android emulator with the real HP-71B ROM: a firmware-created
`WORKFILE` holding `10 DISP 1` / `20 END`, exported through the Android LIF
UI. The volume has one track, one surface, four blocks, directory at block 2, payload
at block 3 and type `BAS71`.

It contains a user BASIC program and no ROM bytes. `tools/test_emu71.py`
imports it into a fresh web machine and checks that `RUN WORKFILE` shows `1`
in the firmware display.
