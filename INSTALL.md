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
./run.sh              # normal GUI
./run.sh --probe      # device check only: sends handshake 07 20, prints reply
./run.sh --any        # also accept any USB HID mouse (device matching override)
```

## 3. Session notes
- **X11**: everything works; macro playback uses uinput when permitted,
  otherwise XTest.
- **Wayland (native, e.g. GNOME/Wayland, KDE/Wayland, Sway)**: the GUI runs
  as a Wayland client (Tk); macro playback uses **uinput** — kernel-level
  injection the compositor treats like a real device. XTest is intentionally
  never used on native Wayland (it would only reach XWayland windows).
- `XDG_SESSION_TYPE` is auto-detected; override with `--backend uinput|xtest`.

## 4. Troubleshooting
- "No matching hidraw device": check `lsusb` for `30fa:1440`; if your Phantom 2
  revision shows another PID, run `./run.sh --any` and file the pair you see.
- Macro Test Play does nothing: you lack uinput permission → recheck step 1,
  or run under X11 once (XTest fallback).
- Font boxes for Chinese macro names: install `fonts-noto-cjk`.
