from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from core.admin import is_admin
from core.backup import clear_active_flag, load_backup, save_backup
from core.display_win32 import (
    DISPLAYCONFIG_SCALING_ASPECTRATIOPRESERVED,
    DISPLAYCONFIG_SCALING_STRETCHED,
    change_display_resolution,
    get_current_mode,
    get_display_scaling,
    has_display_mode,
    set_display_scaling,
)
from core.logger import AppLogger
from core.models import BackupState, MonitorInfo, StepSettings
from core.monitor_driver import (
    disable_monitor_driver,
    enable_monitor_driver,
    get_monitor_driver_status,
)
from core.mouse_settings import (
    get_mouse_params,
    restore_mouse_params,
    set_enhance_pointer_precision,
)
from core.nvidia_api import NvidiaController
from core.valorant_config import (
    apply_valorant_stretched_settings,
    backup_valorant_inis,
    find_valorant_ini_files,
    is_valorant_running,
    restore_valorant_inis,
)

StepCallback = Callable[[str, str, str], None]  # (step_key, status, detail)


class TrueStretchedOrchestrator:
    """Coordinates safe activation, verification, and restoration of True Stretched."""

    def __init__(self, logger: AppLogger) -> None:
        self.logger = logger
        self.nvidia = NvidiaController()
        self._lock = threading.Lock()

    def run_preflight_diagnostics(
        self,
        monitor: MonitorInfo,
        target_w: int,
        target_h: int,
        target_hz: int,
        settings: StepSettings,
    ) -> List[Tuple[str, str]]:
        """Run non-destructive checks and return list of (level, message)."""
        results: List[Tuple[str, str]] = []
        if is_admin():
            results.append(("SUCCESS", "Quyền hệ thống: Đang chạy với quyền Administrator."))
        else:
            lvl = "ERROR" if settings.disable_monitor_driver else "WARNING"
            results.append((lvl, "Quyền hệ thống: Chưa có quyền Administrator (cần thiết để tắt Monitor Driver)."))

        if monitor.is_nvidia_gpu:
            nv_ok = self.nvidia.is_available()
            if nv_ok:
                results.append(("SUCCESS", f"GPU & NVAPI: Đã kết nối {monitor.adapter_name} (nvapi64.dll sẵn sàng)."))
            else:
                results.append(("WARNING", "GPU & NVAPI: Không tải được nvapi64.dll."))
        else:
            results.append(("WARNING", f"GPU: {monitor.friendly_name} đang qua {monitor.adapter_name} (Optimus/iGPU)."))

        if monitor.pnp_device_id:
            drv_status = get_monitor_driver_status(monitor.pnp_device_id)
            results.append(("INFO", f"PnP Monitor ID: {monitor.pnp_device_id} (Trạng thái: {drv_status})."))
        elif settings.disable_monitor_driver:
            results.append(("ERROR", "Không xác định được PnPDeviceID của màn hình để tắt driver."))

        if target_hz > monitor.max_safe_hz:
            results.append(("WARNING", f"Tần số {target_hz}Hz vượt mức EDID an toàn ({monitor.max_safe_hz}Hz)."))
        else:
            results.append(("SUCCESS", f"Tần số quét: {target_hz}Hz nằm trong ngưỡng an toàn (<= {monitor.max_safe_hz}Hz)."))

        if has_display_mode(monitor.device_name, target_w, target_h, min(target_hz, monitor.max_safe_hz)):
            results.append(("SUCCESS", f"Chế độ {target_w}x{target_h} @ {target_hz}Hz đã có sẵn trong Windows."))
        else:
            results.append(("INFO", f"Chế độ {target_w}x{target_h} @ {target_hz}Hz chưa tồn tại — sẽ tạo ở Bước 1."))

        inis = find_valorant_ini_files(settings.custom_valorant_config_dir)
        if inis:
            results.append(("SUCCESS", f"Valorant Config: Tìm thấy {len(inis)} profile."))
        else:
            results.append(("WARNING", "Valorant Config: Không tìm thấy GameUserSettings.ini."))

        if is_valorant_running():
            results.append(("WARNING", "Valorant đang chạy — nên thoát game trước khi sửa file cấu hình."))
        else:
            results.append(("SUCCESS", "Valorant đang tắt — an toàn để chỉnh sửa cấu hình."))

        return results

    def activate(
        self,
        monitor: MonitorInfo,
        target_w: int,
        target_h: int,
        target_hz: int,
        settings: StepSettings,
        on_step: Optional[StepCallback] = None,
    ) -> bool:
        if not self._lock.acquire(blocking=False):
            self.logger.warning("Đang có một tác vụ khác đang chạy, vui lòng chờ.")
            return False

        def report(key: str, status: str, detail: str = "") -> None:
            if on_step:
                on_step(key, status, detail)

        try:
            self.logger.info(
                f"Bắt đầu kích hoạt True Stretched: {target_w}x{target_h} @ {target_hz}Hz trên {monitor.friendly_name}"
            )

            # Pre-flight validation BEFORE altering system state
            if target_w < 640 or target_h < 480:
                self.logger.error(f"Độ phân giải mục tiêu {target_w}x{target_h} không hợp lệ (tối thiểu 640x480).")
                report("backup", "error", "Độ phân giải lỗi")
                return False

            if settings.disable_monitor_driver and not is_admin():
                self.logger.error("Thiếu quyền Administrator để tắt Monitor Driver.")
                report("backup", "error", "Cần quyền Admin")
                return False

            if settings.disable_monitor_driver and not monitor.pnp_device_id:
                self.logger.error("Không xác định được PnPDeviceID của màn hình. Hủy để đảm bảo an toàn.")
                report("mon_driver", "error", "Thiếu PnPDeviceID")
                return False

            if settings.enforce_safe_max_hz and target_hz > monitor.max_safe_hz:
                self.logger.warning(
                    f"Tần số {target_hz}Hz vượt ngưỡng an toàn ({monitor.max_safe_hz}Hz). Tự động giới hạn về {monitor.max_safe_hz}Hz."
                )
                target_hz = monitor.max_safe_hz

            if settings.configure_valorant_ini and is_valorant_running():
                self.logger.warning(
                    "Valorant đang chạy! Hãy đóng Valorant nếu GameUserSettings.ini bị game ghi đè."
                )

            # Step 0: Backup
            report("backup", "running", "Đang lưu snapshot...")
            current = get_current_mode(monitor.device_name)
            orig_w = current.width if current else monitor.current_width
            orig_h = current.height if current else monitor.current_height
            orig_hz = current.refresh_hz if current else monitor.current_hz

            all_inis = find_valorant_ini_files(settings.custom_valorant_config_dir)
            if settings.selected_valorant_profiles:
                selected_paths = [
                    p for name, p in all_inis if name in settings.selected_valorant_profiles
                ]
            else:
                selected_paths = [p for _, p in all_inis]

            ini_backups = backup_valorant_inis(selected_paths) if settings.configure_valorant_ini else []
            drv_status = get_monitor_driver_status(monitor.pnp_device_id)
            was_enabled = drv_status.upper() != "ERROR"
            orig_scaling = get_display_scaling(monitor.device_name)
            orig_mouse = list(get_mouse_params())

            backup = BackupState(
                is_active=True,
                created_at=datetime.now().isoformat(timespec="seconds"),
                device_name=monitor.device_name,
                pnp_device_id=monitor.pnp_device_id,
                original_width=orig_w,
                original_height=orig_h,
                original_hz=orig_hz,
                original_scaling=orig_scaling,
                original_mouse_params=orig_mouse,
                driver_was_enabled=was_enabled,
                target_width=target_w,
                target_height=target_h,
                target_hz=target_hz,
                valorant_backups=ini_backups,
            )
            save_backup(backup)
            self.logger.success(
                f"[Bước 0] Đã backup trạng thái gốc: {orig_w}x{orig_h} @ {orig_hz}Hz ({len(ini_backups)} file Valorant)."
            )
            report("backup", "done", f"{orig_w}x{orig_h}@{orig_hz}Hz")

            # Step 1 + 2: NVIDIA Custom Resolution + Safe Hz
            if settings.create_nvidia_profile:
                report("nvidia_res", "running", "Đang kiểm tra/tạo profile...")
                if not monitor.is_nvidia_gpu:
                    self.logger.warning(
                        "[Bước 1-2] Màn hình đang nối qua iGPU (Optimus), bỏ qua NVAPI Custom Resolution."
                    )
                    report("nvidia_res", "skipped", "Màn hình qua iGPU")
                else:
                    ok, msg = self.nvidia.ensure_custom_resolution(
                        monitor.device_name, target_w, target_h, target_hz, monitor.max_safe_hz
                    )
                    if ok:
                        self.logger.success(f"[Bước 1-2] {msg}")
                        report("nvidia_res", "done", f"{target_w}x{target_h}@{target_hz}Hz")
                    else:
                        self.logger.warning(f"[Bước 1-2] {msg}")
                        report("nvidia_res", "warning", "Kiểm tra NVCP")
            else:
                report("nvidia_res", "skipped", "Đã tắt")

            # Step 3: Full-screen Scaling (GPU vs Display)
            use_gpu_scaling = str(settings.scaling_performer).lower() != "display"
            if settings.set_nvidia_fullscreen_scaling:
                report("nvidia_scale", "running", "Đang chỉnh Scaling...")
                target_ccd = (
                    DISPLAYCONFIG_SCALING_STRETCHED
                    if use_gpu_scaling
                    else DISPLAYCONFIG_SCALING_ASPECTRATIOPRESERVED
                )
                ok_ccd, msg_ccd = set_display_scaling(monitor.device_name, target_ccd)
                ok_nv, msg_nv = self.nvidia.set_fullscreen_gpu_scaling(
                    monitor.device_name, performer=settings.scaling_performer
                )
                if ok_ccd:
                    self.logger.success(f"[Bước 3] {msg_ccd}")
                    if ok_nv:
                        self.logger.info(f"[Bước 3 - NVIDIA] {msg_nv}")
                    else:
                        self.logger.warning(f"[Bước 3 - NVIDIA] {msg_nv}")
                    report(
                        "nvidia_scale",
                        "done",
                        "Full-screen GPU" if use_gpu_scaling else "Display Scaling",
                    )
                else:
                    self.logger.warning(f"[Bước 3] {msg_ccd} | {msg_nv}")
                    report("nvidia_scale", "warning", "Kiểm tra NVCP")
            else:
                report("nvidia_scale", "skipped", "Đã tắt")

            # Step 5 (executed before display switch): Valorant GameUserSettings.ini
            if settings.configure_valorant_ini:
                report("valorant_ini", "running", "Đang cập nhật config...")
                if selected_paths:
                    ok, msg = apply_valorant_stretched_settings(
                        selected_paths,
                        target_w,
                        target_h,
                        set_readonly=settings.set_ini_readonly,
                        fullscreen_mode=settings.valorant_fullscreen_mode,
                    )
                    if ok:
                        self.logger.success(f"[Bước 5] {msg}")
                        report("valorant_ini", "done", f"{len(selected_paths)} profile")
                    else:
                        self.logger.warning(f"[Bước 5] {msg}")
                        report("valorant_ini", "warning", "Lỗi ghi INI")
                else:
                    self.logger.warning("[Bước 5] Không tìm thấy file config Valorant phù hợp.")
                    report("valorant_ini", "skipped", "Không thấy Valorant")
            else:
                report("valorant_ini", "skipped", "Đã tắt")

            # Step 6: Windows Display Resolution (with optional CDS_TEST first)
            if settings.set_windows_resolution:
                report("win_res", "running", f"Đang đổi sang {target_w}x{target_h}...")
                if settings.test_mode_before_apply:
                    ok_test, msg_test = change_display_resolution(
                        monitor.device_name, target_w, target_h, target_hz, test_only=True
                    )
                    if not ok_test:
                        self.logger.error(f"[Bước 6 - Test] {msg_test}")
                        report("win_res", "error", "Test thất bại — rollback")
                        self._rollback_internal()
                        return False

                ok, msg = change_display_resolution(
                    monitor.device_name,
                    target_w,
                    target_h,
                    target_hz,
                    stretch_fullscreen=use_gpu_scaling,
                )
                if ok:
                    if settings.set_nvidia_fullscreen_scaling and use_gpu_scaling:
                        ok_sc, msg_sc = set_display_scaling(
                            monitor.device_name, DISPLAYCONFIG_SCALING_STRETCHED
                        )
                        if not ok_sc:
                            self.logger.warning(f"[Bước 6 - Scaling] {msg_sc}")
                    self.logger.success(f"[Bước 6] {msg}")
                    report("win_res", "done", f"{target_w}x{target_h}@{target_hz}Hz")
                else:
                    self.logger.error(f"[Bước 6] {msg}")
                    report("win_res", "error", "Thất bại — rollback")
                    self._rollback_internal()
                    return False
            else:
                report("win_res", "skipped", "Đã tắt")

            # Step 4: Disable Monitor Driver
            if settings.disable_monitor_driver:
                report("mon_driver", "running", "Đang tắt driver màn hình...")
                ok, msg = disable_monitor_driver(monitor.pnp_device_id)
                if ok:
                    self.logger.success(f"[Bước 4] {msg}")
                    report("mon_driver", "done", "Đã tắt PnP Monitor")
                else:
                    self.logger.error(f"[Bước 4] {msg}")
                    report("mon_driver", "error", "Lỗi tắt driver — rollback")
                    self._rollback_internal()
                    return False

                # Post-verify refresh rate & scaling (Windows sometimes resets Hz or scaling after driver disable)
                if settings.set_windows_resolution:
                    after = get_current_mode(monitor.device_name)
                    if after and after.refresh_hz != target_hz:
                        self.logger.warning(
                            f"Phát hiện Hz tụt về {after.refresh_hz}Hz sau khi tắt driver. Đang ép lại {target_hz}Hz..."
                        )
                        ok_hz, msg_hz = change_display_resolution(
                            monitor.device_name, target_w, target_h, target_hz, stretch_fullscreen=True
                        )
                        if ok_hz:
                            self.logger.success(f"Đã ổn định lại tần số quét: {target_hz}Hz.")
                        else:
                            self.logger.warning(f"Không thể ép lại Hz: {msg_hz}")
                    if settings.set_nvidia_fullscreen_scaling and use_gpu_scaling:
                        cur_scale = get_display_scaling(monitor.device_name)
                        if cur_scale != DISPLAYCONFIG_SCALING_STRETCHED:
                            ok_sc, msg_sc = set_display_scaling(
                                monitor.device_name, DISPLAYCONFIG_SCALING_STRETCHED
                            )
                            if ok_sc:
                                self.logger.info("Đã ép lại Full-screen Stretched sau khi tắt driver màn hình.")
                            else:
                                self.logger.warning(f"Không thể ép lại Scaling sau khi tắt driver: {msg_sc}")
            else:
                report("mon_driver", "skipped", "Đã tắt")

            # Step 6: Mouse Enhance pointer precision
            if settings.configure_mouse_precision:
                report("mouse_accel", "running", "Đang chỉnh chuột...")
                ok_m, msg_m = set_enhance_pointer_precision(settings.enhance_pointer_precision)
                if ok_m:
                    self.logger.success(f"[Bước 6] {msg_m}")
                    report(
                        "mouse_accel",
                        "done",
                        "Bật" if settings.enhance_pointer_precision else "Tắt (Raw)",
                    )
                else:
                    self.logger.warning(f"[Bước 6] {msg_m}")
                    report("mouse_accel", "warning", "Lỗi chỉnh chuột")
            else:
                report("mouse_accel", "skipped", "Đã tắt")

            self.logger.success("Hoàn tất kích hoạt True Stretched!")
            return True
        except Exception as exc:
            self.logger.exception("Lỗi không mong muốn trong quá trình kích hoạt True Stretched", exc)
            report("backup", "error", "Lỗi ngoại lệ")
            self._rollback_internal()
            return False
        finally:
            self._lock.release()

    def restore(self, on_step: Optional[StepCallback] = None) -> bool:
        if not self._lock.acquire(blocking=False):
            self.logger.warning("Đang có tác vụ khác đang chạy.")
            return False
        try:
            return self._rollback_internal(on_step=on_step)
        finally:
            self._lock.release()

    def _rollback_internal(self, on_step: Optional[StepCallback] = None) -> bool:
        backup = load_backup()
        if not backup:
            self.logger.warning("Không tìm thấy dữ liệu backup để khôi phục.")
            return False

        self.logger.info("Đang khôi phục hệ thống về trạng thái ban đầu...")
        all_ok = True

        # 1. Re-enable monitor driver first
        if backup.pnp_device_id and backup.driver_was_enabled:
            ok, msg = enable_monitor_driver(backup.pnp_device_id)
            if ok:
                self.logger.success(msg)
            else:
                self.logger.error(msg)
                all_ok = False
            time.sleep(0.6)

        # 2. Restore Windows resolution & refresh rate (retry if monitor is still re-enumerating)
        if backup.device_name and backup.original_width > 0 and backup.original_height > 0:
            res_ok = False
            last_msg = ""
            for attempt in range(3):
                res_ok, last_msg = change_display_resolution(
                    backup.device_name,
                    backup.original_width,
                    backup.original_height,
                    backup.original_hz or 60,
                )
                if res_ok:
                    break
                time.sleep(0.5)

            if res_ok:
                self.logger.success(last_msg)
            else:
                self.logger.error(last_msg)
                all_ok = False

            if backup.original_scaling > 0:
                set_display_scaling(backup.device_name, backup.original_scaling)

        # 3. Restore Valorant GameUserSettings.ini
        if backup.valorant_backups:
            _, msg = restore_valorant_inis(backup.valorant_backups)
            self.logger.success(msg)

        # 4. Restore Mouse Enhance pointer precision
        if backup.original_mouse_params:
            ok_m, msg_m = restore_mouse_params(backup.original_mouse_params)
            if ok_m:
                self.logger.success(msg_m)
            else:
                self.logger.warning(msg_m)

        clear_active_flag()
        if on_step:
            for key in ("backup", "nvidia_res", "nvidia_scale", "valorant_ini", "win_res", "mon_driver", "mouse_accel"):
                on_step(key, "pending", "")

        if all_ok:
            self.logger.success("Đã khôi phục hoàn toàn về trạng thái ban đầu.")
        else:
            self.logger.warning("Khôi phục hoàn tất nhưng có một số cảnh báo, hãy kiểm tra log.")
        return all_ok


class ValorantWatcher:
    """Optional background watcher that toggles True Stretched with Valorant launch/exit."""

    def __init__(
        self,
        on_valorant_started: Callable[[], None],
        on_valorant_stopped: Callable[[], None],
    ) -> None:
        self._on_start = on_valorant_started
        self._on_stop = on_valorant_stopped
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._was_running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._was_running = is_valorant_running()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False

    def _loop(self) -> None:
        while self._running:
            now_running = is_valorant_running()
            if now_running and not self._was_running:
                self._was_running = True
                self._on_start()
            elif not now_running and self._was_running:
                self._was_running = False
                self._on_stop()
            time.sleep(2.5)
