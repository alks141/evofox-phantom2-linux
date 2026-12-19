#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pages.py — the four setting pages of the EvoFox Phantom 2 Linux port.

Rebuilt from the decompiled "Gaming Mouse 3.0.exe" UI (see
analysis/research/ui_map.md §2.1–2.4):

  ButtonPage      — skin_main.ini BUTTON01..08 + [FUN_STRING] codes 1..41
  PerformancePage — skin_advance.ini: 6 DPI stages, polling rate, speeds
  MacroPage       — skin_mac.ini: macro list / event timeline editor
  LedPage         — skin_color.ini: 16 effects, 7 user colors, brightness

Every page writes straight through ctx.cfg (the GBK INI mirror, compatible
with the Windows app) and only flips ctx.dirty; Apply pushes the mirror to
the device (or saves the INI in demo mode), Cancel reloads it from disk.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import config_store
import keymap
import macro_engine
import skin as skin_mod

try:
    from PIL import Image, ImageTk  # optional: scaling of the original art
except ImportError:
    Image = None
    ImageTk = None

# --- palette -----------------------------------------------------------------
BG = "#1a1d23"
FRAME_BG = "#20242b"
ENTRY_BG = "#2a2f38"
FG = "#e8e8e8"
FG_DIM = "#9aa5b1"
ACCENT = "#e5383b"
SELECT_BG = "#3a4048"

HEADING = ("DejaVu Sans", 12, "bold")
NORMAL = ("DejaVu Sans", 9)

# --- shared data (from the original resources) --------------------------------
CPI_VALUES = [200, 400, 600, 800, 1000, 1200, 1600, 2000, 2400, 3200, 4000, 4800]

# ui_map.md §2.3 LanguageText [UniqueName_LED] — 16 effects, order = LED_TYPE 0..15
LED_EFFECTS = [
    "DPI Breathing Effect", "Cycle Breathing Effect", "Light On",
    "Flowing Water Effect", "Mono Water Effect", "Comet Streak", "Neon",
    "Ambilight", "Flicker", "Star Trek", "Ripple", "Enraptured",
    "Button Response", "LED Off", "Single Color Breathing Effect",
    "Cycle Color",
]

# polling-rate radios: USB_SPEED stored value 0..3
POLLING_RATES = [("125 Hz", 0), ("250 Hz", 1), ("500 Hz", 2), ("1000 Hz", 3)]

# [FUN_STRING] codes 1..41 from skin_main.ini (config_store.FUN_NAMES_EN)
FUN_CHOICES = [(config_store.FUN_NAMES_EN[c], c) for c in sorted(config_store.FUN_NAMES_EN)]
FUN_NAMES = [n for n, _ in FUN_CHOICES]
NAME_TO_CODE = dict(FUN_CHOICES)
LEFT_CLICK_NAME = config_store.FUN_NAMES_EN[1]

# macro-editor key targets (Windows VK codes stored in the .dat files)
VK_CHOICES = [
    ("Left Button", macro_engine.VK_MOUSE_L),
    ("Middle Button", macro_engine.VK_MOUSE_M),
    ("Right Button", macro_engine.VK_MOUSE_R),
    ("Wheel Up", macro_engine.VK_MOUSE_WU),
    ("Wheel Down", macro_engine.VK_MOUSE_WD),
    ("L-Ctrl", 0xA2), ("L-Shift", 0xA0), ("L-Alt", 0xA4), ("L-Win", 0x5B),
    ("R-Ctrl", 0xA3), ("R-Shift", 0xA1), ("R-Alt", 0xA5), ("R-Win", 0x5C),
    ("Enter", 0x0D), ("Escape", 0x1B), ("Space", 0x20), ("Tab", 0x09),
    ("BackSpace", 0x08), ("Delete", 0x2E), ("Insert", 0x2D),
    ("Home", 0x24), ("End", 0x23), ("Page Up", 0x21), ("Page Down", 0x22),
    ("Left", 0x25), ("Up", 0x26), ("Right", 0x27), ("Down", 0x28),
    ("Caps", 0x14), ("Num Lock", 0x90),
]
VK_CHOICES += [(chr(c), c) for c in range(0x30, 0x3A)]      # 0-9
VK_CHOICES += [(chr(c), c) for c in range(0x41, 0x5B)]      # A-Z
VK_CHOICES += [(f"F{i}", 0x70 + i - 1) for i in range(1, 13)]  # F1..F12
VK_NAME = dict(VK_CHOICES)
VK_ACTIONS = [("press", 1), ("release", 2), ("move", 4)]
ACTION_NAME = {1: "press", 2: "release", 4: "move"}
MOVE_NAME = keymap.describe_vk(macro_engine.VK_MOVE)        # "Move"

WARNING_LEFT = 'At least one button must be configured as "Left Click"!'
MAX_MACROS = macro_engine.MAX_SLOTS
MSG_TOO_MANY = "Only can save up to 12 macro groups !"
MSG_EMPTY_NAME = "The name cannot be empty!"


# --- dark theme ----------------------------------------------------------------
def apply_dark_style(root: tk.Misc) -> None:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure(".", background=BG, foreground=FG, fieldbackground=ENTRY_BG,
                    bordercolor="#3a4048", lightcolor=FRAME_BG, darkcolor=BG,
                    troughcolor=ENTRY_BG, focuscolor=ACCENT, font=NORMAL)
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=FG)
    style.configure("Dim.TLabel", background=BG, foreground=FG_DIM)
    style.configure("Warn.TLabel", background=BG, foreground=ACCENT)
    style.configure("P2.TButton", background=FRAME_BG, foreground=FG,
                    padding=(10, 5), borderwidth=1, focusthickness=1)
    style.map("P2.TButton", background=[("active", SELECT_BG), ("pressed", "#454c56")],
              foreground=[("disabled", "#5a626c")])
    style.configure("Apply.TButton", background=ACCENT, foreground="#ffffff",
                    padding=(14, 5), borderwidth=0)
    style.map("Apply.TButton", background=[("active", "#ff5a5d"), ("pressed", "#c22e31")])
    style.map("TCombobox",
              fieldbackground=[("readonly", ENTRY_BG), ("disabled", ENTRY_BG)],
              foreground=[("readonly", FG), ("disabled", "#5a626c")],
              arrowcolor=[("readonly", FG)])
    style.configure("TCombobox", fieldbackground=ENTRY_BG, background=FRAME_BG,
                    foreground=FG, arrowcolor=FG, bordercolor="#3a4048")
    style.configure("TSpinbox", fieldbackground=ENTRY_BG, background=FRAME_BG,
                    foreground=FG, arrowcolor=FG, bordercolor="#3a4048", width=5)
    style.configure("Panel.TLabelframe", background=FRAME_BG, foreground=FG,
                    bordercolor="#3a4048", relief="flat")
    style.configure("Panel.TLabelframe.Label", background=FRAME_BG,
                    foreground="#7fd1b9", font=NORMAL)
    style.configure("P2.Treeview", background=ENTRY_BG, fieldbackground=ENTRY_BG,
                    foreground=FG, rowheight=22, bordercolor="#3a4048")
    style.configure("P2.Treeview.Heading", background=FRAME_BG, foreground=FG,
                    relief="flat")
    style.map("P2.Treeview",
              background=[("selected", SELECT_BG)],
              foreground=[("selected", "#ffffff")])
    style.configure("P2.Vertical.TScrollbar", background=FRAME_BG,
                    troughcolor=BG, bordercolor=BG, arrowcolor=FG)


# --- skinned buttons -------------------------------------------------------------
class ScaledSkin:
    """Presents one skin image set rescaled for a small button.

    Delegates to skin.Skin (skin.py stays untouched); the page backgrounds
    (main_/advanced_/mac_/led_*.jpg are full 1024x737 art) become tab-sized
    thumbnails. If Pillow or the file is missing, photo() returns None and
    SkinnedButton degrades to a text-only canvas.
    """

    def __init__(self, skin: "skin_mod.Skin", name: str, width: int, height: int):
        self.skin, self.name = skin, name
        self.w, self.h = width, height
        self._photos: dict = {}

    def size(self, name: str = ""):
        return (self.w, self.h)

    def photo(self, widget, name: str = "", state: str = "normal"):
        if Image is None:
            return None
        key = f"{self.name}.{state}"
        if key in self._photos:
            return self._photos[key]
        pil = self.skin.raw(self.name, state)
        if pil is None:
            return None
        # shipped main_mask.jpg is uniformly black (= fully transparent under
        # the original luminance-mask rule); such art would vanish, so fall
        # back to the unmasked image for small decorative buttons.
        if pil.mode == "RGBA" and pil.getextrema()[3][0] == 0:
            try:
                import os
                pil = Image.open(os.path.join(
                    self.skin.dir, f"{self.name}_{state}.jpg")).convert("RGB")
            except Exception:
                return None
        img = pil.resize((self.w, self.h), Image.LANCZOS)
        photo = ImageTk.PhotoImage(img, master=widget)
        self._photos[key] = photo
        return photo


def make_button(master, ctx, art: str, text: str, command, size=(150, 42)):
    """SkinnedButton with original art; plain ttk.Button if art is missing."""
    sk = getattr(ctx, "skin", None)
    if sk is not None and sk.size(art) != (0, 0):
        try:
            return skin_mod.SkinnedButton(
                master, ScaledSkin(sk, art, *size), art,
                text=text, command=command, bg=FRAME_BG)
        except Exception:
            pass  # fall through to the plain button
    return ttk.Button(master, text=text, command=command, style="P2.TButton")


# --- page base ---------------------------------------------------------------------
class Page(tk.Frame):
    """Base class: (re)builds all widgets from ctx.cfg on reload()."""

    title = ""

    def __init__(self, parent, ctx):
        super().__init__(parent, bg=BG)
        self.ctx = ctx
        self._loading = True   # change-traces stay silent while widgets load
        self.build()
        self._loading = False

    def reload(self):
        for w in self.winfo_children():
            w.destroy()
        self._loading = True
        self.build()
        self._loading = False

    def profile(self) -> int:
        return self.ctx.cfg.current_profile

    def build(self):
        raise NotImplementedError


def _panel(parent, text: str) -> ttk.Labelframe:
    return ttk.Labelframe(parent, text=text, style="Panel.TLabelframe", padding=10)


# --- CJK display safety -----------------------------------------------------
# The shipped constMacro.dat macro names are Chinese (复制, 粘贴, ...). On a real
# desktop Tk renders them via Xft/fontconfig; on a bare Xvfb (core fonts only)
# they would draw as blanks. Detect once and mask non-renderable glyphs for
# DISPLAY ONLY — the stored names always keep the original characters.
_CJK_OK = None


def _cjk_renderable(root) -> bool:
    global _CJK_OK
    if _CJK_OK is None:
        try:
            import tkinter.font as tkfont
            fo = tkfont.Font(root=root, family="Noto Sans SC", size=9)
            _CJK_OK = fo.measure("\u590d") > 0 and fo.measure("A") > 0
        except Exception:
            _CJK_OK = False
    return _CJK_OK


def display_text(name: str, root) -> str:
    if not name:
        return ""
    if _cjk_renderable(root):
        return name
    return "".join(ch if ord(ch) < 0x2E80 else "?" for ch in name)


# ===================================================================================
# 1. ButtonPage — skin_main.ini BUTTON01..08 + FUN_STRING dropdowns
# ===================================================================================
class ButtonPage(Page):
    title = "Button"

    def build(self):
        prof = self.profile()
        codes = self.ctx.cfg.button_functions(prof)

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(head, text="Button", font=HEADING, bg=BG, fg=FG).pack(side="left")
        tk.Label(head, text=f"  profile: {self.ctx.cfg.profile_name(prof)}",
                 bg=BG, fg=FG_DIM).pack(side="left")
        tk.Label(head, text="Button 9 (K8) is the hardware Fire key",
                 bg=BG, fg=FG_DIM).pack(side="right")

        panel = _panel(self, "Button functions  (config.ini [Config%d] K0..K10)" % prof)
        panel.pack(fill="both", expand=True, padx=12, pady=6)

        self._combo_vars = {}
        grid = tk.Frame(panel, bg=FRAME_BG)
        grid.pack(padx=6, pady=6)
        for i in range(8):
            key = f"K{i}"
            code = codes.get(key, 0)
            name = config_store.FUN_NAMES_EN.get(code, f"Code {code}") if code else "(unused)"
            tk.Label(grid, text=f"Button {i + 1}  ({key})", width=14, anchor="w",
                     bg=FRAME_BG, fg=FG).grid(row=i, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=name)
            cb = ttk.Combobox(grid, textvariable=var, values=FUN_NAMES,
                              state="readonly", width=30, style="TCombobox")
            cb.grid(row=i, column=1, sticky="w", pady=3, padx=(8, 0))
            cb.bind("<<ComboboxSelected>>",
                    lambda e, k=key, v=var: self._set_fun(k, v.get()))
            self._combo_vars[key] = var

        # K8: Fire key (fixed by the hardware matrix)
        code8 = codes.get("K8", 14)
        tk.Label(grid, text="Button 9  (K8)", width=14, anchor="w",
                 bg=FRAME_BG, fg=FG).grid(row=8, column=0, sticky="w", pady=3)
        tk.Label(grid, text=config_store.FUN_NAMES_EN.get(code8, "Fire"),
                 width=30, anchor="w", bg=FRAME_BG, fg=ACCENT).grid(
            row=8, column=1, sticky="w", padx=(8, 0), pady=3)
        tk.Label(grid, text="K9/K10 are internal (LED switch / spare) and keep their stored codes.",
                 bg=FRAME_BG, fg=FG_DIM, font=("DejaVu Sans", 8)).grid(
            row=9, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self._warn = tk.Label(self, text=WARNING_LEFT, bg=BG, fg=ACCENT, font=NORMAL)
        self._warn.pack(anchor="w", padx=16, pady=(2, 10))
        self._check_warning(codes)

    def _set_fun(self, key: str, name: str):
        code = NAME_TO_CODE.get(name, 0)
        self.ctx.cfg.set_button_function(self.profile(), key, code)
        self.ctx.mark_dirty()
        self._check_warning(self.ctx.cfg.button_functions(self.profile()))

    def _check_warning(self, codes: dict):
        """Mirror the original LBWarning dialog: one button must stay Left Click."""
        if any(c == 1 for c in codes.values()):
            self._warn.config(text="", fg=BG)
        else:
            self._warn.config(text=WARNING_LEFT, fg=ACCENT)


# ===================================================================================
# 2. PerformancePage — skin_advance.ini
# ===================================================================================
class PerformancePage(Page):
    title = "Performance"

    def build(self):
        prof = self.profile()
        sec = f"Config{prof}"
        cfg = self.ctx.cfg

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(head, text="Performance", font=HEADING, bg=BG, fg=FG).pack(side="left")
        tk.Label(head, text=f"  profile: {cfg.profile_name(prof)}",
                 bg=BG, fg=FG_DIM).pack(side="left")

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=6)
        left = _panel(body, "DPI stages")
        left.pack(side="left", fill="both", expand=True, anchor="n")
        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0), anchor="n")

        # --- 6 DPI stages -------------------------------------------------------
        header = tk.Frame(left, bg=FRAME_BG)
        header.pack(fill="x")
        for col, cap in enumerate(("#", "On", "CPI", "R", "G", "B")):
            tk.Label(header, text=cap, width=6 if col < 2 else 8, anchor="w",
                     bg=FRAME_BG, fg=FG_DIM).grid(row=0, column=col, sticky="w")
        self._dpi_vars = []
        table = cfg.dpi_table(prof)
        for i in range(6):
            row = table[i] if i < len(table) else {"dpi": 0, "enabled": False, "rgb": (0, 0, 15)}
            fr = tk.Frame(left, bg=FRAME_BG)
            fr.pack(fill="x", pady=2)
            tk.Label(fr, text=f"{i + 1}", width=6, anchor="w", bg=FRAME_BG,
                     fg=FG).pack(side="left")
            en = tk.BooleanVar(value=bool(row["enabled"]))
            tk.Checkbutton(fr, variable=en, command=lambda i=i, e=en: self._write_dpi(i),
                           bg=FRAME_BG, fg=FG, activebackground=FRAME_BG,
                           activeforeground=FG, highlightthickness=0,
                           selectcolor=ENTRY_BG).pack(side="left", padx=(0, 4))
            dpi = tk.StringVar(value=str(row["dpi"]))
            cb = ttk.Combobox(fr, textvariable=dpi, values=[str(v) for v in CPI_VALUES],
                              state="readonly", width=8, style="TCombobox")
            cb.pack(side="left", padx=(2, 10))
            cb.bind("<<ComboboxSelected>>",
                    lambda e, i=i, v=dpi: self._write_dpi(i))
            rgb_vars = []
            for ch, val in zip("RGB", row["rgb"]):
                v = tk.IntVar(value=int(val))
                sp = ttk.Spinbox(fr, from_=0, to=15, textvariable=v, width=4,
                                 style="TSpinbox",
                                 command=lambda i=i, vv=v: self._write_dpi(i))
                sp.pack(side="left", padx=2)
                sp.bind("<KeyRelease>", lambda e, i=i, vv=v: self._write_dpi(i))
                rgb_vars.append(v)
            chip = tk.Label(fr, text="  ", width=3, bg="#000000", relief="flat")
            chip.pack(side="left", padx=(8, 0))
            self._dpi_vars.append({"en": en, "dpi": dpi, "rgb": rgb_vars,
                                   "frame": fr, "chip": chip})
            self._paint_chip(i, row["rgb"])

        # --- active DPI stage ------------------------------------------------------
        active = _panel(right, "Active DPI stage (DPI_LEVEL)")
        active.pack(fill="x", pady=(0, 8))
        self._dpi_level = tk.IntVar(value=cfg.get_int(sec, "DPI_LEVEL", 0))
        rowf = tk.Frame(active, bg=FRAME_BG)
        rowf.pack(anchor="w")
        for i in range(6):
            tk.Radiobutton(rowf, text=str(i + 1), value=i, variable=self._dpi_level,
                           command=lambda: self._write("DPI_LEVEL", self._dpi_level.get()),
                           bg=FRAME_BG, fg=FG, activebackground=FRAME_BG,
                           activeforeground=FG, highlightthickness=0,
                           selectcolor=ENTRY_BG).pack(side="left", padx=6)

        # --- polling rate -----------------------------------------------------------
        poll = _panel(right, "Polling rate (USB_SPEED)")
        poll.pack(fill="x", pady=(0, 8))
        self._usb_speed = tk.IntVar(value=cfg.get_int(sec, "USB_SPEED", 2))
        rowf = tk.Frame(poll, bg=FRAME_BG)
        rowf.pack(anchor="w")
        for label, val in POLLING_RATES:
            tk.Radiobutton(rowf, text=label, value=val, variable=self._usb_speed,
                           command=lambda: self._write("USB_SPEED", self._usb_speed.get()),
                           bg=FRAME_BG, fg=FG, activebackground=FRAME_BG,
                           activeforeground=FG, highlightthickness=0,
                           selectcolor=ENTRY_BG).pack(side="left", padx=6)

        # --- sliders ------------------------------------------------------------------
        speeds = _panel(right, "Speeds")
        speeds.pack(fill="x", pady=(0, 8))
        for cap, key, cur in (("Mouse sensitivity (DPI_SPEED)",
                               "DPI_SPEED", cfg.get_int(sec, "DPI_SPEED", 5)),
                              ("Scroll speed (WHEEL_SPEED)",
                               "WHEEL_SPEED", cfg.get_int(sec, "WHEEL_SPEED", 2))):
            tk.Label(speeds, text=cap, bg=FRAME_BG, fg=FG).pack(anchor="w")
            var = tk.IntVar(value=max(1, min(11, cur)))
            sc = tk.Scale(speeds, from_=1, to=11, orient="horizontal", variable=var,
                          showvalue=True, length=260, bg=FRAME_BG, fg=FG,
                          highlightthickness=0, troughcolor=ENTRY_BG,
                          activebackground=SELECT_BG, sliderrelief="flat",
                          command=lambda v, k=key: self._write(k, int(float(v))))
            sc.pack(anchor="w")

        dbl = _panel(right, "Double click speed (FIRE_TIME)")
        dbl.pack(fill="x")
        self._fire_time = tk.IntVar(value=cfg.get_int(sec, "FIRE_TIME", 50))
        sp = ttk.Spinbox(dbl, from_=0, to=300, textvariable=self._fire_time,
                         width=6, style="TSpinbox", command=self._write_fire)
        sp.pack(anchor="w", pady=4)
        sp.bind("<KeyRelease>", lambda e: self._write_fire())
        tk.Label(dbl, text="ms  (0..300)", bg=FRAME_BG, fg=FG_DIM).pack(anchor="w")

    # -- writers ------------------------------------------------------------------
    def _write(self, key: str, value):
        if self._loading:
            return
        self.ctx.cfg.set(f"Config{self.profile()}", key, value)
        self.ctx.mark_dirty()

    def _write_fire(self):
        if self._loading:
            return
        try:
            v = max(0, min(300, int(self._fire_time.get())))
        except (tk.TclError, ValueError):
            return
        self._write("FIRE_TIME", v)

    def _write_dpi(self, idx: int):
        if self._loading:
            return
        row = self._dpi_vars[idx]
        try:
            dpi = int(row["dpi"].get() or 0)
            rgb = tuple(max(0, min(15, int(v.get()))) for v in row["rgb"])
        except (tk.TclError, ValueError):
            return
        self.ctx.cfg.set_dpi(self.profile(), idx, dpi, bool(row["en"].get()), rgb)
        self.ctx.mark_dirty()
        self._paint_chip(idx, rgb)

    def _paint_chip(self, idx: int, rgb):
        """DPI_COLOR0-5 swatch (4-bit 0..15 channels)."""
        try:
            chip = self._dpi_vars[idx]["chip"]
        except (IndexError, KeyError):
            return
        if chip is not None:
            chip.config(bg="#%02x%02x%02x" % tuple(max(0, min(15, c)) * 17 for c in rgb))


# ===================================================================================
# 3. MacroPage — skin_mac.ini
# ===================================================================================
class EventDialog(tk.Toplevel):
    """Insert/Edit-event dialog (mirror of the original MacVkAndText editor)."""

    def __init__(self, master, event: "macro_engine.MacroEvent | None", on_ok):
        super().__init__(master)
        self.title("Insert event")
        self.configure(bg=FRAME_BG)
        self.resizable(False, False)
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.on_ok = on_ok

        ev = event
        action0 = ev.action if ev and ev.action in (1, 2, 4) else 1
        target0 = ev.target if ev else macro_engine.VK_MOUSE_L
        delay0 = ev.delay_ms if ev else 0

        tk.Label(self, text="Action", bg=FRAME_BG, fg=FG).grid(row=0, column=0, sticky="w", padx=10, pady=(12, 2))
        self.action_var = tk.StringVar(value=ACTION_NAME.get(action0, "press"))
        ac = ttk.Combobox(self, textvariable=self.action_var,
                          values=[n for n, _ in VK_ACTIONS], state="readonly",
                          width=16, style="TCombobox")
        ac.grid(row=0, column=1, sticky="ew", padx=10, pady=(12, 2))

        tk.Label(self, text="Key", bg=FRAME_BG, fg=FG).grid(row=1, column=0, sticky="w", padx=10, pady=2)
        names = [n for n, _ in VK_CHOICES]
        tname = keymap.describe_vk(target0)
        if target0 == macro_engine.VK_MOVE:
            tname = MOVE_NAME
        extra = tname not in VK_NAME and tname != MOVE_NAME
        if extra:
            names = names + [tname]
            VK_NAME[tname] = target0
        self.key_var = tk.StringVar(value=tname)
        self.key_cb = ttk.Combobox(self, textvariable=self.key_var, values=names,
                                   state="readonly", width=16, style="TCombobox")
        self.key_cb.grid(row=1, column=1, sticky="ew", padx=10, pady=2)

        tk.Label(self, text="X delta", bg=FRAME_BG, fg=FG).grid(row=2, column=0, sticky="w", padx=10, pady=2)
        self.x_var = tk.IntVar(value=ev.p1 if ev else 0)
        self.x_sp = ttk.Spinbox(self, from_=-32768, to=32767, textvariable=self.x_var,
                                width=8, style="TSpinbox")
        self.x_sp.grid(row=2, column=1, sticky="w", padx=10, pady=2)

        tk.Label(self, text="Y delta", bg=FRAME_BG, fg=FG).grid(row=3, column=0, sticky="w", padx=10, pady=2)
        self.y_var = tk.IntVar(value=ev.p2 if ev else 0)
        self.y_sp = ttk.Spinbox(self, from_=-32768, to=32767, textvariable=self.y_var,
                                width=8, style="TSpinbox")
        self.y_sp.grid(row=3, column=1, sticky="w", padx=10, pady=2)

        tk.Label(self, text="Delay (ms)", bg=FRAME_BG, fg=FG).grid(row=4, column=0, sticky="w", padx=10, pady=2)
        self.delay_var = tk.IntVar(value=max(0, min(65535, delay0)))
        self.delay_sp = ttk.Spinbox(self, from_=0, to=65535, textvariable=self.delay_var,
                                    width=8, style="TSpinbox")
        self.delay_sp.grid(row=4, column=1, sticky="w", padx=10, pady=2)

        btns = tk.Frame(self, bg=FRAME_BG)
        btns.grid(row=5, column=0, columnspan=2, sticky="e", padx=10, pady=(10, 12))
        ttk.Button(btns, text="OK", style="Apply.TButton", command=self._ok).pack(side="left", padx=4)
        ttk.Button(btns, text="Cancel", style="P2.TButton", command=self.destroy).pack(side="left")

        def _sync(*_):
            moving = self.action_var.get() == "move"
            st = "disabled" if moving else "readonly"
            self.key_cb.config(state=st)
            for sp in (self.x_sp, self.y_sp):
                sp.config(state="normal" if moving else "disabled")
            if moving:
                self.key_var.set(MOVE_NAME)
        ac.bind("<<ComboboxSelected>>", _sync)
        _sync()
        self.bind("<Escape>", lambda e: self.destroy())
        self.wait_window(self)

    def _ok(self):
        try:
            action = dict(VK_ACTIONS)[self.action_var.get()]
            if action == 4:
                target, p1, p2 = macro_engine.VK_MOVE, int(self.x_var.get()), int(self.y_var.get())
                p1 = max(-32768, min(32767, p1))
                p2 = max(-32768, min(32767, p2))
            else:
                target = VK_NAME.get(self.key_var.get())
                if target is None:
                    return
                p1 = p2 = 0
            delay = max(0, min(65535, int(self.delay_var.get())))
        except (tk.TclError, ValueError):
            return
        # keep the original event tuple semantics: action/target/p1/p2/delay_ms
        self.on_ok(macro_engine.MacroEvent(action=action, target=target & 0xFF,
                                           p1=p1, p2=p2, delay_ms=delay))
        self.destroy()


class MacroPage(Page):
    title = "Macro"

    COLS = ("action", "key", "x", "y", "delay")

    def build(self):
        self.macros = self.ctx.get_macros()

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(head, text="Macro", font=HEADING, bg=BG, fg=FG).pack(side="left")
        tk.Label(head, text=f"  {macro_engine.__name__} · data/constMacro.dat · max {MAX_MACROS} groups",
                 bg=BG, fg=FG_DIM).pack(side="left")

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=6)

        # --- left: macro list ------------------------------------------------------
        left = _panel(body, "Macro list")
        left.pack(side="left", fill="y", padx=(0, 10))
        self.mac_list = tk.Listbox(left, width=24, height=16, bg=ENTRY_BG, fg=FG,
                                   selectbackground=SELECT_BG, selectforeground="#fff",
                                   highlightthickness=0, relief="flat",
                                   font=NORMAL, exportselection=False)
        self.mac_list.pack(fill="both", expand=True)
        self.mac_list.bind("<<ListboxSelect>>", lambda e: self._show_macro())
        bl = tk.Frame(left, bg=FRAME_BG)
        bl.pack(fill="x", pady=(8, 0))
        ttk.Button(bl, text="New", style="P2.TButton",
                   command=self._new_macro).pack(side="left", padx=(0, 6))
        ttk.Button(bl, text="Delete", style="P2.TButton",
                   command=self._del_macro).pack(side="left")

        # --- right: detail -----------------------------------------------------------
        right = _panel(body, "Macro detail")
        right.pack(side="left", fill="both", expand=True)

        nrow = tk.Frame(right, bg=FRAME_BG)
        nrow.pack(fill="x", pady=(0, 6))
        tk.Label(nrow, text="Name", bg=FRAME_BG, fg=FG).pack(side="left")
        self.name_var = tk.StringVar()
        self.name_entry = tk.Entry(nrow, textvariable=self.name_var, width=26,
                                   bg=ENTRY_BG, fg=FG, insertbackground=FG,
                                   relief="flat", highlightthickness=1,
                                   font=NORMAL,
                                   highlightbackground="#3a4048", highlightcolor=ACCENT)
        self.name_entry.pack(side="left", padx=8)
        ttk.Button(nrow, text="Rename", style="P2.TButton",
                   command=self._rename).pack(side="left")

        tvf = tk.Frame(right, bg=FRAME_BG)
        tvf.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tvf, columns=self.COLS, show="headings",
                                 height=11, style="P2.Treeview",
                                 selectmode="browse")
        for col, cap, w, anchor in (("action", "Action", 70, "w"),
                                    ("key", "Key", 120, "w"),
                                    ("x", "X", 70, "e"),
                                    ("y", "Y", 70, "e"),
                                    ("delay", "Delay ms", 90, "e")):
            self.tree.heading(col, text=cap)
            self.tree.column(col, width=w, anchor=anchor)
        vsb = ttk.Scrollbar(tvf, orient="vertical", command=self.tree.yview,
                            style="P2.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="left", fill="y")

        erow = tk.Frame(right, bg=FRAME_BG)
        erow.pack(fill="x", pady=(8, 0))
        for cap, fn in (("Insert Event", self._insert_event),
                        ("Edit Event", self._edit_event),
                        ("Delete Event", self._delete_event)):
            ttk.Button(erow, text=cap, style="P2.TButton", command=fn).pack(side="left", padx=(0, 6))

        frow = tk.Frame(right, bg=FRAME_BG)
        frow.pack(fill="x", pady=(8, 0))
        ttk.Button(frow, text="Save to File", style="P2.TButton",
                   command=self._save_file).pack(side="left", padx=(0, 6))
        ttk.Button(frow, text="Test Play", style="P2.TButton",
                   command=self._test_play).pack(side="left", padx=(0, 6))
        ttk.Button(frow, text="Stop", style="P2.TButton",
                   command=self._stop_play).pack(side="left")
        self.ev_count = tk.Label(frow, text="", bg=FRAME_BG, fg=FG_DIM)
        self.ev_count.pack(side="right")

        self._fill_list()
        if self.macros:
            self.mac_list.selection_set(0)
            self._show_macro()

    # -- helpers ------------------------------------------------------------------
    def _selected_index(self):
        sel = self.mac_list.curselection()
        return sel[0] if sel else None

    def _current_macro(self):
        i = self._selected_index()
        return self.macros[i] if i is not None and i < len(self.macros) else None

    def _fill_list(self):
        self.mac_list.delete(0, "end")
        for i, m in enumerate(self.macros):
            self.mac_list.insert("end", self._list_label(i, m))

    def _list_label(self, i: int, m: "macro_engine.Macro") -> str:
        disp = display_text(m.name, self)
        if not disp.strip():
            return f"Macro {i + 1}"
        if disp != m.name:
            return f"Macro {i + 1}. {disp}"   # CJK masked by the current X server
        return disp

    def _show_macro(self):
        m = self._current_macro()
        self.tree.delete(*self.tree.get_children())
        if m is None:
            self.name_var.set("")
            self.ev_count.config(text="")
            return
        # show the masked name when the X server lacks CJK glyphs; _rename
        # guards against writing the mask back into the stored name
        self.name_var.set(display_text(m.name, self))
        for ev in m.events:
            action = ACTION_NAME.get(ev.action, f"type {ev.action}")
            if ev.action == 4:
                key = MOVE_NAME
                x, y = str(ev.p1), str(ev.p2)
            else:
                key = keymap.describe_vk(ev.target)
                x = y = ""
            self.tree.insert("", "end", values=(action, key, x, y, ev.delay_ms))
        self.ev_count.config(text=f"{len(m.events)} events")

    # -- macro list actions ----------------------------------------------------------
    def _new_macro(self):
        if len(self.macros) >= MAX_MACROS:
            self.ctx.set_status(MSG_TOO_MANY)
            return
        n = 1
        names = {m.name for m in self.macros}
        while f"Macro {n}" in names:
            n += 1
        self.macros.append(macro_engine.Macro(name=f"Macro {n}"))
        self._fill_list()
        self.mac_list.selection_set(len(self.macros) - 1)
        self._show_macro()
        self.ctx.mark_dirty()
        self.ctx.set_status(f"New macro created ({len(self.macros)}/{MAX_MACROS})")

    def _del_macro(self):
        i = self._selected_index()
        if i is None:
            return
        del self.macros[i]
        self._fill_list()
        if self.macros:
            self.mac_list.selection_set(max(0, min(i, len(self.macros) - 1)))
        self._show_macro()
        self.ctx.mark_dirty()
        self.ctx.set_status("Macro deleted (use Save to File to persist)")

    def _rename(self):
        m = self._current_macro()
        if m is None:
            return
        name = self.name_var.get().strip()
        if not name:
            self.ctx.set_status(MSG_EMPTY_NAME)
            return
        if name == display_text(m.name, self).strip() and name != m.name:
            # entry shows the CJK mask (headless X server) — keep the real name
            self.ctx.set_status(f"Name unchanged ({m.name!r} — CJK not renderable here)")
            return
        m.name = name[:30]                      # 30 UTF-16 chars in the .dat record
        self._fill_list()
        sel = self._selected_index()
        if sel is not None:
            self.mac_list.selection_clear(0, "end")
            self.mac_list.selection_set(sel)
        self.ctx.mark_dirty()
        self.ctx.set_status(f"Renamed to {m.name!r}")

    # -- event actions -----------------------------------------------------------------
    def _insert_event(self):
        m = self._current_macro()
        if m is None:
            return
        sel = self.tree.selection()
        at = self.tree.index(sel[0]) + 1 if sel else len(m.events)

        def apply(ev):
            m.events.insert(min(at, macro_engine.MAX_EVENTS), ev)
            self._show_macro()
            self.ctx.mark_dirty()
        EventDialog(self, None, apply)

    def _edit_event(self):
        m = self._current_macro()
        if m is None:
            return
        sel = self.tree.selection()
        if not sel:
            self.ctx.set_status("Select an event row first")
            return
        idx = self.tree.index(sel[0])
        ev = m.events[idx]

        def apply(new_ev):
            # preserve original event tuple semantics (action/target/p1/p2/delay_ms)
            m.events[idx] = new_ev
            self._show_macro()
            self.ctx.mark_dirty()
        EventDialog(self, ev, apply)

    def _delete_event(self):
        m = self._current_macro()
        if m is None:
            return
        sel = self.tree.selection()
        if not sel:
            return
        del m.events[self.tree.index(sel[0])]
        self._show_macro()
        self.ctx.mark_dirty()

    # -- file / playback ---------------------------------------------------------------
    def _save_file(self):
        try:
            macro_engine.save_macro_file(self.ctx.macro_path, self.macros)
        except Exception as e:
            self.ctx.set_status(f"Save failed: {e}")
            return
        self.ctx.set_status(f"Saved {len(self.macros)} macros to {self.ctx.macro_path}")

    def _test_play(self):
        m = self._current_macro()
        if m is None or not m.events:
            self.ctx.set_status("Select a macro with events to play")
            return
        try:
            player = self.ctx.get_player()
        except Exception as e:
            self.ctx.set_status(f"Playback backend unavailable: {e}")
            return
        player.play(m, cycles=1)
        self.ctx.set_status(f"Playing {m.name!r} ({len(m.events)} events, 1 cycle)")

    def _stop_play(self):
        if not self.ctx.player_started:
            self.ctx.set_status("Playback not started")
            return
        try:
            self.ctx.get_player().stop()
            self.ctx.set_status("Playback stopped")
        except Exception as e:
            self.ctx.set_status(f"Stop failed: {e}")


# ===================================================================================
# 4. LedPage — skin_color.ini
# ===================================================================================
class LedPage(Page):
    title = "Backlight"

    def build(self):
        prof = self.profile()
        cfg = self.ctx.cfg
        st = cfg.led_state(prof)
        sec = f"Config{prof}"

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(head, text="Backlight", font=HEADING, bg=BG, fg=FG).pack(side="left")
        tk.Label(head, text=f"  profile: {cfg.profile_name(prof)}",
                 bg=BG, fg=FG_DIM).pack(side="left")

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=6)
        left = _panel(body, "LED effect (LED_TYPE)")
        left.pack(side="left", fill="y", padx=(0, 10))
        self.fx_list = tk.Listbox(left, width=32, height=16, bg=ENTRY_BG, fg=FG,
                                  selectbackground=SELECT_BG, selectforeground="#fff",
                                  highlightthickness=0, relief="flat",
                                  font=NORMAL, exportselection=False)
        for name in LED_EFFECTS:
            self.fx_list.insert("end", name)
        self.fx_list.pack(fill="both", expand=True)
        self.fx_list.bind("<<ListboxSelect>>", self._on_fx)
        idx = st["type"] if 0 <= st["type"] < len(LED_EFFECTS) else 0
        self.fx_list.selection_set(idx)
        self.fx_list.see(idx)

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        # --- sliders (side by side to keep the page inside 620 px) -----------------
        adj = _panel(right, "Adjust")
        adj.pack(fill="x", pady=(0, 8))
        slider_row = tk.Frame(adj, bg=FRAME_BG)
        slider_row.pack(anchor="w")
        self._bright = tk.IntVar(value=max(0, min(15, st["bright"])))
        col = tk.Frame(slider_row, bg=FRAME_BG)
        col.pack(side="left", padx=(0, 14))
        tk.Label(col, text="Brightness (LED_BRIGHT)", bg=FRAME_BG, fg=FG).pack(anchor="w")
        tk.Scale(col, from_=0, to=15, orient="horizontal", variable=self._bright,
                 showvalue=True, length=180, width=14, bg=FRAME_BG, fg=FG,
                 highlightthickness=0, troughcolor=ENTRY_BG,
                 activebackground=SELECT_BG, sliderrelief="flat",
                 command=lambda v: self._write("LED_BRIGHT", int(float(v)))).pack(anchor="w")
        self._speed = tk.IntVar(value=max(0, min(15, st["cycle_time"])))
        col = tk.Frame(slider_row, bg=FRAME_BG)
        col.pack(side="left")
        tk.Label(col, text="Speed (LED_CYCTIME)", bg=FRAME_BG, fg=FG).pack(anchor="w")
        tk.Scale(col, from_=0, to=15, orient="horizontal", variable=self._speed,
                 showvalue=True, length=180, width=14, bg=FRAME_BG, fg=FG,
                 highlightthickness=0, troughcolor=ENTRY_BG,
                 activebackground=SELECT_BG, sliderrelief="flat",
                 command=lambda v: self._write("LED_CYCTIME", int(float(v)))).pack(anchor="w")

        # --- 7 user colors -----------------------------------------------------------
        cols = _panel(right, "User colors (LED_USER0..6)")
        cols.pack(fill="both", expand=True, pady=(0, 8))
        self._color_vars = []
        mask = st["cyc_7col_en"]
        for i in range(7):
            row = tk.Frame(cols, bg=FRAME_BG)
            row.pack(fill="x", pady=1)
            en = tk.BooleanVar(value=bool((mask >> i) & 1))
            tk.Checkbutton(row, variable=en, command=lambda i=i, e=en: self._write_color_en(i, e),
                           bg=FRAME_BG, fg=FG, activebackground=FRAME_BG,
                           activeforeground=FG, highlightthickness=0,
                           selectcolor=ENTRY_BG).pack(side="left")
            tk.Label(row, text=f"Color {i + 1}", width=9, anchor="w",
                     bg=FRAME_BG, fg=FG).pack(side="left")
            vals = []
            for ch, val in zip("RGB", st["user_colors"][i]):
                v = tk.IntVar(value=max(0, min(15, int(val))))
                sp = ttk.Spinbox(row, from_=0, to=15, textvariable=v, width=4,
                                 style="TSpinbox",
                                 command=lambda i=i, vv=v: self._write_color(i))
                sp.pack(side="left", padx=2)
                sp.bind("<KeyRelease>", lambda e, i=i, vv=v: self._write_color(i))
                vals.append(v)
            chip = tk.Label(row, text="  ", width=3, bg="#000000", relief="flat")
            chip.pack(side="left", padx=(8, 0))
            self._color_vars.append({"en": en, "rgb": vals, "chip": chip, "row": row})
            self._update_chip(i)

        # --- reactive per-button lighting (optional extra) -----------------------------
        react = _panel(right, "Reactive lighting per button (LED_REACT_EN0..8)")
        react.pack(fill="x")
        rf = tk.Frame(react, bg=FRAME_BG)
        rf.pack(anchor="w")
        self._react_vars = []
        for i in range(9):
            v = tk.BooleanVar(value=bool(cfg.get_int(sec, f"LED_REACT_EN{i}", 0)))
            tk.Checkbutton(rf, text=f"B{i + 1}", variable=v,
                           command=lambda i=i, vv=v: self._write(f"LED_REACT_EN{i}", int(vv.get())),
                           bg=FRAME_BG, fg=FG, activebackground=FRAME_BG,
                           activeforeground=FG, highlightthickness=0,
                           selectcolor=ENTRY_BG).pack(side="left", padx=4)
            self._react_vars.append(v)

    # -- writers --------------------------------------------------------------------
    def _write(self, key: str, value):
        if self._loading:
            return
        self.ctx.cfg.set(f"Config{self.profile()}", key, value)
        self.ctx.mark_dirty()

    def _on_fx(self, _event=None):
        sel = self.fx_list.curselection()
        if sel:
            self._write("LED_TYPE", sel[0])

    def _write_color(self, i: int):
        if self._loading:
            return
        try:
            rgb = tuple(max(0, min(15, int(v.get()))) for v in self._color_vars[i]["rgb"])
        except (tk.TclError, ValueError):
            return
        sec = f"Config{self.profile()}"
        for ch, val in zip(("R", "G", "B"), rgb):
            self.ctx.cfg.set(sec, f"LED_USER{i}_{ch}", val)
        self.ctx.mark_dirty()
        self._update_chip(i)

    def _write_color_en(self, i: int, var):
        if self._loading:
            return
        sec = f"Config{self.profile()}"
        mask = self.ctx.cfg.get_int(sec, "CYC_7COL_EN", 127)
        mask = (mask | (1 << i)) if var.get() else (mask & ~(1 << i))
        self._write("CYC_7COL_EN", mask & 0x7F)

    def _update_chip(self, i: int):
        row = self._color_vars[i]
        try:
            rgb = tuple(max(0, min(15, int(v.get()))) for v in row["rgb"])
        except (tk.TclError, ValueError):
            return
        row["chip"].config(bg="#%02x%02x%02x" % tuple(c * 17 for c in rgb))


PAGE_CLASSES = [ButtonPage, PerformancePage, MacroPage, LedPage]
