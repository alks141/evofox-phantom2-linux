#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
device.py — Linux hidraw device layer + protocol, byte-exact port of the
decompiled Windows app "Gaming Mouse 3.0.exe" (IST_GMouse, OEM Wuxi Instant
Microelectronics). Evidence: Ghidra decompilation (FUN_ addresses in
comments), see docs/PROTOCOL.md.

Wire format: 8-byte HID feature reports on the VENDOR interface only:
    [0x07][cmd][p0..p5]
The Windows app opens TWO handles on TWO vendor collections of the config
interface (decompiled enumeration, callers of FUN_00429670/HidP_GetCaps):
    UsagePage 1 + Usage 0xFF00 -> GENERIC_READ  handle (interrupt-IN reports)
    UsagePage 1 + Usage 0xFF01 -> GENERIC_WRITE handle (ALL 07 XX commands)
On Linux one USB interface = one hidraw node hosting all its top-level
collections, so the config node is the one whose report descriptor contains
0xFF01 (usually 0xFF00 too). Same test implemented on
/sys/.../report_descriptor.

Commands (all verified against the decompiled senders):
  07 20 00 ..       handshake / enter-config — FUN_00418890 first runs the
                    07 18 memory-session pair (FUN_004287f0): 0x10 unlock,
                    5 ms, 0x00 end — THEN 07 20.
  07 10 <btn> <fn>  button function — FUN_00448520: B2 = hardware button
                    code (table DAT_00659c74), fn==0x12 or fn>0x28 → B3=0.
  07 10 01 <v>      active DPI stage / polling setter — FUN_0044af00 (LOW).
  07 11 <m>         macro mode: B2 = 0 soft, 2 hardware — FUN_0044b880.
  07 13 B2..B7      LED effect frame — FUN_00448380 (bit layout below).
  07 14 B2 B3       per-DPI-stage 4-bit RGB — FUN_00448180:
                    B2 = (stage<<5) | C1, B3 = (C2<<4) | C3.
  07 15 d0..d5      6-byte LED palette frame — FUN_004268c0.
  07 16 <m>         side-button bitmap in B3 (FUN_004268c0 sends B3=|7).
  07 17 hi lo       16-bit fire/repeat time — FUN_004484a0.
  07 18 <op> ..     paged onboard memory — FUN_004392a0 bitfield:
                    B2 = p6 | p5<<1 | p3<<2 | p4<<3 | p2<<4 | p1<<5, i.e.
                    0x10 session start, 0x03 write byte (write+start),
                    0x05 read byte (read+start), 0x09 commit (commit+start),
                    0x00 end. B3=index, B4=offset&0xff, B5=(offset>>8)&3,
                    B6=data byte, B7=count-1. One byte per call; read reply
                    data arrives at B1 of the GetFeature reply (FUN_00428670).
  5A/A5 record      per-profile onboard download record (FUN_00430a10):
                    [hdr][slot*32 + verflag][0xA5][PID lo][PID hi]
                    [VID lo][VID hi][0x10 | LED bits]; gen (PID) selects
                    hdr: PID 0x1440 → gen 1 (0xA5/0x5A by VER_SEL flag),
                    PID 0x1E01 → gen 0 (0x5A fixed).

Device→host interrupt-IN reports: ID 0x06 (read thread FUN_0042d4b0);
after a profile switch the app GetFeatures and decodes the new slot from
(reply B6 >> 2) & 3.

CAUTION: config commit causes the mouse to re-enumerate (5 s USB
disconnect/reconnect observed on hardware) — reopen after pushes.
"""
from __future__ import annotations

import glob
import os
import struct
import time

VID = 0x30FA
PIDS = (0x1440, 0x1E01)
GEN = {0x1440: 1, 0x1E01: 0}        # DAT_00653024: 1 = PID1, 0 = PID2

REPORT_ID = 0x07
REPORT_LEN = 8

TRACE = False                        # --trace flips this; prints wire dump


def _trace(msg: str) -> None:
    if TRACE:
        print("[wire] " + msg)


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


def _hid_top_usages(data: bytes) -> list:
    """Walk a HID report descriptor and return the (usage_page, usage) of
    every TOP-LEVEL collection, in order.

    The Windows app opens TWO handles on TWO vendor collections (enumeration
    decompile ~line 24003, callers of FUN_00429670/HidP_GetCaps):
        UsagePage 1 + Usage 0xFF00 -> GENERIC_READ handle  (DAT_006597d4,
        interrupt-IN 0x06 reports via ReadFile)
        UsagePage 1 + Usage 0xFF01 -> GENERIC_WRITE handle (DAT_006597d0,
        ALL 07 XX feature reports via HidD_SetFeature/GetFeature)
    On Linux one USB interface = one hidraw node hosting all its top-level
    collections (e.g. keyboard + 0xFF00 + 0xFF01), so the config node is the
    one whose descriptor contains 0xFF01. Parsing must therefore keep going
    past the first Collection and track nesting depth.
    """
    out = []
    page = usage = None
    depth = 0
    i = 0
    while i < len(data):
        b = data[i]
        if b == 0xFE:                                  # long item
            if i + 2 > len(data):
                break
            i += 3 + (data[i + 1] | (data[i + 2] << 8))
            continue
        size = (b & 0x03) or (4 if b & 0x03 == 3 else 0)
        tag = b & 0xFC
        if tag == 0xA0:                                # main: Collection
            if depth == 0:
                out.append((page, usage))
            depth += 1
        elif b == 0xC0:                                # main: End Collection
            depth = max(0, depth - 1)
            if depth == 0:
                usage = None                           # local items reset
        elif depth == 0 and tag == 0x04:               # global: Usage Page
            page = int.from_bytes(data[i + 1:i + 1 + size], "little")
        elif depth == 0 and tag == 0x08:               # local: Usage
            usage = int.from_bytes(data[i + 1:i + 1 + size], "little")
        i += 1 + size
    return out


def _hid_top_usage(data: bytes):
    """First top-level collection as (usage_page, usage) — compat wrapper."""
    tlcs = _hid_top_usages(data)
    return tlcs[0] if tlcs else (None, None)


class Phantom2Device:
    def __init__(self, path: str, vid: int, pid: int):
        self.path = path
        self.vid, self.pid = vid, pid
        self.gen = GEN.get(pid, 1)                     # DAT_00653024
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    # ---- enumeration ------------------------------------------------------
    @classmethod
    def _scan_sysfs_class(cls, sysfs: str, diag: list, dev_root: str = "/dev"):
        """Tier 1: /sys/class/hidraw/hidraw*/device/{uevent,name,report_descriptor}."""
        out = []
        for devdir in sorted(glob.glob(os.path.join(sysfs, "class/hidraw/hidraw*"))):
            hid_id, phys, name, err = "", "", "", []
            try:
                for line in open(os.path.join(devdir, "device/uevent")):
                    if line.startswith("HID_ID="):
                        hid_id = line.strip().split("=", 1)[1]
                    elif line.startswith("HID_PHYS="):
                        phys = line.strip().split("=", 1)[1]
            except OSError as e:
                err.append(f"uevent: {e.strerror or e}")
            try:
                name = open(os.path.join(devdir, "device/name")).read().strip()
            except OSError as e:
                err.append(f"name: {e.strerror or e}")   # absent on Void 6.18
            tlcs = []
            try:
                desc = open(os.path.join(devdir, "device/report_descriptor"),
                            "rb").read()
                tlcs = _hid_top_usages(desc)
            except OSError as e:
                err.append(f"report_descriptor: {e.strerror or e}")
            parts = hid_id.split(":")
            vid = pid = None
            if len(parts) == 3:
                try:
                    vid, pid = int(parts[1], 16), int(parts[2], 16)
                except ValueError:
                    pass
            # Windows acceptance: two vendor collections on page 1 — 0xFF01
            # is the WRITE (config command) collection, 0xFF00 the READ one.
            cfg_wr = (0x01, 0xFF01) in tlcs
            cfg_rd = (0x01, 0xFF00) in tlcs
            out.append({"node": os.path.join(dev_root, os.path.basename(devdir)),
                        "vid": vid, "pid": pid, "name": name, "phys": phys,
                        "vendor": cfg_wr, "vendor_read": cfg_rd, "tlcs": tlcs,
                        "tier": "sysfs-class", "err": err})
            tlc_txt = " ".join(
                f"{p if p is None else hex(p)}/{u if u is None else hex(u)}"
                for p, u in tlcs) or "?"
            diag.append(f"{os.path.basename(devdir)}  HID_ID={hid_id or '?'}  "
                        f"tlcs=[{tlc_txt}]  phys={phys or '?'}  name={name!r}"
                        + ("  <config 0xFF01>" if cfg_wr else "")
                        + ("  <read 0xFF00>" if cfg_rd else "")
                        + (f"  ({'; '.join(err)})" if err else ""))
        return out

    @classmethod
    def _scan_sysfs_bus(cls, sysfs: str, diag: list, dev_root: str = "/dev"):
        """Tier 2: /sys/bus/hid/devices/*/{uevent,name} + hidraw child."""
        out = []
        for devdir in sorted(glob.glob(os.path.join(sysfs, "bus/hid/devices/*"))):
            try:
                hid_id, phys = "", ""
                for line in open(os.path.join(devdir, "uevent")):
                    if line.startswith("HID_ID="):
                        hid_id = line.strip().split("=", 1)[1]
                    elif line.startswith("HID_PHYS="):
                        phys = line.strip().split("=", 1)[1]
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
                            "vid": vid, "pid": pid, "name": name, "phys": phys,
                            "vendor": False, "vendor_read": False, "tlcs": [],
                            "tier": "sysfs-bus", "err": []})
                diag.append(f"{os.path.basename(hr)}  HID_ID={hid_id}  "
                            f"phys={phys or '?'}  name={name!r}  (via bus/hid)")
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
                                "pid": pid & 0xFFFF, "name": "", "phys": "",
                                "vendor": False, "vendor_read": False,
                                "tlcs": [], "tier": "dev-ioctl", "err": []})
            except OSError as e:
                diag.append(f"{os.path.basename(node)}  ioctl: {e.strerror or e}")
            finally:
                os.close(fd)
        return out

    @classmethod
    def enumerate(cls, any_mouse: bool = False, sysfs_root: str = "/sys",
                  dev_root: str = "/dev"):
        """Return matching candidate nodes, best (config interface) first.

        Ranking mirrors the Windows acceptance logic: the vendor-usage
        interface (report descriptor UsagePage 1 / Usage 0xFF00) wins, then
        HID_PHYS /input1 (the second USB interface), then name keywords,
        then discovery-tier order.
        """
        diag: list[str] = []
        seen = cls._scan_sysfs_class(sysfs_root, diag, dev_root)
        found = [c for c in seen if c["vid"] is not None and
                 (any_mouse or (c["vid"] == VID and c["pid"] in PIDS))]
        if not found:
            seen += cls._scan_sysfs_bus(sysfs_root, diag, dev_root)
            found += [c for c in seen if c["tier"] == "sysfs-bus" and
                      (any_mouse or (c["vid"] == VID and c["pid"] in PIDS))]
        if not found:
            seen += cls._scan_dev_ioctl(dev_root, diag)
            found += [c for c in seen if c["tier"] == "dev-ioctl" and
                      (any_mouse or (c["vid"] == VID and c["pid"] in PIDS))]
        if not found:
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
            return []
        tier_order = {"sysfs-class": 0, "sysfs-bus": 1, "dev-ioctl": 2}
        for c in found:
            name_key = "keyboard" in c["name"].lower() or \
                "vendor" in c["name"].lower()
            phys_key = c["phys"].endswith("/input1") or \
                c["phys"].endswith("/input1:1")
            c["rank"] = (0 if c["vendor"] else 1,        # has 0xFF01 (config write)
                         0 if c.get("vendor_read") else 1,  # has 0xFF00 (read)
                         0 if phys_key else 1,
                         0 if name_key else 1,
                         tier_order[c["tier"]], c["node"])
        found.sort(key=lambda c: c["rank"])
        return found

    @classmethod
    def find(cls, any_mouse: bool = False, sysfs_root: str = "/sys",
             dev_root: str = "/dev"):
        """Open the best-ranked matching device (or None, with diagnostics)."""
        candidates = cls.enumerate(any_mouse, sysfs_root, dev_root)
        if not candidates:
            return None
        best = candidates[0]
        if not best["vendor"] and len(candidates) > 1:
            for c in candidates:
                tlcs = c.get("tlcs") or []
                tlc_txt = " ".join(
                    f"{p if p is None else hex(p)}/{u if u is None else hex(u)}"
                    for p, u in tlcs) or ("descriptor unreadable"
                                          if c.get("err") else "no descriptor")
                print(f"[device] {c['node']}: tlcs=[{tlc_txt}] "
                      f"phys={c['phys'] or '?'}"
                      + (f" ({'; '.join(c['err'])})" if c.get("err") else ""))
            print("[device] WARNING: config collection (0xFF01) not "
                  f"identified; trying {best['node']} first — check "
                  "./run.sh --probe output")
        for c in candidates:
            try:
                return cls(c["node"], c["vid"], c["pid"])
            except OSError as e:
                print(f"[device] {c['node']} ({c['vid']:04x}:{c['pid']:04x}) "
                      f"found but cannot open: {e.strerror or e}")
        print("[device] matching device(s) seen but none openable — install "
              "99-phantom2.rules, replug (or `udevadm trigger`), or retry "
              "with sudo")
        return None

    # ---- low-level transport -----------------------------------------------
    def _packet(self, cmd: int, payload: bytes = b"") -> bytes:
        return bytes([REPORT_ID, cmd & 0xFF]) + \
            bytes(payload[:6]).ljust(6, b"\x00")

    def send(self, cmd: int, payload: bytes = b"") -> None:
        """SetFeature [07][cmd][payload..] (FUN_004392a0 & friends)."""
        import fcntl
        buf = self._packet(cmd, payload)
        _trace(f"Set {buf.hex(' ')}")
        try:
            fcntl.ioctl(self.fd, _cs_feature(REPORT_LEN), buf)
        except OSError as exc:
            raise IOError(f"SetFeature {buf.hex(' ')} failed: {exc}")

    def recv(self) -> bytes:
        """GetFeature report 07 — reply payload starts at byte 1 (B1).
        NOTE: fcntl.ioctl takes POSITIONAL-ONLY args (mutate_flag is the 4th
        positional) — a mutate=True keyword raises TypeError on real devices."""
        import fcntl
        buf = bytearray(REPORT_LEN)
        buf[0] = REPORT_ID
        try:
            fcntl.ioctl(self.fd, _cg_feature(REPORT_LEN), buf)  # mutate default
        except OSError as exc:
            raise IOError(f"GetFeature failed: {exc}")
        _trace(f"Get {bytes(buf).hex(' ')}")
        return bytes(buf)

    # ---- session / handshake (FUN_00418890 + FUN_004287f0) -----------------
    def handshake(self) -> None:
        """07 18 session unlock pair, then 07 20 (exact decompile order)."""
        self.send(0x18, bytes(6))                      # B2=0x10: session start
        time.sleep(0.005)
        self.send(0x00, bytes(6))                      # session end
        time.sleep(0.01)
        self.send(0x20)                                # FUN_00418890: B2=B3=0

    def prime(self) -> None:
        """FUN_004268c0: release side buttons (07 16), blank LED frame (07 15)."""
        time.sleep(0.01)
        self.send(0x16, bytes([0x00, 0x07]))           # B3 = mask|7 (B2 stale=0)
        time.sleep(0.01)
        self.send(0x15, bytes(6))                      # 6-byte zero palette

    def state_read(self) -> bytes:
        """FUN_00430a10 entry: prime B1 then GetFeature; reply B6 bit1 = LED
        mode flag, (B6 >> 2) & 3 = current profile slot (FUN_0042d4b0)."""
        self.send(0x20)                                # B1 primed like the app
        return self.recv()

    # ---- 07 18 paged onboard memory (FUN_004392a0 / FUN_00428740 / _28670) --
    def memory_write(self, index: int, data: bytes, offset: int = 0) -> None:
        """Write loop: one 07 18 03 call per byte (B7 = count-1 constant),
        then 07 18 09 commit, then 07 18 00 end. Session unlock (0x10) is
        part of handshake(), mirroring the decompiled flow."""
        count = len(data)
        for i, byte in enumerate(data):
            off = offset + i
            self.send(0x03, bytes([index & 0xFF, off & 0xFF,
                                   (off >> 8) & 0x03, byte & 0xFF, count - 1]))
        time.sleep(0.004)
        self.send(0x09, bytes([index & 0xFF, 0, 0, 0, count - 1]))   # commit
        time.sleep(0.002)
        self.send(0x00, bytes(6))                                    # end

    def memory_read(self, index: int, count: int, offset: int = 0) -> bytes:
        """Read loop: 07 18 05 per byte, reply data at B1 (FUN_00428670)."""
        out = bytearray()
        for i in range(count):
            off = offset + i
            self.send(0x05, bytes([index & 0xFF, off & 0xFF,
                                   (off >> 8) & 0x03, 0, count - 1]))
            time.sleep(0.002)
            out.append(self.recv()[1])
        time.sleep(0.002)
        self.send(0x00, bytes(6))
        return bytes(out)

    def download_record(self, profile: int, ver_flag: int = 0, led_bits: int = 0):
        """FUN_00430a10 per-profile 8-byte record (gen-dependent 0x5A/0xA5)."""
        hdr = (0x5A if self.gen == 0 else 0xA5)        # gen1 hdr by VER_SEL flag
        b7 = 0x10 + ((led_bits & 1) << 5) + (((led_bits >> 1) & 1) << 6) + \
            (((led_bits >> 2) & 1) << 7)
        return bytes([
            hdr,
            ((profile & 3) << 5) | (ver_flag & 0x1F),
            0xA5,
            self.pid & 0xFF, (self.pid >> 8) & 0xFF,
            self.vid & 0xFF, (self.vid >> 8) & 0xFF,
            b7,
        ])

    # ---- live setters (decompiled senders) ---------------------------------
    def set_button_function(self, button_code: int, fn: int) -> None:
        """07 10 <btn> <fn> — FUN_00448520 (fn 0x12 or >0x28 clears to 0)."""
        fn = fn & 0xFF
        if fn == 0x12 or fn > 0x28:
            fn = 0
        self.send(0x10, bytes([button_code & 0xFF, fn]))

    def set_dpi_stage(self, value: int) -> None:
        """07 10 01 <v> — FUN_0044af00 (LOW confidence meaning)."""
        self.send(0x10, bytes([0x01, value & 0xFF]))

    def set_macro_mode(self, mode: int) -> None:
        """07 11 — B2 = 0 soft / 2 hardware (FUN_0044b880)."""
        self.send(0x11, bytes([0 if mode == 0 else 2]))

    def set_fire_time(self, ms: int) -> None:
        """07 17 hi lo — FUN_004484a0."""
        self.send(0x17, bytes([(ms >> 8) & 0xFF, ms & 0xFF]))

    def set_dpi_color(self, stage: int, c1: int, c2: int, c3: int) -> None:
        """07 14 — FUN_00448180: B2=(stage<<5)|C1 (a11c), B3=(C2<<4)|C3
        (a118, a120). Component→RGB channel mapping is (MED) R→C1, G→C2,
        B→C3 per the preset arrays."""
        self.send(0x14, bytes([((stage & 7) << 5) | (c1 & 0x0F),
                               ((c2 & 0x0F) << 4) | (c3 & 0x0F)]))

    def set_led_effect(self, mode: int, flag7: bool = False, direction: int = 0,
                       sub: int = 0, n: int = 0, extra: int = 0,
                       usb_speed: int = 0, symmetry_a: int = 0,
                       symmetry_b: int = 0, brightness: int = 0x0B,
                       cycle: int = 0x3FFF) -> None:
        """07 13 — FUN_00448380 byte layout:
        B2 = (auto<<7)|mode, B3 = (p<<7)|(dir<<4)|(sub<<3)|(n&7),
        B4 = (usb_speed&3)<<4 | a010<<7 | a014<<6 | extra&0x0F,
        B5 = brightness (0x0b default), B6/B7 = cycle time (0x3fff seen)."""
        b2 = (0x80 if flag7 else 0) | (mode & 0x7F)
        b3 = ((direction & 1) << 7) | ((direction & 7) << 4) | \
            ((sub & 1) << 3) | (n & 7)
        b4 = ((usb_speed & 3) << 4) | ((symmetry_a & 1) << 7) | \
            ((symmetry_b & 1) << 6) | (extra & 0x0F)
        self.send(0x13, bytes([b2, b3, b4, brightness & 0xFF,
                               (cycle >> 8) & 0x03, cycle & 0xFF]))

    def set_led_frame(self, palette: bytes) -> None:
        """07 15 — 6-byte live LED palette (FUN_00422570/FUN_004268c0)."""
        self.send(0x15, palette)

    def set_button_bitmap(self, mask: int) -> None:
        """07 16 — side-button bitmap in B3 (FUN_00422570/FUN_004268c0)."""
        self.send(0x16, bytes([0x00, mask & 0xFF]))

    # ---- config sync --------------------------------------------------------
    def push_config(self, cfg, deep: bool = False) -> None:
        """Live packet sync for one APPLY (order follows the decompiled
        apply path FUN_00430060/FUN_0042d4b0): LED effect, DPI colors, fire
        time, macro mode, per-button functions, then a state read.
        deep=True additionally writes the per-profile 0x5A/0xA5 records to
        onboard memory (FUN_00430a10 download) — causes device re-enumeration.
        """
        self.handshake()
        self.prime()
        state = self.state_read()
        _trace(f"state {state.hex(' ')}")
        for p in range(cfg.profile_count):
            led = cfg.led_state(p)
            self.set_led_effect(
                led["type"], flag7=bool(led.get("auto", 1)),
                direction=led.get("direction", 0), brightness=led["bright"],
                cycle=led["cycle_time"])
            for stage, d in enumerate(cfg.dpi_table(p)):
                if d["enabled"]:
                    r, g, b = d["rgb"]
                    self.set_dpi_color(stage, r, g, b)
            self.set_fire_time(cfg.get_int(f"Config{p}", "FIRE_TIME", 50))
            self.set_macro_mode(cfg.get_int(f"Config{p}", "SOFT_HARD_MAC", 0))
            for key, fn in cfg.button_functions(p).items():
                try:
                    btn = int(key[1:]) + 1              # K0..K10 → wire code (LOW:
                except ValueError:                      #  table unrecovered)
                    continue
                if fn:
                    self.set_button_function(btn, fn)
            if deep:
                rec = self.download_record(p)
                self.memory_write(p, rec)
        if deep:
            self.send(0x20)                             # commit side-effect:
            self.state_read()                           # device re-enumerates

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
        cands = Phantom2Device.enumerate(any_mouse="--any" in argv)
        for c in cands:
            print(f"[device] candidate {c['node']} ({c['vid']:04x}:{c['pid']:04x}) "
                  f"vendor={c['vendor']} phys={c['phys'] or '?'} name={c['name']!r}")
        dev = None
        for c in cands:
            try:
                dev = Phantom2Device(c["node"], c["vid"], c["pid"])
                break
            except OSError as e:
                print(f"[device] {c['node']} cannot open: {e.strerror or e}")
    if dev is None:
        raise SystemExit(1)
    print(f"using {dev.path} VID:PID={dev.vid:04x}:{dev.pid:04x}")
    dev.handshake()
    dev.prime()
    print("state: " + dev.state_read().hex(" "))
    dev.close()
