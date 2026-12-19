#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
skin_ui.py — pixel-faithful replica of the ORIGINAL "Gaming Mouse 3.0.exe"
user interface (Amkette EvoFox Phantom 2, IST_GMouse / Wuxi Instant).

The Windows app is a single 1024x738 skinned window: each page is a full-
screen JPEG (skins/<page>_{normal,over,down}.jpg) and every control is a
hit-rect from skins/1_INI_EN/skin_*.ini [BUTTONPOS].  The *_over/_down
full-page images contain EVERY control's hover/pressed pixels at once —
hover composites that control's rect from the state image (CTagManager
style).  This port does exactly the same via Pillow.

Control coordinates, captions and value ranges are baked from the shipped
skin INIs and the decompiled click dispatchers (FUN_00412b30 pages 0-3,
FUN_00415f90 hover/drag), so behaviour matches the original:
  * page 0 Main/Buttons — 8 assignment slots, profiles, import/export/reset
  * page 1 Performance  — 3 sliders, polling-rate radios, DPI stages
  * page 2 Macro        — macro list / key list / LED list, record, insert
  * page 3 Backlight    — LED mode, 7-cycle colors, brightness/speed,
                          symmetry/direction, per-key LED reaction
APPLY runs the verified onboard-memory image download (device.apply_image).
"""
from __future__ import annotations

import os
import threading
import traceback

import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox

try:
    from PIL import Image, ImageTk
except ImportError:                      # skins need Pillow for compositing
    Image = ImageTk = None

import config_store
import skin as skin_mod

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SKINS_DIR = os.path.join(APP_DIR, "skins")
DATA_DIR = os.path.join(APP_DIR, "data")

WINDOW_W, WINDOW_H = 1024, 737
WINDOW_TITLE = "Gaming Mouse 3.0 — EvoFox Phantom 2 (Linux)"

# skin_main.ini [FUN_STRING] — the button-assignment list (codes 1..41)
FUN_LIST = list(config_store.FUN_NAMES_EN.items())          # [(code, name), ...]
# UniqueName_LED — LED effect names, index = LED_TYPE 0..13
LED_MODES = ["DPI Breathing Effect", "Cycle Breathing Effect", "Light On",
             "Flowing Water Effect", "Mono Water Effect", "Comet Streak",
             "Neon", "Ambilight", "Flicker", "Star Trek", "Ripple",
             "Enraptured", "Button Response", "LED Off"]


def _rgb(v: int) -> int:
    """4-bit stored channel → 8-bit display (app packs (255-16*v); we draw
    a plain linear scale so 0=black, 15=white-ish)."""
    return max(0, min(255, int(v) * 17))


def _display_name(s: str, fallback: str) -> str:
    """Macro names from the shipped constMacro.dat are often Chinese; the
    default Tk font on many Linux boxes has no CJK glyphs and would render
    blanks — fall back to a plain name when non-ASCII."""
    try:
        s.encode("ascii")
        return s or fallback
    except UnicodeEncodeError:
        return fallback


_PAGE_RAW: dict = {}


def _page_raw(art: str, state: str):
    """Page background as plain RGB. The *_mask.jpg files are NOT luminance
    alpha masks for the page art (main_mask.jpg is all black and would wipe
    the whole image) — the exe uses them for click-region maps instead."""
    key = (art, state)
    if key not in _PAGE_RAW and Image is not None:
        p = os.path.join(SKINS_DIR, f"{art}_{state}.jpg")
        _PAGE_RAW[key] = Image.open(p).convert("RGB") if os.path.exists(p) \
            else None
    return _PAGE_RAW.get(key)


class SkinApp(tk.Tk):
    """The skinned main window."""

    def __init__(self, device=None, backend_pref: str = "auto",
                 selftest: bool = False):
        super().__init__()
        self.title(WINDOW_TITLE)
        self.geometry(f"{WINDOW_W}x{WINDOW_H}")   # place()-managed pages
        self.resizable(False, False)              #  don't propagate size
        self.configure(bg="#101319")
        self.device = device
        self.backend_pref = backend_pref
        self.selftest_mode = selftest
        self.cfg = config_store.ConfigStore(os.path.join(DATA_DIR, "config.ini"))
        self.dirty = False
        self._player = None
        self._macros = None
        self._macro_sel = 0
        self._event_sel = -1
        self._recording = None            # pynput listener while recording
        self._status = ("Device: %s (%04x:%04x)" % (device.path, device.vid,
                                                    device.pid) if device
                        else "Device: not connected (demo mode)")
        self._skin = skin_mod.Skin(SKINS_DIR) if Image else None
        self._pages = {}
        self._cur = -1
        self._rec_events = []

        self._build_pages()
        self.show_page(0)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ skin
    def _photo(self, page_art: str, state: str):
        if self._skin is None:
            return None
        ph = self._skin.photo(self, page_art, state)
        return ph

    def _composite(self, art: str, rects) -> ImageTk.PhotoImage:
        """normal page with `rects` [(x0,y0,x1,y1)] pasted from <art>_over."""
        base = _page_raw(art, "normal").copy()
        st = _page_raw(art, "over")
        for (x0, y0, x1, y1) in rects:
            base.paste(st.crop((x0, y0, x1, y1)), (x0, y0))
        return ImageTk.PhotoImage(base, master=self)

    def _page_canvas(self, key: str, art: str) -> "SkinPage":
        page = SkinPage(self, key, art)
        self._pages[key] = page
        return page

    # ----------------------------------------------------------- status/dirty
    def set_status(self, text: str) -> None:
        self._status = text
        page = self._pages.get(self._cur)
        if page:
            page.draw_status(text)

    def mark_dirty(self) -> None:
        self.dirty = True

    # ------------------------------------------------------------- navigation
    def show_page(self, idx: int) -> None:
        self._cur = idx
        page = self._pages[idx]
        page.place(x=0, y=0)
        self.tk.call("raise", page._w)     # widget stacking (Canvas.tkraise
        page.refresh()                     #  would hit the canvas ITEM raise)
        page.draw_status(self._status)

    def select_profile(self, idx: int) -> None:
        self.cfg.current_profile = idx
        self.mark_dirty()
        self.refresh_all()
        self.set_status(f"Profile {self.cfg.profile_name(idx)} selected "
                        "(APPLY writes it to the device)")

    def refresh_all(self) -> None:
        for p in self._pages.values():
            p.refresh()

    # ---------------------------------------------------------------- apply
    def on_apply(self) -> None:
        self.cfg.save()
        if self.device is None:
            self.set_status("Saved to config.ini (demo mode — no device)")
            return
        self.set_status("Applying — downloading config image to the mouse…")
        self.config(cursor="watch")
        threading.Thread(target=self._apply_thread, daemon=True).start()

    def _apply_thread(self) -> None:
        err = None
        try:
            self.device.apply_image(self.cfg)
        except Exception as e:                     # report, never crash the UI
            err = str(e)
        self.after(0, lambda: self._apply_done(err))

    def _apply_done(self, err) -> None:
        self.config(cursor="")
        if err:
            self.set_status(f"APPLY FAILED: {err}")
        else:
            self.dirty = False
            self.set_status("APPLY OK — device re-enumerating; settings live")

    def on_cancel(self) -> None:
        self.cfg = config_store.ConfigStore(
            os.path.join(DATA_DIR, "config.ini"))
        self.dirty = False
        self.refresh_all()
        self.set_status("Cancelled — reloaded from config.ini")

    # ------------------------------------------------------- import/export
    def on_import(self) -> None:
        path = filedialog.askopenfilename(
            title="Import config", filetypes=[("INI files", "*.ini"),
                                              ("All files", "*")])
        if not path:
            return
        try:
            other = config_store.ConfigStore(path)
            merged = False
            for i in range(4):
                if f"Config{i}" in other.sections:
                    self.cfg.sections[f"Config{i}"] = dict(other.sections[f"Config{i}"])
                    merged = True
            if not merged:
                raise ValueError("no [ConfigN] sections found")
            self.mark_dirty()
            self.refresh_all()
            self.set_status(f"Imported {os.path.basename(path)} (APPLY to push)")
        except Exception as e:
            messagebox.showerror("Import", str(e), parent=self)

    def on_export(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Export config", defaultextension=".ini",
            filetypes=[("INI files", "*.ini")])
        if not path:
            return
        self.cfg.save(path)
        self.set_status(f"Exported to {path}")

    def on_reset(self) -> None:
        rst = os.path.join(DATA_DIR, "configReset.ini")
        if os.path.exists(rst):
            r = config_store.ConfigStore(rst)
            for i in range(4):
                if f"Config{i}" in r.sections:
                    self.cfg.sections[f"Config{i}"] = dict(r.sections[f"Config{i}"])
            self.mark_dirty()
            self.refresh_all()
            self.set_status("Profiles reset to factory defaults (APPLY to push)")

    # ------------------------------------------------------------- macros
    def get_macros(self):
        if self._macros is None:
            try:
                import macro_engine
                self._macros = macro_engine.load_macro_file(
                    os.path.join(DATA_DIR, "constMacro.dat"))
            except Exception:
                self._macros = []
        return self._macros

    def save_macros(self) -> None:
        try:
            import macro_engine
            macro_engine.save_macro_file(
                os.path.join(DATA_DIR, "constMacro.dat"), self.get_macros())
        except Exception as e:
            self.set_status(f"macro save failed: {e}")

    def get_player(self):
        if self._player is None:
            import inject
            import macro_player
            self._player = macro_player.MacroPlayer(
                backend=inject.create_backend(self.backend_pref))
        return self._player

    def macro_record(self) -> None:
        """Record keyboard/mouse events with pynput if available."""
        if self._recording is not None:
            self._stop_record()
            return
        try:
            from pynput import keyboard, mouse
        except ImportError:
            self.set_status("Record needs pynput (pip install pynput) — "
                            "use Insert Event to build macros by hand")
            return
        macros = self.get_macros()
        if not macros:
            import macro_engine
            macros.append(macro_engine.Macro(name="Macro 1"))
        self._macro_sel = 0
        self._rec_events = []
        import macro_engine
        mac = macros[self._macro_sel]
        mac.events = list(self._rec_events)
        self.set_status("RECORDING — press ESC to stop")

        def on_key(key, down):
            try:
                code = key.vk if hasattr(key, "vk") else None
            except Exception:
                code = None
            if key == keyboard.Key.esc and down:
                self.after(0, self._stop_record)
                return False
            if code is None:
                code = _vk_of(key)
            if code:
                self._rec_events.append(macro_engine.MacroEvent(
                    action=1 if down else 2, target=code, delay_ms=50))

        def on_click(x, y, btn, pressed):
            m = {mouse.Button.left: 0xF0, mouse.Button.right: 0xF2,
                 mouse.Button.middle: 0xF1}.get(btn)
            if m:
                self._rec_events.append(macro_engine.MacroEvent(
                    action=1 if pressed else 2, target=m, delay_ms=50))

        self._recording = (
            keyboard.Listener(on_press=lambda k: on_key(k, True),
                              on_release=lambda k: on_key(k, False)),
            mouse.Listener(on_click=on_click))
        for l in self._recording:
            l.start()

    def _stop_record(self) -> None:
        if self._recording is not None:
            for l in self._recording:
                try:
                    l.stop()
                except Exception:
                    pass
            self._recording = None
        self.get_macros()[self._macro_sel].events = list(self._rec_events)
        self.save_macros()
        self.refresh_all()
        self.set_status(f"Recorded {len(self._rec_events)} events — saved")

    def macro_insert(self) -> None:
        """Insert Event dialog (delay / key / mouse / move)."""
        win = tk.Toplevel(self)
        win.title("Insert Event")
        win.configure(bg="#20242b")
        win.transient(self)
        tk.Label(win, text="Type:", bg="#20242b", fg="#e8e8e8").grid(
            row=0, column=0, padx=6, pady=6, sticky="e")
        cb = ttk = tk.StringVar(value="Key press")
        box = tk.OptionMenu(win, cb, "Key press", "Key release", "Mouse click",
                            "Delay", "Mouse move")
        box.config(bg="#20242b", fg="#e8e8e8")
        box.grid(row=0, column=1, padx=6, pady=6)
        tk.Label(win, text="Code (VK / L=240 M=241 R=242):",
                 bg="#20242b", fg="#e8e8e8").grid(row=1, column=0, padx=6,
                                                  sticky="e")
        e_code = tk.Entry(win); e_code.insert(0, "30")
        e_code.grid(row=1, column=1, padx=6, pady=6)
        tk.Label(win, text="Delay ms:", bg="#20242b", fg="#e8e8e8").grid(
            row=2, column=0, padx=6, sticky="e")
        e_ms = tk.Entry(win); e_ms.insert(0, "100")
        e_ms.grid(row=2, column=1, padx=6, pady=6)
        tk.Label(win, text="Move dX dY:", bg="#20242b", fg="#e8e8e8").grid(
            row=3, column=0, padx=6, sticky="e")
        e_xy = tk.Entry(win); e_xy.insert(0, "0 0")
        e_xy.grid(row=3, column=1, padx=6, pady=6)

        def ok():
            import macro_engine
            typ = cb.get()
            ms = int(e_ms.get() or 0)
            ev = macro_engine.MacroEvent(delay_ms=ms)
            if typ == "Key press":
                ev.action, ev.target = 1, int(e_code.get() or 0)
            elif typ == "Key release":
                ev.action, ev.target = 2, int(e_code.get() or 0)
            elif typ == "Mouse click":
                ev.action, ev.target = 1, int(e_code.get() or 0xF0)
            elif typ == "Mouse move":
                ev.action = 4
                xy = (e_xy.get() or "0 0").split()
                ev.p1 = int(xy[0]) if xy and xy[0] else 0
                ev.p2 = int(xy[1]) if len(xy) > 1 else 0
            macros = self.get_macros()
            if not macros:
                macros.append(macro_engine.Macro(name="Macro 1"))
            macros[self._macro_sel].events.append(ev)
            self.save_macros()
            self.mark_dirty()
            self.refresh_all()
            win.destroy()

        tk.Button(win, text="Insert", command=ok, bg="#3a4150",
                  fg="#e8e8e8").grid(row=4, column=0, columnspan=2, pady=8)

    def macro_play(self) -> None:
        macros = self.get_macros()
        if not macros:
            return
        mac = macros[self._macro_sel]
        try:
            self.get_player().play(mac)
            self.set_status(f"Playing {mac.name}")
        except Exception as e:
            self.set_status(f"play failed: {e}")

    def macro_repeat(self, mode: int) -> None:
        """REPEAT1/2/3 radios — mode 0/1/2 in the record header (blob byte)."""
        macros = self.get_macros()
        if not macros:
            return
        mac = macros[self._macro_sel]
        mac.b60 = (mac.b60 & 0xF8) | (mode + 1)
        self.save_macros()
        self.mark_dirty()
        self.set_status(f"{mac.name}: repeat mode {mode + 1}")

    # ------------------------------------------------------------- close
    def _on_close(self) -> None:
        if self._recording is not None:
            self._stop_record()
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
        self.destroy()

    # ----------------------------------------------------------- selftest
    def run_selftest(self) -> bool:
        names = []
        try:
            for i in range(4):
                self.show_page(i)
                self.update_idletasks()
                names.append(type(self._pages[i]).__name__)
            if self.cfg.profile_count < 1:
                raise AssertionError("profile_count is zero")
        except Exception:
            traceback.print_exc()
            print("SELFTEST FAILED")
            self.destroy()
            return False
        print("SELFTEST OK " + ",".join(names))
        self.destroy()
        return True


SkinApp._selftest = SkinApp.run_selftest


def _page_art(key: str) -> str:
    return {"main": "main", 1: "advanced", "perf": "advanced",
            "mac": "mac", "led": "led"}.get(key, key)


def _vk_of(key) -> int:
    """pynput key → rough Windows VK (good enough for macro capture)."""
    try:
        c = getattr(key, "char", None)
        if c and c.isalnum():
            return ord(c.upper())
        name = getattr(key, "name", "")
        table = {"space": 0x20, "enter": 0x0D, "esc": 0x1B, "tab": 0x09,
                 "backspace": 0x08, "shift": 0x10, "ctrl_l": 0xA2,
                 "ctrl_r": 0xA3, "alt_l": 0xA4, "alt_r": 0xA5,
                 "caps_lock": 0x14, "up": 0x26, "down": 0x28, "left": 0x25,
                 "right": 0x27, "delete": 0x2E, "home": 0x24, "end": 0x23}
        return table.get(name, 0)
    except Exception:
        return 0


# =====================================================================
# SkinPage — full-page canvas with state-composited backgrounds
# =====================================================================
class SkinPage(tk.Canvas):
    """One 1024x737 page. Hotspots are (x, y, w, h, kind, data, handlers);
    hover/press composite the control's rect from <art>_over/_down.jpg."""

    def __init__(self, app: SkinApp, key: str, art: str):
        super().__init__(app, width=WINDOW_W, height=WINDOW_H,
                         highlightthickness=0, bd=0, bg="#101319")
        self.app, self.key, self.art = app, key, art
        self.hotspots = []            # dicts: rect, kind, cb, hover
        self._bg = None
        self._normal_img = None
        self._over_cache = {}
        self._down_cache = {}
        self._hover = None
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        if Image is None:
            self.create_text(512, 300, text="Pillow required for the skin "
                             "(pip install pillow)", fill="#e8e8e8")

    # -- background compositing (CTagManager style) ----------------------
    def build_bg(self) -> None:
        if Image is None:
            return
        art = _page_art(self.art)
        n = _page_raw(art, "normal")
        if n is None:
            return
        self._normal_img = ImageTk.PhotoImage(n, master=self)
        self._bg = self.create_image(0, 0, image=self._normal_img, anchor="nw")
        self.tag_lower(self._bg)
        for hs in self.hotspots:
            if hs.get("hover"):
                r = hs["rect"]
                o = _page_raw(art, "over")
                d = _page_raw(art, "down")
                if o is not None:
                    comp = n.copy()
                    comp.paste(o.crop(r), r[:2])
                    self._over_cache[id(hs)] = ImageTk.PhotoImage(comp,
                                                                 master=self)
                if d is not None:
                    comp2 = n.copy()
                    comp2.paste(d.crop(r), r[:2])
                    self._down_cache[id(hs)] = ImageTk.PhotoImage(comp2,
                                                                 master=self)

    def _apply_state(self, hs, pressed: bool) -> None:
        if Image is None or self._bg is None:
            return
        if hs is None or not hs.get("hover"):
            self.itemconfig(self._bg, image=self._normal_img)
        elif pressed:
            self.itemconfig(self._bg, image=self._down_cache[id(hs)])
        else:
            self.itemconfig(self._bg, image=self._over_cache[id(hs)])

    # -- hotspot helpers ---------------------------------------------------
    def add(self, x, y, w, h, kind="click", cb=None, hover=True, data=None):
        hs = {"rect": (x, y, x + w, y + h), "kind": kind, "cb": cb,
              "hover": hover, "data": data or {}, "tag": f"hs{len(self.hotspots)}"}
        self.hotspots.append(hs)
        x0, y0, x1, y1 = hs["rect"]
        self.create_rectangle(x0, y0, x1, y1, fill="", outline="",
                              tags=(hs["tag"],))
        self.tag_bind(hs["tag"], "<Enter>", lambda e: self._enter(e, hs))
        self.tag_bind(hs["tag"], "<Leave>", lambda e: self._leave(e))
        if kind == "slider":
            self.tag_bind(hs["tag"], "<B1-Motion>",
                          lambda e: self._drag(e, hs))
        return hs

    def _drag(self, e, hs):
        hs["cb"](e.x, e.y, True) if hs["cb"] else None

    def _hit(self, x, y):
        for hs in self.hotspots:
            x0, y0, x1, y1 = hs["rect"]
            if x0 <= x <= x1 and y0 <= y <= y1:
                return hs
        return None

    def _enter(self, _e, hs):
        self._hover = hs
        self._apply_state(hs, False)

    def _leave(self, _e):
        self._hover = None
        self._apply_state(None, False)

    def _press(self, e):
        self._hover = self._hit(e.x, e.y) or self._hover
        if self._hover and self._hover.get("hover"):
            self._apply_state(self._hover, True)

    def _release(self, e):
        hs = self._hit(e.x, e.y)
        self._apply_state(hs, False)
        self._hover = hs
        if hs and hs["cb"]:
            if hs["kind"] == "slider":
                hs["cb"](e.x, e.y, False)
            else:
                hs["cb"]()

    # -- overlay text/shape helpers ----------------------------------------
    def clear_overlay(self):
        self.delete("ov")

    def text(self, x, y, s, size=10, fill="#e8e8e8", anchor="w",
             bold=False, font="DejaVu Sans"):
        return self.create_text(x, y, text=s, fill=fill, anchor=anchor,
                                font=(font, size, "bold" if bold else "normal"),
                                tags=("ov",))

    def rect(self, x, y, w, h, fill, outline=""):
        return self.create_rectangle(x, y, x + w, y + h, fill=fill,
                                     outline=outline, tags=("ov",))

    def knob(self, x_track, y_track, w_track, h_track, frac, color="#c9ccd1"):
        """Slider knob — a pill across the track like the original art."""
        x = x_track + int(frac * (w_track - 10))
        self.rect(x, y_track - 4, 10, h_track + 8, color)

    def draw_status(self, s):
        self.delete("status")
        self.create_text(512, WINDOW_H - 10, text=s, fill="#9fd6c0",
                         font=("DejaVu Sans", 9), tags=("status",))

    # -- per-page refresh (overridden below) --------------------------------
    def refresh(self):
        self.clear_overlay()


# =====================================================================
# Page 0 — Main / Buttons (skins/1_INI_EN/skin_main.ini [BUTTONPOS])
# =====================================================================
class MainPage(SkinPage):
    SLOT_XY = [(186, 234), (186, 309), (186, 383), (186, 458),
               (657, 234), (657, 309), (657, 383), (657, 458)]
    SLOT_WH = (200, 40)
    PROF_XY = [(24, 620), (117, 620), (208, 620), (300, 620)]

    def __init__(self, app):
        super().__init__(app, "main", "main")
        a = self.add
        a(946, 12, 20, 20, cb=self.app.iconify)                # MINIMIZE
        a(984, 12, 20, 20, cb=self.app._on_close)              # EXIT
        a(33, 66, 140, 48, cb=lambda: self.app.show_page(0))   # Button page
        a(203, 66, 140, 48, cb=lambda: self.app.show_page(2))  # Macro
        a(688, 66, 140, 48, cb=lambda: self.app.show_page(1))  # Performance
        a(852, 66, 140, 48, cb=lambda: self.app.show_page(3))  # Backlight
        a(700, 647, 140, 44, cb=self.app.on_apply)             # APPLY
        a(852, 647, 140, 44, cb=self.app.on_cancel)            # Cancel
        for i, (px, py) in enumerate(self.PROF_XY):            # profiles
            a(px, py, 67, 70,
              cb=lambda i=i: self.app.select_profile(i))
        a(421, 648, 50, 50, cb=self.app.on_import)             # import
        a(493, 648, 50, 50, cb=self.app.on_export)             # export
        a(560, 648, 50, 50, cb=self.app.on_reset)              # reset
        for i, (x, y) in enumerate(self.SLOT_XY):              # 8 assignments
            a(x, y, *self.SLOT_WH, cb=lambda i=i: self._assign(i))
        a(13, 523, 62, 56, cb=self._light)                     # Music-lighting
        self.build_bg()

    def _light(self):
        sec = f"Config{self.app.cfg.current_profile}"
        v = 0 if self.app.cfg.get_int(sec, "MODE_LIGHT", 0) else 1
        self.app.cfg.set(sec, "MODE_LIGHT", v)
        self.app.mark_dirty()
        self.refresh()
        self.app.set_status(f"Music-lighting {'on' if v else 'off'} (APPLY)")

    def _assign(self, idx):
        m = tk.Menu(self, tearoff=0, bg="#20242b", fg="#e8e8e8")
        sec = f"Config{self.app.cfg.current_profile}"
        cur = self.app.cfg.get_int(sec, f"K{idx}", 0)
        m.add_command(label=f"Button {idx + 1}: "
                            f"{config_store.FUN_NAMES_EN.get(cur, 'No Function')}",
                      state="disabled")
        m.add_separator()
        m.add_command(label="No Function", command=lambda: self._set(idx, 0))
        for code, name in FUN_LIST:
            m.add_command(label=f"{code:>2}  {name}",
                          command=lambda c=code: self._set(idx, c))
        macros = self.app.get_macros()
        if macros:
            mm = tk.Menu(m, tearoff=0, bg="#20242b", fg="#e8e8e8")
            for mi, mac in enumerate(macros):
                mm.add_command(label=_display_name(mac.name,
                                                   f"Macro {mi + 1}"),
                               command=lambda mi=mi: self._set(idx, 0x32 + mi))
            m.add_cascade(label="Hardware Macros", menu=mm)
        m.tk_popup(self.winfo_rootx() + self.SLOT_XY[idx][0],
                   self.winfo_rooty() + self.SLOT_XY[idx][1] + 20)

    def _set(self, idx, code):
        self.app.cfg.set(f"Config{self.app.cfg.current_profile}", f"K{idx}",
                         code)
        self.app.mark_dirty()
        self.refresh()

    def refresh(self):
        super().refresh()
        cfg = self.app.cfg
        prof = cfg.current_profile
        # nav captions (art shows empty pills)
        for x, label in ((33, "Button"), (203, "Macro"), (688, "Performance"),
                         (852, "Backlight")):
            self.text(x + 70, 90, label, anchor="center", size=11)
        self.text(770, 669, "Apply", anchor="center", size=12, bold=True)
        self.text(922, 669, "Cancel", anchor="center", size=12, bold=True)
        for i, (px, py) in enumerate(self.PROF_XY):
            # the hexagon art carries no captions (like the original); the
            # active slot is marked with a thin amber ring
            if i == prof:
                self.rect(px - 2, py - 2, 71, 74, fill="", outline="#ffbc07")
        for x, label in ((421, "Import"), (493, "Export"), (560, "Reset")):
            self.text(x + 25, 690, label, anchor="center", size=8)
        for i, (x, y) in enumerate(self.SLOT_XY):              # assignments
            code = cfg.get_int(f"Config{prof}", f"K{i}", 0)
            name = config_store.FUN_NAMES_EN.get(code, "No Function")
            self.text(x + 100, y + 20, name, anchor="center", size=10)


# =====================================================================
# Page 1 — Performance (skin_advance.ini)
# =====================================================================
class PerfPage(SkinPage):
    SLIDERS = [  # (label, track x,y,w,h, steps, ini key, show xy)
        ("Mouse Sensitivity", 135, 256, 292, 16, 11, "DPI_SPEED", (438, 247)),
        ("Scroll Speed", 135, 372, 292, 16, 11, "WHEEL_SPEED", (438, 364)),
        ("Double Click Speed", 135, 485, 292, 16, 300, "FIRE_TIME",
         (428, 480)),
    ]
    DPI_SLIDER = (570, 452, 314, 50)
    POLL_XY = [(564, 251), (654, 251), (745, 251), (835, 251)]
    EN_XY = [(576, 370), (632, 370), (689, 370), (745, 370), (802, 370),
             (858, 370)]
    SEL_XY = [(576, 400), (628, 400), (683, 400), (739, 400), (798, 400),
              (855, 400)]
    COL_XY = [(575, 428), (630, 428), (688, 428), (744, 428), (801, 428),
              (857, 428)]
    TXT_XY = [(573, 400), (628, 400), (683, 400), (741, 400), (798, 400),
              (855, 400)]

    def __init__(self, app):
        super().__init__(app, "perf", "advanced")
        sec = f"Config{app.cfg.current_profile}"
        for label, x, y, w, h, steps, key, _show in self.SLIDERS:
            self.add(x, y, w, h, kind="slider",
                     cb=lambda px, py, drag, key=key, steps=steps, x=x, w=w:
                     self._slide(key, steps, x, w, px, py, drag),
                     data={"steps": steps})
        for i, (x, y) in enumerate(self.POLL_XY):
            self.add(x, y, 64, 28, cb=lambda i=i: self._poll(i))
        for i, (x, y) in enumerate(self.EN_XY):
            self.add(x, y, 15, 15, cb=lambda i=i: self._dpi_en(i))
        for i, (x, y) in enumerate(self.SEL_XY):
            self.add(x, y, 56, 20, cb=lambda i=i: self._dpi_sel(i))
        for i, (x, y) in enumerate(self.COL_XY):
            self.add(x, y, 26, 5, cb=lambda i=i: self._dpi_col(i))
        self.add(*self.DPI_SLIDER, kind="slider",
                 cb=lambda px, py, drag: self._dpi_slide(px, drag))
        self.build_bg()

    def _sec(self):
        return f"Config{self.app.cfg.current_profile}"

    def _slide(self, key, steps, x0, w, px, _py, drag):
        v = max(0, min(steps - 1, round((px - x0) / w * (steps - 1))))
        sec = self._sec()
        old = self.app.cfg.get_int(sec, key, 0)
        if key == "FIRE_TIME":
            v = max(8, v)                      # app clamps min 8 ms
        if v != old or not drag:
            self.app.cfg.set(sec, key, v)
            self.app.mark_dirty()
            self.refresh()
            if key == "FIRE_TIME" and self.app.device is not None:
                try:                           # live 07 17 like the app
                    self.app.device.set_fire_time(v)
                except Exception:
                    pass

    def _dpi_slide(self, px, drag):
        x0, _y, w, _h = self.DPI_SLIDER
        v = max(0, min(22, round((px - x0) / w * 22)))
        sec = self._sec()
        cur = self.app.cfg.get_int(sec, "DPI_LEVEL", 1)
        self.app.cfg.set(sec, f"DPI_SET{cur}", v)
        self.app.mark_dirty()
        self.refresh()

    def _poll(self, i):
        self.app.cfg.set(self._sec(), "USB_SPEED", i)
        self.app.mark_dirty()
        self.refresh()
        self.app.set_status(
            f"Polling rate {('125 Hz', '250 Hz', '500 Hz', '1000 Hz')[i]}"
            " — written to onboard memory on APPLY")

    def _dpi_en(self, i):
        sec = self._sec()
        self.app.cfg.set(sec, f"DPI_SET_EN{i}",
                         0 if self.app.cfg.get_int(sec, f"DPI_SET_EN{i}", 0)
                         else 1)
        self.app.mark_dirty()
        self.refresh()

    def _dpi_sel(self, i):
        if self.app.cfg.get_int(self._sec(), f"DPI_SET_EN{i}", 0):
            self.app.cfg.set(self._sec(), "DPI_LEVEL", i)
            self.app.mark_dirty()
            self.refresh()

    def _dpi_col(self, i):
        sec = self._sec()
        cur = self.app.cfg.get_int(sec, f"DPI{i}_R", 0) * 17, \
            self.app.cfg.get_int(sec, f"DPI{i}_G", 0) * 17, \
            self.app.cfg.get_int(sec, f"DPI{i}_B", 0) * 17
        rgb = colorchooser.askcolor(color=cur, parent=self,
                                    title=f"DPI stage {i + 1} color")
        if rgb and rgb[0]:
            r, g, b = (max(0, min(15, round(c / 17))) for c in rgb[0])
            self.app.cfg.set(sec, f"DPI{i}_R", r)
            self.app.cfg.set(sec, f"DPI{i}_G", g)
            self.app.cfg.set(sec, f"DPI{i}_B", b)
            self.app.mark_dirty()
            self.refresh()
            if self.app.device is not None:    # live 07 14 like FUN_0041bb60
                try:
                    self.app.device.set_dpi_color(
                        self.app.cfg.get_int(sec, "DPI_LEVEL", 0), r, g, b)
                except Exception:
                    pass

    def refresh(self):
        super().refresh()
        cfg = self.app.cfg
        sec = self._sec()
        dev = self.app.device
        for label, x, y, w, h, steps, key, show in self.SLIDERS:
            self.text(x, y - 40, label, size=10)
            v = cfg.get_int(sec, key, 0)
            self.knob(x, y, w, h, v / (steps - 1))
            txt = f"{v} ms" if key == "FIRE_TIME" else str(v)
            self.text(show[0] + 20, show[1] + 9, txt, anchor="center", size=10)
        for i, (x, y) in enumerate(self.POLL_XY):     # polling selection box
            sel = cfg.get_int(sec, "USB_SPEED", 0) == i
            if sel:
                self.rect(x - 2, y - 2, 68, 32, fill="",
                          outline="#ffbc07")
        cur = cfg.get_int(sec, "DPI_LEVEL", 1)
        for i, (x, y) in enumerate(self.EN_XY):       # dpi enable checkboxes
            on = cfg.get_int(sec, f"DPI_SET_EN{i}", 0)
            self.rect(x, y, 15, 15, fill="#101319", outline="#8a8f98")
            if on:
                self.text(x + 7, y + 8, "x", anchor="center", size=9,
                          fill="#ffbc07")
        for i, (x, y) in enumerate(self.SEL_XY):
            dpi_i = device_dpi_index(cfg.get_int(sec, f"DPI_SET{i}", 0))
            if cfg.get_int(sec, f"DPI_SET_EN{i}", 0):
                import device as _device
                val = _device.Phantom2Device.DPI_VALUES[dpi_i]
                self.text(x + 28, y + 10, str(val), anchor="center", size=9,
                          fill="#ffbc07" if i == cur else "#e8e8e8")
        for i, (x, y) in enumerate(self.COL_XY):
            r = cfg.get_int(sec, f"DPI{i}_R", 0)
            g = cfg.get_int(sec, f"DPI{i}_G", 0)
            b = cfg.get_int(sec, f"DPI{i}_B", 0)
            self.rect(x, y, 26, 5,
                      fill=f"#{_rgb(r):02x}{_rgb(g):02x}{_rgb(b):02x}",
                      outline="#444")
        x0, y, w, _h = self.DPI_SLIDER
        self.knob(x0, y, w, 6, cur / 5)               # stage selector marks


def device_dpi_index(v: int) -> int:
    import device as _device
    return _device.Phantom2Device.dpi_index_from_ini(v)


# =====================================================================
# Page 2 — Macro (skin_mac.ini)
# =====================================================================
class MacPage(SkinPage):
    PANELS = [(38, 197, 202, 319), (280, 197, 202, 319), (520, 197, 202, 319)]

    def __init__(self, app):
        super().__init__(app, "mac", "mac")
        self.add(38, 517, 205, 32, cb=self.app.macro_record)
        self.add(280, 517, 205, 32, cb=self.app.macro_insert)
        self.add(218, 531, 22, 18, cb=self.app.macro_play)     # ▶ panel 1
        self.add(460, 531, 22, 18, cb=self.app.macro_play)     # ▶ panel 2
        for i, y in enumerate((186, 226, 262)):
            self.add(752, y, 20, 20, cb=lambda i=i: self.app.macro_repeat(i))
        for pi, (x, y, w, h) in enumerate(self.PANELS):
            self.add(x, y, w, h, cb=lambda px, py, pi=pi: self._pick(pi, py))
        self.build_bg()
        e = tk.Entry(self, bg="#101319", fg="#e8e8e8", insertbackground="#fff",
                     relief="flat", justify="center")
        e.insert(0, "1")
        e.bind("<FocusOut>", self._times)
        e.bind("<Return>", self._times)
        self.create_window(944 + 36, 262 + 10, window=e, width=72, height=20,
                           tags=("ov",))
        self._times_entry = e

    def _times(self, _e=None):
        try:
            n = int(self._times_entry.get() or 1)
        except ValueError:
            n = 1
        macros = self.app.get_macros()
        if macros:
            macros[self.app._macro_sel].w62 = max(1, min(255, n))
            self.app.save_macros()
            self.app.mark_dirty()

    def _pick(self, panel, py):
        row = max(0, (py - 197 - 6) // 18)
        if panel == 0:
            macros = self.app.get_macros()
            self.app._macro_sel = min(row, max(0, len(macros) - 1))
            self.app._event_sel = -1
        elif panel == 1:
            self.app._event_sel = row
        self.refresh()

    def refresh(self):
        super().refresh()
        self.text(56, 166, "Macro List", size=10)
        self.text(292, 166, "Key in macro", size=10)
        self.text(580, 166, "Led parameters in macro", size=10)
        self.text(140, 533, "Record", anchor="center", size=11, bold=True)
        self.text(382, 533, "Insert Event", anchor="center", size=11,
                  bold=True)
        for i, (y, label) in enumerate((
                (196, "Cycle until the key released"),
                (236, "Cycle until the key clicked again"),
                (272, "Specified cycle times"))):
            self.text(776, y + 10, label, size=9)
        macros = self.app.get_macros()
        x, y, w, h = self.PANELS[0]
        self.rect(x, y, w, h, fill="#0c0e12", outline="#3a4150")
        for i, mac in enumerate(macros[:16]):
            self.text(x + 8, y + 10 + i * 18,
                      _display_name(mac.name, f"Macro {i + 1}"), size=9,
                      fill="#ffbc07" if i == self.app._macro_sel else "#e8e8e8")
        if not macros:
            self.text(x + 8, y + 12, "(no macros — Insert Event to create)",
                      size=8, fill="#9aa0a8")
        x, y, w, h = self.PANELS[1]
        self.rect(x, y, w, h, fill="#0c0e12", outline="#3a4150")
        if macros:
            mac = macros[self.app._macro_sel]
            for i, ev in enumerate(mac.events[:16]):
                self.text(x + 8, y + 10 + i * 18,
                          f"{i}: {macro_event_text(ev)}", size=9,
                          fill="#ffbc07" if i == self.app._event_sel
                          else "#e8e8e8")
            if not mac.events:
                self.text(x + 8, y + 12, "(empty — Record or Insert Event)",
                          size=8, fill="#9aa0a8")
        x, y, w, h = self.PANELS[2]
        self.rect(x, y, w, h, fill="#0c0e12", outline="#3a4150")
        self.text(x + 8, y + 12, "(LED events)", size=8, fill="#9aa0a8")
        mac = macros[self.app._macro_sel] if macros else None
        mode = (mac.b60 & 7) - 1 if mac else 0
        for i, y in enumerate((186, 226, 262)):       # repeat radios
            self.rect(752, y, 20, 20, fill="#0c0e12", outline="#8a8f98")
            if i == mode:
                self.rect(758, y + 6, 8, 8, fill="#ffbc07", outline="")
        self._times_entry.delete(0, "end")
        self._times_entry.insert(0, str(mac.w62 if mac else 1))


def macro_event_text(ev) -> str:
    if ev.action == 1:
        return f"press {describe_target(ev.target)} wait {ev.delay_ms}ms"
    if ev.action == 2:
        return f"release {describe_target(ev.target)} wait {ev.delay_ms}ms"
    if ev.action == 4:
        return f"move X{ev.p1:+d} Y{ev.p2:+d} wait {ev.delay_ms}ms"
    if ev.action in (3, 6):
        return f"DPI/param t{ev.target} wait {ev.delay_ms}ms"
    return "nop"


def describe_target(t: int) -> str:
    names = {0xF0: "L-click", 0xF1: "M-click", 0xF2: "R-click",
             0xF3: "Wheel up", 0xF4: "Wheel down"}
    return names.get(t, f"VK {t:#04x}" if t else "-")


# =====================================================================
# Page 3 — Backlight / LED (skin_color.ini)
# =====================================================================
class LedPage(SkinPage):
    CHIP_XY = [(632, 289), (666, 289), (700, 289), (733, 289), (767, 289),
               (800, 289), (834, 289)]
    EN_XY = [(634, 326), (668, 326), (701, 326), (735, 326), (769, 326),
             (802, 326), (836, 326)]
    REACT_EN = [(66, 225), (304, 225), (204, 274), (53, 400), (54, 361),
                (341, 377), (334, 414), (29, 300)]
    REACT_TYPE = [(84, 218), (325, 218), (224, 266), (72, 392), (72, 353),
                  (359, 369), (347, 409), (53, 295)]
    DIRS = [(615, 466, 0, "Clockwise"), (753, 466, 1, "Anti Clockwise"),
            (615, 488, 2, "Two way"), (753, 488, 3, "Overwrite")]

    def __init__(self, app):
        super().__init__(app, "led", "led")
        self.add(637, 225, 202, 25, cb=self._mode_menu)
        for i, (x, y) in enumerate(self.CHIP_XY):
            self.add(x, y, 19, 18, cb=lambda i=i: self._chip(i))
        for i, (x, y) in enumerate(self.EN_XY):
            self.add(x, y, 15, 15, cb=lambda i=i: self._chip_en(i))
        self.add(662, 380, 169, 14, kind="slider",
                 cb=lambda px, py, d: self._slide("LED_BRIGHT", 7,
                                                  662, 169, px, d))
        self.add(662, 407, 169, 14, kind="slider",
                 cb=lambda px, py, d: self._slide("LED_CYCTIME", 6,
                                                  662, 169, px, d))
        self.add(615, 443, 13, 13, cb=self._symmetry)
        for x, y, val, _label in self.DIRS:
            self.add(x, y, 12, 12, cb=lambda val=val: self._direc(val))
        for i, (x, y) in enumerate(self.REACT_EN):
            self.add(x, y, 14, 14, cb=lambda i=i: self._react_en(i))
        for i, (x, y) in enumerate(self.REACT_TYPE):
            self.add(x, y, 145, 22, cb=lambda i=i: self._react_type(i))
        self.build_bg()

    def _sec(self):
        return f"Config{self.app.cfg.current_profile}"

    def _mode_menu(self):
        m = tk.Menu(self, tearoff=0, bg="#20242b", fg="#e8e8e8")
        cur = self.app.cfg.get_int(self._sec(), "LED_TYPE", 0)
        for i, name in enumerate(LED_MODES):
            m.add_command(label=f"{i:>2}  {name}" + ("  <-" if i == cur else ""),
                          command=lambda i=i: self._mode(i))
        m.tk_popup(self.winfo_rootx() + 637,
                   self.winfo_rooty() + 225 + 25)

    def _mode(self, i):
        self.app.cfg.set(self._sec(), "LED_TYPE", i)
        self.app.mark_dirty()
        self.refresh()
        self._live_13()

    def _live_13(self):
        """Stage-color/mode change sends 07 13 immediately (FUN_0041bb60)."""
        if self.app.device is None:
            return
        cfg = self.app.cfg
        sec = self._sec()
        try:
            self.app.device.set_led_effect(
                cfg.get_int(sec, "LED_TYPE", 0), auto=True,
                direction=cfg.get_int(sec, "LED_FEATURE_DIREC", 0),
                speed_idx=max(0, min(6, 7 - cfg.get_int(sec, "LED_BRIGHT",
                                                       0))),
                cycle=cfg.get_int(sec, "LED_CYCTIME", 2))
        except Exception:
            pass

    def _chip(self, i):
        sec = self._sec()
        cur = (self.app.cfg.get_int(sec, f"LED_USER{i}_R", 0) * 17,
               self.app.cfg.get_int(sec, f"LED_USER{i}_G", 0) * 17,
               self.app.cfg.get_int(sec, f"LED_USER{i}_B", 0) * 17)
        rgb = colorchooser.askcolor(color=cur, parent=self,
                                    title=f"Cycle color {i + 1}")
        if rgb and rgb[0]:
            r, g, b = (max(0, min(15, round(c / 17))) for c in rgb[0])
            self.app.cfg.set(sec, f"LED_USER{i}_R", r)
            self.app.cfg.set(sec, f"LED_USER{i}_G", g)
            self.app.cfg.set(sec, f"LED_USER{i}_B", b)
            self.app.mark_dirty()
            self.refresh()

    def _chip_en(self, i):
        sec = self._sec()
        en = self.app.cfg.get_int(sec, "CYC_7COL_EN", 127)
        self.app.cfg.set(sec, "CYC_7COL_EN", (1 << i) ^ en)
        self.app.mark_dirty()
        self.refresh()

    def _slide(self, key, steps, x0, w, px, _drag):
        v = max(0, min(steps - 1, round((px - x0) / w * (steps - 1))))
        self.app.cfg.set(self._sec(), key, v)
        self.app.mark_dirty()
        self.refresh()
        self._live_13()

    def _symmetry(self):
        sec = self._sec()
        self.app.cfg.set(sec, "LED_FEATURE_SYMMETRY",
                         0 if self.app.cfg.get_int(sec, "LED_FEATURE_SYMMETRY",
                                                   0) else 1)
        self.app.mark_dirty()
        self.refresh()
        self._live_13()

    def _direc(self, val):
        self.app.cfg.set(self._sec(), "LED_FEATURE_DIREC", val)
        self.app.mark_dirty()
        self.refresh()
        self._live_13()

    def _react_en(self, i):
        sec = self._sec()
        self.app.cfg.set(sec, f"LED_REACT_EN{i + 1}",
                         0 if self.app.cfg.get_int(sec, f"LED_REACT_EN{i + 1}",
                                                   0) else 1)
        self.app.mark_dirty()
        self.refresh()

    def _react_type(self, i):
        m = tk.Menu(self, tearoff=0, bg="#20242b", fg="#e8e8e8")
        for j, name in enumerate(LED_MODES):
            m.add_command(label=name, command=lambda j=j: self._react_set(i, j))
        x, y = self.REACT_TYPE[i]
        m.tk_popup(self.winfo_rootx() + x, self.winfo_rooty() + y + 22)

    def _react_set(self, i, j):
        self.app.cfg.set(self._sec(), f"LED_REACT_TYPE{i + 1}", j)
        self.app.mark_dirty()
        self.refresh()

    def refresh(self):
        super().refresh()
        cfg = self.app.cfg
        sec = self._sec()
        led_type = cfg.get_int(sec, "LED_TYPE", 0)
        self.text(637 + 101, 237, LED_MODES[led_type] if led_type <
                  len(LED_MODES) else f"Mode {led_type}",
                  anchor="center", size=10)
        for i, (x, y) in enumerate(self.CHIP_XY):
            r = cfg.get_int(sec, f"LED_USER{i}_R", 0)
            g = cfg.get_int(sec, f"LED_USER{i}_G", 0)
            b = cfg.get_int(sec, f"LED_USER{i}_B", 0)
            self.rect(x, y, 19, 18,
                      fill=f"#{_rgb(r):02x}{_rgb(g):02x}{_rgb(b):02x}",
                      outline="#444")
        en = cfg.get_int(sec, "CYC_7COL_EN", 127)
        for i, (x, y) in enumerate(self.EN_XY):
            self.rect(x, y, 15, 15, fill="#101319", outline="#8a8f98")
            if en & (1 << i):
                self.text(x + 7, y + 8, "x", anchor="center", size=9,
                          fill="#ffbc07")
        self.text(605, 385, "Brightness", size=9)
        self.knob(662, 380, 169, 14,
                  cfg.get_int(sec, "LED_BRIGHT", 0) / 6)
        self.text(629, 412, "Speed", size=9)
        self.knob(662, 407, 169, 14,
                  cfg.get_int(sec, "LED_CYCTIME", 2) / 5)
        self.text(642, 449, "Symmetry", size=9)
        if cfg.get_int(sec, "LED_FEATURE_SYMMETRY", 0):
            self.text(621, 450, "x", anchor="center", size=9, fill="#ffbc07")
        for x, y, val, label in self.DIRS:
            self.text(x + 25, y + 6, label, size=9)
            sel = cfg.get_int(sec, "LED_FEATURE_DIREC", 0) == val
            self.rect(x, y, 12, 12, fill="#0c0e12", outline="#8a8f98")
            if sel:
                self.rect(x + 3, y + 3, 6, 6, fill="#ffbc07", outline="")
        for i, (x, y) in enumerate(self.REACT_EN):
            on = cfg.get_int(sec, f"LED_REACT_EN{i + 1}", 0)
            self.rect(x, y, 14, 14, fill="#101319", outline="#8a8f98")
            if on:
                self.text(x + 7, y + 8, "x", anchor="center", size=9,
                          fill="#ffbc07")
            tx, ty = self.REACT_TYPE[i]
            self.rect(tx, ty, 145, 22, fill="#0c0e12", outline="#3a4150")
            self.text(tx + 72, ty + 11, LED_MODES[
                cfg.get_int(sec, f"LED_REACT_TYPE{i + 1}", 0)],
                anchor="center", size=8)


# =====================================================================
# SkinApp page construction glue
# =====================================================================
def _build_pages(self: SkinApp):
    self._pages = {
        0: MainPage(self),
        1: PerfPage(self),
        2: MacPage(self),
        3: LedPage(self),
    }


SkinApp._build_pages = _build_pages
