"""Detect user idle time via Windows GetLastInputInfo."""

import ctypes
import ctypes.wintypes


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.UINT),
        ("dwTime", ctypes.wintypes.DWORD),
    ]


# GetTickCount returns an unsigned 32-bit DWORD.  ctypes defaults to a signed
# int, which goes negative once the PC has been up ~24.9 days and makes idle
# time come out negative (idle never detected).
_kernel32 = ctypes.windll.kernel32
_kernel32.GetTickCount.restype = ctypes.wintypes.DWORD


def get_idle_duration_s() -> float:
    """Return seconds since last keyboard/mouse input."""
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii))
    # Mask to 32 bits so the subtraction stays correct across the ~49.7-day
    # tick-count wrap.
    millis = (_kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF
    return millis / 1000.0
