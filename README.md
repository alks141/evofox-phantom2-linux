# EvoFox Phantom 2 — Linux Configurator

A Linux port of Amkette's official Windows configurator for the
**EvoFox Phantom 2** gaming mouse (the app shipped as `Gaming Mouse 3.0.exe`
v1.0.0.1 — Inno Setup installer, MFC x86, OEM Wuxi Instant Microelectronics,
project `IST_GMouse`).

This is **not a look-alike written from scratch**: the config store, macro
file format, device protocol and even the bitmap UI skin were recovered from
the decompiled Windows EXE and re-implemented in portable Python. Every
ported behaviour is traceable to a decompiled function — see
[docs/PORT_NOTES.md](docs/PORT_NOTES.md) for the function-by-function map and
[docs/PROTOCOL.md](docs/PROTOCOL.md) for the reverse-engineered HID protocol.

**Status:** GUI + macro engine fully working offline (verified in-sandbox);
device layer implements the full protocol confirmed against the decompiled
binary and the real hardware's USB identity (`30fa:1440`, two HID interfaces,
config interface = the vendor "Keyboard" hidraw). Live hardware writes are
the remaining untested step — start with `./run.sh --probe`.

## What works

| Page | Features |
|---|---|
| **Button** | 8 buttons × 41 function codes, 4 hardware profiles (Office / Game I / Game II / Media), profile import/export (`.dat`, byte-compatible with the Windows app) |
| **Macro** | Loads the **original** `constMacro.dat` (8 factory macros + PUBG recoil set), byte-compatible reader/writer, full event editor, **macro playback on Linux** via uinput (works on X11 *and* native Wayland; XTest fallback on X11) |
| **Performance** | 6 DPI stages (CPI 200–4800, per-stage colours, enable), polling-rate group, sensitivity/wheel sliders, fire / double-click time |
| **Backlight** | 16 LED effects, 7 user colours, brightness/speed, per-button reactive lighting |

No device connected? The GUI runs in demo mode — INI editing, macro editing
and Test Play (injection) still work.

## How it talks to the mouse

- Transport: **8-byte HID feature reports**, report ID `0x07`, sent on the
  mouse's *second* HID interface (`hidraw1`, the vendor "Keyboard" interface).
  On Linux: `HIDIOCSFEATURE`/`HIDIOCGFEATURE` ioctls.
- Device→host: interrupt-IN reports, ID `0x06` (DPI±/profile-switch buttons).
- Command table (evidence addresses in
  [docs/PROTOCOL.md](docs/PROTOCOL.md)):

| Cmd | Packet | Meaning |
|---|---|---|
| `0x20` | `07 20 00 …` | Handshake / enter-config |
| `0x10` | `07 10 <fn>` | Button function code 1..41 |
| `0x11` | `07 11 <m>` | Macro mode: 0=software, 2=onboard |
| `0x13` | `07 13 …` | LED effect frame (mode, colours, brightness, cycle time) |
| `0x14` | `07 14 …` | Per-DPI-stage RGB |
| `0x17` | `07 17 hi lo` | 16-bit fire/double-click time (ms) |
| `0x18` | `07 18 <op> …` | Paged onboard memory: write `03`, read `05`, commit `0A`, session start `10`, end `00` |

Pushing a config can make the mouse re-enumerate (visible in dmesg as a
5-second disconnect/reconnect cycle) — the port reopens the device after
saves.

## Quick start

```bash
# 1. permissions (mouse hidraw + uinput)
sudo cp 99-phantom2.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger   # then REPLUG the mouse

# 2. run
./run.sh                # full GUI — auto-probes the mouse, demo mode if absent
./run.sh --probe        # probe only: tests every interface + handshake — safe first test
./run.sh --trace --probe          # also dump every HID feature report
./run.sh --any          # accept any USB HID mouse (matching override)
./run.sh --device /dev/hidraw1    # use a specific hidraw node
./run.sh --backend uinput         # force macro backend (auto | uinput | xtest)
```

Requirements: Python 3.8+ with Tk, Pillow (`pip3 install pillow`), and for
macro playback write access to `/dev/uinput` (the udev rule grants it) — or
an X11 session for the XTest fallback. See [INSTALL.md](INSTALL.md) for
troubleshooting (incl. Void Linux / elogind notes).

If `--probe` can't find the mouse it prints a diagnostic dump of every hidraw
node seen (HID_ID, top-level collections, phys, ioctl results) — include that
output when filing an issue. Device discovery runs through three independent
tiers (`/sys/class/hidraw` → `/sys/bus/hid` → raw `/dev/hidraw*` ioctls), and
the config interface is identified the same way the Windows app does it: the
node whose HID report descriptor contains the vendor collection with
UsagePage 1 + Usage 0xFF01 (the command channel) — 0xFF00 is its read
sibling. `--trace` prints every feature report on the wire.

## Repo layout

```
phantom2_app/        the port (pure Python 3)
  device.py          hidraw device layer + reverse-engineered protocol
  macro_engine.py    constMacro.dat reader/writer (byte-compatible)
  macro_player.py    playback scheduler
  inject.py          uinput / XTest event injection (Wayland-safe)
  config_store.py    config.ini mirror (Windows-app compatible)
  pages.py / phantom2.py / skin.py / keymap.py   Tk GUI + original skin
  data/              original config.ini, configReset.ini, constMacro.dat
  skins/             original UI bitmaps (extracted from the Windows app)
docs/                PROTOCOL.md, PORT_NOTES.md (decompiled-func → code map)
99-phantom2.rules    udev rule (hidraw + uinput, uaccess — works with systemd
                     logind and elogind)
run.sh               launcher
```

## Honest limitations

1. **Live-device writes not yet hardware-verified.** The protocol was
   recovered from the decompiled binary and the device identity/interface
   layout was confirmed on real hardware (dmesg: `30fa:1440`, hidraw0 =
   mouse, hidraw1 = vendor config interface), but a full config exchange
   hasn't been captured yet. Lower-confidence encodings are flagged in
   `device.py` and [docs/PROTOCOL.md](docs/PROTOCOL.md) §4. `--probe` is
   the safe first step.
2. DPI CPI-value / polling-rate packets are candidates (flagged low
   confidence in the protocol doc).
3. Sound-reactive lighting is not ported (needs audio capture; the Windows
   app used WinMM-era APIs).
4. Macro *recording* from `/dev/input/*` needs `input` group membership;
   editing and playback work everywhere.

## Legal notes

- The original Windows installer, its extracted payload and the full Ghidra
  decompilation are **not** included in this repository — they remain the
  property of Amkette / Wuxi Instant Microelectronics. This repo contains the
  interoperability re-implementation, the original config/macro data files
  the app writes on any user's machine (`phantom2_app/data/`), the extracted
  UI bitmaps needed to render the ported interface (`phantom2_app/skins/`),
  and the analysis docs.
- If you own the mouse, you already have the software; this port exists so
  you can configure it from Linux.

## Credits

- Protocol and internals recovered with **Ghidra** from
  `Gaming Mouse 3.0.exe` (`IST_GMouse`, Wuxi Instant OEM family — same
  vendor stack as Blaze/other "USB GAMING MOUSE" devices).
- Vendor-family protocol research by the open-source mouse community
  (documented in [docs/PROTOCOL.md](docs/PROTOCOL.md)).
