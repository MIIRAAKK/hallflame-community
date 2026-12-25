"""Screenshots of the target window, for the planner to *see* what UI Automation can't describe."""

from __future__ import annotations

import ctypes
import io
from dataclasses import dataclass

_dpi_set = False


def make_dpi_aware() -> None:
    """Use physical pixels everywhere so UIA rects, screenshots and clicks agree."""
    global _dpi_set
    if _dpi_set:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except (OSError, AttributeError):
        ctypes.windll.user32.SetProcessDPIAware()
    _dpi_set = True


@dataclass
class Shot:
    jpeg: bytes
    left: int
    top: int
    width: int
    height: int
    signature: tuple[str, bytes] | None = None

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Map normalised 0–1000 image coords to screen pixels."""
        x = min(max(x, 0), 1000)
        y = min(max(y, 0), 1000)
        return self.left + round(x / 1000 * self.width), self.top + round(y / 1000 * self.height)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    from ctypes import wintypes

    r = wintypes.RECT()
    # DWMWA_EXTENDED_FRAME_BOUNDS excludes the invisible resize border.
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _signature(hwnd, rect, img) -> tuple[str, bytes]:
    # A stable coordinate system is part of the evidence for a pointer.
    return f"{hwnd}:{rect}", img.convert("L").resize((96, 54), reducing_gap=2).tobytes()


def fingerprint(hwnd: int) -> tuple[str, bytes]:
    from PIL import ImageGrab

    rect = window_rect(hwnd)
    if rect[2] - rect[0] < 10 or rect[3] - rect[1] < 10:
        return "", b""
    return _signature(hwnd, rect, ImageGrab.grab(bbox=rect, all_screens=True))


def capture(hwnd: int, max_width: int = 1280, quality: int = 70, *, guide=False) -> Shot | None:
    from PIL import ImageGrab

    make_dpi_aware()
    left, top, right, bottom = window_rect(hwnd)
    if right - left < 10 or bottom - top < 10:
        return None
    img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    signature = _signature(hwnd, (left, top, right, bottom), img) if guide else None
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return Shot(buf.getvalue(), left, top, right - left, bottom - top, signature)
