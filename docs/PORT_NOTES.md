# PORT_NOTES — what was reused from the decompiled EXE and where

Original: `Gaming Mouse 3.0.exe` v1.0.0.1 (2024-09-27), MFC x86, signer
"Wuxi Instant Microelectronics Co., Ltd.", project `IST_GMouse`, chip codename
A825. Full decompile: `../decompiled_source.zip` (14,028 functions).

The port is **built on top of the decompiled artifact**, not from scratch:

| Original (address) | Reused in Linux port |
|---|---|
| constMacro.dat loader `sub_43F5D0` / PUBG loader `sub_4296C0` | `phantom2_app/macro_engine.py::load_macro_file` (same INI container, same 3-digit-decimal record layout, same 12-slot/275-event caps, short-record tolerance) |
| record writer `sub_445060` + formatter `sub_422450` (`"00%d"/"0%d"/"%d"`) | `macro_engine.py::encode_record` / `_fmt3` |
| VK↔HID transform `sub_466BF0` / `sub_451040` | kept identity in files (VK stored, byte-compatible); `keymap.py` converts VK→evdev at execution |
| macro runtime struct layout (2962 B, events 8 groups) | `macro_engine.MacroEvent` (action/target/p1/p2/delay_ms) |
| factory macros (`复制`, `粘贴`, …) + PUBG recoil set | shipped verbatim in `phantom2_app/data/` — loaded, displayed, editable, playable |
| config mirror (CTagManager; loader `FUN_0043e020`, writer `FUN_00448900`) | `phantom2_app/config_store.py` (GBK INI, 4 profiles, same key schema, import/export .dat) |
| config.ini + configReset.ini + constMacro.dat | shipped verbatim in `phantom2_app/data/` |
| device enumeration (`FUN_0043b280`, HidD_GetAttributes VID/PID globals) | `device.py::find()` — VID 0x30FA/PID 0x1440(+0x1E01) read from the same .data constants |
| feature-report transport (buffer DAT_00659488, report ID 0x07) | `device.py::send/recv` (hidraw HIDIOCS/CGFEATURE, same 8-byte layout) |
| setters: buttons `FUN_00448520`, macro-mode `FUN_0044b880`, LED `FUN_00448380`, DPI-colour `FUN_00448180`, fire `FUN_004484a0`, page/commit `FUN_00428740` | `device.py` setters with the same cmd bytes (`docs/PROTOCOL.md` table) |
| APPLY device-sync `FUN_00430a10` | `device.py::push_config` (handshake → per-profile buttons/LED/fire → macro mode) |
| SendInput macro playback | `inject.py` — uinput (X11 **and** native Wayland) + X11 XTest fallback; `macro_player.py` replays the same event stream incl. loop modes REPEAT1/2/3 |
| whole bitmap UI (skins/*.jpg, CTagManager skin INIs) | original skin JPGs shipped in `phantom2_app/skins/`, rendered by `skin.py::SkinnedButton`; 4 tabs, profile bar, dialogs rebuilt in Tk (`phantom2.py`, `pages.py`) |

Windows-specific code that has **no** Linux equivalent was replaced, not dropped:
SetupDi path walking → /sys/class/hidraw enumeration; RegisterDeviceNotification →
pyudev-free polling of /sys/class/hidraw (hot-plug re-scan); SendInput → uinput/XTest;
WinMM audio capture for sound-reactive LED → not ported (marked in UI as unavailable).
