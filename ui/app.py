from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Dict, List, Optional

from core.admin import is_admin, relaunch_as_admin
from core.backup import has_pending_recovery, load_backup
from core.display_win32 import (
    enumerate_monitors,
    generate_stretched_presets,
    get_supported_refresh_rates,
)
from core.hotkey import GlobalPanicHotkey
from core.logger import AppLogger, get_logs_dir
from core.models import MonitorInfo, StepSettings, StretchPreset, UserPreferences, ValorantProfileInfo
from core.nvidia_api import NvidiaController
from core.orchestrator import TrueStretchedOrchestrator, ValorantWatcher
from core.settings_store import load_preferences, save_preferences
from core.valorant_config import find_valorant_profiles

# Tactical Calibration Instrument Palette
BG_CANVAS = "#12161F"
BG_SURFACE = "#191F2C"
BG_ELEVATED = "#202838"
BORDER = "#2A3346"
TEXT_PRIMARY = "#ECE8E1"
TEXT_MUTED = "#8B96A8"
ACCENT_CRIMSON = "#FF4655"
ACCENT_CRIMSON_HOVER = "#E03A48"
ACCENT_SAFE = "#2EE59D"
ACCENT_WARN = "#F5A623"

FONT_DISPLAY = ("Bahnschrift", 15, "bold")
FONT_SECTION = ("Bahnschrift", 11, "bold")
FONT_BODY = ("Segoe UI", 9)
FONT_BODY_BOLD = ("Segoe UI", 9, "bold")
FONT_MONO = ("Consolas", 9)


class ConfirmRollbackDialog(tk.Toplevel):
    """Safety confirmation dialog that auto-rolls back on timeout."""

    def __init__(
        self,
        parent: tk.Tk,
        timeout_seconds: int,
        res_label: str,
        on_keep: callable,
        on_revert: callable,
    ) -> None:
        super().__init__(parent)
        self.title("Xác nhận hiển thị an toàn")
        self.configure(bg=BG_SURFACE)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self._remaining = max(5, int(timeout_seconds))
        self._on_keep = on_keep
        self._on_revert = on_revert
        self._decided = False

        w, h = 420, 200
        px = parent.winfo_x() + max(0, (parent.winfo_width() - w) // 2)
        py = parent.winfo_y() + max(0, (parent.winfo_height() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")

        frame = tk.Frame(self, bg=BG_SURFACE, highlightbackground=BORDER, highlightthickness=1, padx=20, pady=18)
        frame.pack(fill="both", expand=True)

        tk.Label(
            frame,
            text="Kiểm tra tín hiệu màn hình",
            font=FONT_SECTION,
            fg=TEXT_PRIMARY,
            bg=BG_SURFACE,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            frame,
            text=f"Đã chuyển sang {res_label}. Nếu màn hình hiển thị bình thường, hãy xác nhận để giữ cấu hình.",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            wraplength=375,
            justify="left",
        ).pack(fill="x", pady=(6, 10))

        self._countdown_var = tk.StringVar()
        tk.Label(
            frame,
            textvariable=self._countdown_var,
            font=FONT_MONO,
            fg=ACCENT_WARN,
            bg=BG_SURFACE,
            anchor="w",
        ).pack(fill="x", pady=(0, 14))

        btns = tk.Frame(frame, bg=BG_SURFACE)
        btns.pack(fill="x")

        tk.Button(
            btns,
            text="Giữ cài đặt",
            font=FONT_BODY_BOLD,
            bg=ACCENT_SAFE,
            fg="#0B1118",
            activebackground="#25C987",
            relief="flat",
            padx=16,
            pady=6,
            cursor="hand2",
            command=self._keep,
        ).pack(side="left")

        tk.Button(
            btns,
            text="Khôi phục ngay",
            font=FONT_BODY,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            activebackground=BORDER,
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
            command=self._revert,
        ).pack(side="left", padx=(10, 0))

        self.protocol("WM_DELETE_WINDOW", self._revert)
        self._tick()

    def _tick(self) -> None:
        if self._decided:
            return
        if self._remaining <= 0:
            self._revert()
            return
        self._countdown_var.set(f"Tự động khôi phục sau {self._remaining} giây...")
        self._remaining -= 1
        self.after(1000, self._tick)

    def _keep(self) -> None:
        if self._decided:
            return
        self._decided = True
        self.destroy()
        self._on_keep()

    def _revert(self) -> None:
        if self._decided:
            return
        self._decided = True
        self.destroy()
        self._on_revert()


class TrueStretchedApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("True Stretched NVIDIA — Valorant Display Calibration")
        self.configure(bg=BG_CANVAS)
        self.geometry("1160x790")
        self.minsize(1000, 700)

        self.logger = AppLogger()
        self.orchestrator = TrueStretchedOrchestrator(self.logger)
        self.prefs: UserPreferences = load_preferences()

        self.monitors: List[MonitorInfo] = []
        self.presets: List[StretchPreset] = []
        self.is_stretched_active = False
        self._busy = False
        self._restoring_prefs = True

        # Step toggle vars initialized from saved preferences
        st = self.prefs.steps
        self.var_step_nvidia_res = tk.BooleanVar(value=st.create_nvidia_profile)
        self.var_step_nvidia_scale = tk.BooleanVar(value=st.set_nvidia_fullscreen_scaling)
        self.var_step_mon_driver = tk.BooleanVar(value=st.disable_monitor_driver)
        self.var_step_valorant_ini = tk.BooleanVar(value=st.configure_valorant_ini)
        self.var_step_win_res = tk.BooleanVar(value=st.set_windows_resolution)
        self.var_step_mouse_accel = tk.BooleanVar(value=st.configure_mouse_precision)
        self.var_enhance_pointer_precision = tk.StringVar(
            value="Bật" if st.enhance_pointer_precision else "Tắt (Khuyên dùng cho FPS)"
        )
        self.var_ini_readonly = tk.BooleanVar(value=st.set_ini_readonly)
        self.var_confirm_timeout = tk.BooleanVar(value=st.require_confirm_timeout)
        self.var_confirm_seconds = tk.IntVar(value=st.confirm_timeout_seconds)
        self.var_test_mode = tk.BooleanVar(value=st.test_mode_before_apply)
        self.var_enforce_safe_hz = tk.BooleanVar(value=st.enforce_safe_max_hz)
        self.var_auto_max_hz = tk.BooleanVar(value=self.prefs.auto_max_safe_hz)
        self.var_scaling_performer = tk.StringVar(
            value="GPU (Full-screen Stretched)"
            if st.scaling_performer != "display"
            else "Display (Màn hình tự scale)"
        )
        self.var_auto_watch = tk.BooleanVar(value=st.auto_watch_valorant)
        self.var_custom_val_dir = tk.StringVar(value=st.custom_valorant_config_dir)

        # Selection vars
        self.var_monitor = tk.StringVar()
        self.var_preset = tk.StringVar()
        self.var_custom_w = tk.StringVar(value=str(self.prefs.target_width))
        self.var_custom_h = tk.StringVar(value=str(self.prefs.target_height))
        self.var_target_hz = tk.IntVar(value=self.prefs.target_hz or 60)
        self.var_max_hz_label = tk.StringVar(value="Max an toàn: -- Hz")
        self.var_hotkey_label = tk.StringVar(value="Phím tắt khẩn cấp: Ctrl+Shift+F12")
        self.var_val_profile_filter = tk.StringVar(value="Tất cả tài khoản")
        mode_labels = {
            1: "Windowed Fullscreen (1 - Khuyên dùng)",
            0: "Fullscreen (0)",
            2: "Legacy Mode (2)",
        }
        self.var_val_display_mode = tk.StringVar(
            value=mode_labels.get(st.valorant_fullscreen_mode, mode_labels[1])
        )

        self._step_badges: Dict[str, tk.Label] = {}
        self._valorant_profiles: List[ValorantProfileInfo] = []

        self._configure_ttk_styles()
        self._build_ui()
        self.report_callback_exception = self._handle_tk_exception

        # Global Panic Hotkey
        self._hotkey = GlobalPanicHotkey(
            on_trigger=lambda: self.after(0, self._emergency_restore),
            on_status=lambda ok, label: self.after(0, self._on_hotkey_status, ok, label),
        )
        self._hotkey.start()

        # Optional Valorant Watcher
        self._watcher = ValorantWatcher(
            on_valorant_started=lambda: self.after(0, self._on_watcher_started),
            on_valorant_stopped=lambda: self.after(0, self._on_watcher_stopped),
        )
        if self.var_auto_watch.get():
            self._watcher.start()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Load historical logs from previous sessions first
        self._load_existing_logs()

        # Initial load
        self._refresh_monitors(apply_saved_prefs=True)
        self._refresh_valorant_profiles()
        self._restoring_prefs = False
        self._poll_logs()
        self.after(300, self._check_pending_recovery)

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            fieldbackground=BG_ELEVATED,
            background=BG_ELEVATED,
            foreground=TEXT_PRIMARY,
            bordercolor=BORDER,
            arrowcolor=TEXT_PRIMARY,
            padding=5,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", BG_ELEVATED)],
            selectbackground=[("readonly", BG_ELEVATED)],
            selectforeground=[("readonly", TEXT_PRIMARY)],
        )

    def _panel(self, parent: tk.Widget, **pack_kw) -> tk.Frame:
        frame = tk.Frame(
            parent,
            bg=BG_SURFACE,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        if pack_kw:
            frame.pack(**pack_kw)
        return frame

    def _build_ui(self) -> None:
        # Top Header Bar
        header = tk.Frame(self, bg=BG_SURFACE, highlightbackground=BORDER, highlightthickness=1, padx=20, pady=12)
        header.pack(fill="x")

        title_box = tk.Frame(header, bg=BG_SURFACE)
        title_box.pack(side="left")
        tk.Label(
            title_box,
            text="True Stretched NVIDIA",
            font=FONT_DISPLAY,
            fg=TEXT_PRIMARY,
            bg=BG_SURFACE,
        ).pack(side="left")
        tk.Label(
            title_box,
            text="  Valorant Display Calibration",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
        ).pack(side="left", pady=(3, 0))

        right_hdr = tk.Frame(header, bg=BG_SURFACE)
        right_hdr.pack(side="right")

        tk.Label(
            right_hdr,
            textvariable=self.var_hotkey_label,
            font=FONT_MONO,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
        ).pack(side="left", padx=(0, 14))

        if is_admin():
            tk.Label(
                right_hdr,
                text="Administrator",
                font=FONT_BODY_BOLD,
                fg=ACCENT_SAFE,
                bg=BG_ELEVATED,
                padx=10,
                pady=4,
            ).pack(side="left", padx=(0, 10))
        else:
            tk.Button(
                right_hdr,
                text="Cấp quyền Admin",
                font=FONT_BODY_BOLD,
                fg="#0B1118",
                bg=ACCENT_WARN,
                activebackground="#D9901A",
                relief="flat",
                padx=10,
                pady=4,
                cursor="hand2",
                command=self._request_admin,
            ).pack(side="left", padx=(0, 10))

        tk.Button(
            right_hdr,
            text="Khôi phục khẩn cấp",
            font=FONT_BODY,
            fg=TEXT_PRIMARY,
            bg=BG_ELEVATED,
            activebackground=BORDER,
            relief="flat",
            padx=12,
            pady=4,
            cursor="hand2",
            command=self._emergency_restore,
        ).pack(side="left")

        # Main 2-column body
        body = tk.Frame(self, bg=BG_CANVAS, padx=18, pady=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=5, uniform="col")
        body.columnconfigure(1, weight=6, uniform="col")
        body.rowconfigure(0, weight=1)

        left_col = tk.Frame(body, bg=BG_CANVAS)
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        right_col = tk.Frame(body, bg=BG_CANVAS)
        right_col.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        self._build_left_column(left_col)
        self._build_right_column(right_col)

    def _build_left_column(self, parent: tk.Frame) -> None:
        # 1. Master Toggle Card
        hero = self._panel(parent, fill="x", pady=(0, 10))
        hero_in = tk.Frame(hero, bg=BG_SURFACE, padx=16, pady=12)
        hero_in.pack(fill="x")

        top_row = tk.Frame(hero_in, bg=BG_SURFACE)
        top_row.pack(fill="x")

        self._status_dot = tk.Label(top_row, text="●", font=("Segoe UI", 12), fg=TEXT_MUTED, bg=BG_SURFACE)
        self._status_dot.pack(side="left")
        self._status_text = tk.Label(
            top_row,
            text="Trạng thái: Màn hình gốc (Native)",
            font=FONT_SECTION,
            fg=TEXT_PRIMARY,
            bg=BG_SURFACE,
        )
        self._status_text.pack(side="left", padx=(6, 0))

        self._toggle_btn = tk.Button(
            hero_in,
            text="Bật True Stretched",
            font=("Bahnschrift", 12, "bold"),
            fg=TEXT_PRIMARY,
            bg=ACCENT_CRIMSON,
            activebackground=ACCENT_CRIMSON_HOVER,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            pady=9,
            cursor="hand2",
            command=self._on_toggle_clicked,
        )
        self._toggle_btn.pack(fill="x", pady=(10, 8))

        tk.Checkbutton(
            hero_in,
            text="Tự động bật/tắt khi mở & thoát Valorant (Auto-Watch)",
            variable=self.var_auto_watch,
            command=self._on_auto_watch_toggled,
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            selectcolor=BG_ELEVATED,
            activebackground=BG_SURFACE,
            activeforeground=TEXT_PRIMARY,
        ).pack(anchor="w")

        # 2. Display & Profile Config
        disp = self._panel(parent, fill="x", pady=(0, 10))
        disp_in = tk.Frame(disp, bg=BG_SURFACE, padx=16, pady=12)
        disp_in.pack(fill="x")

        hdr = tk.Frame(disp_in, bg=BG_SURFACE)
        hdr.pack(fill="x", pady=(0, 6))
        tk.Label(hdr, text="Cấu hình màn hình & độ phân giải", font=FONT_SECTION, fg=TEXT_PRIMARY, bg=BG_SURFACE).pack(side="left")
        tk.Button(
            hdr,
            text="Làm mới",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
            command=lambda: self._refresh_monitors(apply_saved_prefs=False),
        ).pack(side="right")

        tk.Label(disp_in, text="Màn hình mục tiêu", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).pack(anchor="w")
        self._mon_combo = ttk.Combobox(disp_in, textvariable=self.var_monitor, state="readonly")
        self._mon_combo.pack(fill="x", pady=(2, 8))
        self._mon_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_monitor_changed(preserve_custom=False))

        preset_hdr = tk.Frame(disp_in, bg=BG_SURFACE)
        preset_hdr.pack(fill="x")
        tk.Label(preset_hdr, text="Preset True Stretched", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).pack(side="left")
        tk.Button(
            preset_hdr,
            text="Cập nhật từ NVIDIA",
            font=FONT_BODY,
            fg=ACCENT_SAFE,
            bg=BG_ELEVATED,
            relief="flat",
            padx=7,
            pady=1,
            cursor="hand2",
            command=self._sync_nvidia_profiles,
        ).pack(side="right", padx=(5, 0))
        tk.Button(
            preset_hdr,
            text="+ Lưu preset",
            font=FONT_BODY,
            fg=ACCENT_SAFE,
            bg=BG_ELEVATED,
            relief="flat",
            padx=7,
            pady=1,
            cursor="hand2",
            command=self._save_custom_preset,
        ).pack(side="right")
        tk.Button(
            preset_hdr,
            text="Xóa preset",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=7,
            pady=1,
            cursor="hand2",
            command=self._delete_custom_preset,
        ).pack(side="right", padx=(0, 5))

        self._preset_combo = ttk.Combobox(disp_in, textvariable=self.var_preset, state="readonly")
        self._preset_combo.pack(fill="x", pady=(3, 8))
        self._preset_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_preset_changed())

        grid = tk.Frame(disp_in, bg=BG_SURFACE)
        grid.pack(fill="x", pady=(0, 8))

        tk.Label(grid, text="Rộng (px)", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).grid(row=0, column=0, sticky="w")
        tk.Label(grid, text="Cao (px)", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).grid(row=0, column=1, sticky="w", padx=(10, 0))
        tk.Label(grid, text="Tần số quét (Hz)", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).grid(row=0, column=2, sticky="w", padx=(10, 0))

        e_w = tk.Entry(grid, textvariable=self.var_custom_w, width=9, font=FONT_MONO, bg=BG_ELEVATED, fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY, relief="flat")
        e_w.grid(row=1, column=0, sticky="w", pady=(2, 0), ipady=4)
        e_w.bind("<KeyRelease>", lambda _e: self._on_custom_dim_changed())

        e_h = tk.Entry(grid, textvariable=self.var_custom_h, width=9, font=FONT_MONO, bg=BG_ELEVATED, fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY, relief="flat")
        e_h.grid(row=1, column=1, sticky="w", padx=(10, 0), pady=(2, 0), ipady=4)
        e_h.bind("<KeyRelease>", lambda _e: self._on_custom_dim_changed())

        self._hz_spin = tk.Spinbox(
            grid,
            from_=60,
            to=540,
            textvariable=self.var_target_hz,
            width=7,
            font=FONT_MONO,
            bg=BG_ELEVATED,
            fg=ACCENT_SAFE,
            buttonbackground=BORDER,
            relief="flat",
            command=self._redraw_preview,
        )
        self._hz_spin.grid(row=1, column=2, sticky="w", padx=(10, 0), pady=(2, 0), ipady=3)
        self._hz_spin.bind("<KeyRelease>", lambda _e: self._redraw_preview())

        tk.Label(
            grid,
            textvariable=self.var_max_hz_label,
            font=FONT_MONO,
            fg=ACCENT_SAFE,
            bg=BG_SURFACE,
        ).grid(row=1, column=3, sticky="w", padx=(12, 0))

        tk.Checkbutton(
            disp_in,
            text="Tự động quét & chọn Max Hz an toàn (không OC) cho FPS",
            variable=self.var_auto_max_hz,
            command=self._on_auto_max_hz_toggled,
            font=FONT_BODY,
            fg=ACCENT_SAFE,
            bg=BG_SURFACE,
            selectcolor=BG_ELEVATED,
            activebackground=BG_SURFACE,
            activeforeground=ACCENT_SAFE,
        ).pack(anchor="w", pady=(0, 4))

        action_row = tk.Frame(disp_in, bg=BG_SURFACE)
        action_row.pack(fill="x", pady=(2, 0))

        self._create_nv_btn = tk.Button(
            action_row,
            text="Tạo profile NVIDIA",
            font=FONT_BODY_BOLD,
            fg=TEXT_PRIMARY,
            bg=ACCENT_CRIMSON,
            activebackground=ACCENT_CRIMSON_HOVER,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._create_nvidia_profile_now,
        )
        self._create_nv_btn.pack(side="left")

        tk.Button(
            action_row,
            text="Quét Max Hz",
            font=FONT_BODY_BOLD,
            fg=ACCENT_SAFE,
            bg=BG_ELEVATED,
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._scan_and_apply_max_hz,
        ).pack(side="left", padx=(8, 0))

        tk.Button(
            action_row,
            text="Kiểm tra hệ thống",
            font=FONT_BODY_BOLD,
            fg=TEXT_PRIMARY,
            bg=BG_ELEVATED,
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._run_diagnostics,
        ).pack(side="left", padx=(8, 0))

        tk.Button(
            action_row,
            text="Mở NVIDIA Control Panel",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=NvidiaController.open_nvidia_control_panel,
        ).pack(side="left", padx=(8, 0))

        # 3. Pipeline Steps & Granular Settings
        steps = self._panel(parent, fill="both", expand=True)
        steps_in = tk.Frame(steps, bg=BG_SURFACE, padx=16, pady=12)
        steps_in.pack(fill="both", expand=True)

        shdr = tk.Frame(steps_in, bg=BG_SURFACE)
        shdr.pack(fill="x", pady=(0, 6))
        tk.Label(shdr, text="Quy trình & Tùy chỉnh từng bước", font=FONT_SECTION, fg=TEXT_PRIMARY, bg=BG_SURFACE).pack(side="left")
        tk.Button(
            shdr,
            text="Mặc định",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=7,
            pady=1,
            cursor="hand2",
            command=self._reset_preferences,
        ).pack(side="right")

        step_defs = [
            ("backup", "0. Lưu backup trạng thái ban đầu (bắt buộc)", None),
            ("nvidia_res", "1. Tạo profile NVIDIA & giữ Hz an toàn", self.var_step_nvidia_res),
            ("nvidia_scale", "2. NVIDIA Scaling: Full-screen trên GPU", self.var_step_nvidia_scale),
            ("valorant_ini", "3. Chỉnh Valorant: Windowed Fullscreen + Fill", self.var_step_valorant_ini),
            ("win_res", "4. Đổi độ phân giải Windows & ổn định Hz", self.var_step_win_res),
            ("mon_driver", "5. Tắt PnP Monitor Driver của màn hình chọn", self.var_step_mon_driver),
            ("mouse_accel", "6. Chuột: Chỉnh Enhance pointer precision", self.var_step_mouse_accel),
        ]

        for key, label_txt, var in step_defs:
            row = tk.Frame(steps_in, bg=BG_SURFACE)
            row.pack(fill="x", pady=1)
            if var is not None:
                tk.Checkbutton(
                    row,
                    text=label_txt,
                    variable=var,
                    command=self._persist_preferences,
                    font=FONT_BODY,
                    fg=TEXT_PRIMARY,
                    bg=BG_SURFACE,
                    selectcolor=BG_ELEVATED,
                    activebackground=BG_SURFACE,
                    activeforeground=TEXT_PRIMARY,
                ).pack(side="left")
            else:
                tk.Label(row, text=f"  {label_txt}", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).pack(side="left")

            badge = tk.Label(row, text="Chờ", font=FONT_MONO, fg=TEXT_MUTED, bg=BG_ELEVATED, padx=6, pady=1)
            badge.pack(side="right")
            self._step_badges[key] = badge

        sep = tk.Frame(steps_in, bg=BORDER, height=1)
        sep.pack(fill="x", pady=6)

        scale_row = tk.Frame(steps_in, bg=BG_SURFACE)
        scale_row.pack(fill="x", pady=(0, 4))
        tk.Label(
            scale_row,
            text="Perform scaling on:",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
        ).pack(side="left")
        self._scaling_combo = ttk.Combobox(
            scale_row,
            textvariable=self.var_scaling_performer,
            values=["GPU (Full-screen Stretched)", "Display (Màn hình tự scale)"],
            state="readonly",
            width=26,
        )
        self._scaling_combo.pack(side="left", padx=(8, 6))
        self._scaling_combo.bind("<<ComboboxSelected>>", lambda _e: self._persist_preferences())
        tk.Button(
            scale_row,
            text="Áp dụng ngay",
            font=FONT_BODY,
            fg=ACCENT_SAFE,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=1,
            cursor="hand2",
            command=self._apply_scaling_now,
        ).pack(side="left")

        mouse_row = tk.Frame(steps_in, bg=BG_SURFACE)
        mouse_row.pack(fill="x", pady=(0, 4))
        tk.Label(
            mouse_row,
            text="Enhance pointer precision:",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
        ).pack(side="left")
        self._mouse_combo = ttk.Combobox(
            mouse_row,
            textvariable=self.var_enhance_pointer_precision,
            values=["Tắt (Khuyên dùng cho FPS)", "Bật"],
            state="readonly",
            width=23,
        )
        self._mouse_combo.pack(side="left", padx=(8, 6))
        self._mouse_combo.bind("<<ComboboxSelected>>", lambda _e: self._persist_preferences())
        tk.Button(
            mouse_row,
            text="Áp dụng ngay",
            font=FONT_BODY,
            fg=ACCENT_SAFE,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=1,
            cursor="hand2",
            command=self._apply_mouse_precision_now,
        ).pack(side="left")

        tk.Checkbutton(
            steps_in,
            text="Chặn vượt ngưỡng Max Safe Hz (không overclock)",
            variable=self.var_enforce_safe_hz,
            command=self._on_safe_hz_toggled,
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            selectcolor=BG_ELEVATED,
            activebackground=BG_SURFACE,
        ).pack(anchor="w")

        tk.Checkbutton(
            steps_in,
            text="Kiểm tra CDS_TEST trước khi áp dụng độ phân giải",
            variable=self.var_test_mode,
            command=self._persist_preferences,
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            selectcolor=BG_ELEVATED,
            activebackground=BG_SURFACE,
        ).pack(anchor="w")

        tk.Checkbutton(
            steps_in,
            text="Khóa Read-only file GameUserSettings.ini khi bật",
            variable=self.var_ini_readonly,
            command=self._persist_preferences,
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            selectcolor=BG_ELEVATED,
            activebackground=BG_SURFACE,
        ).pack(anchor="w")

        timeout_row = tk.Frame(steps_in, bg=BG_SURFACE)
        timeout_row.pack(fill="x")
        tk.Checkbutton(
            timeout_row,
            text="Xác nhận an toàn (tự khôi phục sau:",
            variable=self.var_confirm_timeout,
            command=self._persist_preferences,
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            selectcolor=BG_ELEVATED,
            activebackground=BG_SURFACE,
        ).pack(side="left")
        tk.Spinbox(
            timeout_row,
            from_=5,
            to=60,
            textvariable=self.var_confirm_seconds,
            width=4,
            font=FONT_MONO,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            buttonbackground=BORDER,
            relief="flat",
            command=self._persist_preferences,
        ).pack(side="left", padx=4)
        tk.Label(timeout_row, text="giây)", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).pack(side="left")

    def _build_right_column(self, parent: tk.Frame) -> None:
        # 1. Live Viewport Geometry Preview
        prev = self._panel(parent, fill="x", pady=(0, 10))
        prev_in = tk.Frame(prev, bg=BG_SURFACE, padx=16, pady=12)
        prev_in.pack(fill="x")

        tk.Label(prev_in, text="Mô phỏng tỉ lệ hiển thị (Viewport Geometry)", font=FONT_SECTION, fg=TEXT_PRIMARY, bg=BG_SURFACE).pack(anchor="w", pady=(0, 8))

        self._preview_canvas = tk.Canvas(
            prev_in,
            height=180,
            bg=BG_CANVAS,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self._preview_canvas.pack(fill="x")
        self._preview_canvas.bind("<Configure>", lambda _e: self._redraw_preview())

        self._preview_meta = tk.Label(
            prev_in,
            text="",
            font=FONT_MONO,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            anchor="w",
        )
        self._preview_meta.pack(fill="x", pady=(6, 0))

        # 2. Valorant Profiles & Custom Config Path
        val_panel = self._panel(parent, fill="x", pady=(0, 10))
        val_in = tk.Frame(val_panel, bg=BG_SURFACE, padx=16, pady=12)
        val_in.pack(fill="x")

        vhdr = tk.Frame(val_in, bg=BG_SURFACE)
        vhdr.pack(fill="x")
        tk.Label(vhdr, text="Cấu hình tài khoản Valorant", font=FONT_SECTION, fg=TEXT_PRIMARY, bg=BG_SURFACE).pack(side="left")
        tk.Button(
            vhdr,
            text="Quét lại",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
            command=self._refresh_valorant_profiles,
        ).pack(side="right")
        tk.Button(
            vhdr,
            text="Chọn thư mục...",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
            command=self._browse_valorant_dir,
        ).pack(side="right", padx=(0, 6))

        self._val_info_label = tk.Label(
            val_in,
            text="Đang quét...",
            font=FONT_MONO,
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            anchor="w",
            justify="left",
        )
        self._val_info_label.pack(fill="x", pady=(6, 6))

        prof_row = tk.Frame(val_in, bg=BG_SURFACE)
        prof_row.pack(fill="x")
        tk.Label(prof_row, text="Profile:", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).pack(side="left")
        self._val_profile_combo = ttk.Combobox(prof_row, textvariable=self.var_val_profile_filter, state="readonly")
        self._val_profile_combo.pack(side="left", fill="x", expand=True, padx=(8, 6))
        self._val_profile_combo.bind("<<ComboboxSelected>>", lambda _e: self._persist_preferences())
        tk.Button(
            prof_row,
            text="Đặt tên nick...",
            font=FONT_BODY,
            fg=ACCENT_SAFE,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
            command=self._rename_valorant_profile,
        ).pack(side="right")

        mode_row = tk.Frame(val_in, bg=BG_SURFACE)
        mode_row.pack(fill="x", pady=(6, 0))
        tk.Label(mode_row, text="Display Mode (Game):", font=FONT_BODY, fg=TEXT_MUTED, bg=BG_SURFACE).pack(side="left")
        self._val_mode_combo = ttk.Combobox(
            mode_row,
            textvariable=self.var_val_display_mode,
            values=[
                "Windowed Fullscreen (1 - Khuyên dùng)",
                "Fullscreen (0)",
                "Legacy Mode (2)",
            ],
            state="readonly",
        )
        self._val_mode_combo.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self._val_mode_combo.bind("<<ComboboxSelected>>", lambda _e: self._persist_preferences())

        # 3. Live Execution Log
        log_panel = self._panel(parent, fill="both", expand=True)
        log_in = tk.Frame(log_panel, bg=BG_SURFACE, padx=16, pady=12)
        log_in.pack(fill="both", expand=True)

        lhdr = tk.Frame(log_in, bg=BG_SURFACE)
        lhdr.pack(fill="x", pady=(0, 8))
        tk.Label(lhdr, text="Nhật ký hoạt động (Live Log)", font=FONT_SECTION, fg=TEXT_PRIMARY, bg=BG_SURFACE).pack(side="left")

        tk.Button(
            lhdr,
            text="Xóa log",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
            command=self._clear_log,
        ).pack(side="right", padx=(6, 0))

        tk.Button(
            lhdr,
            text="Mở thư mục Log",
            font=FONT_BODY,
            fg=TEXT_MUTED,
            bg=BG_ELEVATED,
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
            command=lambda: os.startfile(str(get_logs_dir())),
        ).pack(side="right")

        log_box = tk.Frame(log_in, bg=BG_CANVAS, highlightbackground=BORDER, highlightthickness=1)
        log_box.pack(fill="both", expand=True)

        self._log_text = tk.Text(
            log_box,
            bg=BG_CANVAS,
            fg=TEXT_PRIMARY,
            font=FONT_MONO,
            relief="flat",
            wrap="word",
            state="disabled",
            padx=10,
            pady=8,
        )
        scroll = tk.Scrollbar(log_box, command=self._log_text.yview)
        self._log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self._log_text.pack(side="left", fill="both", expand=True)

        self._log_text.tag_configure("INFO", foreground=TEXT_MUTED)
        self._log_text.tag_configure("SUCCESS", foreground=ACCENT_SAFE)
        self._log_text.tag_configure("WARNING", foreground=ACCENT_WARN)
        self._log_text.tag_configure("ERROR", foreground=ACCENT_CRIMSON)

    # --- Logic & Event Handlers ---

    def _selected_monitor(self) -> Optional[MonitorInfo]:
        idx = self._mon_combo.current()
        if 0 <= idx < len(self.monitors):
            return self.monitors[idx]
        return None

    def _refresh_monitors(self, apply_saved_prefs: bool = False) -> None:
        prev_device = (
            self.prefs.selected_device_name
            if apply_saved_prefs
            else (self._selected_monitor().device_name if self._selected_monitor() else "")
        )
        self.monitors = enumerate_monitors()
        if not self.monitors:
            self.logger.error("Không tìm thấy màn hình nào đang hoạt động.")
            return

        labels = [m.display_label for m in self.monitors]
        self._mon_combo["values"] = labels

        target_idx = 0
        if prev_device:
            for i, m in enumerate(self.monitors):
                if m.device_name == prev_device:
                    target_idx = i
                    break
        self._mon_combo.current(target_idx)
        self._on_monitor_changed(preserve_custom=True, apply_saved_prefs=apply_saved_prefs)
        self.logger.info(f"Đã nhận diện {len(self.monitors)} màn hình.")

    def _on_monitor_changed(self, preserve_custom: bool = False, apply_saved_prefs: bool = False) -> None:
        mon = self._selected_monitor()
        if not mon:
            return

        nv_modes = (
            self.orchestrator.nvidia.list_custom_displays(mon.device_name)
            if mon.is_nvidia_gpu
            else []
        )
        self.presets = generate_stretched_presets(
            mon.native_width,
            mon.native_height,
            self.prefs.custom_presets,
            nvidia_modes=nv_modes,
        )
        self._preset_combo["values"] = [p.label for p in self.presets]

        if apply_saved_prefs and self.prefs.target_width > 0 and self.prefs.target_height > 0:
            self.var_custom_w.set(str(self.prefs.target_width))
            self.var_custom_h.set(str(self.prefs.target_height))
            matched = next(
                (i for i, p in enumerate(self.presets) if p.width == self.prefs.target_width and p.height == self.prefs.target_height),
                -1,
            )
            if matched >= 0:
                self._preset_combo.current(matched)
            elif self.presets:
                self._preset_combo.set(f"{self.prefs.target_width}x{self.prefs.target_height} (Tùy chỉnh)")
        elif not preserve_custom and self.presets:
            self._preset_combo.current(0)
            self._on_preset_changed()

        max_to = mon.max_safe_hz if self.var_enforce_safe_hz.get() else 540
        self._hz_spin.configure(to=max_to)
        if self.var_auto_max_hz.get():
            self.var_target_hz.set(mon.max_safe_hz)
        elif apply_saved_prefs and 60 <= self.prefs.target_hz <= max_to:
            self.var_target_hz.set(self.prefs.target_hz)
        elif not preserve_custom or self.var_target_hz.get() > max_to:
            self.var_target_hz.set(mon.max_safe_hz)

        self.var_max_hz_label.set(f"Max an toàn: {mon.max_safe_hz}Hz (EDID)")
        self._redraw_preview()
        self._persist_preferences()

        if not mon.is_nvidia_gpu:
            self.logger.warning(
                f"Lưu ý: {mon.friendly_name} đang kết nối qua {mon.adapter_name}. "
                "Nếu đây là laptop Optimus không có MUX Switch, NVIDIA Custom Resolution có thể không khả dụng."
            )

    def _on_auto_max_hz_toggled(self) -> None:
        if self.var_auto_max_hz.get():
            self._scan_and_apply_max_hz(rescan=False)
        self._persist_preferences()

    def _scan_and_apply_max_hz(self, rescan: bool = True) -> None:
        if rescan:
            self._refresh_monitors(apply_saved_prefs=False)
        mon = self._selected_monitor()
        if not mon:
            return
        rates = get_supported_refresh_rates(mon)
        self.var_target_hz.set(mon.max_safe_hz)
        self._redraw_preview()
        self._persist_preferences()
        rates_str = ", ".join(f"{r}Hz" for r in rates) if rates else f"{mon.max_safe_hz}Hz"
        self.logger.success(
            f"Đã quét tần số quét an toàn (không OC) trên {mon.friendly_name}: [{rates_str}] -> Chọn cao nhất: {mon.max_safe_hz}Hz."
        )

    def _on_preset_changed(self) -> None:
        idx = self._preset_combo.current()
        if 0 <= idx < len(self.presets):
            p = self.presets[idx]
            self.var_custom_w.set(str(p.width))
            self.var_custom_h.set(str(p.height))
            self._redraw_preview()
            self._persist_preferences()

    def _on_custom_dim_changed(self) -> None:
        self._redraw_preview()
        self._persist_preferences()

    def _on_safe_hz_toggled(self) -> None:
        mon = self._selected_monitor()
        if mon:
            max_to = mon.max_safe_hz if self.var_enforce_safe_hz.get() else 540
            self._hz_spin.configure(to=max_to)
            try:
                if self.var_enforce_safe_hz.get() and self.var_target_hz.get() > mon.max_safe_hz:
                    self.var_target_hz.set(mon.max_safe_hz)
            except (tk.TclError, ValueError):
                self.var_target_hz.set(mon.max_safe_hz)
        self._redraw_preview()
        self._persist_preferences()

    def _save_custom_preset(self) -> None:
        try:
            w = int(self.var_custom_w.get())
            h = int(self.var_custom_h.get())
        except ValueError:
            messagebox.showerror("Lỗi", "Nhập chiều rộng và chiều cao hợp lệ trước khi lưu preset.")
            return
        if w < 640 or h < 480:
            messagebox.showerror("Lỗi", "Độ phân giải tối thiểu là 640x480.")
            return

        # Deduplicate
        self.prefs.custom_presets = [
            p for p in self.prefs.custom_presets if not (int(p.get("width", 0)) == w and int(p.get("height", 0)) == h)
        ]
        self.prefs.custom_presets.insert(0, {"name": f"Custom {w}x{h}", "width": w, "height": h})
        self._persist_preferences()
        mon = self._selected_monitor()
        if mon:
            self.presets = generate_stretched_presets(mon.native_width, mon.native_height, self.prefs.custom_presets)
            self._preset_combo["values"] = [p.label for p in self.presets]
            self._preset_combo.current(0)
        self.logger.success(f"Đã lưu preset tùy chỉnh {w}x{h}.")

    def _sync_nvidia_profiles(self) -> None:
        mon = self._selected_monitor()
        if not mon:
            self.logger.error("Chưa chọn màn hình để đồng bộ profile NVIDIA.")
            return
        if not mon.is_nvidia_gpu:
            self.logger.warning(f"Màn hình {mon.friendly_name} không nối trực tiếp GPU NVIDIA.")
            return
        nv_modes = self.orchestrator.nvidia.list_custom_displays(mon.device_name)
        self.presets = generate_stretched_presets(
            mon.native_width,
            mon.native_height,
            self.prefs.custom_presets,
            nvidia_modes=nv_modes,
        )
        self._preset_combo["values"] = [p.label for p in self.presets]
        if nv_modes:
            self._preset_combo.current(0)
            self._on_preset_changed()
            found_str = ", ".join(f"{m.width}x{m.height}@{m.refresh_hz}Hz" for m in nv_modes)
            self.logger.success(f"Đã cập nhật {len(nv_modes)} profile từ NVIDIA: {found_str}")
        else:
            self.logger.info("Không tìm thấy Custom Resolution nào đã lưu trong NVIDIA Control Panel.")

    def _delete_custom_preset(self) -> None:
        idx = self._preset_combo.current()
        if not (0 <= idx < len(self.presets)):
            return
        p = self.presets[idx]
        if not p.is_custom:
            messagebox.showinfo("Thông báo", "Chỉ có thể xóa các preset do người dùng tự lưu.")
            return
        self.prefs.custom_presets = [
            item for item in self.prefs.custom_presets
            if not (int(item.get("width", 0)) == p.width and int(item.get("height", 0)) == p.height)
        ]
        self._persist_preferences()
        self._on_monitor_changed(preserve_custom=False)
        self.logger.info(f"Đã xóa preset tùy chỉnh {p.width}x{p.height}.")

    def _redraw_preview(self) -> None:
        c = self._preview_canvas
        c.delete("all")
        cw = max(300, c.winfo_width())
        ch = max(150, c.winfo_height())

        mon = self._selected_monitor()
        nat_w = mon.native_width if mon else 1920
        nat_h = mon.native_height if mon else 1080
        try:
            hz = int(self.var_target_hz.get())
        except (tk.TclError, ValueError):
            hz = mon.max_safe_hz if mon else 60

        try:
            tgt_w = max(320, int(self.var_custom_w.get()))
            tgt_h = max(240, int(self.var_custom_h.get()))
        except (tk.TclError, ValueError):
            tgt_w, tgt_h = 1440, 1080

        pad = 22
        avail_w = cw - pad * 2
        avail_h = ch - pad * 2
        scale = min(avail_w / nat_w, avail_h / nat_h)
        pw = int(nat_w * scale)
        ph = int(nat_h * scale)
        x0 = (cw - pw) // 2
        y0 = (ch - ph) // 2

        c.create_rectangle(x0, y0, x0 + pw, y0 + ph, outline=BORDER, width=2, fill="#151B26")

        nat_aspect = nat_w / nat_h
        tgt_aspect = tgt_w / tgt_h
        if tgt_aspect < nat_aspect:
            inner_w = int(ph * tgt_aspect)
            ix0 = x0 + (pw - inner_w) // 2
            c.create_rectangle(ix0, y0 + 2, ix0 + inner_w, y0 + ph - 2, outline=TEXT_MUTED, dash=(4, 4), width=1)

        c.create_rectangle(x0 + 3, y0 + 3, x0 + pw - 3, y0 + ph - 3, outline=ACCENT_CRIMSON, width=2)

        stretch_ratio = nat_aspect / tgt_aspect if tgt_aspect > 0 else 1.0
        c.create_text(
            cw // 2,
            ch // 2 - 10,
            text=f"{tgt_w} × {tgt_h}  @  {hz}Hz",
            fill=TEXT_PRIMARY,
            font=("Consolas", 12, "bold"),
        )
        c.create_text(
            cw // 2,
            ch // 2 + 14,
            text=f"Độ giãn ngang: {stretch_ratio:.2f}x  |  Full-screen Fill (Không viền đen)",
            fill=ACCENT_SAFE if stretch_ratio > 1.02 else TEXT_MUTED,
            font=FONT_BODY,
        )

        self._preview_meta.configure(
            text=f"Gốc: {nat_w}x{nat_h} ({nat_aspect:.2f}:1)  ->  Mục tiêu: {tgt_w}x{tgt_h} ({tgt_aspect:.2f}:1)"
        )

    def _browse_valorant_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Chọn thư mục VALORANT\\Saved\\Config hoặc WindowsClient")
        if chosen:
            self.var_custom_val_dir.set(chosen)
            self._refresh_valorant_profiles()
            self._persist_preferences()

    def _refresh_valorant_profiles(self) -> None:
        custom_dir = self.var_custom_val_dir.get().strip()
        self._valorant_profiles = find_valorant_profiles(
            custom_dir, aliases=self.prefs.valorant_profile_aliases
        )
        options = ["Tất cả tài khoản"] + [p.display_label for p in self._valorant_profiles]
        self._val_profile_combo["values"] = options

        saved_sel = self.prefs.steps.selected_valorant_profiles
        matched_label = "Tất cả tài khoản"
        if saved_sel:
            for p in self._valorant_profiles:
                if p.profile_id == saved_sel[0]:
                    matched_label = p.display_label
                    break
        self.var_val_profile_filter.set(matched_label)

        if not self._valorant_profiles:
            self._val_info_label.configure(
                text="Chưa tìm thấy GameUserSettings.ini. Hãy mở game ít nhất 1 lần hoặc bấm 'Chọn thư mục...'.",
                fg=ACCENT_WARN,
            )
        else:
            preview = ", ".join(
                p.alias if p.alias else f"{p.profile_id[:10]}...({p.last_modified})"
                for p in self._valorant_profiles
            )
            self._val_info_label.configure(
                text=f"Tìm thấy {len(self._valorant_profiles)} profile (mới nhất trước): {preview}",
                fg=ACCENT_SAFE,
            )

    def _selected_valorant_profile_obj(self) -> Optional[ValorantProfileInfo]:
        idx = self._val_profile_combo.current()
        if idx > 0 and (idx - 1) < len(self._valorant_profiles):
            return self._valorant_profiles[idx - 1]
        return None

    def _rename_valorant_profile(self) -> None:
        prof = self._selected_valorant_profile_obj()
        if not prof:
            if not self._valorant_profiles:
                messagebox.showinfo("Thông báo", "Chưa phát hiện profile Valorant nào để đặt tên.")
                return
            prof = self._valorant_profiles[0]

        new_name = simpledialog.askstring(
            "Đặt tên tài khoản Valorant",
            f"Nhập tên gợi nhớ (VD: Main#VN) cho profile:\n{prof.profile_id}\n(Chơi gần nhất: {prof.last_modified or 'N/A'})",
            initialvalue=prof.alias,
            parent=self,
        )
        if new_name is None:
            return
        cleaned = new_name.strip()
        if cleaned:
            self.prefs.valorant_profile_aliases[prof.profile_id] = cleaned
            self.logger.success(f"Đã đặt tên profile {prof.profile_id[:10]}... -> {cleaned}")
        else:
            self.prefs.valorant_profile_aliases.pop(prof.profile_id, None)
            self.logger.info(f"Đã xóa tên gợi nhớ của profile {prof.profile_id[:10]}...")

        self.prefs.steps.selected_valorant_profiles = [prof.profile_id]
        self._refresh_valorant_profiles()
        self._persist_preferences()

    def _collect_settings(self) -> StepSettings:
        try:
            timeout_sec = max(5, min(60, int(self.var_confirm_seconds.get())))
        except (tk.TclError, ValueError):
            timeout_sec = 15

        prof = self._selected_valorant_profile_obj()
        selected_profiles = [prof.profile_id] if prof else []
        performer = "display" if "Display" in self.var_scaling_performer.get() else "gpu"
        mode_str = self.var_val_display_mode.get()
        val_mode = 0 if "(0)" in mode_str else (2 if "(2)" in mode_str else 1)

        return StepSettings(
            create_nvidia_profile=self.var_step_nvidia_res.get(),
            enforce_safe_max_hz=self.var_enforce_safe_hz.get(),
            set_nvidia_fullscreen_scaling=self.var_step_nvidia_scale.get(),
            scaling_performer=performer,
            disable_monitor_driver=self.var_step_mon_driver.get(),
            configure_valorant_ini=self.var_step_valorant_ini.get(),
            valorant_fullscreen_mode=val_mode,
            set_windows_resolution=self.var_step_win_res.get(),
            configure_mouse_precision=self.var_step_mouse_accel.get(),
            enhance_pointer_precision=(self.var_enhance_pointer_precision.get() == "Bật"),
            set_ini_readonly=self.var_ini_readonly.get(),
            require_confirm_timeout=self.var_confirm_timeout.get(),
            confirm_timeout_seconds=timeout_sec,
            auto_watch_valorant=self.var_auto_watch.get(),
            test_mode_before_apply=self.var_test_mode.get(),
            custom_valorant_config_dir=self.var_custom_val_dir.get().strip(),
            selected_valorant_profiles=selected_profiles,
        )

    def _persist_preferences(self) -> None:
        if self._restoring_prefs:
            return
        mon = self._selected_monitor()
        try:
            w = int(self.var_custom_w.get())
            h = int(self.var_custom_h.get())
        except (tk.TclError, ValueError):
            w, h = self.prefs.target_width, self.prefs.target_height
        try:
            hz = int(self.var_target_hz.get())
        except (tk.TclError, ValueError):
            hz = self.prefs.target_hz

        self.prefs.selected_device_name = mon.device_name if mon else self.prefs.selected_device_name
        self.prefs.target_width = w
        self.prefs.target_height = h
        self.prefs.target_hz = hz
        self.prefs.auto_max_safe_hz = self.var_auto_max_hz.get()
        self.prefs.steps = self._collect_settings()
        try:
            save_preferences(self.prefs)
        except Exception:
            pass

    def _reset_preferences(self) -> None:
        if not messagebox.askyesno("Xác nhận", "Đưa tất cả cài đặt và preset tùy chỉnh về mặc định?"):
            return
        self.prefs = UserPreferences()
        self._restoring_prefs = True
        st = self.prefs.steps
        self.var_step_nvidia_res.set(st.create_nvidia_profile)
        self.var_step_nvidia_scale.set(st.set_nvidia_fullscreen_scaling)
        self.var_step_mon_driver.set(st.disable_monitor_driver)
        self.var_step_valorant_ini.set(st.configure_valorant_ini)
        self.var_step_win_res.set(st.set_windows_resolution)
        self.var_step_mouse_accel.set(st.configure_mouse_precision)
        self.var_enhance_pointer_precision.set("Tắt (Khuyên dùng cho FPS)")
        self.var_ini_readonly.set(st.set_ini_readonly)
        self.var_confirm_timeout.set(st.require_confirm_timeout)
        self.var_confirm_seconds.set(st.confirm_timeout_seconds)
        self.var_test_mode.set(st.test_mode_before_apply)
        self.var_enforce_safe_hz.set(st.enforce_safe_max_hz)
        self.var_auto_max_hz.set(self.prefs.auto_max_safe_hz)
        self.var_scaling_performer.set("GPU (Full-screen Stretched)")
        self.var_auto_watch.set(st.auto_watch_valorant)
        self.var_custom_val_dir.set("")
        self.var_val_display_mode.set("Windowed Fullscreen (1 - Khuyên dùng)")
        self._watcher.stop()
        self._restoring_prefs = False
        self._refresh_monitors(apply_saved_prefs=False)
        self._refresh_valorant_profiles()
        self._persist_preferences()
        self.logger.info("Đã khôi phục cài đặt ứng dụng về mặc định.")

    def _apply_scaling_now(self) -> None:
        from core.display_win32 import (
            DISPLAYCONFIG_SCALING_ASPECTRATIOPRESERVED,
            DISPLAYCONFIG_SCALING_STRETCHED,
            set_display_scaling,
        )

        mon = self._selected_monitor()
        if not mon:
            self.logger.error("Chưa chọn màn hình mục tiêu để đổi Scaling.")
            return
        performer = "display" if "Display" in self.var_scaling_performer.get() else "gpu"
        target_ccd = (
            DISPLAYCONFIG_SCALING_STRETCHED
            if performer == "gpu"
            else DISPLAYCONFIG_SCALING_ASPECTRATIOPRESERVED
        )
        ok_ccd, msg_ccd = set_display_scaling(mon.device_name, target_ccd)
        ok_nv, msg_nv = self.orchestrator.nvidia.set_fullscreen_gpu_scaling(mon.device_name, performer=performer)
        if ok_ccd:
            self.logger.success(msg_ccd)
        else:
            self.logger.error(msg_ccd)
        if ok_nv:
            self.logger.info(msg_nv)
        else:
            self.logger.warning(msg_nv)
        self._persist_preferences()

    def _apply_mouse_precision_now(self) -> None:
        from core.mouse_settings import set_enhance_pointer_precision

        enabled = self.var_enhance_pointer_precision.get() == "Bật"
        ok, msg = set_enhance_pointer_precision(enabled)
        if ok:
            self.logger.success(msg)
            self._update_step_badge("mouse_accel", "done", "Bật" if enabled else "Tắt (Raw)")
        else:
            self.logger.error(msg)
            self._update_step_badge("mouse_accel", "error", "Lỗi")
        self._persist_preferences()

    def _handle_tk_exception(self, exc_type, exc_value, exc_tb) -> None:
        self.logger.exception("Lỗi giao diện (UI Exception)", exc_value)

    def _create_nvidia_profile_now(self) -> None:
        if self._busy:
            self.logger.warning("Đang có tác vụ khác đang chạy, vui lòng chờ.")
            return
        mon = self._selected_monitor()
        if not mon:
            messagebox.showerror("Lỗi", "Chưa chọn màn hình mục tiêu.")
            return
        try:
            tgt_w = int(self.var_custom_w.get())
            tgt_h = int(self.var_custom_h.get())
            tgt_hz = int(self.var_target_hz.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("Lỗi", "Độ phân giải hoặc tần số quét không hợp lệ.")
            return

        if tgt_w < 640 or tgt_h < 480:
            messagebox.showerror("Lỗi", "Độ phân giải tối thiểu là 640x480.")
            return

        if self.var_enforce_safe_hz.get() and tgt_hz > mon.max_safe_hz:
            tgt_hz = mon.max_safe_hz
            self.var_target_hz.set(tgt_hz)

        if not mon.is_nvidia_gpu:
            self.logger.warning(
                f"Không thể tạo profile NVIDIA trên {mon.friendly_name} vì đang chạy qua {mon.adapter_name} (Optimus/iGPU)."
            )
            messagebox.showwarning(
                "Không kết nối trực tiếp NVIDIA",
                f"Màn hình {mon.friendly_name} đang nối qua {mon.adapter_name}.\n"
                "Hãy chuyển MUX Switch sang NVIDIA GPU only trước khi tạo profile.",
            )
            return

        self._busy = True
        self._create_nv_btn.configure(state="disabled")
        self._update_step_badge("nvidia_res", "running", "Đang tạo profile...")
        self.logger.info(f"Đang tạo profile NVIDIA riêng lẻ: {tgt_w}x{tgt_h} @ {tgt_hz}Hz trên {mon.friendly_name}...")

        def worker() -> None:
            ok, msg = self.orchestrator.nvidia.ensure_custom_resolution(
                mon.device_name, tgt_w, tgt_h, tgt_hz, mon.max_safe_hz
            )
            self.after(0, lambda: self._on_create_nv_finished(ok, msg, tgt_w, tgt_h, tgt_hz))

        threading.Thread(target=worker, daemon=True).start()

    def _on_create_nv_finished(self, ok: bool, msg: str, tgt_w: int, tgt_h: int, tgt_hz: int) -> None:
        self._busy = False
        self._create_nv_btn.configure(state="normal")
        if ok:
            self.logger.success(msg)
            self._update_step_badge("nvidia_res", "done", f"{tgt_w}x{tgt_h}@{tgt_hz}Hz")
        else:
            self.logger.warning(msg)
            self._update_step_badge("nvidia_res", "warning", "Thất bại")

    def _run_diagnostics(self) -> None:
        mon = self._selected_monitor()
        if not mon:
            self.logger.error("Không có màn hình nào được chọn để kiểm tra.")
            return
        try:
            tgt_w = int(self.var_custom_w.get())
            tgt_h = int(self.var_custom_h.get())
            tgt_hz = int(self.var_target_hz.get())
        except (tk.TclError, ValueError):
            self.logger.error("Độ phân giải hoặc Hz nhập vào không hợp lệ.")
            return

        settings = self._collect_settings()
        self.logger.info("--- Bắt đầu kiểm tra hệ thống (Pre-flight Dry Run) ---")

        def worker() -> None:
            checks = self.orchestrator.run_preflight_diagnostics(mon, tgt_w, tgt_h, tgt_hz, settings)
            for lvl, msg in checks:
                if lvl == "SUCCESS":
                    self.logger.success(msg)
                elif lvl == "WARNING":
                    self.logger.warning(msg)
                elif lvl == "ERROR":
                    self.logger.error(msg)
                else:
                    self.logger.info(msg)
            self.logger.info("--- Kết thúc kiểm tra hệ thống ---")

        threading.Thread(target=worker, daemon=True).start()

    def _update_step_badge(self, key: str, status: str, detail: str) -> None:
        badge = self._step_badges.get(key)
        if not badge:
            return
        styles = {
            "pending": ("Chờ", TEXT_MUTED, BG_ELEVATED),
            "running": ("Đang chạy", ACCENT_WARN, BG_ELEVATED),
            "done": (detail or "Xong", ACCENT_SAFE, BG_ELEVATED),
            "skipped": (detail or "Bỏ qua", TEXT_MUTED, BG_ELEVATED),
            "warning": (detail or "Cảnh báo", ACCENT_WARN, BG_ELEVATED),
            "error": (detail or "Lỗi", ACCENT_CRIMSON, BG_ELEVATED),
        }
        txt, fg, bg = styles.get(status, ("Chờ", TEXT_MUTED, BG_ELEVATED))
        badge.configure(text=txt, fg=fg, bg=bg)

    def _set_active_visual(self, active: bool) -> None:
        self.is_stretched_active = active
        if active:
            self._status_dot.configure(fg=ACCENT_SAFE)
            self._status_text.configure(text="Trạng thái: Đang bật True Stretched")
            self._toggle_btn.configure(
                text="Khôi phục màn hình gốc",
                bg=BG_ELEVATED,
                activebackground=BORDER,
            )
        else:
            self._status_dot.configure(fg=TEXT_MUTED)
            self._status_text.configure(text="Trạng thái: Màn hình gốc (Native)")
            self._toggle_btn.configure(
                text="Bật True Stretched",
                bg=ACCENT_CRIMSON,
                activebackground=ACCENT_CRIMSON_HOVER,
            )

    def _on_toggle_clicked(self) -> None:
        if self._busy:
            return
        if self.is_stretched_active:
            self._run_restore()
        else:
            self._run_activate()

    def _run_activate(self) -> None:
        mon = self._selected_monitor()
        if not mon:
            messagebox.showerror("Lỗi", "Chưa chọn màn hình mục tiêu.")
            return

        try:
            tgt_w = int(self.var_custom_w.get())
            tgt_h = int(self.var_custom_h.get())
            tgt_hz = int(self.var_target_hz.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("Lỗi", "Độ phân giải hoặc tần số quét không hợp lệ.")
            return

        settings = self._collect_settings()
        self._persist_preferences()

        if settings.disable_monitor_driver and not is_admin():
            if messagebox.askyesno(
                "Cần quyền Administrator",
                "Bước tắt Monitor Driver yêu cầu quyền Administrator.\nBạn có muốn khởi động lại ứng dụng với quyền Admin không?",
            ):
                self._request_admin()
            return

        self._busy = True
        self._toggle_btn.configure(state="disabled")

        def worker() -> None:
            ok = self.orchestrator.activate(
                mon,
                tgt_w,
                tgt_h,
                tgt_hz,
                settings,
                on_step=lambda k, s, d: self.after(0, self._update_step_badge, k, s, d),
            )
            self.after(0, lambda: self._on_activate_finished(ok, f"{tgt_w}x{tgt_h}@{tgt_hz}Hz", settings))

        threading.Thread(target=worker, daemon=True).start()

    def _on_activate_finished(self, ok: bool, res_label: str, settings: StepSettings) -> None:
        self._busy = False
        self._toggle_btn.configure(state="normal")
        if not ok:
            self._set_active_visual(False)
            return

        self._set_active_visual(True)
        if settings.require_confirm_timeout:
            ConfirmRollbackDialog(
                self,
                settings.confirm_timeout_seconds,
                res_label,
                on_keep=lambda: self.logger.success("Người dùng đã xác nhận giữ cấu hình True Stretched."),
                on_revert=self._run_restore,
            )

    def _run_restore(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._toggle_btn.configure(state="disabled")

        def worker() -> None:
            ok = self.orchestrator.restore(
                on_step=lambda k, s, d: self.after(0, self._update_step_badge, k, s, d)
            )
            self.after(0, lambda: self._on_restore_finished(ok))

        threading.Thread(target=worker, daemon=True).start()

    def _on_restore_finished(self, ok: bool) -> None:
        self._busy = False
        self._toggle_btn.configure(state="normal")
        self._set_active_visual(False)
        if ok:
            self._refresh_monitors(apply_saved_prefs=False)

    def _emergency_restore(self) -> None:
        self.logger.warning("Kích hoạt khôi phục khẩn cấp!")
        self._run_restore()

    def _on_hotkey_status(self, ok: bool, label: str) -> None:
        if ok:
            self.var_hotkey_label.set(f"Phím tắt khẩn cấp: {label}")
        else:
            self.var_hotkey_label.set("Phím tắt: Không khả dụng")
            self.logger.warning("Không thể đăng ký phím tắt toàn cục (Ctrl+Shift+F12 / Ctrl+Alt+F12 đã bị chiếm).")

    def _on_auto_watch_toggled(self) -> None:
        if self.var_auto_watch.get():
            self._watcher.start()
            self.logger.info("Đã bật Auto-Watch: Tự động kích hoạt khi Valorant mở và khôi phục khi thoát.")
        else:
            self._watcher.stop()
            self.logger.info("Đã tắt Auto-Watch.")
        self._persist_preferences()

    def _on_watcher_started(self) -> None:
        if not self.is_stretched_active and not self._busy:
            self.logger.info("Phát hiện Valorant khởi chạy — tự động bật True Stretched.")
            self._run_activate()

    def _on_watcher_stopped(self) -> None:
        if self.is_stretched_active and not self._busy:
            self.logger.info("Phát hiện Valorant đã thoát — tự động khôi phục màn hình gốc.")
            self._run_restore()

    def _check_pending_recovery(self) -> None:
        if has_pending_recovery():
            b = load_backup()
            info = f"{b.original_width}x{b.original_height}@{b.original_hz}Hz" if b else "ban đầu"
            if messagebox.askyesno(
                "Phát hiện phiên trước chưa khôi phục",
                f"Phiên làm việc trước có thể đã thoát đột ngột khi đang bật True Stretched.\n"
                f"Bạn có muốn khôi phục ngay về trạng thái {info} không?",
            ):
                self._run_restore()
            else:
                self._set_active_visual(True)

    def _request_admin(self) -> None:
        self._persist_preferences()
        if relaunch_as_admin():
            self._watcher.stop()
            self._hotkey.stop()
            self.logger.close()
            self.destroy()
        else:
            messagebox.showerror("Lỗi UAC", "Không thể nâng quyền Administrator.")

    def _poll_logs(self) -> None:
        try:
            while True:
                ts, level, msg = self.logger.ui_queue.get_nowait()
                self._log_text.configure(state="normal")
                self._log_text.insert("end", f"[{ts}] ", "INFO")
                self._log_text.insert("end", f"[{level}] ", level)
                self._log_text.insert("end", f"{msg}\n")
                self._log_text.see("end")
                self._log_text.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(120, self._poll_logs)

    def _load_existing_logs(self) -> None:
        lines = self.logger.read_all_logs()
        if not lines:
            return
        self._log_text.configure(state="normal")
        for line in lines:
            tag = "INFO"
            if "[SUCCESS]" in line:
                tag = "SUCCESS"
            elif "[WARNING]" in line:
                tag = "WARNING"
            elif "[ERROR]" in line:
                tag = "ERROR"
            self._log_text.insert("end", line + "\n", tag)
        self._log_text.insert("end", "--- Phiên làm việc mới ---\n", "INFO")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        if not messagebox.askyesno(
            "Xóa toàn bộ log",
            "Bạn có chắc muốn xóa toàn bộ nhật ký hiển thị và các file log cũ trên máy không?",
        ):
            return
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.configure(state="disabled")
        ok, msg = self.logger.clear_all_logs()
        if ok:
            self.logger.info(msg)
        else:
            self.logger.warning(msg)

    def _on_close(self) -> None:
        self._persist_preferences()
        if self.is_stretched_active:
            ans = messagebox.askyesnocancel(
                "Đang bật True Stretched",
                "Bạn có muốn khôi phục màn hình về trạng thái gốc trước khi thoát không?",
            )
            if ans is None:
                return
            if ans:
                self.orchestrator.restore()
        self._watcher.stop()
        self._hotkey.stop()
        self.logger.close()
        self.destroy()
