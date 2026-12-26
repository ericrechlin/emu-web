# Bundled ROM images

emu-web release packages include the HP ROM image for every
model the catalogs list, in `bundled-roms/<family>/`. Apart from the five images that the
vendored Emu48 for Android tree carries (`third_party/emu48android/app/src/main/assets/calculators/rom.*`),
the ROM bytes are not in git. `tools/bundled-roms.json` pins them and
`tools/fetch-bundled-roms.py` rebuilds and verifies the tree; `since` is the date and
time a ROM has in the ZIPs. A new or changed ROM gets the current one.
Each release ZIP carries `ROMS-NOTICE.txt`.
`tools/package-release.sh` refuses to package an unverified tree and runs
`tools/scan-roms.py --expect-bundled`, which fails unless every pinned ROM
is present with its exact hash and no other file contains ROM data.

## Redistribution basis

The ROM images are copyright by HP, and HP has allowed their distribution for decades. Emu48 for Android and hpcalc.org ship the same images. No written HP license accompanies the HP-71B module images, and their archives contain no license text.

The ROM images are HP's copyright and are not covered by the GPL. The
Emu48 for Android ReadMe says the same of the five images it ships:
"some included files are not covered by the GPL; these include ROM image
files (copyrighted by HP)". hpcalc.org offers `28crom-c.zip`, `28srom.zip`
and `rom71.zip` as public downloads.

The HP-71B plug-in module images beyond `rom71.zip` (Ports…) come from two
places. The HP modules, CMT Tools and Zengrange Zenwand are from Sylvain
Côté's HP-71 Compendium. The JPC ROM Version F, Joe Horn's
Symbolix ROM and Scott Adams's Pirate Adventure ROM are public downloads on
J-F Garnier's site (https://www.jeffcalc.hp41.eu/emu71/index.html), which
offers each as a module image for Emu71. The third-party images remain their authors' copyright. The
readme of `pirate71.zip` says: "The Scott Adams original text Adventure
games are still copyrighted by Scott Adams and are not Public Domain. They
may be freely downloaded and enjoyed though."

## Source archives

| Archive | Bytes | SHA-256 | Source |
|---|---:|---|---|
| `28crom-c.zip` | 89825 | `ca0d92951dc29e18d97ee3636f280ee6160bbbb4e7969c4627557c6d567be58b` | https://www.hpcalc.org/hp28/programming/28crom-c.zip |
| `28srom.zip` | 92300 | `0b822dd13d9fcb815727c13ae4b00719c91ba9eb78d78d9d188e770526aa247a` | https://www.hpcalc.org/hp28/programming/28srom.zip |
| `rom71.zip` | 134829 | `7d2033eee723ba23241c10c30581cc26b47896114066f766c4974e01d77a5d78` | https://www.hpcalc.org/other/pc/rom71.zip |
| `PioneerROMs.zip` | 723462 | `cdde32ea9ec919a45d9a9d90b6ead1f5b6b4d2afb4fe9fa0dffc36d59ab6a87f` | HP Pioneer-series system ROM images (HP-10B, HP-14B, HP-17B, HP 17BII, HP 19BII, HP-20S, HP-21S, HP-22S, HP-27S, HP-32S, HP 32SII and HP-42S); no public URL |
| HP-71B module images | 496218 | `b72884c396e29db2efb6788d50218b57c28021b1a959d8249771fa4b72fbe50f` | Sylvain Côté's HP-71 Compendium; `tools/bundled-roms.json` names the archive and where to obtain it |
| `jpcromf.zip` | 23759 | `ef77f5e5b74405675ae06c63ce9916ccb0b52491a79eec1142c3682c2fe6fa1b` | https://www.jeffcalc.hp41.eu/emu71/files/jpcromf.zip (J-F Garnier's site) |
| `symbolix.zip` | 13018 | `91ae148dc882f71470bd2ca578e932e938c62cf58f833fc85956f16c535853e6` | https://www.jeffcalc.hp41.eu/emu71/files/symbolix.zip (J-F Garnier's site) |
| `pirate71.zip` | 10304 | `b8eb02e556b29483cbbc62e8a0d42d587eca8f05e8f84d5127579ad8faba7a2b` | https://www.jeffcalc.hp41.eu/emu71/files/pirate71.zip (J-F Garnier's site) |

The five Emu48 images come from the vendored
`third_party/emu48android/app/src/main/assets/calculators/` (dgis
Emu48ForAndroid_3.2, `0e5908bc`). dgis patches the 38G/39G/48 images so the
calculator does not auto-sleep; they are bundled exactly as dgis ships them.

## Bundled files

| Family | ROM | Bytes | SHA-256 | Source |
|---|---|---:|---|---|
| emu28 | `HP28C.ROM` | 131072 | `e0429dec711d60a4f736eb80269d1b32f70bd1a05e7d3be630cadb60bc9a672f` | `28crom-c.zip` member `28C_1CC.ROM` |
| emu42 | `HP10B.ROM` | 10240 | `77f23d820a3ba96e3b84da5c7ac2d4e4b14f7d2f808e2f3d38d0501aa9531a44` | `PioneerROMs.zip` member `HP10B.ROM` |
| emu42 | `HP14B.ROM` | 16384 | `5b2f2964abf98fec01559b9949aee65f7c5d778a25dd611244e7b24f1735ebb5` | `PioneerROMs.zip` member `HP14B.ROM` |
| emu42 | `HP17B.ROM` | 98304 | `41a9cbc39b642626feb4ba91679ec8a8796c04e3e2af10a0a8076a9e2add0cab` | `PioneerROMs.zip` member `HP17B-BB.ROM` |
| emu42 | `HP17BII.ROM` | 98304 | `68a5ed3289be18d817a3cd60a039778df60d4dacaf1ac995065992d9fe8d2170` | `PioneerROMs.zip` member `HP17BII-BA.ROM` |
| emu42 | `HP19BII.ROM` | 131072 | `1132c06e80f39e995356a1192881457d607e785ed43b9e21253c54dd5c68d82a` | `PioneerROMs.zip` member `HP19BII-C.ROM` |
| emu42 | `HP20S.ROM` | 10240 | `0a35d4d2d93e5cf20e3be49aebdf3286aa70c1a4b618d33d27c8e9bd1b7bc86e` | `PioneerROMs.zip` member `HP20S.ROM` |
| emu42 | `HP21S.ROM` | 10240 | `4d4952cded3151b8656c0cfabef9e90594e09d9919adad7b7a4a6f4e8b93ad15` | `PioneerROMs.zip` member `HP21S.ROM` |
| emu42 | `HP22S.ROM` | 16384 | `3dae68bcb79adc70bcd86b2ec569db14dafe8cc61b6195194db2da79ccf17a71` | `PioneerROMs.zip` member `HP22S.ROM` |
| emu42 | `HP27S.ROM` | 65536 | `f176a00422ef130b60fef3ca2f7364bce86fa621fe673f1b3576797be805c32f` | `PioneerROMs.zip` member `HP27S-B.ROM` |
| emu42 | `HP28S.ROM` | 131072 | `b59a7828b2460a4564ad37311e36e37cc5cc01b9cf4f65ed1c9abe0882b85487` | `28srom.zip` member `28S_2BB.ROM` |
| emu42 | `HP32S.ROM` | 16384 | `453efc21c12ecba1292bd79998ea83e4b792dac793c149d8af2796ef82c2a061` | `PioneerROMs.zip` member `HP32S.ROM` |
| emu42 | `HP32SII.ROM` | 16384 | `b79690f5235b3cf66461b7760f89b7a9f408d9ea8483e5cd515758ba7e150940` | `PioneerROMs.zip` member `HP32SII-B.ROM` |
| emu42 | `HP42S.ROM` | 65536 | `f4c5f9f0e1d89074b7ca49add99b3ea72ed7fae9370b421de20a0cd8384c08f3` | `PioneerROMs.zip` member `HP42S-C.ROM` |
| emu48 | `rom.38g` | 524288 | `3c9f747f637757d3adc414ed14d7f3636033f34f0a72e6e453ee197987f16be7` | vendored dgis/emu48android |
| emu48 | `rom.39g` | 1048576 | `f7d8495bbce3d512bf7b72e5a6bd5bf0f4287b357df76cacd941a579791b074d` | vendored dgis/emu48android |
| emu48 | `rom.48g` | 524288 | `de3a5a07b0f00640f4ba3599ea4092e9473113aad75c04bd03d3e37c059b5b33` | vendored dgis/emu48android |
| emu48 | `rom.48s` | 262144 | `1b82c950e6afcd485851b0488b1e337c6afb94242b93b8704ce9c325dd5bae9e` | vendored dgis/emu48android |
| emu48 | `rom-1196.49g` | 4194304 | `b5371ca6d25424a8138705aea919b7590b11f00b5eeb32f4aac33664d7d1c476` | HP 49G, `beta1196.zip` member `rom.49g` |
| emu48 | `rom-210.49g` | 2097152 | `58c3de6b7fc75a0ba65fca7437c4d49d8f26ca9e334a57e4d3bc4f8fb2dc8c11` | Alternate HP 50g firmware 2.10, vendored dgis/emu48android |
| emu48 | `rom-215.49g` | 2097152 | `b01c13e24a692f35e6087106d58ec205b4696d5b5e35d57f8f94015f8bb1f1ca` | Default HP 48gII, 49g+ and 50g firmware 2.15 |
| emu71 | `HP71B.ROM` | 65536 | `0863507b7cd8a326515ede1ce29bcd66b46857b261ec852d94559ed5ccb2576f` | `rom71.zip` member `ROM71.BIN`, from hpcalc.org (https://www.hpcalc.org/other/pc/rom71.zip) |
| emu71 | `MATHROM.BIN` (module) — HP 82480A Math Pac | 32768 | `bf3138e832f110b73241b297cf61fbf177a8ba39220ce995d5857c81b70bf78e` | `rom71.zip` member `MATHROM.BIN`, from hpcalc.org (https://www.hpcalc.org/other/pc/rom71.zip) |
| emu71 | `FORTHROM.BIN` (module) — HP 82441A FORTH/Assembler ROM | 16384 | `e3aa514c33dceccb8d0808cf3098f98b5ae22be3305775a37813fad6ff18d64b` | `rom71.zip` member `FORTHROM.BIN`, from hpcalc.org (https://www.hpcalc.org/other/pc/rom71.zip) |
| emu71 | `HRDFORTH.BIN` (module) — HP 82441A FORTH/Assembler ROM | 32768 | `54dc30db630cd91fbc7d4367847d146119ae8ad940829708472b3663457d43cb` | `rom71.zip` member `HRDFORTH.BIN`, from hpcalc.org (https://www.hpcalc.org/other/pc/rom71.zip) |
| emu71 | `Hpilrom.bin` (module) — HP 82401A HP-IL Interface | 16384 | `2b7f7c32e2a5a0740af49665d3b5fa004450f62a5ed14f787b813a4575090d36` | `rom71.zip` member `Hpilrom.bin`, from hpcalc.org (https://www.hpcalc.org/other/pc/rom71.zip) |
| emu71 | `CMT_CMTTOOLS_ROM.BIN` (module) — CMT Tools | 32768 | `7d188bd3ff5d3732ef472d55937220801b4ad423f0893d7c314446d2876b75bc` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-5061-7246_DIAGNOSTIC_ROM.BIN` (module) — HP 5061-7246 Diagnostic ROM | 65536 | `06a55989d548b5a62bcda337550953aa2739762611ba8f1bc91e278e328a980f` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-5953-5622_DEMONSTRATION_ROM.BIN` (module) — HP 5953-5622 Demonstration ROM | 16384 | `47784496dacdaddca4b97fba44c30f92d1ea9e1b85bfb82a5c9c5955694a7d00` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82479A_DATA-ACQUISITION_ROM.BIN` (module) — HP 82479A Data Acquisition Pac | 65536 | `85edf621aee17fe30d9a224454e56f479cd90393b434e2051b15ac503fe0a14e` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82481A_AC-CIRCUIT_ROM.BIN` (module) — HP 82481A Circuit Analysis Pac | 16384 | `8aec509798b3be353192e059bc328507602c3b65ddb1546a7fe1a23d92b968f2` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82482A_FINANCE_ROM.BIN` (module) — HP 82482A Finance Pac | 16384 | `de1a136619835865f65b480edb3600cb68cb8c75fa74067407c9dfc57eed33ce` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82483A_SURVEYING_ROM.BIN` (module) — HP 82483A Surveying Pac | 16384 | `a08dc35f818350e4d7247352b26c9ec2f10eb70476c8db18a037f323b25a435e` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82484A_CURVE-FITTING_ROM.BIN` (module) — HP 82484A Curve Fitting Pac | 32768 | `a63fca33cd832e5157778e59f1a78a396fb57b137dab742efb37d4ee29edfef6` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82485A_TEXT-EDITOR_ROM.BIN` (module) — HP 82485A Text Editor | 16384 | `954edb8cbe257820062d49b86cab2dca900c4c4d7a272871975f8ba6716bd1dd` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82488A_DATA-COMMUNICATIONS_ROM.BIN` (module) — HP 82488A Data Communications Pac | 16384 | `c121374e853ba0397071cc0d2c80f394678d8acf60d2d4bfe7d41e0437e87723` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82489A_AMPI-STATISTICS_ROM.BIN` (module) — HP 82489A AMPI Statistics Library | 32768 | `a5b1c2738b33791527442a9a6b1a3293fc3f589a086eeb41f453268ef9537562` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82490A_HP-41-TRANSLATOR_ROM.BIN` (module) — HP 82490A HP-41 Translator Pac | 16384 | `f54af5e678a5542dc81e6f6b9b61d2394c61d7218b9894e8460d5bd9ff90fa59` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `HP-82490A_HP-41-TRANSLATOR_HRD.BIN` (module) — HP 82490A HP-41 Translator Pac | 32768 | `f36fa8fbbdfbd0a1c99dab9d1b23451e6abd6abfd1028e157d10dc6a0457989e` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `ZENGRANGE_ZENWAND-71_ROM.BIN` (module) — Zengrange Zenwand | 16384 | `f99d231d25b5d06b7aeae3b9376132e36c803d983db3c9912687e33457d34324` | from Sylvain Côté's HP-71 Compendium |
| emu71 | `JPCF05.BIN` (module) — JPC ROM Version F | 32768 | `5f71aaac3d07104bbf0c61f7da272d6c1094669d89b42c2c62d2783cca8eb210` | `jpcromf.zip` member `JPCF05.BIN`, from J-F Garnier's site (https://www.jeffcalc.hp41.eu/emu71/index.html) |
| emu71 | `SYMBOLIX.BIN` (module) — Joe Horn's Symbolix ROM | 32768 | `d501a2e566ad359d2a813cab03117227f92b1a77b0879a245c711fa53a0b89a7` | `symbolix.zip` member `SYMBOLIX.BIN`, from J-F Garnier's site (https://www.jeffcalc.hp41.eu/emu71/index.html) |
| emu71 | `PIRATE.BIN` (module) — Scott Adams's Pirate Adventure ROM | 32768 | `1c4fb8598ef702e9e0b5122d88f0ce8f0ec1ba1dd9da3041b18d02c9cb857a21` | `pirate71.zip` member `PIRATE.BIN`, from J-F Garnier's site (https://www.jeffcalc.hp41.eu/emu71/index.html) |

Emu42 uses one revision of each model, the file named in the table. Not bundled: PioneerROMs.zip alternates HP17B-A, HP17BII-AA, HP27S-A, HP32SII.ROM (unsuffixed revision), HP42S-A, HP42S-B. The Emu71 module images are the modules of the Ports… dialog, which lists them by the names above.

## User ROMs

A ROM file dropped on the calculator overrides the bundled image of
the same name, now and on later visits (IndexedDB). It must have the size of
the bundled image, or twice that with one nibble per byte. **Use included
ROM** removes it again.
