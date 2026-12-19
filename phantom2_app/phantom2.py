#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
phantom2.py — main entry of the EvoFox Phantom 2 configurator (Linux port).

Rebuild of the "Gaming Mouse 3.0.exe" (IST_GMouse, OEM Wuxi Instant
Microelectronics) GUI on Tk, using the ORIGINAL extracted skin bitmaps for
the tab / profile buttons and the GBK INI mirror (config_store.ConfigStore)
for all settings.

Layout (ui_map.md §2.1):
  * top profile bar   — PROFILE00..03 = Office / Game I / Game II / Media
                        + IMPORT_CONFIG / EXPORT_CONFIG / RESET_CONFIG
  * tab bar           — BASE_SETTING=Button, ADV_SETTING=Performance,
                        MAC_SETTING=Macro, LED_SETTING=Backlight
  * footer            — CANCEL / APPLY

Device mode: --probe / --any / --device select the hidraw transport. When a
mouse is found, ctx.device is a Phantom2Device and APPLY pushes the config to
it (feature reports; protocol in device.py / docs/PROTOCOL.md); otherwise the
app stays in demo mode and persists to data/config.ini only.

Usage:
    python3 phantom2.py                        # GUI (auto-probe; demo mode if absent)
    python3 phantom2.py --probe                # probe + 07 20 handshake, print, exit
    python3 phantom2.py --any                  # accept any USB HID mouse
    python3 phantom2.py --device /dev/hidraw1  # use a specific hidraw node
    python3 phantom2.py --backend uinput       # macro backend: auto|uinput|xtest
    python3 phantom2.py --selftest             # build UI, verify all pages, exit
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import config_store
import skin as skin_mod
import skin_ui

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SKINS_DIR = os.path.join(APP_DIR, "skins")
DATA_DIR = os.path.join(APP_DIR, "data")


def main(argv=None):
    ap = argparse.ArgumentParser(description="EvoFox Phantom 2 configurator (Linux port)")
    ap.add_argument("--selftest", action="store_true",
                    help="build the UI, verify all pages construct, then exit")
    ap.add_argument("--probe", action="store_true",
                    help="probe for the mouse, send the 07 20 handshake, exit")
    ap.add_argument("--any", action="store_true",
                    help="accept any USB HID mouse (device-matching override)")
    ap.add_argument("--device", metavar="PATH",
                    help="use a specific hidraw node (e.g. /dev/hidraw1)")
    ap.add_argument("--backend", choices=("auto", "uinput", "xtest"),
                    default="auto",
                    help="macro playback backend (default: auto — uinput, else XTest)")
    ap.add_argument("--trace", action="store_true",
                    help="log every HID feature report on the wire")
    args = ap.parse_args(argv)

    import device as device_mod
    device_mod.TRACE = args.trace

    if os.geteuid() == 0:
        print("[warn] running as root — prefer fixing the udev rule instead; "
              "data files may become root-owned: "
              "sudo chown -R $(id -un):$(id -gn) phantom2_app/data")

    if args.probe:
        if args.device:
            dev = device_mod.Phantom2Device(args.device, device_mod.VID, 0)
            print(f"opened {dev.path} directly")
            cands = [{"node": dev.path, "vid": dev.vid, "pid": dev.pid,
                      "vendor": None, "vendor_read": False, "tlcs": [],
                      "name": "", "phys": "", "err": []}]
        else:
            cands = device_mod.Phantom2Device.enumerate(any_mouse=args.any)
        if not cands:
            print("PROBE FAILED — no matching device (see diagnostics above)")
            return 1
        print(f"[probe] {len(cands)} matching interface(s); testing each:")
        working = []
        for c in cands:
            tag = f"{c['node']} ({c['vid']:04x}:{c['pid']:04x})"
            cfg_wr, cfg_rd = device_mod._tlc_flags(c.get("tlcs") or [])
            if cfg_wr:
                tag += "  <config 0xFF01 — command channel>"
            elif cfg_rd:
                tag += "  <read 0xFF00>"
            elif c.get("vendor") is False:
                tag += "  (input interface)"
            try:
                dev = device_mod.Phantom2Device(c["node"], c["vid"], c["pid"])
            except OSError as e:
                print(f"[probe] {tag}  open FAILED: {e.strerror or e} "
                      "(udev rule not applied?)")
                continue
            try:
                dev.handshake()
                dev.prime()
                state = dev.state_read()
                slot = (state[6] >> 2) & 3
                print(f"[probe] {tag}  handshake OK, state {state.hex(' ')} "
                      f"(profile slot {slot})")
                if cfg_wr:                         # read-back proves the
                    try:                           # UNLOCKED session path
                        mem = dev.memory_read(0x18, 8)   # app reads block 0x18
                        print(f"[probe] {tag}  onboard block 0x18 [0..7]: "
                              + mem.hex(" "))
                    except Exception as e:
                        print(f"[probe] {tag}  onboard read FAILED: {e}")
                working.append((dev, c))
            except Exception as e:                 # any per-candidate failure
                dev.close()                        #  must not kill the probe
                print(f"[probe] {tag}  handshake FAILED: {e}")
        if not working:
            print("PROBE FAILED — interfaces seen but none usable (see above)")
            return 1
        vendor_ok = [w for w in working if w[1].get("vendor")]
        dev, c = (vendor_ok or working)[0]
        for d, _ in working:
            if d is not dev:
                d.close()
        where = " (config 0xFF01)" if c.get("vendor") else ""
        print(f"PROBE OK — using {dev.path} "
              f"({dev.vid:04x}:{dev.pid:04x}){where}")
        return 0

    device = None
    if not args.selftest:
        try:
            if args.device:
                device = device_mod.Phantom2Device(args.device, device_mod.VID, 0)
            else:
                device = device_mod.Phantom2Device.find(any_mouse=args.any)
        except Exception as e:
            print(f"[device] {e} — continuing in demo mode")
    try:
        app = skin_ui.SkinApp(device=device, backend_pref=args.backend)
    except Exception:
        traceback.print_exc()
        return 1
    if args.selftest:
        app.after(1500, app._selftest)
    try:
        app.mainloop()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
