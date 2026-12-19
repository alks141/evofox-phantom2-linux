# EvoFox Phantom 2 — Reverse-Engineered HID Protocol

Source of truth: full Ghidra decompilation of `Gaming Mouse 3.0.exe`
(14,028 functions → `../decompiled_source.zip`), plus three analysis passes
(`protocol_1_transport.md`, `protocol_2_commands.md`, `protocol_3_dataflow.md`).
Addresses below refer to the decompiled image (ImageBase 0x400000).

## 0. Hardware confirmation (user dmesg, Void Linux 6.18, eudev/elogind)

The real device confirms the analysis: `30fa:1440`, Product **"USB GAMING MOUSE "**,
Manufacturer **"INSTANT"**, two HID interfaces —
`0003:30FA:1440.x002` input0 **hidraw0** (mouse) and `0003:30FA:1440.x003`
input1 **hidraw1** ("… **Keyboard**", also hiddev0). The config interface is
the **second one** (hidraw1); its real report descriptor carries **five
top-level collections** (user probe dump: `tlcs=[0x1/0x6 0xc/0x1 0xff00/0x1
0xff01/0x1 0x1/0x80]`) — keyboard, consumer control, **vendor page 0xFF00
usage 1**, **vendor page 0xFF01 usage 1**, system control. The decompile's
enumeration (FUN_00429670 callers, ~lines 24003/24017) tests
`HIDP_CAPS.Usage==0xFF00/0xFF01 && UsagePage==1` for the two handles it
opens — the firmware evidently serves a different declaration form to
Windows than to Linux, so the port accepts BOTH forms (`device._tlc_flags`):
`0xFF01` = WRITE/command collection (`DAT_006597d0`, all `07 XX` reports),
`0xFF00` = READ collection (`DAT_006597d4`, interrupt-IN reports).

**Session gate (critical):** the handshake FUN_00418890 = FUN_00427a30
(tray icon, no HID) → **FUN_004287f0 session pair** → `07 20` packet.
FUN_004392a0 builds `B2 = param_2<<4 + param_6 + param_1<<5 + param_3*4 +
param_4*8 + param_5*2`; the session pair is `FUN_004392a0(0,1,0,…)` →
`07 18 10 …` (**session start = write unlock**), Sleep(5), `07 18 00 …`
(session end). Without the `0x10` unlock the firmware still answers reads
(state replies look normal!) but silently drops every setter packet — an
early port bug did exactly that and APPLY appeared to do nothing.

Note the observed 5-second disconnect/reconnect cycles when settings are
pushed — config commit causes re-enumeration, so reopen the device after
saves (the port does).

## 1. Transport

| Item | Value | Evidence |
|---|---|---|
| I/O | **8-byte HID feature reports only** (`HidD_SetFeature`/`HidD_GetFeature`, no WriteFile) | imports + FUN_004268c0 |
| Report ID | **0x07** (byte 0 of every report) | senders set DAT_00659488 = 7 before every call |
| Layout | `[0x07][cmd][p0..p5]` | global buffer DAT_00659488..DAT_0065948F, handle DAT_006597d0 |
| Length gate | `HIDP_CAPS.FeatureReportByteLength`; accepted top-level collections: UsagePage 1 + Usage **0xFF00** (read handle) and 1 + **0xFF01** (write handle, command channel) | FUN_00429670 callers, decompile lines 24003/24017 |
| Device→host | interrupt-IN reports, ID **0x06**; b1: 1=DPI+, 2=DPI−, 3=profile switch, b2=(idx>>2)&3 | read thread FUN_0042d4b0 |
| VID/PID | **0x30FA / 0x1440** (accepted pair from .data globals DAT_00653008/0c/10); 0x1E01 likely 2nd-gen PID | `.data` @ VA 0x653008 (raw offset 0x251408) |
| Generation flag | DAT_00653024 = 2 selects config-download framing 0x5A/0xA5 | FUN_00430a10 |

## 2. Command table

| Cmd | Packet | Meaning | Sender | Confidence |
|---|---|---|---|---|
| 0x20 | `07 20 00 00 00 00 00 00` | Handshake / enter-config on device open | FUN_00418890 | high bytes, med meaning |
| 0x10 | `07 10 <hw-code> <fn>` | **Clears-only**: sends B3=0 when fn==0x12 or fn>0x28; valid fn values are NEVER sent (B2 = button table DAT_00659c74[button]) — assignment lives in onboard memory | FUN_00448520 | high (verified body) |
| 0x10 | `07 10 01 <v>` | Candidate DPI-stage / polling setter | FUN_0044af00, FUN_0044b4a0 | low |
| 0x0B | `07 0B v_hi v_lo d_hi d_lo 00 00` | 16-bit value + signed delta setter (UI cases 5/6 negate delta) — likely DPI resolution; not used by APPLY | UI handler ~line 20890 | med bytes, low meaning |
| 0x11 | `07 11 <m>` | Macro mode: 0=soft (app), 2=hardware (onboard) | FUN_0044b880 | med-high |
| 0x13 | `07 13 B2..B7` | LED effect (verified body): B2=(global DAT_00653064<<7=1)\|mode, B3=(auto<<7)\|(dir&7)<<4\|(sub&1)<<3\|(n&7), B4=(symA<<7)\|(symB<<6)\|(usb&3)<<4\|**0x0B** (DAT_0065935c), B5=speed index &7 (UI brightness maps here), B6/B7=cycle (0x4002 seen) | FUN_00448380 | high bytes |
| 0x14 | `07 14 (stage<<5)\|r\|(g<<4)\|(b...)` | Per-DPI-stage 4-bit RGB | FUN_00448180, FUN_00474590 | high |
| 0x15 | `07 15 d0..d5` | 6-byte page write / live LED frame | FUN_00422570 | med |
| 0x16 | `07 16 <mask>` | Side-LED / button-bitmap (bit0=F1, bit1=F3, bit2=F2) | FUN_00418890, FUN_004268c0 | high |
| 0x17 | `07 17 hi lo` | 16-bit fire/double-click time (ms) | FUN_004484a0 | med |
| 0x18 | `07 18 <op> ...` | Paged onboard memory (FUN_004392a0: B2=(p2<<4)+p6+(p1<<5)+p3*4+p4*8+p5*2): **10**=session start/unlock, **03**=write byte, **05**=read byte, **09**=commit, **00**=end. **B3 = byte offset in block, B4/B5 = block index lo/hi**, B6 = data, B7 = count-1. Reads zero-prefill the range first (FUN_0043c770); read data at reply B1 | FUN_004392a0, FUN_00428740, FUN_00428670/FUN_0043c770 | high (verified callers) |
| — | record byte 7 | `0x10 + (active_slot & 3) + LED bits<<5..7` (DAT_006bedf6 & 3 term) | FUN_00430a10 | med |

## 3. Sequences (from decompiled flow)

- **Startup** (`FUN_0043b280` enumeration → `FUN_004186f0` hot-plug → `FUN_00415950` state 1):
  `07 20` handshake → `FUN_004268c0` (`07 16`, `07 15`) → `FUN_00430a10` state read
  (GetFeature incl. LED bit) → config download with VID/PID bytes in 0x5A/0xA5 framing
  (generation flag DAT_00653024).
- **APPLY** (`FUN_00422970` spawns ini-save worker `FUN_00438c80` and the
  download worker `FUN_0044e950` → `FUN_00430a10`): writes all 4 `[ConfigN]`
  sections + CurConfig to config.ini, then the FULL onboard-memory image via
  paged `07 18` writes (FUN_00428740 per 8-byte page: `07 18 03` ×8, `07 18 09`
  commit, `07 18 00` end; B3 = byte offset, B4/B5 = byte address):

  | addr | content |
  |---|---|
  | 0x00 (gen0) / **0x01 ×1 byte (gen1)** | header: `[slot<<5|verflag]` etc. (asm 0x431993) |
  | 0x08 | button-slot codes 1–8 (profile 0 row of `DAT_006591af`, stride 14/profile) |
  | 0x10 | slot 9, DPI enable bits b3, marker 0x08 b4, DPI stage codes nibble-packed b5–7 (`DAT_0065306c` idx→code) |
  | 0x18 | **config A**: `18|cur_stage`, DPI enables, FIRE_TIME lo/hi, `0x80|(LED_TYPE&7)<<4|f<<3|cycle`, `CYC_7COL_EN&0x7F|gen*0x80`, **USB_SPEED mask {0,1,3,7}**, `DAT_00658ee0<<2` |
  | 0x20/0x28/0x30 | per-stage RGB nibbles (18 values) + 7-color set bitset + LED type bit3 |
  | 0x38 | LED features (`0x80|sym<<6|dir<<4|user_col`), slots 10–12, brightness `a01c&7<<4` |
  | 0x40–0x68 | slots 13–48 (`0x40[3]='n'`=0x6E marker, DAT_006bedfc=14 buttons) |
  | 0x98 | per-button DPI-cycle stage nibbles (`DAT_00659d40`) |
  | 0x6E/0x70/0x78/0x7F | macro size, directory (per-profile offsets + `MODE_LIGHT<<7|slot`, magic **0x71**), end, terminator |
  | 0xA0–0x2CF | macro mapping table, 10-byte entries at `p*0x8C + b*10` |
  | 0x400+ | macro event streams (repeat word + delay/key/0xF6-move/0xF9-sub events, 8-byte pages, cap 0xF1F) |

  then the closing session pair (FUN_004287f0: `07 18 10` + `07 18 00`),
  Windows pointer-speed SPI calls, and `07 10` clears (`FUN_00448520`) when
  SOFT_HARD_MAC=1. **No host→device profile-switch command exists** — the UI
  tabs are UI-only; switching happens on-device (0x06 reports). UI editing
  sends live packets only for stage colors (`07 14` + `07 13`), fire time
  (`07 17`) and the side-LED bitmap (`07 16`); everything else rides APPLY.
  Port coverage: full image except hardware-macro event streams (directory
  written empty) — see INSTALL.md "What APPLY writes".
- **Profile switch**: device report `06 03` (b2=(idx>>2)&3) → app writes
  `[Init] CurConfig`, reloads `FUN_0043e020`, re-sends `07 10` × buttons, `07 13` × 3,
  `07 11`.
- **Save-to-device**: `07 18 10` session → `07 18 03` slot writes → `07 18 0A` commit →
  `07 18 00` end (FUN_00428740).
- **Macros**: both modes exist — onboard upload via `07 18` pages ("hard"), live soft-play
  via `07 0B` moves + `07 15`/`07 16` frames + `07 17` repeat (`FUN_00430060`);
  `SOFT_HARD_MAC` selects. Bound buttons carry function code **0x32+slot** (DAT_00659010).
- **Sound-reactive**: SoundWave class (ctor 0x4736d0) streams `07 14`/`07 13` frames
  (FUN_00474590/FUN_00474860), persisted to `[ShareData]`.

## 4. Open items (could not be verified without hardware)

1. ~~DPI CPI-value packet~~ — RESOLVED: no dedicated packet; DPI stage codes
   ride the 0x10 onboard record, index→code via DAT_0065306c; polling rate
   rides 0x18 byte 6 (mask {0,1,3,7} for 125/250/500/1000 Hz).
2. `07 0B` semantics — RESOLVED: soft-macro relative mouse move
   (`dx_hi dx_lo dy_hi dy_lo`, sign by param 3..6), FUN_00422570 0xF6 branch.
3. `07 18` page map (which slot/page holds mapping, macro and LED-reactive blobs).
4. Exact bit layout of `07 13` B3 sub-flags and `07 14` packing order.
5. Firmware handshake interleaving at startup (medium confidence).

The Linux port implements the verified subset in `phantom2_app/device.py` and
flags the low-confidence parts in code comments. Hardware owners can verify with:
`sudo ./run.sh --probe` (sends handshake only) before enabling full pushes.
