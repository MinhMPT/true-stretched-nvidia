from __future__ import annotations

import ctypes
import os
import sys
from typing import Sequence


def is_admin() -> bool:
    """Return True if the current process has Administrator privileges."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(
    script_path: str | None = None,
    extra_args: Sequence[str] | None = None,
) -> bool:
    """Relaunch the current script or frozen executable with UAC Administrator elevation."""
    try:
        forwarded = list(extra_args) if extra_args is not None else [
            arg for arg in sys.argv[1:] if arg != "--no-elevate"
        ]
        if getattr(sys, "frozen", False):
            exe_path = sys.executable
            params = " ".join(f'"{arg}"' for arg in forwarded)
            work_dir = os.path.dirname(exe_path)
        else:
            target = os.path.abspath(script_path or sys.argv[0])
            exe_path = sys.executable
            params = " ".join(f'"{arg}"' for arg in [target, *forwarded])
            work_dir = os.path.dirname(target)

        rc = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            exe_path,
            params,
            work_dir,
            1,
        )
        return int(rc) > 32
    except Exception:
        return False


def enable_dpi_awareness() -> None:
    """Enable per-monitor DPI awareness so tkinter renders crisply on Windows."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
