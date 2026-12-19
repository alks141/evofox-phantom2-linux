#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
config_store.py — Linux port of the device-settings mirror.

The Windows app keeps a full mirror of the device settings in
skins/config/config.ini (read/written with GetPrivateProfileStringW; GBK
encoded because OEM UI strings are Chinese). Everything the app shows is
first stored here and then pushed to the mouse via HID feature reports
(protocol.py). This module ports the INI layer: GBK-aware read/write,
profile handling (4 slots: Office / Game I / Game II / Game III/Media),
defaults from configReset.ini, and the field schema.

Layout ported from the shipped config.ini:
  [Init]        VER_SEL, CurConfig, ConfigNum=4, ConfigName1..4 (+_EN)
  [PRODUCTNAME] PRODUCTNAME_CN/EN
  [KEYNUM]      KeyNum=8
  [KEYMAP]      K1..K9_MAP   (hardware scan matrix S{row}_R{col})
  [KEY_UIFC]    K1..K9_INIT_VAL (default function codes)
  [Config0..3]  per-profile settings (see FIELDS below)
  plus global tail keys (USB_SPEED, LED_TYPE, FIRE_TIME, Sound*...)
"""
from __future__ import annotations

import codecs
import os
from typing import Dict, List, Optional

DEFAULT_FUNCS = {
    # [KEY_UIFC] defaults — function codes from skin_main.ini FUN_STRING
    "K1": 1,     # LEFT_KEY
    "K2": 1,     # MIDDLE_KEY
    "K3": 1,     # RIGHT_KEY
    "K4": 1,     # FORWARD_KEY
    "K5": 1,     # BACK_KEY
    "K6": 16,    # DPI+
    "K7": 17,    # DPI-
    "K8": 14,    # Fire
    "K9": 19,    # LedSwitch
}

FUN_NAMES_EN = {
    1: "Left Button", 2: "Scroll Wheel", 3: "Right Button", 4: "Backward",
    5: "Forward", 6: "DPI Switch", 7: "Extend", 8: "Media", 9: "Macro",
    10: "Shortcut", 11: "Profiles Selection", 12: "Show Desktop",
    13: "Double Click", 14: "Fire", 15: "LED Mode Switch", 16: "DPI +",
    17: "DPI -", 18: "Fn function", 19: "Office (mode)", 20: "Game I",
    21: "Game II", 22: "Media (mode)", 23: "Browser", 24: "Media Player",
    25: "Mail", 26: "Volume Up", 27: "Volume Down", 28: "Previous Track",
    29: "Next Track", 30: "Mute", 31: "Play/Pause", 32: "Calculator",
    33: "Copy", 34: "Paste", 35: "My Computer", 36: "Undo", 37: "Lock PC",
    38: "Close Window", 39: "Select All", 40: "Search", 41: "Mode Loop",
}

PROFILE_NAMES_EN = ["Office", "Game I", "Game II", "Media"]

# Per-profile scalar fields mirrored from the shipped config.ini.
PROFILE_FIELDS = [
    "DPI_LEVEL", "USB_SPEED", "FIRE_TIME", "WHEEL_SPEED", "DPI_SPEED",
    "LED_TYPE", "LED_USER_COLOR", "LED_USER_COLER_EN", "LED_FEATURE_SCOLOR",
    "LED_FEATURE_SYMMETRY", "LED_FEATURE_DIREC", "LED_BRIGHT", "LED_CYCTIME",
    "LED_CYC_TIME", "CYC_7COL_EN", "MODE_LIGHT", "WHEEL_STATUS",
    "SOFT_HARD_MAC", "SMALLMODE_STATUS", "SoundWaveMode", "SoundSpeaker",
    "SoundMicroph", "SoundBright", "SoundBright2", "WaveShowStatu",
]


class ConfigStore:
    """GBK INI container compatible with the Windows app's mirror."""

    def __init__(self, path: str):
        self.path = path
        self.sections: Dict[str, "dict[str, str]"] = {}
        self.order: List[str] = []
        if os.path.exists(path):
            self.load(path)

    # -- IO -------------------------------------------------------------
    def load(self, path: str) -> None:
        raw = open(path, "rb").read()
        text = self._decode(raw)
        cur = None
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("//"):
                continue
            if s.startswith("[") and "]" in s:
                name = s[1:s.index("]")].strip()
                if name not in self.sections:
                    self.sections[name] = {}
                    self.order.append(name)
                cur = self.sections[name]
                continue
            if cur is None or "=" not in s:
                continue
            k, v = s.split("=", 1)
            cur[k.strip()] = v.split("//")[0].strip()

    @staticmethod
    def _decode(raw: bytes) -> str:
        if raw.startswith(codecs.BOM_UTF16_LE):
            return raw.decode("utf-16-le")
        for enc in ("gbk", "utf-8"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("gbk", errors="replace")

    def save(self, path: Optional[str] = None) -> None:
        """Write back preserving section order; GBK like the original."""
        path = path or self.path
        out = []
        for name in self.order:
            out.append(f"[{name}]")
            for k, v in self.sections[name].items():
                out.append(f"{k}={v}")
            out.append("")
        open(path, "w", encoding="gbk", errors="replace", newline="\r\n").write(
            "\r\n".join(out) + "\r\n")

    # -- accessors --------------------------------------------------------
    def get(self, section: str, key: str, default: str = "") -> str:
        return self.sections.get(section, {}).get(key, default)

    def get_int(self, section: str, key: str, default: int = 0) -> int:
        v = self.get(section, key, "")
        try:
            return int(v)
        except ValueError:
            return default

    def set(self, section: str, key: str, value) -> None:
        if section not in self.sections:
            self.sections[section] = {}
            self.order.append(section)
        self.sections[section][key] = str(value)

    # -- schema helpers -----------------------------------------------------
    @property
    def profile_count(self) -> int:
        return self.get_int("Init", "ConfigNum", 4)

    @property
    def current_profile(self) -> int:
        return self.get_int("Init", "CurConfig", 0)

    @current_profile.setter
    def current_profile(self, idx: int) -> None:
        self.set("Init", "CurConfig", idx)

    def profile_name(self, idx: int, english: bool = True) -> str:
        key = f"ConfigName{idx + 1}{'_EN' if english else ''}"
        return self.get("Init", key, PROFILE_NAMES_EN[idx]) or PROFILE_NAMES_EN[idx]

    def button_functions(self, profile: int) -> Dict[str, int]:
        """K0..K10 function codes for a profile ([ConfigN] section)."""
        sec = f"Config{profile}"
        out = {}
        for i in range(11):
            out[f"K{i}"] = self.get_int(sec, f"K{i}", 0)
        return out

    def set_button_function(self, profile: int, key: str, func: int) -> None:
        self.set(f"Config{profile}", key, func)

    def dpi_table(self, profile: int) -> List[dict]:
        """6 DPI stages: value, enable, RGB (4-bit 0..15, as stored)."""
        sec = f"Config{profile}"
        out = []
        for i in range(6):
            out.append({
                "dpi": self.get_int(sec, f"DPI_SET{i}", 0),
                "enabled": bool(self.get_int(sec, f"DPI_SET_EN{i}", 0)),
                "rgb": (
                    self.get_int(sec, f"DPI{i}_R", 0),
                    self.get_int(sec, f"DPI{i}_G", 0),
                    self.get_int(sec, f"DPI{i}_B", 0),
                ),
            })
        return out

    def set_dpi(self, profile: int, idx: int, dpi: int, enabled: bool,
                rgb=(0, 0, 15)) -> None:
        sec = f"Config{profile}"
        self.set(sec, f"DPI_SET{idx}", dpi)
        self.set(sec, f"DPI_SET_EN{idx}", int(enabled))
        self.set(sec, f"DPI{idx}_R", rgb[0])
        self.set(sec, f"DPI{idx}_G", rgb[1])
        self.set(sec, f"DPI{idx}_B", rgb[2])

    def led_state(self, profile: int) -> dict:
        sec = f"Config{profile}"
        return {
            "type": self.get_int(sec, "LED_TYPE", 0),
            "bright": self.get_int(sec, "LED_BRIGHT", 0),
            "cycle_time": self.get_int(sec, "LED_CYCTIME", 2),
            "cyc_7col_en": self.get_int(sec, "CYC_7COL_EN", 127),
            "user_colors": [
                (self.get_int(sec, f"LED_USER{i}_R", 0),
                 self.get_int(sec, f"LED_USER{i}_G", 0),
                 self.get_int(sec, f"LED_USER{i}_B", 0))
                for i in range(7)
            ],
        }

    def export_profile(self, profile: int, path: str) -> None:
        """Export one [ConfigN] as a .dat the Windows app can import."""
        sub = ConfigStore.__new__(ConfigStore)
        sub.sections = {}
        sub.order = []
        sec = f"Config{profile}"
        sub.sections[sec] = dict(self.sections.get(sec, {}))
        sub.order.append(sec)
        sub.sections["Init"] = {"ConfigNum": "1",
                                f"ConfigName{profile + 1}_EN": self.profile_name(profile)}
        sub.order.append("Init")
        sub.save(path)

    def import_profile(self, path: str, profile: int) -> None:
        other = ConfigStore(path)
        # the exporter stores the profile under its original index; try all
        for i in range(4):
            sec = f"Config{i}"
            if sec in other.sections and other.sections[sec]:
                self.sections[f"Config{profile}"] = dict(other.sections[sec])
                if f"Config{profile}" not in self.order:
                    self.order.append(f"Config{profile}")
                return
        raise ValueError(f"no [ConfigN] section found in {path}")
