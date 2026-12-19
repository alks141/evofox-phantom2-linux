# INSTALL — EvoFox Phantom 2 Linux port

## Requirements
- Linux with Python 3.8+ and Tk (present on nearly every desktop distro)
- Pillow (`pip3 install pillow`) — **required**: the UI is a pixel replica of
  the original skinned app and composites the skin JPEGs with it
- Optional for macro Record: `pynput` (`pip3 install pynput`). Macro playback
  uses the built-in uinput/XTest backends (no extra package).
- For macro playback: write access to `/dev/uinput` (X11 **and** Wayland), or
  an X11 session for the XTest fallback

## 1. udev permissions (mouse + uinput)
```bash
sudo cp 99-phantom2.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
```
The rule grants your seat's user access to the Phantom 2 HID device (VID 30FA
PID 1440/1E01) and to /dev/uinput. Log out/in once, or replug the mouse.

## 2. Run
```bash
./run.sh                       # normal GUI — auto-probes, demo mode if no mouse
./run.sh --probe               # device check only: handshake 07 20 + diagnostics
./run.sh --any                 # also accept any USB HID mouse (matching override)
./run.sh --device /dev/hidraw1 # use a specific hidraw node
./run.sh --backend uinput      # force macro backend: auto | uinput | xtest
```

The window is the ORIGINAL app's skin (1024×738, same JPEGs and the same
control coordinates as the shipped `skin_*.ini` files): Button assignments,
Macro, Performance and Backlight pages, profile tabs bottom-left,
Import/Export/Reset and Apply/Cancel bottom-right. APPLY downloads the full
onboard-memory image (same byte layout as the Windows app — polling rate,
DPI stages/colors, fire time, LED config, button slots) and the mouse
re-enumerates; a brief disconnect/reconnect after APPLY is expected.

### What APPLY writes (verified against the decompile)
- header (0x01), button-slot table (0x08–0x68), DPI/polling/fire/LED config
  record (0x18), per-stage RGB pages (0x20–0x30), LED features (0x38),
  per-button DPI-stage nibbles (0x98), empty macro directory (0x6E–0x7F),
  zeroed macro mapping table (0xA0–0x2CF), closing session pair.
- **Hardware-macro event streams are not uploaded yet** (the directory is
  written empty); macros still record and play host-side. Button function
  codes map from the ini exactly like the app (1-based `K1..K9` Windows keys
  or the port's 0-based `K0..` keys — both read).
- `config.ini [ConfigN] DPI_SETn` stores the **slider index 0..22**
  (200..12800 DPI table), exactly like the Windows app; DPI numbers written
  by older builds of this port are auto-converted.

## 3. Session notes
- **X11**: everything works; macro playback uses uinput when permitted,
  otherwise XTest.
- **Wayland (native, e.g. GNOME/Wayland, KDE/Wayland, Sway)**: the GUI runs
  as a Wayland client (Tk); macro playback uses **uinput** — kernel-level
  injection the compositor treats like a real device. XTest is intentionally
  never used on native Wayland (it would only reach XWayland windows).
- `XDG_SESSION_TYPE` is auto-detected; override with `--backend uinput` or
  `--backend xtest` (type the value only — `|` in docs just means "or").

## 4. Troubleshooting
- "open FAILED: Permission denied" (probe/GUI as your user): the udev rule did
  not apply. `uaccess` alone is unreliable on Void/eudev+elogind, so the rule
  also sets `MODE:="0666"`. Re-copy the rule, run
  `sudo udevadm control --reload && sudo udevadm trigger`, then **unplug and
  replug the mouse** (trigger alone is not always enough for hidraw nodes).
  Verify with `ls -l /dev/hidraw*` (expect `crw-rw-rw-` on the phantom's
  nodes). If you ever ran `sudo ./run.sh`, fix ownership once:
  `sudo chown -R $(id -un):$(id -gn) phantom2_app/data`
- "no matching hidraw device": the probe prints a dump of every hidraw node
  it saw (HID_ID, usage, phys, ioctl results) — include that output when
  reporting an issue. Check `lsusb` shows `30fa:1440`; if your unit shows
  another PID, run `./run.sh --any` and report the pair. Discovery uses
  three tiers (sysfs class → sysfs bus → raw /dev/hidraw* ioctls).
- **Which interface is used**: the config interface hosts three top-level HID
  collections; the Windows app sends all commands through the one with
  UsagePage 1 + Usage **0xFF01** (and reads reports via a second one, 0xFF00).
  The port picks the node whose report descriptor contains 0xFF01, and
  `./run.sh --probe` tests every matching interface, printing each one's
  state reply.
- "APPLY changes nothing on the mouse": run `./run.sh --trace --probe` and
  the GUI with `--trace`; every feature report is printed as
  `[wire] Set/Get ...`. Compare against docs/PROTOCOL.md and include the
  dump in your report. Note the mouse briefly re-enumerates after a
  successful onboard-memory commit — a quick disconnect/reconnect after
  APPLY is expected.
- Macro Test Play does nothing: you lack uinput permission → recheck step 1,
  or run under X11 once (XTest fallback).
- Font boxes for Chinese macro names: install `fonts-noto-cjk`.
