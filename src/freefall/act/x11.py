"""Live input injection on Linux X11.

Primary transport: libXtst XTestFake* calls on one persistent X
connection — no per-event process spawns, and XSync after each event
gives deterministic ordering (measured: xdotool spawn-per-event
sequences intermittently lose presses under capturer load, while a
single persistent connection with sync does not). Falls back to
xdotool subprocesses when libXtst is unavailable; unicode text always
goes through `xdotool type` (XTest has no UTF-8 string primitive that
stays layout-independent).

Mirrors QuartzBackend's post(OSEvent) contract. The planner emits
modifiers as their own key_down events, so no CGEvent-flag translation
is needed. `fn` has no X11 equivalent and raises, like an unknown key.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time

from .events import OSEvent
from .interrupt import ESC_KEYCODE, UserInputMonitor

_LAST_POST = [0.0]  # monotonic ts of last X11Backend.post (monitor filter)

_BUTTONS = {"left": 1, "middle": 2, "right": 3}

# Freefall key names (act/keys.py) -> X11 keysyms (for the xdotool path).
KEYSYMS: dict[str, str] = {
    "return": "Return", "tab": "Tab", "space": "space", "delete": "BackSpace",
    "forwarddelete": "Delete", "escape": "Escape", "home": "Home", "end": "End",
    "pageup": "Prior", "pagedown": "Next", "left": "Left", "right": "Right",
    "down": "Down", "up": "Up", "help": "Help", "capslock": "Caps_Lock",
    "cmd": "Super_L", "rightcmd": "Super_R", "shift": "Shift_L", "rightshift": "Shift_R",
    "control": "Control_L", "rightcontrol": "Control_R", "option": "Alt_L",
    "rightoption": "Alt_R",
    "volumeup": "XF86AudioRaiseVolume", "volumedown": "XF86AudioLowerVolume",
    "mute": "XF86AudioMute",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
}

# Freefall key names -> X11 keysym codes (for the XTest path).
KEYSYM_CODES: dict[str, int] = {
    "return": 0xFF0D, "tab": 0xFF09, "space": 0x20, "delete": 0xFF08,
    "forwarddelete": 0xFFFF, "escape": 0xFF1B, "home": 0xFF50, "end": 0xFF57,
    "pageup": 0xFF55, "pagedown": 0xFF56, "left": 0xFF51, "right": 0xFF53,
    "down": 0xFF54, "up": 0xFF52, "help": 0xFF61, "capslock": 0xFFE5,
    "cmd": 0xFFEB, "rightcmd": 0xFFEC, "shift": 0xFFE1, "rightshift": 0xFFE2,
    "control": 0xFFE3, "rightcontrol": 0xFFE4, "option": 0xFFE9,
    "rightoption": 0xFFEA,
    "volumeup": 0x1008FF13, "volumedown": 0x1008FF11, "mute": 0x1008FF12,
    **{f"f{i}": 0xFFBE + i - 1 for i in range(1, 13)},
}


class X11Backend:
    name = "xtest"  # xdotool fallback shares this class/name surface

    def __init__(self) -> None:
        if not os.environ.get("DISPLAY"):
            raise RuntimeError("DISPLAY not set (Linux live mode needs an X11 display)")
        self.buttons_down: set[str] = set()
        self._pending_down = None
        self._disp = None
        self._xtst = None
        self._x11 = None
        self._keycode_cache: dict[str, int] = {}
        try:
            import ctypes

            x11 = ctypes.CDLL("libX11.so.6")
            xtst = ctypes.CDLL("libXtst.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            errs = self.__dict__.setdefault("_x_errors", [])

            def _handler(d, e):
                try:
                    b = ctypes.cast(e, ctypes.POINTER(ctypes.c_ubyte))
                    errs.append((b[32], b[33], b[34]))
                except Exception:
                    pass
                return 0

            handler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(_handler)
            self._x_err_handler = handler
            x11.XSetErrorHandler.argtypes = [
                ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
            ]
            x11.XSetErrorHandler(handler)
            disp = x11.XOpenDisplay(None)
            if disp:
                self._x11 = x11
                self._xtst = xtst
                self._disp = disp
                xtst.XTestFakeMotionEvent.argtypes = [
                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong,
                ]
                xtst.XTestFakeButtonEvent.argtypes = [
                    ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong,
                ]
                xtst.XTestFakeKeyEvent.argtypes = [
                    ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong,
                ]
                x11.XKeysymToKeycode.restype = ctypes.c_uint
                x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                # Clear any button latch left by a previous crashed client
                # (XTest button state is server-side and outlives clients).
                for _btn in (1, 2, 3):
                    xtst.XTestFakeButtonEvent(ctypes.c_void_p(disp), _btn, 0, 0)
                x11.XSync(ctypes.c_void_p(disp), 0)
        except Exception:
            self._disp = None
            self._xtst = None
        if self._disp is None and not shutil.which("xdotool"):
            raise RuntimeError("no input transport: libXtst unavailable and xdotool not on PATH")

    # -- xdotool fallback -------------------------------------------------
    def _run(self, *args: str) -> None:
        proc = subprocess.run(
            ["xdotool", *args], check=True, capture_output=True, text=True, timeout=15
        )
        if os.environ.get("FREEFALL_X11_DEBUG"):
            print(f"[xdotool] rc={proc.returncode} args={args} stderr={proc.stderr.strip()!r}", file=sys.stderr)

    def _keysym_name(self, e: OSEvent) -> str:
        key = e.key or ""
        if len(key) == 1:
            return key
        if key in KEYSYMS:
            return KEYSYMS[key]
        raise ValueError(f"key {key!r} has no X11 keysym mapping")

    def _keycode(self, e: OSEvent) -> int:
        import ctypes

        key = e.key or ""
        if key in self._keycode_cache:
            return self._keycode_cache[key]
        if len(key) == 1:
            code = key.encode("latin-1", "replace")[0]
        elif key in KEYSYM_CODES:
            code = KEYSYM_CODES[key]
        else:
            raise ValueError(f"key {key!r} has no X11 keysym mapping")
        kc = self._x11.XKeysymToKeycode(ctypes.c_void_p(self._disp), code)
        if not kc:
            raise ValueError(f"key {key!r} (keysym {code:#x}) not mapped on this display")
        self._keycode_cache[key] = int(kc)
        return int(kc)

    def _sync(self) -> None:
        import ctypes

        self._x11.XSync(ctypes.c_void_p(self._disp), 0)

    def _move(self, e: OSEvent) -> None:
        if e.x is None or e.y is None:
            return
        x, y = int(round(e.x)), int(round(e.y))
        if self._xtst is not None:
            import ctypes

            self._xtst.XTestFakeMotionEvent(ctypes.c_void_p(self._disp), 0, x, y, 0)
            self._sync()
        else:
            self._run("mousemove", str(x), str(y))

    def post(self, e: OSEvent) -> None:
        _LAST_POST[0] = time.monotonic()
        if e.kind == "sleep":
            self._flush_pending_down()
            time.sleep(e.ms / 1000.0)
            return
        if self._xtst is not None and e.kind != "unicode":
            self._post_xtest(e)
            return
        self._post_xdotool(e)

    def _flush_pending_down(self) -> None:
        pending = getattr(self, "_pending_down", None)
        if pending is None:
            return
        self._pending_down = None
        if self._xtst is None:
            return  # xdotool path never buffers (pending stays None there)
        import ctypes

        btn, x, y = pending
        D = ctypes.c_void_p(self._disp)
        if x is not None and y is not None:
            self._xtst.XTestFakeMotionEvent(D, 0, int(round(x)), int(round(y)), 0)
            self._sync()
        self._xtst.XTestFakeButtonEvent(D, _BUTTONS[btn], 1, 0)
        self._sync()
        self.buttons_down.add(btn)

    def _post_xtest(self, e: OSEvent) -> None:
        import ctypes

        D = ctypes.c_void_p(self._disp)
        if e.kind == "mouse_down":
            # Buffer the press: if the next event is a release it was a
            # click, delivered as one press/release pair with a short dwell.
            self._flush_pending_down()
            self._pending_down = (e.button, e.x, e.y)
            return
        if e.kind == "mouse_up":
            if self._pending_down is not None and self._pending_down[0] == e.button:
                btn, x, y = self._pending_down
                self._pending_down = None
                if x is not None and y is not None:
                    self._xtst.XTestFakeMotionEvent(D, 0, int(round(x)), int(round(y)), 0)
                    self._sync()
                self._xtst.XTestFakeButtonEvent(D, _BUTTONS[btn], 1, 0)
                self._sync()
                time.sleep(0.025)  # press dwell: instant releases lose activations under load
                self._xtst.XTestFakeButtonEvent(D, _BUTTONS[btn], 0, 0)
                self._sync()
                self.buttons_down.discard(btn)
                return
            self._move(e)
            time.sleep(0.025)  # press dwell: instant releases lose activations under load
            self._xtst.XTestFakeButtonEvent(D, _BUTTONS[e.button], 0, 0)
            self._sync()
            self.buttons_down.discard(e.button)
            return
        # Any other event first flushes a buffered press (drag/hold).
        self._flush_pending_down()
        if e.kind in {"mouse_move", "mouse_drag"}:
            self._move(e)
            return
        if e.kind == "key_down":
            self._xtst.XTestFakeKeyEvent(D, self._keycode(e), 1, 0)
            self._sync()
            return
        if e.kind == "key_up":
            self._xtst.XTestFakeKeyEvent(D, self._keycode(e), 0, 0)
            self._sync()
            return
        if e.kind == "scroll":
            self._move(e)
            for _ in range(abs(e.dy)):
                btn = 5 if e.dy < 0 else 4
                self._xtst.XTestFakeButtonEvent(D, btn, 1, 0)
                self._xtst.XTestFakeButtonEvent(D, btn, 0, 0)
            for _ in range(abs(e.dx)):
                btn = 7 if e.dx < 0 else 6
                self._xtst.XTestFakeButtonEvent(D, btn, 1, 0)
                self._xtst.XTestFakeButtonEvent(D, btn, 0, 0)
            self._sync()
            return
        raise ValueError(f"unknown event kind {e.kind}")

    def _post_xdotool(self, e: OSEvent) -> None:
        if e.kind in {"mouse_move", "mouse_drag"}:
            self._move(e)
            return
        if e.kind == "mouse_down":
            btn = str(_BUTTONS[e.button])
            if e.x is not None and e.y is not None:
                self._run("mousemove", str(int(round(e.x))), str(int(round(e.y))))
                try:
                    import mss

                    with mss.mss() as _sct:
                        _sct.grab({"left": 0, "top": 0, "width": 1, "height": 1})
                except Exception:
                    pass
                time.sleep(0.06)
            self._run("mousedown", btn)
            self.buttons_down.add(e.button)
            return
        if e.kind == "mouse_up":
            self._move(e)
            time.sleep(0.025)  # press dwell (see XTest path)
            self._run("mouseup", str(_BUTTONS[e.button]))
            self.buttons_down.discard(e.button)
            return
        if e.kind == "key_down":
            self._run("keydown", self._keysym_name(e))
            return
        if e.kind == "key_up":
            self._run("keyup", self._keysym_name(e))
            return
        if e.kind == "unicode":
            self._run("type", "--clearmodifiers", "--", e.text or "")
            time.sleep(0.004)
            return
        if e.kind == "scroll":
            self._move(e)
            if e.dy:
                self._run("click", "--repeat", str(abs(e.dy)), "5" if e.dy < 0 else "4")
            if e.dx:
                self._run("click", "--repeat", str(abs(e.dx)), "7" if e.dx < 0 else "6")
            return
        raise ValueError(f"unknown event kind {e.kind}")


class X11UserInputMonitor(UserInputMonitor):
    """Polling Linux equivalent of the CGEvent tap.

    Polls XQueryKeymap in-process (Esc keycode rising edges feed the
    same handle() Escx2 kill logic; any other key press counts as user
    input) and pointer position via xdotool (movement = user input).
    XQueryPointer is avoided: it segfaults via ctypes on this libX11.
    Button-only presses without motion are not detected. Our own
    injected events are indistinguishable from user input here (no
    tagging on X11), so events within 500 ms of a backend post are
    treated as tagged and ignored.
    """

    def _run(self) -> None:  # overrides the CGEvent tap thread body
        try:
            import ctypes

            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            disp = x11.XOpenDisplay(None)
            if not disp:
                raise RuntimeError("could not open X display")
            x11.XKeysymToKeycode.restype = ctypes.c_uint
            x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            esc_kc = int(x11.XKeysymToKeycode(ctypes.c_void_p(disp), 0xFF1B))
            if not esc_kc:
                raise RuntimeError("Escape keysym not mapped on this display")
        except Exception as exc:
            self.error = f"X11 input monitor unavailable: {exc}"
            self._ready.set()
            return
        self._poll_stop = threading.Event()
        keys = ctypes.create_string_buffer(32)
        prev_keys = bytes(32)
        prev_pos: tuple[int, int] | None = None
        self._ready.set()
        while not self._poll_stop.is_set():
            try:
                x11.XQueryKeymap(ctypes.c_void_p(disp), keys)
            except Exception:
                break
            cur = keys.raw
            if cur != prev_keys:
                for kc in range(256):
                    was = prev_keys[kc >> 3] >> (kc & 7) & 1
                    now = cur[kc >> 3] >> (kc & 7) & 1
                    if now and not was:
                        tagged = (time.monotonic() - _LAST_POST[0]) < 0.5
                        self.handle("key_down", ESC_KEYCODE if kc == esc_kc else kc, tagged)
                prev_keys = cur
            try:
                proc = subprocess.run(
                    ["xdotool", "getmouselocation", "--shell"],
                    capture_output=True, text=True, timeout=5,
                )
                vals = {}
                for line in proc.stdout.splitlines():
                    if "=" in line:
                        k, v = line.split("=", 1)
                        vals[k.strip()] = v.strip()
                pos = (int(vals.get("X", 0)), int(vals.get("Y", 0)))
                if prev_pos is not None and pos != prev_pos:
                    tagged = (time.monotonic() - _LAST_POST[0]) < 0.5
                    self.handle("mouse_move", None, tagged)
                prev_pos = pos
            except Exception:
                pass
            if self.killswitch.stopped:
                break
            self._poll_stop.wait(0.05)

    def stop(self) -> None:
        stop_evt = getattr(self, "_poll_stop", None)
        if stop_evt is not None:
            stop_evt.set()
