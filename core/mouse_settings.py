from __future__ import annotations

import ctypes
from typing import Iterable, Tuple

user32 = ctypes.windll.user32

SPI_GETMOUSE = 0x0003
SPI_SETMOUSE = 0x0004
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02


def get_mouse_params() -> Tuple[int, int, int]:
    """Read current Windows mouse acceleration tuple (threshold1, threshold2, speed)."""
    arr = (ctypes.c_int * 3)()
    if user32.SystemParametersInfoW(SPI_GETMOUSE, 0, arr, 0):
        return (int(arr[0]), int(arr[1]), int(arr[2]))
    return (0, 0, 0)


def is_enhance_pointer_precision_enabled() -> bool:
    """Return True if Windows 'Enhance pointer precision' is currently enabled."""
    _, _, speed = get_mouse_params()
    return speed != 0


def set_enhance_pointer_precision(enabled: bool) -> Tuple[bool, str]:
    """Enable or disable Windows 'Enhance pointer precision' (Mouse Properties -> Motion)."""
    params = (6, 10, 1) if enabled else (0, 0, 0)
    arr = (ctypes.c_int * 3)(*params)
    ok = bool(
        user32.SystemParametersInfoW(
            SPI_SETMOUSE,
            0,
            arr,
            SPIF_UPDATEINIFILE | SPIF_SENDCHANGE,
        )
    )
    state_label = "Bật" if enabled else "Tắt"
    if ok:
        return True, f"Đã {state_label} 'Enhance pointer precision' (Mouse: {params})."
    err = ctypes.get_last_error()
    return False, f"Không thể {state_label} 'Enhance pointer precision' (Win32 error={err})."


def restore_mouse_params(params: Iterable[int]) -> Tuple[bool, str]:
    """Restore saved (threshold1, threshold2, speed) mouse parameters."""
    vals = list(params)
    if len(vals) != 3:
        return False, "Dữ liệu khôi phục chuột không hợp lệ."
    arr = (ctypes.c_int * 3)(int(vals[0]), int(vals[1]), int(vals[2]))
    ok = bool(
        user32.SystemParametersInfoW(
            SPI_SETMOUSE,
            0,
            arr,
            SPIF_UPDATEINIFILE | SPIF_SENDCHANGE,
        )
    )
    if ok:
        return True, f"Đã khôi phục cài đặt chuột (Enhance pointer precision: {'Bật' if vals[2] != 0 else 'Tắt'})."
    return False, "Không thể khôi phục cài đặt chuột về trạng thái ban đầu."
