#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
macro_player.py — macro playback thread (Linux port of the app's runtime
macro execution).

The Windows app replays stored macro events through SendInput; on Linux the
same event stream is played through inject.py (uinput → works on X11 and
Wayland; XTest fallback). Supports:
  * press/release keyboard + mouse events (VK targets from the files)
  * relative mouse moves (code 4, X/Y deltas)
  * per-event delays (16-bit ms)
  * loop modes mirroring the macro editor's REPEAT1/2/3:
      0 = cycle until the key is released
      1 = cycle until the key is clicked again (toggle)
      2 = run a fixed number of cycles (REPEATTIMES)
"""
from __future__ import annotations

import threading
import time

import inject
import keymap
from macro_engine import Macro, MacroEvent


class MacroPlayer:
    def __init__(self, backend=None):
        self.backend = backend or inject.create_backend()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._trigger_released = threading.Event()

    # -- one-shot playback --------------------------------------------------
    def play(self, macro: Macro, cycles: int = 1) -> None:
        self.stop()
        self._stop.clear()
        self._trigger_released.set()
        self._thread = threading.Thread(
            target=self._run, args=(macro, cycles, None),
            daemon=True, name="macro-play")
        self._thread.start()

    # -- looped playback (bound to a mouse button) ---------------------------
    def play_looped(self, macro: Macro, mode: int = 0, times: int = 1) -> None:
        """mode 0: until trigger released; 1: toggle; 2: fixed count."""
        self.stop()
        self._stop.clear()
        self._trigger_released.clear()
        self._thread = threading.Thread(
            target=self._run, args=(macro, None, (mode, times)),
            daemon=True, name="macro-loop")
        self._thread.start()

    def notify_trigger(self, released: bool) -> None:
        """Call from the device/keyboard listener when the bound key toggles."""
        if released:
            self._trigger_released.set()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.backend.release_all()

    # -- internals -------------------------------------------------------------
    def _run(self, macro: Macro, cycles, loop) -> None:
        try:
            if loop is None:
                for _ in range(max(1, cycles or 1)):
                    self._play_once(macro)
                    if self._stop.is_set():
                        break
            else:
                mode, times = loop
                if mode == 0:
                    while not self._stop.is_set() and not self._trigger_released.is_set():
                        self._play_once(macro)
                elif mode == 1:
                    while not self._stop.is_set() and not self._trigger_released.is_set():
                        self._play_once(macro)
                    # toggle mode: wait for next click handled by caller
                else:
                    for _ in range(max(1, times)):
                        if self._stop.is_set():
                            break
                        self._play_once(macro)
        finally:
            self.backend.release_all()

    def _play_once(self, macro: Macro) -> None:
        for ev in macro.events:
            if self._stop.is_set():
                return
            self._apply_event(ev)
            if ev.delay_ms:
                # interruptible sleep in 10ms slices for responsive stop
                waited = 0
                while waited < ev.delay_ms and not self._stop.is_set():
                    step = min(10, ev.delay_ms - waited)
                    time.sleep(step / 1000.0)
                    waited += step

    def _apply_event(self, ev: MacroEvent) -> None:
        target = ev.target & 0xFF
        if ev.action == 1:          # press
            self._press(target, True)
        elif ev.action == 2:        # release
            self._press(target, False)
        elif ev.action == 4:        # relative move (target 0xF6)
            self.backend.move(ev.p1, ev.p2)
        # actions 3/6: parameter variants — not needed for shipped macros

    def _press(self, target: int, down: bool) -> None:
        kc = keymap.vk_to_keycode(target)
        if kc is None:
            return
        if keymap.is_mouse_vk(target):
            if kc in ("wheel_up", "wheel_down"):
                self.backend.wheel(kc)
            else:
                self.backend.button(kc, down)
        else:
            self.backend.key(kc, down)


if __name__ == "__main__":
    # smoke test without a real mouse: play macro 0 (Copy) via XTest/uinput
    import sys
    from macro_engine import load_macro_file
    path = sys.argv[1] if len(sys.argv) > 1 else "data/constMacro.dat"
    macros = load_macro_file(path)
    be = inject.create_backend("xtest" if "--xtest" in sys.argv else "auto")
    print(f"backend={be.name}; playing {macros[0].name!r}")
    MacroPlayer(be).play(macros[0])
    print("done")
    be.close()
