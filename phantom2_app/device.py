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
  07 18 <op> ..     paged onboard memory — FUN_004392a0 builds
                    B2 = (p2<<4) + p6 + (p1<<5) + p3*4 + p4*8 + p5*2, i.e.
                    0x10 session start (FUN_004287f0 unlock pair), 0x03
                    write byte, 0x05 read byte, 0x09 commit, 0x00 end.
                    B3 = byte offset within the block, B4/B5 = BLOCK index
                    lo/hi, B6 = data byte, B7 = count-1 (FUN_00428740 /
                    FUN_00428670). Read reply data arrives at B1 of the
                    GetFeature reply (FUN_00428670); reads zero-prefill the
                    range first (FUN_0043c770).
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


def _tlc_flags(tlcs) -> tuple:
    """(has_config_write, has_config_read) — the vendor collections the
    Windows app accepts, in EITHER declaration form:
      * UsagePage 1 + Usage 0xFF01 / 0xFF00 — the HIDP_CAPS test in the
        decompile (lines 24003/24017: caps.Usage==0xFFxx && caps.UsagePage==1)
      * vendor page 0xFF01 / 0xFF00 + Usage 1 — the form this firmware
        actually serves (user probe dump: tlcs=[... 0xff00/0x1 0xff01/0x1 ...])
    """
    wr = rd = False
    for p, u in tlcs:
        if (p, u) in ((0x01, 0xFF01), (0xFF01, 0x01)):
            wr = True
        if (p, u) in ((0x01, 0xFF00), (0xFF00, 0x01)):
            rd = True
    return wr, rd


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
            # Windows acceptance: two vendor collections — 0xFF01 is the
            # WRITE (config command) collection, 0xFF00 the READ one. Both
            # declaration forms accepted (see _tlc_flags).
            cfg_wr, cfg_rd = _tlc_flags(tlcs)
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
        """Session pair, then 07 20 — exact decompile order (FUN_00418890:
        FUN_004287f0 then the 07 20 packet). FUN_004392a0(0,1,0,...) builds
        B2 = param_2<<4 = 0x10 = SESSION START (write unlock); the 07 18 00
        packet is session END. Sending 0x00 here instead of 0x10 never
        unlocked config mode — reads still answered, every setter packet
        was silently dropped by the firmware."""
        self.send(0x18, bytes([0x10]))                 # B2=0x10: session start
        time.sleep(0.005)
        self.send(0x18, bytes(6))                      # B2=0x00: session end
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
    # FUN_004392a0 sets DAT_00659488=7, DAT_00659489=0x18 (B1 = CMD 0x18) and
    # B2 = (p2<<4) + p6 + (p1<<5) + p3*4 + p4*8 + p5*2 = OP byte; B3 = p8
    # (per-BYTE OFFSET), B4/B5 = p7 lo/hi (block byte address), B6 = p10
    # (data), B7 = p9 (count-1). So every packet is
    #   07 18 <op> [byte_off] [addr_lo] [addr_hi] [data] [count-1]
    # with op: 0x10 session start, 0x03 write byte, 0x05 read byte,
    # 0x09 commit, 0x00 end. (An earlier port revision put the op in B1 —
    # the firmware ignores such packets; caught by the wire-sequence tests.)
    def memory_write(self, index: int, data: bytes, offset: int = 0) -> None:
        """FUN_00428740 write block: per-byte 07 18 03 (no inter-byte sleep),
        Sleep(4), commit 07 18 09, Sleep(2), end 07 18 00 (B4 = index)."""
        count = len(data)
        idx_lo, idx_hi = index & 0xFF, (index >> 8) & 0xFF
        for i, byte in enumerate(data):
            self.send(0x18, bytes([0x03, (offset + i) & 0xFF, idx_lo, idx_hi,
                                   byte & 0xFF, count - 1]))
        time.sleep(0.004)
        self.send(0x18, bytes([0x09, 0, idx_lo, idx_hi, 0, count - 1]))
        time.sleep(0.002)
        self.send(0x18, bytes([0x00, 0, idx_lo, idx_hi, 0, 0]))

    def memory_read(self, index: int, count: int, offset: int = 0) -> bytes:
        """FUN_00428670 read block: first FUN_0043c770 zero-writes the same
        range (07 18 03 data=0, Sleep(2) per byte) and ends with B4 = index;
        then the 07 18 05 loop (Sleep(2), GetFeature) — data at reply[1];
        all-zero end packet."""
        count = max(1, count)
        idx_lo, idx_hi = index & 0xFF, (index >> 8) & 0xFF
        for i in range(count):                         # FUN_0043c770 prefill
            self.send(0x18, bytes([0x03, (offset + i) & 0xFF, idx_lo, idx_hi,
                                   0, count - 1]))
            time.sleep(0.002)
        time.sleep(0.002)
        self.send(0x18, bytes([0x00, 0, idx_lo, idx_hi, 0, 0]))
        out = bytearray()
        for i in range(count):
            self.send(0x18, bytes([0x05, (offset + i) & 0xFF, idx_lo, idx_hi,
                                   0, count - 1]))
            time.sleep(0.002)
            out.append(self.recv()[1])
        time.sleep(0.002)
        self.send(0x18, bytes(6))
        return bytes(out)

    def download_record(self, profile: int, ver_flag: int = 0, led_bits: int = 0,
                        active_slot: int = 0):
        """FUN_00430a10 per-profile 8-byte record (gen-dependent 0x5A/0xA5).
        Byte 7 also carries (DAT_006bedf6 & 3) — presumably the active slot
        at save time (LOW confidence)."""
        hdr = (0x5A if self.gen == 0 else 0xA5)        # gen1 hdr by VER_SEL flag
        b7 = 0x10 + (active_slot & 3) + ((led_bits & 1) << 5) + \
            (((led_bits >> 1) & 1) << 6) + (((led_bits >> 2) & 1) << 7)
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
        """07 10 <hw-code> <fn> — FUN_00448520 is CLEARS-ONLY: it sends
        B3 = 0 when fn == 0x12 or fn > 0x28 and sends NOTHING for valid
        functions (B2 = button table DAT_00659c74[button]). Real function
        assignment lives in onboard memory (not recovered) — do not call
        this expecting to set a function; only clears go out."""
        fn = fn & 0xFF
        if fn == 0x12 or fn > 0x28:
            self.send(0x10, bytes([button_code & 0xFF, 0]))

    def set_dpi_stage(self, value: int) -> None:
        """07 10 01 <v> — FUN_0044af00 (B2=1, B3=value; LOW confidence)."""
        self.send(0x10, bytes([0x01, value & 0xFF]))

    def set_dpi_xy(self, value: int, delta: int = 0) -> None:
        """07 0B — UI handler near decompile line 20890: B2/B3 = 16-bit
        value, B4/B5 = 16-bit signed delta (cases 5/6 negate), B6 = B7 = 0.
        Semantics LOW confidence (likely DPI resolution + applied delta);
        exposed but not used by push_config."""
        self.send(0x0B, bytes([(value >> 8) & 0xFF, value & 0xFF,
                               (delta >> 8) & 0xFF, delta & 0xFF, 0, 0]))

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

    def set_led_effect(self, mode: int, auto: bool = True, direction: int = 0,
                       sub: int = 0, n: int = 0, usb_speed: int = 0,
                       symmetry_a: int = 0, symmetry_b: int = 0,
                       speed_idx: int = 7, cycle: int = 0x4002) -> None:
        """07 13 — FUN_00448380 body verified:
        B2 = (DAT_00653064<<7 = 1) | mode,
        B3 = (auto<<7) | (direction&7)<<4 | (sub&1)<<3 | (n&7),
        B4 = (symmetry_a<<7) | (symmetry_b<<6) | (usb_speed&3)<<4 | 0x0B
             (DAT_0065935c constant low nibble),
        B5 = speed index &7 (the UI brightness control maps here),
        B6/B7 = cycle time (0x4002 at the verified call site)."""
        b2 = 0x80 | (mode & 0x7F)
        b3 = ((1 if auto else 0) << 7) | ((direction & 7) << 4) | \
            ((sub & 1) << 3) | (n & 7)
        b4 = ((symmetry_a & 1) << 7) | ((symmetry_b & 1) << 6) | \
            ((usb_speed & 3) << 4) | 0x0B
        self.send(0x13, bytes([b2, b3, b4, speed_idx & 7,
                               (cycle >> 8) & 0x03, cycle & 0xFF]))

    def set_led_frame(self, palette: bytes) -> None:
        """07 15 — 6-byte live LED palette (FUN_00422570/FUN_004268c0)."""
        self.send(0x15, palette)

    def set_button_bitmap(self, mask: int) -> None:
        """07 16 — side-button bitmap in B3 (FUN_00422570/FUN_004268c0)."""
        self.send(0x16, bytes([0x00, mask & 0xFF]))

    # ---- config sync --------------------------------------------------------
    def push_config(self, cfg, deep: bool = False) -> None:
        """Live packet sync for one APPLY. ONLY the ACTIVE profile is pushed:
        every live setter acts on the active profile (DAT_006bede0) and the
        app switches profiles on-device — looping over all profiles here
        would overwrite the active one repeatedly. Button-function assignment
        is NOT sent live (FUN_00448520 is clears-only, see its docstring).
        deep=True additionally writes the per-profile 0x5A/0xA5 records to
        onboard memory (FUN_00430a10 download) — causes re-enumeration.
        """
        self.handshake()
        self.prime()
        state = self.state_read()
        slot = (state[6] >> 2) & 3                     # FUN_0042d4b0 decode
        _trace(f"state {state.hex(' ')} slot {slot}")
        led = cfg.led_state(slot)
        self.set_led_effect(
            led["type"], auto=bool(led.get("auto", 1)),
            direction=led.get("direction", 0), speed_idx=led["bright"],
            cycle=led["cycle_time"])
        for stage, d in enumerate(cfg.dpi_table(slot)):
            if d["enabled"]:
                r, g, b = d["rgb"]
                self.set_dpi_color(stage, r, g, b)
        self.set_fire_time(cfg.get_int(f"Config{slot}", "FIRE_TIME", 50))
        self.set_macro_mode(cfg.get_int(f"Config{slot}", "SOFT_HARD_MAC", 0))
        if deep:
            for p in range(cfg.profile_count):
                rec = self.download_record(p)
                self.memory_write(p, rec)              # LOW conf block index
            self.send(0x20)                            # commit side-effect:
            self.state_read()                          # device re-enumerates

    # ---- full onboard-memory image download (FUN_00430a10, verified) --------
    # The real APPLY writes a ~600-byte image through the paged 07 18 channel:
    # per-profile button-slot table, DPI/LED/polling config record, RGB pages,
    # macro directory, mapping table. Layout decoded from FUN_00430a10
    # (decompile 27789–30020) + call-site disassembly (FUN_00428740 args).
    # Byte addresses are the B4/B5 "block index" of memory_write; B3 is the
    # per-byte offset. Record order and marker bytes follow the app exactly.
    DPI_HW_CODES = [0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09,
                    0x0A, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13,
                    0x14, 0x15, 0x16, 0x17, 0x18]          # DAT_0065306c (23)
    DPI_VALUES = [200, 400, 600, 800, 1000, 1200, 1400, 1600, 1800, 2000,
                  2400, 3200, 4000, 4800, 5600, 6400, 7200, 8000, 8800,
                  9600, 10400, 11200, 12800]              # FUN_00412b30 slider
    USB_SPEED_MASK = (0x00, 0x01, 0x03, 0x07)             # DAT_00659c56

    @classmethod
    def dpi_index_from_ini(cls, v: int) -> int:
        """config.ini DPI_SETn stores the slider INDEX (0..22, loader
        FUN_0043e020 → DAT_0065a1d0). Values >22 are legacy DPI numbers —
        map them back to the index (kept compatible with older port writes)."""
        if 0 <= v < len(cls.DPI_HW_CODES):
            return v
        try:
            return cls.DPI_VALUES.index(v)
        except ValueError:
            return 0

    @staticmethod
    def device_func_code(v: int) -> int:
        """UI function code → device slot code (FUN_00430a10 28140–28310)."""
        v = int(v) & 0xFFFFFFFF
        if 1 <= v <= 6:
            return v                                      # direct hw codes
        if v == 0x0F:
            return 0x15                                   # LED mode switch
        if v == 0x12:
            return 0x14                                   # macro replay marker
        if v < 0x13:
            return v - 5                                  # Extend..Fn → 2..13
        if 0x13 <= v <= 0x16:
            return v + 4                                  # profile switch 0x17..0x1A
        if 0x17 <= v <= 0x20:
            return 0x0F                                   # media class
        if 0x32 <= v <= 0xFF:
            return 0x1F                                   # hardware macro class
        if v == 30000:
            return 0x0A
        if v == 40000:
            return 0x16
        if 30001 <= v <= 30004:
            return (0x00, 0x10, 0x1B, 0x1C)[v - 30001]
        return 0x00                                      # unassigned / soft macro

    def _apply_page(self, addr: int, data) -> None:
        self.memory_write(addr, bytes(data))

    def apply_image(self, cfg) -> None:
        """Full config download exactly like the Windows APPLY
        (FUN_00422970 worker → FUN_00430a10): handshake, session unlock
        (in handshake), then every record below, then the closing session
        pair (FUN_004287f0) that commits the image.

        Limitations vs the app (documented in docs/PROTOCOL.md §3):
        hardware-macro event streams are not encoded yet — the macro
        directory is written empty (matching a no-macro profile), and the
        per-button DPI-cycle stage nibbles (0x98) are zeroed (app default).
        """
        def _cfg_for(prof: int):
            sec = f"Config{prof}"
            led = cfg.led_state(prof)
            fire = max(8, min(300, cfg.get_int(sec, "FIRE_TIME", 50)))
            usb_idx = cfg.get_int(sec, "USB_SPEED", 0) & 3
            dpi_level = self.dpi_index_from_ini(
                cfg.get_int(sec, "DPI_LEVEL", 1))
            dpi = cfg.dpi_table(prof)
            en_bits = 0
            for i, d in enumerate(dpi):
                if d["enabled"]:
                    en_bits |= 1 << i
            keynum = max(0, min(13, cfg.get_int(
                "KEYNUM", "KeyNum", cfg.get_int("KEYZUM", "KeyNum", 8))))
            return sec, led, fire, usb_idx, dpi_level, dpi, en_bits, keynum

        sec, led, fire, usb_idx, dpi_level, dpi, en_bits, keynum = \
            _cfg_for(cfg.current_profile)

        def slot_code(prof: int, slot: int) -> int:
            """Device code for button slot `slot` (1-based) in a profile.
            Key naming: the Windows app writes 1-based K1..K9 keys, the older
            port writes 0-based K0..K10 — detect the scheme by checking K0
            (its value may legitimately be 0 = No Function, so the probe is
            existence-based). Slots beyond KeyNum are unassigned = 0."""
            i = slot - 1
            if 0 <= i < keynum:
                s = f"Config{prof}"
                base = 0 if cfg.get(s, "K0", None) is not None else 1
                v = cfg.get(s, f"K{i + base}", None)
                if v is None or v == "":
                    return 0
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    v = 0
                return self.device_func_code(v) & 0x3F
            return 0

        self.handshake()                      # session pair (0x10/0x00) + 07 20
        self.prime()
        state = self.state_read()             # FUN_00430a10 opens with a read
        p = (state[6] >> 2) & 3               # download targets the ACTIVE slot
        sec, led, fire, usb_idx, dpi_level, dpi, en_bits, keynum = \
            _cfg_for(p)
        led_type = led["type"]
        cycle = max(0, min(7, led["cycle_time"]))
        bright = max(0, min(6, 7 - led["bright"])) if led["bright"] <= 6 \
            else 0                            # DAT_0065a01c = 7 − UI slider

        # 0x00/0x01 header — gen1 (PID 1440) writes ONE byte at addr 0x01
        # (asm 0x431993: count=1, buf=local_130+1); byte1 = slot<<5 | verflag.
        if self.gen == 0:
            self._apply_page(0x00, bytes([
                0x5A, (p & 3) << 5, 0xA5,
                self.pid & 0xFF, (self.pid >> 8) & 0xFF,
                self.vid & 0xFF, (self.vid >> 8) & 0xFF,
                0x10 | (p & 3)]))
        else:
            self.memory_write(0x01, bytes([(p & 3) << 5 | 0x03]))

        # 0x08..0x68 button-slot table (slots 1..13 per profile, stride 14)
        self._apply_page(0x08, [slot_code(p, s) for s in range(1, 9)])
        rec10 = [slot_code(p, 9), 0, 0, en_bits & 0x3F, 0x08]
        for i in range(6):                    # nibble-packed stage codes
            code = 0
            if dpi[i]["enabled"]:
                code = self.DPI_HW_CODES[self.dpi_index_from_ini(dpi[i]["dpi"])]
            if i % 2 == 0:
                rec10.append(code & 0x0F)
            else:
                rec10[-1] |= (code & 0x0F) << 4
        self._apply_page(0x10, rec10)

        # 0x18 profile config A — polling rate, fire time, LED summary
        b4 = 0x80 | ((led_type & 7) << 4) | \
            ((1 if led_type == 0x0C else 0) << 3) | \
            (7 if led_type == 0x0D else cycle & 7)
        self._apply_page(0x18, [
            0x18 | dpi_level,                 # marker | current stage (b0&7)
            en_bits & 0x3F,
            fire & 0xFF, (fire >> 8) & 0xFF,
            b4,
            (led["cyc_7col_en"] & 0x7F) | (0x80 if self.gen else 0),
            self.USB_SPEED_MASK[usb_idx],
            0x00])                            # DAT_00658ee0 (always 0 here)

        # 0x20/0x28/0x30 RGB nibbles for the 6 DPI stages (18 values 0..15)
        vals = []
        for d in dpi:
            vals += [c & 0x0F for c in d["rgb"]]
        self._apply_page(0x20, [vals[i] for i in range(8)])
        self._apply_page(0x28, [vals[8 + i] if 8 + i < len(vals) else 0
                                for i in range(8)])
        rec30 = [vals[16] if len(vals) > 16 else 0,
                 vals[17] if len(vals) > 17 else 0,
                 led["cyc_7col_en"] & 0x7F,
                 ((led_type & 8) << 4) & 0xFF,
                 0, 0, 0, 0]
        self._apply_page(0x30, rec30)

        # 0x38 extended LED features + slots 10..12 + user color/brightness
        sym = cfg.get_int(sec, "LED_FEATURE_SYMMETRY", 0) & 1
        direc = cfg.get_int(sec, "LED_FEATURE_DIREC", 0) & 3
        user_col = cfg.get_int(sec, "LED_USER_COLOR",
                               cfg.get_int(sec, "LED_USER_COLER_EN", 0x0B))
        self._apply_page(0x38, [
            0, 0,
            0x80 | (sym << 6) | (direc << 4) | (user_col & 0x0F),
            slot_code(p, 10), slot_code(p, 11), slot_code(p, 12),
            0x00,
            ((bright & 7) << 4) & 0xFF])

        # 0x40..0x68 remaining slots (13..48) + 'n' marker, zeros past KeyNum
        self._apply_page(0x40, [0, 0, 0, 0x6E, slot_code(p, 13), 0, 0, 0])
        for addr in (0x48, 0x50, 0x58, 0x60, 0x68):
            self._apply_page(addr, bytes(8))

        # 0x98 per-button DPI-cycle stage nibbles (app default: 0)
        self._apply_page(0x98, bytes(8))

        # macro directory — empty (no hardware-macro encoder yet)
        mode_light = cfg.get_int(sec, "MODE_LIGHT", 0) & 1
        self.memory_write(0x6E, bytes([0, 0]))
        self._apply_page(0x70, [0, 0, 0, 0, 0, 0,
                                (mode_light << 7) | (p & 3), 0x71])
        self.memory_write(0x78, bytes([0, 0, 0]))
        self.memory_write(0x7F, bytes([0]))

        # 0xA0..0x2CF macro mapping table (560 bytes = 70 pages) — zeroed so
        # stale entries from a previous Windows apply cannot fire
        for i in range(70):
            self._apply_page(0xA0 + i * 8, bytes(8))

        # closing session pair (FUN_004287f0) — commits the image
        self.send(0x18, bytes([0x10]))
        self.send(0x18, bytes(6))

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
