#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
macro_engine.py — Linux port of the IST_GMouse ("Gaming Mouse 3.0.exe") macro store.

This is a direct port of the decompiled serializer/parser of the original Windows
app (Amkette EvoFox Phantom 2 configurator, OEM Wuxi Instant Microelectronics):

  * loader            sub_43F5D0  (constMacro.dat, GetPrivateProfileStringW)
  * loader            sub_4296C0  (PUBG*.dat, identical record parser)
  * writer            sub_445060  (WritePrivateProfileStringW)
  * 3-digit formatter sub_422450  ("00%d" / "0%d" / "%d" — always 3 digits)
  * VK<->HID usage transform on load/save: sub_466BF0 / sub_451040 (kept
    identity here: files store Windows VK codes; we convert to Linux keycodes
    at execution time via keymap.py, and keep VK in exported files so they
    remain byte-compatible with the Windows app).

File format (see docs/MACRO_FORMAT.md for full evidence):
  [Init]  DAT_VER=3
  [Macros] macroNum=<n>
  <slot>=<3-digit decimal fields, 8 fields per event>
     groups 0-59  : macro name, UTF-16LE, up to 30 chars (2 groups/char)
     group 60     : config byte b60
     groups 61-62 : config word w62 (lo,hi)
     groups 63-64 : config word w64 = EVENT COUNT
     groups 65-66 : config word w66
     groups 67-68 : config word w68
     groups 69-70 : config word w70
     groups 71-72 : config word w72
     groups 73-80 : config bytes 74..81
     groups 81+   : events, 8 groups each:
                    [action][target_vk][p1_lo][p1_hi][p2_lo][p2_hi][delay_lo][delay_hi]
                    action: 1=press 2=release 4=move(target 0xF6, p1/p2 = X/Y deltas)
                    target: Windows VK (keyboard) / 0xF0 LMB / 0xF1..0xF4 other
                            mouse buttons / 0xF6 move marker
                    delay : ms 0..65535
  Writer cap: 275 event slots; 12 macro slots max (loader loops 0..11).
  Short records are tolerated (missing groups read as 0), exactly like the
  original parser (CString::Mid past end -> "" -> _wtoi -> 0).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

DAT_VER = 3
MAX_SLOTS = 12          # loader loops i = 0..11
MAX_EVENTS = 275        # writer cap (81 + 275*8 = 2281 groups)
EVENT_GROUPS = 8
NAME_GROUPS = 60        # 30 UTF-16LE chars
HEADER_GROUPS = 81      # 60 name + 21 config


# Mouse-button virtual-key aliases used by the original files (evidence:
# PUBG recoil macros press/release 0xF0 around move events; move marker 0xF6).
VK_MOUSE_L = 0xF0
VK_MOUSE_M = 0xF1
VK_MOUSE_R = 0xF2
VK_MOUSE_WU = 0xF3
VK_MOUSE_WD = 0xF4
VK_MOVE = 0xF6


@dataclass
class MacroEvent:
    action: int = 0            # 1 press, 2 release, 4 move, 3/6 param variants, 0 padding
    target: int = 0            # VK code or 0xF0.. / 0xF6 move marker
    p1: int = 0                # signed 16-bit (X delta / param)
    p2: int = 0                # signed 16-bit (Y delta / param)
    delay_ms: int = 0          # unsigned 16-bit (ms after event)

    def as_tuple(self):
        return (self.action, self.target, self.p1, self.p2, self.delay_ms)


@dataclass
class Macro:
    name: str = ""
    b60: int = 0
    w62: int = 0
    w66: int = 0
    w68: int = 0
    w70: int = 0
    w72: int = 0
    bytes74_81: List[int] = field(default_factory=lambda: [0] * 8)
    events: List[MacroEvent] = field(default_factory=list)
    # fields present in the source record but not yet mapped to UI semantics
    extra_header: dict = field(default_factory=dict)

    def describe(self) -> str:
        """Human-readable timeline, mirroring the original '%d--- %d' trace style."""
        out = []
        for ev in self.events:
            if ev.action == 1:
                out.append(f"press  {ev.target:#04x} wait {ev.delay_ms}ms")
            elif ev.action == 2:
                out.append(f"release {ev.target:#04x} wait {ev.delay_ms}ms")
            elif ev.action == 4:
                out.append(f"move   X{ev.p1:+d} Y{ev.p2:+d} wait {ev.delay_ms}ms")
            elif ev.action in (3, 6):
                out.append(f"param  a{ev.action} t{ev.target:#04x} "
                           f"p1={ev.p1} p2={ev.p2} wait {ev.delay_ms}ms")
            else:
                out.append(f"nop    ({ev.action})")
        return "\n".join(out)


def _fmt3(v: int) -> str:
    """sub_422450: Format(val<10 ? '00%d' : val<100 ? '0%d' : '%d', val).

    Values are always stored as unsigned bytes/words here; the original code
    only ever passes 0..255 for byte fields. Word fields are split lo/hi first.
    """
    v &= 0xFF
    if v < 10:
        return f"00{v}"
    if v < 100:
        return f"0{v}"
    return f"{v}"


def _split_word(word: int) -> (int, int):
    return word & 0xFF, (word >> 8) & 0xFF


def _join_word(lo: int, hi: int) -> int:
    return (lo & 0xFF) | ((hi & 0xFF) << 8)


def _signed16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v


def encode_record(macro: Macro) -> str:
    """Port of writer sub_445060 (emit fields as 3-digit decimal groups)."""
    groups: List[int] = []
    # 0-59: name UTF-16LE, 30 chars, NUL padded
    name_chars = macro.name.encode("utf-16-le")[:NAME_GROUPS]
    name_chars = name_chars + b"\x00" * (NAME_GROUPS - len(name_chars))
    # layout order follows group indices: b60, w62, w64=count, w66, w68, w70, w72
    groups.extend(name_chars)
    groups.append(macro.b60 & 0xFF)
    lo, hi = _split_word(macro.w62); groups.extend((lo, hi))
    # event count first (w64) then the rest — layout order is by group index
    count = min(len(macro.events), MAX_EVENTS)
    lo, hi = _split_word(count); groups.extend((lo, hi))
    lo, hi = _split_word(macro.w66); groups.extend((lo, hi))
    lo, hi = _split_word(macro.w68); groups.extend((lo, hi))
    lo, hi = _split_word(macro.w70); groups.extend((lo, hi))
    lo, hi = _split_word(macro.w72); groups.extend((lo, hi))
    groups.extend(macro.bytes74_81[:8] + [0] * max(0, 8 - len(macro.bytes74_81)))
    # events, 8 groups each
    for ev in macro.events[:MAX_EVENTS]:
        p1lo, p1hi = (ev.p1 & 0xFF), ((ev.p1 >> 8) & 0xFF)
        p2lo, p2hi = (ev.p2 & 0xFF), ((ev.p2 >> 8) & 0xFF)
        dlo, dhi = (ev.delay_ms & 0xFF), ((ev.delay_ms >> 8) & 0xFF)
        groups.extend((ev.action & 0xFF, ev.target & 0xFF,
                       p1lo, p1hi, p2lo, p2hi, dlo, dhi))
    return "".join(_fmt3(g) for g in groups)


def decode_record(digits: str) -> Macro:
    """Port of loader sub_43F5D0 / sub_4296C0 record parser.

    Missing groups read as 0 (the original reads Mid() past end -> "" -> 0).
    Stale bytes beyond the declared event count are kept in extra_header only
    as a count; consumers honour the count field (see MACRO_FORMAT.md §5).
    """
    def g(idx: int) -> int:
        s = digits[idx * 3: idx * 3 + 3]
        return int(s) if s.isdigit() else 0

    if len(digits) % 3:
        digits = digits + "0" * (3 - len(digits) % 3)

    m = Macro()
    raw_name = bytearray()
    for i in range(NAME_GROUPS):
        raw_name.append(g(i))
    m.name = raw_name.decode("utf-16-le", errors="replace").rstrip("\x00")

    m.b60 = g(60)
    m.w62 = _join_word(g(61), g(62))
    count = _join_word(g(63), g(64))
    m.w66 = _join_word(g(65), g(66))
    m.w68 = _join_word(g(67), g(68))
    m.w70 = _join_word(g(69), g(70))
    m.w72 = _join_word(g(71), g(72))
    m.bytes74_81 = [g(73 + i) for i in range(8)]

    total_groups = len(digits) // 3
    n_events = (total_groups - HEADER_GROUPS) // EVENT_GROUPS
    events: List[MacroEvent] = []
    for k in range(n_events):
        base = HEADER_GROUPS + k * EVENT_GROUPS
        ev = MacroEvent(
            action=g(base), target=g(base + 1),
            p1=_signed16(g(base + 2) | (g(base + 3) << 8)),
            p2=_signed16(g(base + 4) | (g(base + 5) << 8)),
            delay_ms=g(base + 6) | (g(base + 7) << 8),
        )
        events.append(ev)

    used = min(count, len(events))
    m.events = events[:used]
    if used < len(events):
        # original writer serialises all slots without zeroing: keep stale tail
        # count so we can round-trip the file byte-exactly if needed.
        m.extra_header["stale_event_count"] = len(events) - used
    return m


def load_macro_file(path: str) -> List[Macro]:
    """Load constMacro.dat / PUBG*.dat / macro\\.dat (INI container)."""
    raw = open(path, "rb").read()
    try:
        text = raw.decode("utf-16-le") if raw[:2] in (b"\xff\xfe",) else None
    except UnicodeDecodeError:
        text = None
    if text is None:
        # shipped files are ANSI/UTF-8 INI; try GBK then latin-1 like the app
        for enc in ("utf-8", "gbk", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw.decode("latin-1")

    sections: dict = {}
    cur = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        if line.startswith("[") and "]" in line:
            cur = line[1:line.index("]")]
            sections.setdefault(cur, {})
            continue
        if cur and "=" in line:
            k, v = line.split("=", 1)
            sections[cur][k.strip()] = v.split("//")[0].strip()

    macros_section = sections.get("Macros", {})
    n = int(macros_section.get("macroNum", "0") or "0")
    out: List[Macro] = []
    for i in range(min(n, MAX_SLOTS)):
        digits = macros_section.get(str(i), "")
        if digits:
            out.append(decode_record(digits))
        else:
            out.append(Macro())
    return out


def save_macro_file(path: str, macros: List[Macro]) -> None:
    """Write INI container exactly like writer sub_445060 (CRLF line ends)."""
    lines = ["[Init]", f"DAT_VER={DAT_VER}", "[Macros]",
             f"macroNum={min(len(macros), MAX_SLOTS)}"]
    for i, m in enumerate(macros[:MAX_SLOTS]):
        lines.append(f"{i}={encode_record(m)}")
    data = "\r\n".join(lines) + "\r\n"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(data)


# ---------------------------------------------------------------------------
# Export compatibility: Windows-side app converts VK<->HID usage on load/save
# (sub_466BF0 / sub_451040). We keep VK codes in files (byte-compatible with
# the shipped data), so no transform is applied here. See keymap.py for the
# VK -> Linux keycode conversion used at execution time.

if __name__ == "__main__":  # self-test against the shipped factory file
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else \
        "/home/z/my-project/analysis/extracted/app/skins/config/constMacro.dat"
    macros = load_macro_file(path)
    print(f"loaded {len(macros)} macros from {os.path.basename(path)}")
    for i, m in enumerate(macros):
        print(f"  [{i}] {m.name!r}: {len(m.events)} events")
        print("       " + m.describe().replace("\n", "\n       "))
    # round-trip check
    tmp = "/tmp/macro_roundtrip.dat"
    save_macro_file(tmp, macros)
    again = load_macro_file(tmp)
    ok = all(
        [e.as_tuple() for e in a.events] == [e.as_tuple() for e in b.events]
        and a.name == b.name for a, b in zip(macros, again)
    ) and len(macros) == len(again)
    print("round-trip:", "OK" if ok else "MISMATCH")
