#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
keymap.py — Windows VK code -> Linux evdev keycode mapping.

Macro files (constMacro.dat / PUBG*.dat / macro .dat) store Windows VK codes
(evidence: loader converts VK->HID usage via sub_466BF0; files contain
162=VK_LCONTROL, 91=VK_LWIN, 164=VK_LMENU, 112=F1, 115=F4 ...). On Linux we
convert VK -> evdev keycode directly for injection (uinput / XTest).

Mouse targets used by the original files: 0xF0=LMB (certain, 51 press + 35
release events in PUBG macros), 0xF6=move marker (certain), 0xF1..0xF4 =
other mouse actions (MEDIUM confidence; mapped here as M/RMB/wheel-up/down).
We also accept the standard Windows mouse VKs 0x01/0x02/0x04/0x05/0x06.
"""
from __future__ import annotations

# --- evdev keycodes (linux/input-event-codes.h) ----------------------------
KEY_ESC = 1
KEY_1, KEY_2, KEY_3, KEY_4, KEY_5, KEY_6, KEY_7, KEY_8, KEY_9, KEY_0 = 2, 3, 4, 5, 6, 7, 8, 9, 10, 11
KEY_MINUS, KEY_EQUAL, KEY_BACKSPACE, KEY_TAB = 12, 13, 14, 15
KEY_Q, KEY_W, KEY_E, KEY_R, KEY_T, KEY_Y, KEY_U, KEY_I, KEY_O, KEY_P = 16, 17, 18, 19, 20, 21, 22, 23, 24, 25
KEY_LEFTBRACE, KEY_RIGHTBRACE, KEY_ENTER, KEY_LEFTCTRL = 26, 27, 28, 29
KEY_A, KEY_S, KEY_D, KEY_F, KEY_G, KEY_H, KEY_J, KEY_K, KEY_L = 30, 31, 32, 33, 34, 35, 36, 37, 38
KEY_SEMICOLON, KEY_APOSTROPHE, KEY_GRAVE, KEY_LEFTSHIFT, KEY_BACKSLASH = 39, 40, 41, 42, 43
KEY_Z, KEY_X, KEY_C, KEY_V, KEY_B, KEY_N, KEY_M = 44, 45, 46, 47, 48, 49, 50
KEY_COMMA, KEY_DOT, KEY_SLASH, KEY_RIGHTSHIFT, KEY_KPASTERISK, KEY_LEFTALT, KEY_SPACE = 51, 52, 53, 54, 55, 56, 57
KEY_CAPSLOCK = 58
KEY_F1, KEY_F2, KEY_F3, KEY_F4, KEY_F5, KEY_F6, KEY_F7, KEY_F8, KEY_F9, KEY_F10 = 59, 60, 61, 62, 63, 64, 65, 66, 67, 68
KEY_NUMLOCK, KEY_SCROLLLOCK = 69, 70
KEY_KP7, KEY_KP8, KEY_KP9, KEY_KPMINUS, KEY_KP4, KEY_KP5, KEY_KP6, KEY_KPPLUS, KEY_KP1, KEY_KP2, KEY_KP3, KEY_KP0, KEY_KPDOT = 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83
KEY_F11, KEY_F12 = 87, 88
KEY_KPENTER, KEY_RIGHTCTRL, KEY_KPSLASH = 96, 97, 98
KEY_RIGHTALT, KEY_HOME, KEY_UP, KEY_PAGEUP, KEY_LEFT, KEY_RIGHT, KEY_END, KEY_DOWN, KEY_PAGEDOWN, KEY_INSERT, KEY_DELETE = 100, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111
KEY_PAUSE = 119
KEY_LEFTMETA, KEY_RIGHTMETA, KEY_COMPOSE = 125, 126, 127
KEY_F13 = 183  # ..F24=194
KEY_KPASTERISK_ = 55

BTN_LEFT, BTN_RIGHT, BTN_MIDDLE, BTN_SIDE, BTN_EXTRA = 0x110, 0x111, 0x112, 0x113, 0x114
BTN_FORWARD, BTN_BACK, BTN_TASK = 0x115, 0x116, 0x117

# --- Windows VK -> evdev -----------------------------------------------------
_VK_TABLE = {
    0x08: KEY_BACKSPACE, 0x09: KEY_TAB, 0x0D: KEY_ENTER,
    0x13: KEY_PAUSE, 0x14: KEY_CAPSLOCK, 0x1B: KEY_ESC, 0x20: KEY_SPACE,
    0x21: KEY_PAGEUP, 0x22: KEY_PAGEDOWN, 0x23: KEY_END, 0x24: KEY_HOME,
    0x25: KEY_LEFT, 0x26: KEY_UP, 0x27: KEY_RIGHT, 0x28: KEY_DOWN,
    0x2D: KEY_INSERT, 0x2E: KEY_DELETE,
    0x30: KEY_0, 0x31: KEY_1, 0x32: KEY_2, 0x33: KEY_3, 0x34: KEY_4,
    0x35: KEY_5, 0x36: KEY_6, 0x37: KEY_7, 0x38: KEY_8, 0x39: KEY_9,
    0x5B: KEY_LEFTMETA, 0x5C: KEY_RIGHTMETA,
    0x60: KEY_KP0, 0x61: KEY_KP1, 0x62: KEY_KP2, 0x63: KEY_KP3, 0x64: KEY_KP4,
    0x65: KEY_KP5, 0x66: KEY_KP6, 0x67: KEY_KP7, 0x68: KEY_KP8, 0x69: KEY_KP9,
    0x6A: KEY_KPASTERISK, 0x6B: KEY_KPPLUS, 0x6D: KEY_KPMINUS, 0x6E: KEY_KPDOT,
    0x6F: KEY_KPSLASH,
    0x90: KEY_NUMLOCK, 0x91: KEY_SCROLLLOCK,
    0xA0: 42, 0xA1: 54,                    # L/R shift
    0xA2: 29, 0xA3: 97,                    # L/R ctrl
    0xA4: 56, 0xA5: 100,                   # L/R alt
    0xBA: 39, 0xBB: 13, 0xBC: 51, 0xBD: 12, 0xBE: 52, 0xBF: 53, 0xC0: 41,
    0xDB: 26, 0xDC: 43, 0xDD: 27, 0xDE: 40,
}
# letters
for _i in range(26):
    _VK_TABLE[0x41 + _i] = 30 + _i          # VK_A..VK_Z -> KEY_A..KEY_Z
# F1..F10 = VK 0x70..0x79, F11=0x7A, F12=0x7B, F13..F24 = 0x7C..0x87
for _i in range(10):
    _VK_TABLE[0x70 + _i] = 59 + _i
_VK_TABLE[0x7A] = 87
_VK_TABLE[0x7B] = 88
for _i in range(12):
    _VK_TABLE[0x7C + _i] = 183 + _i

VK_MOUSE_L = 0xF0
VK_MOUSE_M = 0xF1
VK_MOUSE_R = 0xF2
VK_MOUSE_WU = 0xF3
VK_MOUSE_WD = 0xF4
VK_MOVE = 0xF6

MOUSE_VK = {
    VK_MOUSE_L: BTN_LEFT,
    VK_MOUSE_M: BTN_MIDDLE,
    VK_MOUSE_R: BTN_RIGHT,
    VK_MOUSE_WU: "wheel_up",
    VK_MOUSE_WD: "wheel_down",
    0x01: BTN_LEFT, 0x02: BTN_RIGHT, 0x04: BTN_MIDDLE,
    0x05: BTN_SIDE, 0x06: BTN_EXTRA,
}


def vk_to_keycode(vk: int):
    """Windows VK -> evdev keycode, or None if unknown."""
    vk &= 0xFF
    if vk in MOUSE_VK:
        return MOUSE_VK[vk]
    return _VK_TABLE.get(vk)


def is_mouse_vk(vk: int) -> bool:
    return (vk & 0xFF) in MOUSE_VK


def describe_vk(vk: int) -> str:
    """Human name for UI, mirroring the original key-name tables."""
    vk &= 0xFF
    names = {
        0xF0: "Left Button", 0xF1: "Middle Button", 0xF2: "Right Button",
        0xF3: "Wheel Up", 0xF4: "Wheel Down", 0xF6: "Move",
        0xA2: "L-Ctrl", 0xA3: "R-Ctrl", 0xA4: "L-Alt", 0xA5: "R-Alt",
        0xA0: "L-Shift", 0xA1: "R-Shift", 0x5B: "L-Win", 0x5C: "R-Win",
        0x0D: "Enter", 0x1B: "Escape", 0x08: "BackSpace", 0x09: "Tab",
        0x20: "Space", 0x2E: "Delete", 0x2D: "Insert", 0x24: "Home",
        0x23: "End", 0x21: "Page Up", 0x22: "Page Down",
        0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
        0x14: "Caps", 0x90: "Num Lock", 0x91: "Scroll Lock", 0x13: "Pause",
    }
    if vk in names:
        return names[vk]
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x70 <= vk <= 0x7B:
        return f"F{vk - 0x70 + 1}"
    return f"VK {vk:#04x}"
