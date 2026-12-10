from __future__ import annotations

import argparse
import sys
from typing import Sequence

from core.admin import enable_dpi_awareness, is_admin, relaunch_as_admin


def ensure_admin_and_launch(argv: Sequence[str] | None = None) -> int:
    """
    Primary entry script: automatically requests Windows Administrator (UAC)
    privileges before starting True Stretched NVIDIA.
    """
    parser = argparse.ArgumentParser(
        description="Khởi chạy True Stretched NVIDIA (tự động xin quyền Administrator)."
    )
    parser.add_argument(
        "--no-elevate",
        action="store_true",
        help="Chạy không cần nâng quyền UAC (chế độ chỉ đọc / bỏ qua bước tắt driver).",
    )
    args, remaining = parser.parse_known_args(list(argv) if argv is not None else sys.argv[1:])

    if not args.no_elevate and not is_admin():
        if relaunch_as_admin(script_path=__file__, extra_args=remaining):
            return 0
        # User declined UAC or elevation failed — inform via dialog before exiting
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            proceed = messagebox.askyesno(
                "Chưa được cấp quyền Administrator",
                "Ứng dụng cần quyền Administrator để bật/tắt Monitor Driver.\n"
                "Bạn có muốn vẫn mở ứng dụng ở chế độ giới hạn (không tắt driver) không?",
            )
            root.destroy()
            if not proceed:
                return 1
        except Exception:
            return 1

    enable_dpi_awareness()
    from ui.app import TrueStretchedApp

    app = TrueStretchedApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(ensure_admin_and_launch())
