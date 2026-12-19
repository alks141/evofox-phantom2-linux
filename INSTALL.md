# INSTALL — EvoFox Phantom 2 Linux port

## Requirements
- Linux with Python 3.8+ and Tk (present on nearly every desktop distro)
- Pillow (`pip3 install pillow`) — skin mask compositing (optional but recommended)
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
- "no matching hidraw device": the probe prints a diagnostic dump of every
  hidraw node it saw (HID_ID, interface name, ioctl results) — include that
  output when reporting an issue. Check `lsusb` shows `30fa:1440` and
  `ls -l /dev/hidraw*`; if your unit shows another PID, run `./run.sh --any`
  and report the pair. Discovery uses three tiers (sysfs class → sysfs bus →
  raw /dev/hidraw* ioctls), so one broken sysfs assumption can't hide it.
- Macro Test Play does nothing: you lack uinput permission → recheck step 1,
  or run under X11 once (XTest fallback).
- Font boxes for Chinese macro names: install `fonts-noto-cjk`.
