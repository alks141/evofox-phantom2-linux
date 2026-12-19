#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
inject.py — Linux input injection for macro playback, dual-backend.

Backends:
  * UInputBackend  (primary)  — virtual keyboard+mouse through /dev/uinput.
        Kernel-level injection: identical behaviour on X11 and native Wayland
        sessions (compositor sees it like a real device). Requires write access
        to /dev/uinput — install 99-phantom2.rules or run the setup script.
  * XTestBackend   (fallback) — X11 XTest extension via libX11 ctypes.
        Works on X11 sessions and under XWayland, but cannot reach native
        Wayland clients. Auto-selected only when uinput is unavailable and
        the session is X11.

The original Windows app injects macros with SendInput()/keybd_event; this
module is the Linux equivalent used by macro_engine playback.
"""
from __future__ import annotations

import ctypes
import fcntl
import os
import struct
import time

from keymap import (BTN_BACK, BTN_EXTRA, BTN_FORWARD, BTN_LEFT, BTN_MIDDLE,
                    BTN_RIGHT, BTN_SIDE, KEY_COMPOSE, KEY_LEFTMETA,
                    KEY_RIGHTMETA, is_mouse_vk, vk_to_keycode)

EV_SYN, EV_KEY, EV_REL = 0x00, 0x01, 0x02
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0, 1, 6, 8

_UINPUT = "/dev/uinput"
# ioctls (linux/uinput.h)
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
# struct uinput_user_dev: name[80] + bustype/vendor/product/version(u16 x4)
# + ff_effects_max(s32) + absmin/absmax/absfuzz/absflat (64 x s32 each)
_UINPUT_USER_DEV = struct.Struct("80sHHHHi" + "i" * 256)
BUS_USB = 0x03


class UInputBackend:
    """Virtual uinput keyboard + relative mouse. Works on X11 and Wayland."""

    name = "uinput"

    def __init__(self):
        self.fd_k = self._create_device(
            "phantom2-vkbd", keys=True, rels=())
        self.fd_m = self._create_device(
            "phantom2-vmouse", keys=False,
            rels=(REL_X, REL_Y, REL_WHEEL, REL_HWHEEL),
            mouse_buttons=True)
        self._pressed: set = set()

    @staticmethod
    def available() -> bool:
        try:
            return os.access(_UINPUT, os.W_OK)
        except OSError:
            return False

    def _create_device(self, name, keys, rels, mouse_buttons=False):
        fd = os.open(_UINPUT, os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
            fcntl.ioctl(fd, UI_SET_EVBIT, EV_SYN)
            if mouse_buttons:
                for btn in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE,
                            BTN_SIDE, BTN_EXTRA, BTN_FORWARD, BTN_BACK):
                    fcntl.ioctl(fd, UI_SET_KEYBIT, btn)
            if keys:
                for code in range(1, 248):
                    fcntl.ioctl(fd, UI_SET_KEYBIT, code)
            for rel in rels:
                fcntl.ioctl(fd, UI_SET_RELBIT, rel)
            dev = _UINPUT_USER_DEV.pack(
                name.encode()[:79], BUS_USB, 0x1992, 0xA825, 0x0001, 0,
                *([0] * 256))
            os.write(fd, dev)
            fcntl.ioctl(fd, UI_DEV_CREATE)
        except Exception:
            os.close(fd)
            raise
        return fd

    def _emit(self, fd, ev_type, code, value):
        # input_event on 64-bit: timeval(2 x i64) + u16 type + u16 code + s32 value
        t = time.time()
        sec = int(t)
        usec = int((t - sec) * 1_000_000)
        os.write(fd, struct.pack("qqHHi", sec, usec, ev_type, code, value))

    def _emit_m(self, ev_type, code, value):
        self._emit(self.fd_m, ev_type, code, value)

    def _emit_k(self, code, value):
        self._emit(self.fd_k, EV_KEY, code, value)

    # --- public API -------------------------------------------------------
    def key(self, keycode: int, is_press: bool):
        val = 1 if is_press else 0
        if is_press:
            self._pressed.add(keycode)
        else:
            self._pressed.discard(keycode)
        self._emit_k(keycode, val)
        self._emit(self.fd_k, EV_SYN, 0, 0)

    def button(self, btn: int, is_press: bool):
        val = 1 if is_press else 0
        if is_press:
            self._pressed.add(btn)
        else:
            self._pressed.discard(btn)
        self._emit_m(EV_KEY, btn, val)
        self._emit_m(EV_SYN, 0, 0)

    def move(self, dx: int, dy: int):
        if dx:
            self._emit_m(EV_REL, REL_X, dx)
        if dy:
            self._emit_m(EV_REL, REL_Y, dy)
        self._emit_m(EV_SYN, 0, 0)

    def wheel(self, direction: str):
        val = 1 if direction == "wheel_up" else -1
        self._emit_m(EV_REL, REL_WHEEL, val)
        self._emit_m(EV_SYN, 0, 0)

    def release_all(self):
        for code in list(self._pressed):
            if code >= 0x100:
                self.button(code, False)
            else:
                self.key(code, False)

    def close(self):
        for fd in (self.fd_k, self.fd_m):
            try:
                fcntl.ioctl(fd, UI_DEV_DESTROY)
                os.close(fd)
            except OSError:
                pass


class XTestBackend:
    """X11 XTest fallback (X11 sessions / XWayland). No Wayland-native reach."""

    name = "xtest"

    def __init__(self):
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.xtst = ctypes.CDLL("libXtst.so.6")
        self.dpy = self.x11.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("XOpenDisplay failed")
        self.x11.XSync(self.dpy, False)
        self._pressed: set = set()

    @staticmethod
    def available() -> bool:
        if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
            return False  # native wayland: XTest is useless
        try:
            ctypes.CDLL("libXtst.so.6")
            return True
        except OSError:
            return False

    def key(self, keycode: int, is_press: bool):
        self.xtst.XTestFakeKeyEvent(self.dpy, keycode, bool(is_press), 0)
        self.x11.XSync(self.dpy, False)

    def button(self, btn: int, is_press: bool):
        # map evdev BTN_* to X11 button numbers
        xbtn = {BTN_LEFT: 1, BTN_MIDDLE: 2, BTN_RIGHT: 3,
                BTN_BACK: 8, BTN_FORWARD: 9}.get(btn)
        if xbtn is None:
            return
        self.xtst.XTestFakeButtonEvent(self.dpy, xbtn, bool(is_press), 0)
        self.x11.XSync(self.dpy, False)

    def move(self, dx: int, dy: int):
        self.x11.XWarpPointer(self.dpy, None, None, 0, 0, 0, 0, dx, dy)
        self.x11.XSync(self.dpy, False)

    def wheel(self, direction: str):
        btn = 4 if direction == "wheel_up" else 5
        self.xtst.XTestFakeButtonEvent(self.dpy, btn, True, 0)
        self.xtst.XTestFakeButtonEvent(self.dpy, btn, False, 0)
        self.x11.XSync(self.dpy, False)

    def release_all(self):
        pass

    def close(self):
        if self.dpy:
            self.x11.XCloseDisplay(self.dpy)
            self.dpy = None


def create_backend(prefer: str = "auto"):
    """Pick the best backend. 'auto': uinput, else XTest on X11."""
    if prefer in ("auto", "uinput") and UInputBackend.available():
        try:
            return UInputBackend()
        except OSError as exc:
            if prefer == "uinput":
                raise
            print(f"[inject] uinput unavailable ({exc}); trying XTest")
    if prefer in ("auto", "xtest") and XTestBackend.available():
        return XTestBackend()
    raise RuntimeError(
        "No input injection backend available.\n"
        "  - install the udev rule (see INSTALL.md) to enable /dev/uinput, or\n"
        "  - run under an X11 session for the XTest fallback.")


if __name__ == "__main__":  # smoke test
    import sys
    backend = create_backend(sys.argv[1] if len(sys.argv) > 1 else "auto")
    print(f"backend: {backend.name}")
    time.sleep(0.5)
    backend.move(5, 0)
    backend.key(30, True)   # KEY_A
    time.sleep(0.05)
    backend.key(30, False)
    print("injected: move +5x, tap 'A' -> done")
    backend.close()
