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

# hidraw ioctls: HIDIOCSFEATURE/HIDIOCGFEATURE = _IOC(dir,'H',nr,len)
def _hid_ioctl(nr: int, size: int) -> int:
    return (3 << 30) | (size << 16) | (0x48 << 8) | nr

def _cs_feature(size: int) -> int:
    return _hid_ioctl(0x06, size)

def _cg_feature(size: int) -> int:
    return _hid_ioctl(0x07, size)

REPORT_ID = 0x07
REPORT_LEN = 8


class Phantom2Device:
    def __init__(self, path: str, vid: int, pid: int):
        self.path = path
        self.vid, self.pid = vid, pid
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    # ---- enumeration ------------------------------------------------------
    @classmethod
    def find(cls, any_mouse: bool = False):
        """Return the config-interface hidraw device (or None).

        The mouse exposes two hidraw nodes (see dmesg on real hardware):
          hidraw0  HID_NAME "INSTANT USB GAMING MOUSE"           (input iface 0)
          hidraw1  HID_NAME "INSTANT USB GAMING MOUSE Keyboard"  (vendor iface 1)
        Feature reports (report ID 0x07) belong to the vendor interface, so we
        prefer the node whose name marks it as the non-input interface and fall
        back to any matching node with a warning.
        """
        candidates = []
        for devdir in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
            uev, name = os.path.join(devdir, "device/uevent"), ""
            info = {}
            try:
                for line in open(uev):
                    if "=" in line:
                        k, v = line.strip().split("=", 1)
                        info[k] = v
                name = open(os.path.join(devdir, "device/name")).read().strip()
            except OSError:
                continue
            parts = info.get("HID_ID", "").split(":")     # 0003:000030FA:00001440
            if len(parts) != 3:
                continue
            try:
                vid, pid = int(parts[1], 16), int(parts[2], 16)
            except ValueError:
                continue
            if any_mouse or (vid == VID and pid in PIDS):
                # /sys/class/hidraw/hidrawN -> /dev/hidrawN
                dev_node = "/dev/" + os.path.basename(devdir)
                candidates.append((dev_node, vid, pid, name))
        if not candidates:
            return None
        # prefer the vendor/config interface (name not ending in plain "Mouse")
        config = [c for c in candidates
                  if "keyboard" in c[3].lower() or "vendor" in c[3].lower()]
        pick = config[0] if config else candidates[0]
        if not config:
            print("[device] WARNING: only the mouse input interface found; "
                  "feature reports may fail — expect the 'Keyboard' interface")
        return cls(*pick[:3])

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
    dev = Phantom2Device.find(any_mouse="--any" in __import__("sys").argv)
    if dev is None:
        print("no matching hidraw device (VID %04X, PIDs %s)" % (VID, [hex(p) for p in PIDS]))
        print("plug in the mouse, install 99-phantom2.rules, or retry with --any")
    else:
        print(f"found {dev.path} VID:PID={dev.vid:04x}:{dev.pid:04x}")
        dev.handshake()
        print("handshake 07 20 sent OK")
        dev.close()
