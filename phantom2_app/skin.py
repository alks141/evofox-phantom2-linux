#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
skin.py — loader for the ORIGINAL bitmap skin of "Gaming Mouse 3.0.exe".

The Windows app draws its whole UI from skins/*.jpg triples
(<name>_normal/_over/_down.jpg, optional <name>_mask.jpg). We reuse the very
same files extracted from the EXE, so the Linux port keeps the original look:

  * normal  — rest state
  * over    — hover state
  * down    — pressed state
  * mask    — luminance alpha mask (white = opaque, black = transparent),
              composited with Pillow when available

This mirrors the app's CTagManager/skin rendering; button coordinates come
from skins/1_INI_EN/skin_main.ini [BUTTONPOS] entries (ported per page).
"""
from __future__ import annotations

import os

try:
    from PIL import Image, ImageTk  # Pillow: masks + compositing
except ImportError:  # fall back to Tk photo (JPG/PNG supported natively in Tk 8.6+)
    Image = None
    ImageTk = None

import tkinter as tk


class Skin:
    """Directory-backed skin image cache."""

    def __init__(self, skins_dir: str):
        self.dir = skins_dir
        self._cache: dict[str, tk.PhotoImage] = {}
        self._pil: dict[str, object] = {}

    def _path(self, name: str, state: str) -> str:
        return os.path.join(self.dir, f"{name}_{state}.jpg")

    def raw(self, name: str, state: str = "normal"):
        """PIL image (RGB) for compositing; None if Pillow missing / no file."""
        key = f"{name}.{state}"
        if key in self._pil:
            return self._pil[key]
        if Image is None:
            return None
        p = self._path(name, state)
        if not os.path.exists(p):
            self._pil[key] = None
            return None
        img = Image.open(p).convert("RGB")
        mask_p = os.path.join(self.dir, f"{name}_mask.jpg")
        if os.path.exists(mask_p):
            mask = Image.open(mask_p).convert("L").point(lambda a: 255 if a >= 128 else 0)
            img = img.convert("RGBA")
            img.putalpha(mask)
        self._pil[key] = img
        return img

    def photo(self, widget: tk.Misc, name: str, state: str = "normal"):
        """tk.PhotoImage, cache-keyed to widget's toplevel for refcounting."""
        key = f"{name}.{state}"
        if key in self._cache:
            return self._cache[key]
        pil = self.raw(name, state)
        if pil is not None:
            photo = ImageTk.PhotoImage(pil, master=widget)
        else:
            try:
                photo = tk.PhotoImage(widget, file=self._path(name, state))
            except Exception:
                photo = None
        if photo is not None:
            self._cache[key] = photo
        return photo

    def size(self, name: str) -> tuple[int, int]:
        pil = self.raw(name, "normal")
        if pil is not None:
            return pil.size
        return (0, 0)


class SkinnedButton(tk.Canvas):
    """Canvas-based button rendering the original *_normal/_over/_down art."""

    def __init__(self, master, skin: Skin, name: str, text: str = "",
                 command=None, width=None, height=None, bg="#20242b",
                 label_color="#e8e8e8", **kw):
        w, h = skin.size(name)
        if not (w and h):
            w, h = width or 120, height or 40
        super().__init__(master, width=w, height=h, highlightthickness=0,
                         bg=bg, bd=0, **kw)
        self.skin, self.name, self.text = skin, name, text
        self.command = command
        self._state = "normal"
        self._label_color = label_color
        self._draw()
        self.bind("<Enter>", lambda e: self._set_state("over"))
        self.bind("<Leave>", lambda e: self._set_state("normal"))
        self.bind("<ButtonPress-1>", lambda e: self._set_state("down"))
        self.bind("<ButtonRelease-1>", self._release)

    def _set_state(self, st):
        self._state = st
        self._draw()

    def _release(self, e):
        if 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self._set_state("normal")
            if self.command:
                self.command()

    def _draw(self):
        self.delete("all")
        photo = self.skin.photo(self, self.name, self._state)
        if photo is not None:
            self.create_image(0, 0, image=photo, anchor="nw")
        if self.text:
            self.create_text(self.winfo_reqwidth() // 2,
                             self.winfo_reqheight() // 2,
                             text=self.text, fill=self._label_color,
                             font=("DejaVu Sans", 9))
