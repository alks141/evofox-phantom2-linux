#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
device.py — Linux hidraw device layer + protocol (ported from the decompiled
Windows app "Gaming Mouse 3.0.exe" / IST_GMouse, OEM Wuxi Instant Microelectronics).

Transport (reverse-engineered, see docs/PROTOCOL.md for evidence):
  * 8-byte HID feature reports, report ID 0x07 (global buffer DAT_00659488,
    HidD_SetFeature/HidD_GetFeature only — no WriteFile). On Linux: hidraw
    ioctl HIDIOCSFEATURE/HIDIOCGFEATURE with byte0 = 0x07.
  * [0x07][cmd][6 payload bytes]. Command table (from decompiled senders):
      07 20 ..  handshake / enter-config           (FUN_00418890)
      07 10 <f> button function code, 1..41        (FUN_00448520, FUN_00430060)
      07 11 <m> macro mode: 0=soft, 2=hardware     (FUN_0044b880)
      07 13 ..  LED effect frame                    (FUN_00448380, FUN_00474860)
      07 14 ..  per-DPI-stage RGB colour            (FUN_00448180, FUN_00474590)
      07 17 hi lo 16-bit repeat/fire time          (FUN_004484a0)
      07 18 <op> .. paged onboard memory R/W       (FUN_004392a0/FUN_00428740)
                 op 03=write page 05=read 0A=commit 10=session start 00=end
  * Device→host input reports: report ID 0x06, b1: 1/2=DPI+/DPI- button,
    3=profile switch, payload b2: (idx>>2)&3 (read thread FUN_0042d4b0).

VID/PID — confirmed two ways: read from the app's .data acceptance globals
(DAT_00653008/0c/10: VID 0x30FA, PID 0x1440) AND confirmed by hardware dmesg
(30fa:1440 "INSTANT USB GAMING MOUSE", manufacturer "INSTANT"). The mouse
enumerates TWO HID interfaces: input0 = mouse (hidraw0), input1 = vendor
"Keyboard" interface (hidraw1) — the CONFIG interface carrying the 0x07
feature reports is the second one; find() prefers it automatically.
"""
from __future__ import annotations

import glob
import os
import struct

VID = 0x30FA
PIDS = (0x1440, 0x1E01)

# hidraw ioctls (linux/hidraw.h): _IOC(dir,'H',nr,size), dir: 1=W 2=R 3=W|R.
# Kernel header: HIDIOCSFEATURE and HIDIOCGFEATURE are BOTH
# _IOC(_IOC_WRITE|_IOC_READ, 'H', 0x06/0x07, len) — verified against
# /usr/include/linux/hidraw.h (do not "fix" GFEATURE to plain _IOR).
def _hid_ioctl(nr: int, size: int, direction: int = 3) -> int:
    return (direction << 30) | (size << 16) | (0x48 << 8) | nr

def _cs_feature(size: int) -> int:
    return _hid_ioctl(0x06, size)

def _cg_feature(size: int) -> int:
    return _hid_ioctl(0x07, size)

# HIDIOCGRAWINFO = _IOR('H', 0x03, struct hidraw_devinfo{__u32 bustype,
# __s16 vendor, __s16 product}) — used by the /dev/hidraw* discovery fallback.
_HIDIOCGRAWINFO = _hid_ioctl(0x03, 8, direction=2)

REPORT_ID = 0x07
REPORT_LEN = 8


class Phantom2Device:
    def __init__(self, path: str, vid: int, pid: int):
        self.path = path
        self.vid, self.pid = vid, pid
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    # ---- enumeration ------------------------------------------------------
    @classmethod
    def _scan_sysfs_class(cls, sysfs: str, diag: list, dev_root: str = "/dev"):
        """Tier 1: /sys/class/hidraw/hidraw*/device/{uevent,name}."""
        out = []
        for devdir in sorted(glob.glob(os.path.join(sysfs, "class/hidraw/hidraw*"))):
            hid_id, name, err = "", "", []
            try:
                for line in open(os.path.join(devdir, "device/uevent")):
                    if line.startswith("HID_ID="):
                        hid_id = line.strip().split("=", 1)[1]
            except OSError as e:
                err.append(f"uevent: {e.strerror or e}")
            try:
                name = open(os.path.join(devdir, "device/name")).read().strip()
            except OSError as e:
                err.append(f"name: {e.strerror or e}")
            parts = hid_id.split(":")
            vid = pid = None
            if len(parts) == 3:
                try:
                    vid, pid = int(parts[1], 16), int(parts[2], 16)
                except ValueError:
                    pass
            out.append({"node": os.path.join(dev_root, os.path.basename(devdir)),
                        "vid": vid, "pid": pid, "name": name,
                        "tier": "sysfs-class", "err": err})
            diag.append(f"{os.path.basename(devdir)}  HID_ID={hid_id or '?'}  "
                        f"name={name!r}" + (f"  ({'; '.join(err)})" if err else ""))
        return out

    @classmethod
    def _scan_sysfs_bus(cls, sysfs: str, diag: list, dev_root: str = "/dev"):
        """Tier 2: /sys/bus/hid/devices/*/{uevent,name} + hidraw child."""
        out = []
        for devdir in sorted(glob.glob(os.path.join(sysfs, "bus/hid/devices/*"))):
            try:
                hid_id = next((l.strip().split("=", 1)[1]
                               for l in open(os.path.join(devdir, "uevent"))
                               if l.startswith("HID_ID=")), "")
            except OSError:
                continue
            parts = hid_id.split(":")
            if len(parts) != 3:
                continue
            try:
                vid, pid = int(parts[1], 16), int(parts[2], 16)
            except ValueError:
                continue
            try:
                name = open(os.path.join(devdir, "name")).read().strip()
            except OSError:
                name = ""
            for hr in sorted(glob.glob(os.path.join(devdir, "hidraw/hidraw*"))):
                out.append({"node": os.path.join(dev_root, os.path.basename(hr)),
                            "vid": vid, "pid": pid, "name": name,
                            "tier": "sysfs-bus", "err": []})
                diag.append(f"{os.path.basename(hr)}  HID_ID={hid_id}  "
                            f"name={name!r}  (via bus/hid)")
        return out

    @classmethod
    def _scan_dev_ioctl(cls, dev_root: str, diag: list):
        """Tier 3: /dev/hidraw* + HIDIOCGRAWINFO — needs no sysfs at all."""
        import fcntl
        out = []
        for node in sorted(glob.glob(os.path.join(dev_root, "hidraw*")), key=len):
            try:
                fd = os.open(node, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as e:
                diag.append(f"{os.path.basename(node)}  open: {e.strerror or e}")
                continue
            try:
                raw = fcntl.ioctl(fd, _HIDIOCGRAWINFO, b"\x00" * 8)
                bustype, vid, pid = struct.unpack("<Ihh", raw)
                diag.append(f"{os.path.basename(node)}  ioctl: bustype={bustype} "
                            f"vid={vid & 0xFFFF:04x} pid={pid & 0xFFFF:04x}")
                if bustype == 3:                       # BUS_USB
                    out.append({"node": node, "vid": vid & 0xFFFF,
                                "pid": pid & 0xFFFF, "name": "",
                                "tier": "dev-ioctl", "err": []})
            except OSError as e:
                diag.append(f"{os.path.basename(node)}  ioctl: {e.strerror or e}")
            finally:
                os.close(fd)
        return out

    @classmethod
    def find(cls, any_mouse: bool = False, sysfs_root: str = "/sys",
             dev_root: str = "/dev"):
        """Locate and open the config-interface hidraw device (or None).

        Three independent discovery tiers, so one broken assumption (sysfs
        layout quirk, missing uevent attrs — as hit on Void 6.18) cannot hide
        the mouse:
          1. /sys/class/hidraw/hidraw*/device/{uevent,name}
          2. /sys/bus/hid/devices/*/hidraw/hidrawN
          3. /dev/hidraw* + HIDIOCGRAWINFO ioctl (works without sysfs)
        The mouse exposes two interfaces (hidraw0 = input, hidraw1 = vendor
        "Keyboard" config interface); the config one is preferred by name.
        On a miss, a diagnostic dump of every node seen is printed — include
        it in bug reports.
        """
        diag: list[str] = []
        seen = cls._scan_sysfs_class(sysfs_root, diag, dev_root)
        candidates = [c for c in seen if c["vid"] is not None and
                      (any_mouse or (c["vid"] == VID and c["pid"] in PIDS))]
        if not candidates:
            seen += cls._scan_sysfs_bus(sysfs_root, diag, dev_root)
            candidates = [c for c in seen if c["tier"] == "sysfs-bus" and
                          (any_mouse or (c["vid"] == VID and c["pid"] in PIDS))]
        if not candidates:
            seen += cls._scan_dev_ioctl(dev_root, diag)
            candidates = [c for c in seen if c["tier"] == "dev-ioctl" and
                          (any_mouse or (c["vid"] == VID and c["pid"] in PIDS))]
        if not candidates:
            print(f"[device] no matching hidraw device (VID {VID:04X}, "
                  f"PIDs {[hex(p) for p in PIDS]})")
            print("[device] hidraw nodes seen:")
            if diag:
                print("\n".join("[device]   " + l for l in diag))
            else:
                print("[device]   (none — /sys/class/hidraw and /dev/hidraw* "
                      "are both empty)")
            print("[device] hints: `lsusb` should show 30fa:1440; check "
                  "`ls -l /dev/hidraw*`; install 99-phantom2.rules and replug")
            return None
        config = [c for c in candidates
                  if "keyboard" in c["name"].lower()
                  or "vendor" in c["name"].lower()]
        order = config + [c for c in candidates if c not in config]
        if not config:
            print("[device] WARNING: vendor/config interface not identified by "
                  f"name; trying {order[0]['node']} first")
        for c in order:
            try:
                return cls(c["node"], c["vid"], c["pid"])
            except OSError as e:
                print(f"[device] {c['node']} ({c['vid']:04x}:{c['pid']:04x}) "
                      f"found but cannot open: {e.strerror or e}")
        print("[device] matching device(s) seen but none openable — install "
              "99-phantom2.rules, replug (or `udevadm trigger`), or retry "
              "with sudo")
        return None

    # ---- feature reports ----------------------------------------------------
    def send(self, cmd: int, payload: bytes = b"") -> None:
        """Send feature report [07][cmd][payload...8 bytes total]."""
        buf = bytes([REPORT_ID, cmd & 0xFF]) + bytes(payload[:6]).ljust(6, b"\x00")
        fcntl_ioctl = _cs_feature(REPORT_LEN)
        try:
            import fcntl
            fcntl.ioctl(self.fd, fcntl_ioctl, buf)
        except OSError as exc:
            raise IOError(f"SetFeature {buf.hex(' ')} failed: {exc}")

    def recv(self, cmd: int) -> bytes:
        """Read back a feature report (report id 0x07 + cmd echoed in b1)."""
        import fcntl
        buf = bytearray(bytes([REPORT_ID, cmd & 0xFF]) + b"\x00" * 6)
        try:
            fcntl.ioctl(self.fd, _cg_feature(REPORT_LEN), buf, mutate=True)
        except OSError as exc:
            raise IOError(f"GetFeature failed: {exc}")
        return bytes(buf)

    def handshake(self) -> None:
        """FUN_00418890: 07 20 00 00 00 00 on device open."""
        self.send(0x20)

    # ---- settings (ported setters) ---------------------------------------
    def set_button_function(self, index: int, code: int) -> None:
        """07 10 <code> — button function 1..41 (FUN_00448520 via FUN_00430060)."""
        if not 1 <= code <= 41:
            raise ValueError("function code must be 1..41")
        self.send(0x10, bytes([code]))

    def set_macro_mode(self, mode: int) -> None:
        """07 11 <mode> — 0=soft (app plays), 2=hardware (onboard). FUN_0044b880."""
        self.send(0x11, bytes([mode]))

    def set_fire_time(self, ms: int) -> None:
        """07 17 hi lo — 16-bit fire/double-click time. FUN_004484a0."""
        self.send(0x17, bytes([(ms >> 8) & 0xFF, ms & 0xFF]))

    def set_led_effect(self, mode: int, cyc7_mask: int, direction: int = 0,
                       bright: int = 11, cyc_time: int = 3) -> None:
        """07 13 ... — LED effect frame (FUN_00448380 / FUN_00474860).

        b2 = (flag<<7) | 7-col enable mask (bit i = LED_USERi)
        b3 = (mode<<7) | (direction<<4) | sub-flags
        b5 = brightness (default 0x0b), b6/b7 = cycle time.
        Confidence: MED-HIGH (structure verified, bit layout inferred).
        """
        b2 = (0x01 << 7) | (cyc7_mask & 0x7F)
        b3 = ((mode & 0x01) << 7) | ((direction & 0x07) << 4)
        self.send(0x13, bytes([b2, b3, 0, bright & 0x0F,
                               cyc_time & 0xFF, cyc_time & 0xFF]))

    def set_dpi_color(self, stage: int, r: int, g: int, b: int) -> None:
        """07 14 (stage<<5)|r|(g<<4)... — 4-bit per-stage RGB (FUN_00448180)."""
        packed = ((stage & 0x03) << 5) | (r & 0x0F) | ((g & 0x0F) << 1) | ((b & 0x0F) << 4)
        self.send(0x14, bytes([packed]))

    def set_page(self, slot: int, page: bytes, commit: bool = True) -> None:
        """Onboard memory write: session 07 18 10, page write 07 18 03,
        commit 07 18 0A, end 07 18 00 (FUN_00428740)."""
        self.send(0x18, bytes([0x10]))                    # session start
        for i in range(0, len(page), 4):
            chunk = page[i:i + 4]
            hi = (i >> 8) & 0xFF
            lo = i & 0xFF
            self.send(0x18, bytes([0x03, slot & 0xFF, hi, lo]) + chunk.ljust(4, b"\x00"))
        if commit:
            self.send(0x18, bytes([0x0A]))                # commit
        self.send(0x18, bytes([0x00]))                    # end

    def read_page(self, slot: int) -> bytes:
        """Onboard memory read (FUN_00428670): 07 18 05 <slot> .., reply via GetFeature."""
        out = bytearray()
        for page_hi in range(2):
            self.send(0x18, bytes([0x05, slot & 0xFF, page_hi]))
            out += self.recv(0x18)[2:]
        return bytes(out)

    # ---- push full config (mirrors APPLY → FUN_00430a10 device sync) ------
    def push_config(self, cfg) -> None:
        """Port of the APPLY device-sync: handshake, then per-profile buttons,
        LED frames, fire time; finally config mirror stays in the INI (the
        GUI saves it). Order follows FUN_0042d4b0/FUN_00430a10 evidence."""
        self.handshake()
        for p in range(cfg.profile_count):
            for key, code in cfg.button_functions(p).items():
                try:
                    idx = int(key[1:])            # K0..K10
                except ValueError:
                    continue
                if code:
                    self.set_button_function(idx, code)
            led = cfg.led_state(p)
            for stage, d in enumerate(cfg.dpi_table(p)):
                self.set_dpi_color(stage, *d["rgb"])
            self.set_led_effect(led["type"], led["cyc_7col_en"],
                                bright=led["bright"], cyc_time=led["cycle_time"])
            self.set_fire_time(cfg.get_int(f"Config{p}", "FIRE_TIME", 50))
        self.set_macro_mode(cfg.get_int(f"Config{cfg.current_profile}",
                                        "SOFT_HARD_MAC", 0))

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


if __name__ == "__main__":
    import sys
    argv = sys.argv[1:]
    dev_path = None
    if "--device" in argv:
        i = argv.index("--device")
        if i + 1 >= len(argv):
            print("usage: device.py [--any] [--device /dev/hidrawN]")
            raise SystemExit(2)
        dev_path = argv[i + 1]
    if dev_path:
        dev = Phantom2Device(dev_path, VID, 0)
        print(f"opened {dev.path} directly")
    else:
        dev = Phantom2Device.find(any_mouse="--any" in argv)
    if dev is None:
        raise SystemExit(1)
    print(f"found {dev.path} VID:PID={dev.vid:04x}:{dev.pid:04x}")
    dev.handshake()
    print("handshake 07 20 sent OK")
    dev.close()
