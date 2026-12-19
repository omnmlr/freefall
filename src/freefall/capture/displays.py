"""Display enumeration and cursor position.

macOS: Quartz. Linux X11: mss monitors + xdotool cursor (Wayland needs
a portal backend and will typically enumerate nothing here).
"""
from __future__ import annotations

import sys

from ..types import DisplayGeometry


def _quartz():
    import Quartz  # noqa: N813

    return Quartz


def _list_displays_linux() -> list[DisplayGeometry]:
    try:
        import mss

        with mss.mss() as sct:
            mons = sct.monitors[1:]
    except Exception:
        return []
    return [
        DisplayGeometry(
            display_id=i + 1,
            x=float(m["left"]),
            y=float(m["top"]),
            width_pt=float(m["width"]),
            height_pt=float(m["height"]),
            scale=1.0,
            is_main=(i == 0),
        )
        for i, m in enumerate(mons)
    ]


def _cursor_linux() -> tuple[float, float]:
    import shutil
    import subprocess

    if not shutil.which("xdotool"):
        return (0.0, 0.0)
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
        return float(vals.get("X", 0)), float(vals.get("Y", 0))
    except Exception:
        return (0.0, 0.0)


def list_displays() -> list[DisplayGeometry]:
    if sys.platform.startswith("linux"):
        return _list_displays_linux()
    Q = _quartz()
    err, ids, count = Q.CGGetActiveDisplayList(16, None, None)
    if err:
        return []
    main = Q.CGMainDisplayID()
    out = []
    for did in list(ids)[:count]:
        b = Q.CGDisplayBounds(did)
        mode = Q.CGDisplayCopyDisplayMode(did)
        scale = 1.0
        if mode is not None and Q.CGDisplayModeGetWidth(mode):
            scale = Q.CGDisplayModeGetPixelWidth(mode) / Q.CGDisplayModeGetWidth(mode)
        out.append(
            DisplayGeometry(
                display_id=int(did),
                x=float(b.origin.x),
                y=float(b.origin.y),
                width_pt=float(b.size.width),
                height_pt=float(b.size.height),
                scale=float(scale),
                is_main=int(did) == int(main),
            )
        )
    out.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return out


def cursor_position() -> tuple[float, float]:
    if sys.platform.startswith("linux"):
        return _cursor_linux()
    Q = _quartz()
    p = Q.CGEventGetLocation(Q.CGEventCreate(None))
    return float(p.x), float(p.y)


def display_at(x: float, y: float, displays: list[DisplayGeometry] | None = None) -> DisplayGeometry | None:
    for d in displays or list_displays():
        if d.x <= x < d.x + d.width_pt and d.y <= y < d.y + d.height_pt:
            return d
    return None


def pick_display(index: int = 0) -> DisplayGeometry:
    """index 0 = display under the cursor; 1..N = sorted list (main first)."""
    displays = list_displays()
    if not displays:
        raise RuntimeError("no active display: the screen is asleep or locked, wake it and retry")
    if index > 0:
        return displays[min(index, len(displays)) - 1]
    x, y = cursor_position()
    return display_at(x, y, displays) or displays[0]
