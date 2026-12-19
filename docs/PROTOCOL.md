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
the **second one** (hidraw1) and it hosts **three top-level collections**:
keyboard, plus two vendor ones the Windows app opens as separate handles
(decompiled enumeration, callers of FUN_00429670/HidP_GetCaps, ~line 24003):
UsagePage 1 + **Usage 0xFF00 → GENERIC_READ handle** `DAT_006597d4`
(interrupt-IN reports), UsagePage 1 + **Usage 0xFF01 → GENERIC_WRITE handle**
`DAT_006597d0` — and ALL `07 XX` feature reports go through `DAT_006597d0`,
i.e. the **0xFF01 collection**. On Linux both collections live on the same
hidraw node; `device.py::find()` picks the node whose report descriptor
contains 0xFF01. Note the observed 5-second disconnect/reconnect cycles when
settings are pushed — config commit causes re-enumeration, so reopen the
device after saves (the port does).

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
| 0x10 | `07 10 <fn>` | Button function code 1..41 (K0..K10) | FUN_00448520 (loop in FUN_00430060) | high |
| 0x10 | `07 10 01 <v>` | Candidate DPI-stage / polling setter | FUN_0044af00, FUN_0044b4a0 | low |
| 0x11 | `07 11 <m>` | Macro mode: 0=soft (app), 2=hardware (onboard) | FUN_0044b880 | med-high |
| 0x13 | `07 13 B2..B7` | LED effect: B2=(flag<<7)\|7col_mask, B3=(mode<<7)\|(dir<<4)\|flags, B5=brightness (def 0x0b), B6/B7=cycle time | FUN_00448380, FUN_00474860 | med-high |
| 0x14 | `07 14 (stage<<5)\|r\|(g<<4)\|(b...)` | Per-DPI-stage 4-bit RGB | FUN_00448180, FUN_00474590 | high |
| 0x15 | `07 15 d0..d5` | 6-byte page write / live LED frame | FUN_00422570 | med |
| 0x16 | `07 16 <mask>` | Side-LED / button-bitmap (bit0=F1, bit1=F3, bit2=F2) | FUN_00418890, FUN_004268c0 | high |
| 0x17 | `07 17 hi lo` | 16-bit fire/double-click time (ms) | FUN_004484a0 | med |
| 0x18 | `07 18 <op> ...` | Paged onboard memory: **03**=write page, **05**=read, **0A**=commit, **10**=session start, **00**=end | FUN_004392a0, read FUN_00428670/FUN_0043c770, write FUN_00428740 | high mechanism, page map open |
| 0x0B | `07 0B dx_hi dx_lo dy_hi dy_lo` | Macro mouse-move upload (quadrant sign coding) | FUN_00422570 | med |

## 3. Sequences (from decompiled flow)

- **Startup** (`FUN_0043b280` enumeration → `FUN_004186f0` hot-plug → `FUN_00415950` state 1):
  `07 20` handshake → `FUN_004268c0` (`07 16`, `07 15`) → `FUN_00430a10` state read
  (GetFeature incl. LED bit) → config download with VID/PID bytes in 0x5A/0xA5 framing
  (generation flag DAT_00653024).
- **APPLY** (`FUN_00438c80`): writes all 4 `[ConfigN]` sections + CurConfig back to
  config.ini **first** (no packets), then worker thread `FUN_0044e950` → `FUN_00430a10`:
  per profile: button mappings + macro blobs via `07 18` page writes, then `07 10` per
  button, `07 13` LED frames, `07 11`, `07 10 01 xx`.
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

1. Exact DPI CPI-value packet (DPI_SETn) — candidates `07 10 01 <v>` or 2-bit field in `07 13` B4.
2. Dedicated polling-rate (USB_SPEED 0..3) packet.
3. `07 18` page map (which slot/page holds mapping, macro and LED-reactive blobs).
4. Exact bit layout of `07 13` B3 sub-flags and `07 14` packing order.
5. Firmware handshake interleaving at startup (medium confidence).

The Linux port implements the verified subset in `phantom2_app/device.py` and
flags the low-confidence parts in code comments. Hardware owners can verify with:
`sudo ./run.sh --probe` (sends handshake only) before enabling full pushes.
