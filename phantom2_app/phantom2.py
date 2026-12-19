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
import pages
import skin as skin_mod

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SKINS_DIR = os.path.join(APP_DIR, "skins")
DATA_DIR = os.path.join(APP_DIR, "data")

BG = pages.BG
FG = pages.FG
FG_DIM = pages.FG_DIM
ACCENT = pages.ACCENT

# (title, skin art name, page class) — art: main_/advanced_/mac_/led_*.jpg
TABS = [
    ("Button", "main", pages.ButtonPage),
    ("Performance", "advanced", pages.PerformancePage),
    ("Macro", "mac", pages.MacroPage),
    ("Backlight", "led", pages.LedPage),
]
PROFILE_ART = "Profile"          # Profile_normal/_over/_down/_mask.jpg
WINDOW_TITLE = "EvoFox Phantom 2 — Gaming Mouse 3.0 (Linux port)"
STATUS_NO_DEVICE = "Device: not connected (demo mode)"


# ==============================================================================
# AppContext — shared state passed to every page
# ==============================================================================
class AppContext:
    """cfg mirror + lazy MacroPlayer + dirty flag + status line."""

    def __init__(self, root: tk.Misc, device=None, backend_pref: str = "auto"):
        self.root = root
        self.cfg = config_store.ConfigStore(os.path.join(DATA_DIR, "config.ini"))
        self.device = device          # Phantom2Device, or None (demo mode)
        self.backend_pref = backend_pref
        self._player = None           # MacroPlayer, created on first use
        self._macros = None           # macro list cache (data/constMacro.dat)
        self.dirty = False
        self.skin = self._load_skin()
        self.macro_path = os.path.join(DATA_DIR, "constMacro.dat")
        self.reset_path = os.path.join(DATA_DIR, "configReset.ini")
        if device:
            status = (f"Device: {device.path} ({device.vid:04x}:{device.pid:04x})"
                      " — APPLY pushes to the mouse")
        else:
            status = STATUS_NO_DEVICE
        self.status_var = tk.StringVar(value=status)

    # -- skin ---------------------------------------------------------------
    @staticmethod
    def _load_skin():
        try:
            return skin_mod.Skin(SKINS_DIR)
        except Exception:
            return None            # missing/broken skins -> plain ttk widgets

    # -- status / dirty -------------------------------------------------------
    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def mark_dirty(self) -> None:
        self.dirty = True

    # -- lazy macro cache -------------------------------------------------------
    def get_macros(self):
        """Macros from data/constMacro.dat, loaded once per session."""
        if self._macros is None:
            try:
                self._macros = __import__("macro_engine").load_macro_file(self.macro_path)
            except Exception:
                self._macros = []
        return self._macros

    # -- lazy MacroPlayer ---------------------------------------------------------
    @property
    def player_started(self) -> bool:
        return self._player is not None

    def get_player(self):
        """MacroPlayer with the configured injection backend (auto|uinput|xtest)."""
        if self._player is None:
            import inject
            import macro_player
            self._player = macro_player.MacroPlayer(
                backend=inject.create_backend(self.backend_pref))
        return self._player

    # -- Apply / Cancel ---------------------------------------------------------------
    def apply(self) -> str:
        """Save the INI mirror; push to the device when one is attached."""
        err = None
        if self.device is not None:
            try:
                self.device.push_config(self.cfg)
            except Exception as e:            # never lose the INI write on push errors
                err = str(e)
        try:
            self.cfg.save()
        except Exception as e:                # e.g. root-owned data/ from a sudo run
            err = f"{err}; " if err else ""
            err += f"config save failed: {e}"
        self.dirty = False
        return err

    def cancel(self) -> None:
        """Reload the settings mirror from disk (drop unsaved edits)."""
        try:
            self.cfg = config_store.ConfigStore(os.path.join(DATA_DIR, "config.ini"))
            self.dirty = False
        except Exception as e:
            self.set_status(f"Reload failed: {e}")


# ==============================================================================
# Main window
# ==============================================================================
class Phantom2App(tk.Tk):
    def __init__(self, device=None, backend_pref: str = "auto"):
        super().__init__()
        self.title(WINDOW_TITLE)
        self.geometry("960x620")
        self.minsize(860, 560)
        self.configure(bg=BG)
        pages.apply_dark_style(self)

        self.ctx = AppContext(self, device=device, backend_pref=backend_pref)
        self._pages = {}          # tab index -> Page instance (lazy)
        self._cur_tab = -1
        self._tab_bars = []
        self._profile_bars = []

        self._build_top()
        self._build_profile_bar()
        self._build_tab_bar()
        self._build_content()
        self._build_footer()

        self.show_tab(0)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # -- UI construction ------------------------------------------------------
    def _build_top(self):
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 2))
        tk.Label(top, text="EvoFox Phantom 2", font=pages.HEADING,
                 bg=BG, fg=FG).pack(side="left")
        tk.Label(top, text="Gaming Mouse 3.0 · Linux port", bg=BG,
                 fg=FG_DIM).pack(side="left", padx=(8, 0))
        tk.Label(top, textvariable=self.ctx.status_var, bg=BG,
                 fg="#7fd1b9").pack(side="right")

    def _nav_button(self, parent, art, text, command, size):
        """SkinnedButton wrapped with an active-underline bar."""
        wrap = tk.Frame(parent, bg=BG)
        btn = pages.make_button(wrap, self.ctx, art, text, command, size=size)
        btn.pack()
        bar = tk.Frame(wrap, bg=BG, height=3)
        bar.pack(fill="x")
        return wrap, bar

    def _build_profile_bar(self):
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=12, pady=(2, 0))
        n = max(1, min(4, self.ctx.cfg.profile_count or 4))
        for i in range(n):
            wrap, underline = self._nav_button(
                bar, PROFILE_ART, self.ctx.cfg.profile_name(i),
                lambda i=i: self.select_profile(i), size=(108, 34))
            wrap.pack(side="left", padx=(0, 6), pady=(2, 0))
            self._profile_bars.append(underline)
        self._set_active(self._profile_bars, self.ctx.cfg.current_profile)

        actions = tk.Frame(bar, bg=BG)
        actions.pack(side="right")
        for cap, fn in (("Import", self.import_profile),
                        ("Export", self.export_profile),
                        ("Reset", self.reset_profile)):
            ttk.Button(actions, text=cap, style="P2.TButton",
                       command=fn).pack(side="left", padx=(6, 0))

    def _build_tab_bar(self):
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=12, pady=(6, 0))
        for i, (title, art, _cls) in enumerate(TABS):
            wrap, underline = self._nav_button(
                bar, art, title, lambda i=i: self.show_tab(i), size=(132, 40))
            wrap.pack(side="left", padx=(0, 6))
            self._tab_bars.append(underline)
        self._set_active(self._tab_bars, 0)

    def _build_content(self):
        self.content = tk.Frame(self, bg=BG)
        self.content.pack(fill="both", expand=True)

    def _build_footer(self):
        foot = tk.Frame(self, bg=BG)
        foot.pack(fill="x", padx=12, pady=(4, 10))
        self.dirty_label = tk.Label(foot, text="", bg=BG, fg=ACCENT)
        self.dirty_label.pack(side="left")
        ttk.Button(foot, text="CANCEL", style="P2.TButton",
                   command=self.on_cancel).pack(side="right")
        ttk.Button(foot, text="APPLY", style="Apply.TButton",
                   command=self.on_apply).pack(side="right", padx=(0, 8))

    # -- navigation ------------------------------------------------------------
    @staticmethod
    def _set_active(bars, index):
        for i, bar in enumerate(bars):
            bar.config(bg=ACCENT if i == index else BG)

    def show_tab(self, idx: int):
        cls = TABS[idx][2]
        page = self._pages.get(idx)
        if page is None:
            page = cls(self.content, self.ctx)     # lazy-create
            self._pages[idx] = page
        if self._cur_tab >= 0 and self._cur_tab in self._pages:
            self._pages[self._cur_tab].pack_forget()
        page.pack(fill="both", expand=True)
        self._cur_tab = idx
        self._set_active(self._tab_bars, idx)

    def select_profile(self, idx: int):
        if idx == self.ctx.cfg.current_profile:
            return
        self.ctx.cfg.current_profile = idx
        self.ctx.mark_dirty()
        self._set_active(self._profile_bars, idx)
        for page in self._pages.values():          # pages read per-profile state
            page.reload()
        self.ctx.set_status(
            f"Profile: {self.ctx.cfg.profile_name(idx)} "
            f"(unsaved — press APPLY to push)")

    def _reload_pages(self):
        for page in self._pages.values():
            page.reload()
        self._refresh_dirty()

    def _refresh_dirty(self):
        self.dirty_label.config(text="* unsaved changes" if self.ctx.dirty else "")

    # -- profile import / export / reset ------------------------------------------
    def import_profile(self):
        path = filedialog.askopenfilename(
            parent=self, title="Import profile",
            filetypes=[("Profile data (*.dat)", "*.dat"), ("All files", "*.*")])
        if not path:
            return
        try:
            self.ctx.cfg.import_profile(path, self.ctx.cfg.current_profile)
        except Exception as e:
            messagebox.showerror("Import failed", str(e), parent=self)
            return
        self.ctx.mark_dirty()
        self._reload_pages()
        self.ctx.set_status(f"Imported profile from {os.path.basename(path)} (unsaved)")

    def export_profile(self):
        cur = self.ctx.cfg.current_profile
        path = filedialog.asksaveasfilename(
            parent=self, title="Export profile",
            defaultextension=".dat",
            initialfile=f"{self.ctx.cfg.profile_name(cur)}.dat",
            filetypes=[("Profile data (*.dat)", "*.dat"), ("All files", "*.*")])
        if not path:
            return
        try:
            self.ctx.cfg.export_profile(cur, path)
        except Exception as e:
            messagebox.showerror("Export failed", str(e), parent=self)
            return
        self.ctx.set_status(f"Exported profile {cur + 1} to {path}")

    def reset_profile(self):
        cur = self.ctx.cfg.current_profile
        if not messagebox.askyesno(
                "Reset profile",
                f"Reset profile {self.ctx.cfg.profile_name(cur)!r} to factory defaults?",
                parent=self):
            return
        try:
            self.ctx.cfg.import_profile(self.ctx.reset_path, cur)
        except Exception as e:
            messagebox.showerror("Reset failed", str(e), parent=self)
            return
        self.ctx.mark_dirty()
        self._reload_pages()
        self.ctx.set_status(f"Profile {cur + 1} reset to factory defaults (unsaved)")

    # -- Apply / Cancel -------------------------------------------------------------
    def on_apply(self):
        err = self.ctx.apply()
        self._refresh_dirty()
        if self.ctx.device is None:
            base = "Settings saved to config.ini (demo mode — no device attached)"
        else:
            base = "Settings pushed to device and saved to config.ini"
        self.ctx.set_status(f"{base}{' — push error: ' + err if err else ''}")

    def on_cancel(self):
        self.ctx.cancel()
        self._reload_pages()
        self.ctx.set_status("Changes discarded — settings reloaded from config.ini")

    def _on_close(self):
        if self.ctx.dirty:
            if not messagebox.askyesno(
                    "Quit", "There are unsaved changes. Quit anyway?", parent=self):
                return
        if self.ctx.player_started:
            try:
                self.ctx.get_player().stop()
            except Exception:
                pass
        self.destroy()

    # -- selftest ---------------------------------------------------------------------
    def _selftest(self):
        names = []
        try:
            for i in range(len(TABS)):
                self.show_tab(i)
                self.update_idletasks()
                inst = self._pages[i]
                if not isinstance(inst, TABS[i][2]):
                    raise AssertionError(f"tab {i}: wrong page class")
                names.append(TABS[i][2].__name__)
            if self.ctx.cfg.profile_count < 1:
                raise AssertionError("profile_count is zero")
        except Exception:
            traceback.print_exc()
            print("SELFTEST FAILED")
            try:
                self.destroy()
            except Exception:
                pass
            return
        print("SELFTEST OK " + ",".join(names))
        self.destroy()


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
        app = Phantom2App(device=device, backend_pref=args.backend)
    except Exception:
        traceback.print_exc()
        return 1
    if args.selftest:
        app.after(1200, app._selftest)
    try:
        app.mainloop()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
