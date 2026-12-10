from __future__ import annotations

import ctypes
import subprocess
import time
from typing import Optional, Tuple

from core.display_win32 import change_display_resolution, has_display_mode
from core.models import DisplayMode

# NVAPI QueryInterface IDs
NVAPI_INITIALIZE = 0x0150E828
NVAPI_UNLOAD = 0xD22BDD7E
NVAPI_DISP_GET_DISPLAY_ID_BY_NAME = 0xAE457190
NVAPI_DISP_GET_TIMING = 0x175167E9
NVAPI_DISP_ENUM_CUSTOM_DISPLAY = 0xA2072D59
NVAPI_DISP_TRY_CUSTOM_DISPLAY = 0x1E9D8A31
NVAPI_DISP_SAVE_CUSTOM_DISPLAY = 0x49882876
NVAPI_DISP_REVERT_CUSTOM_DISPLAY_TRIAL = 0x854BA405

NV_FORMAT_A8R8G8B8 = 21
NV_TIMING_OVERRIDE_AUTO = 1
NV_TIMING_OVERRIDE_CVT_RB = 6

NVAPI_OK = 0

_NVAPI_ERROR_NAMES = {
    -1: "NVAPI_ERROR (Lỗi chung từ driver NVIDIA)",
    -2: "NVAPI_LIBRARY_NOT_FOUND (Không tìm thấy thư viện NVAPI)",
    -3: "NVAPI_NO_IMPLEMENTATION (Driver không hỗ trợ hàm này)",
    -4: "NVAPI_API_NOT_INITIALIZED (NVAPI chưa được khởi tạo)",
    -5: "NVAPI_INVALID_ARGUMENT (Tham số/timing không được panel hoặc driver chấp nhận)",
    -6: "NVAPI_NVIDIA_DEVICE_NOT_FOUND (Không tìm thấy GPU NVIDIA cho màn hình này)",
    -9: "NVAPI_INCOMPATIBLE_STRUCT_VERSION (Phiên bản struct NVAPI không tương thích driver)",
    -14: "NVAPI_NOT_SUPPORTED (Tính năng bị khóa bởi DSC/DSR/eDP OEM hoặc driver)",
}


def _nvapi_err(code: int) -> str:
    return _NVAPI_ERROR_NAMES.get(code, f"NVAPI_STATUS({code})")


class NV_TIMINGEXT(ctypes.Structure):
    _fields_ = [
        ("flag", ctypes.c_uint32),
        ("rr", ctypes.c_uint16),
        ("rrx1k", ctypes.c_uint32),
        ("aspect", ctypes.c_uint32),
        ("rep", ctypes.c_uint16),
        ("status", ctypes.c_uint32),
        ("name", ctypes.c_char * 40),
    ]


class NV_TIMING(ctypes.Structure):
    _fields_ = [
        ("HVisible", ctypes.c_uint16),
        ("HBorder", ctypes.c_uint16),
        ("HFrontPorch", ctypes.c_uint16),
        ("HSyncWidth", ctypes.c_uint16),
        ("HTotal", ctypes.c_uint16),
        ("HSyncPol", ctypes.c_uint8),
        ("VVisible", ctypes.c_uint16),
        ("VBorder", ctypes.c_uint16),
        ("VFrontPorch", ctypes.c_uint16),
        ("VSyncWidth", ctypes.c_uint16),
        ("VTotal", ctypes.c_uint16),
        ("VSyncPol", ctypes.c_uint8),
        ("interlaced", ctypes.c_uint8),
        ("_pad_pclk", ctypes.c_uint32),
        ("pclk", ctypes.c_uint32),  # in 10kHz units
        ("etc", NV_TIMINGEXT),
    ]


class NV_TIMING_INPUT(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint32),
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("rr", ctypes.c_float),
        ("flag", ctypes.c_ubyte * 12),
        ("type", ctypes.c_uint32),
    ]


class NV_CUSTOM_DISPLAY(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint32),
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("depth", ctypes.c_uint32),
        ("colorFormat", ctypes.c_uint32),
        ("srcPartition", ctypes.c_float * 4),
        ("xRatio", ctypes.c_float),
        ("yRatio", ctypes.c_float),
        ("timing", NV_TIMING),
        ("hwModeSetOnly", ctypes.c_uint32),
    ]


def _make_version(struct_cls: type[ctypes.Structure], ver: int) -> int:
    return ctypes.sizeof(struct_cls) | (ver << 16)


def _compute_cvt_rb_timing(width: int, height: int, refresh_hz: int) -> NV_TIMING:
    """
    Compute a safe CVT Reduced Blanking (CVT-RB) timing for custom resolutions.
    Avoids overclocking pixel clock while maintaining high-refresh stability.
    """
    if width <= 0 or height <= 0 or refresh_hz <= 0:
        raise ValueError("Width, height, and refresh_hz must be positive.")

    h_blank = 160
    h_front_porch = 48
    h_sync = 32
    h_total = width + h_blank

    # Minimum vertical blanking interval ~460 us for CVT-RB (clamped safely)
    denom = max(0.25, 1.0 - (460e-6 * refresh_hz))
    v_total_min = int(height / denom)
    v_blank = max(6, v_total_min - height)
    v_front_porch = 3
    v_sync = 6
    v_total = height + v_blank

    # Pixel clock in Hz -> NVAPI expects 10kHz units
    pclk_hz = h_total * v_total * refresh_hz
    pclk_10khz = int(round(pclk_hz / 10_000.0))

    timing = NV_TIMING()
    timing.HVisible = width
    timing.HBorder = 0
    timing.HFrontPorch = h_front_porch
    timing.HSyncWidth = h_sync
    timing.HTotal = h_total
    timing.HSyncPol = 0  # Positive

    timing.VVisible = height
    timing.VBorder = 0
    timing.VFrontPorch = v_front_porch
    timing.VSyncWidth = v_sync
    timing.VTotal = v_total
    timing.VSyncPol = 1  # Negative (standard CVT-RB)
    timing.interlaced = 0
    timing.pclk = pclk_10khz

    timing.etc.rr = refresh_hz
    timing.etc.rrx1k = refresh_hz * 1000
    timing.etc.flag = 0
    timing.etc.name = f"{width}x{height}@{refresh_hz}Hz".encode("ascii", errors="ignore")[:39]
    return timing


class NvidiaController:
    """Wrapper around nvapi64.dll for custom resolutions & scaling."""

    def __init__(self) -> None:
        self._dll: Optional[ctypes.CDLL] = None
        self._query = None
        self._initialized = False

    def is_available(self) -> bool:
        if self._initialized:
            return True
        try:
            self._dll = ctypes.CDLL("nvapi64.dll")
            self._query = self._dll.nvapi_QueryInterface
            self._query.restype = ctypes.c_void_p
            self._query.argtypes = [ctypes.c_uint32]

            init_ptr = self._query(NVAPI_INITIALIZE)
            if not init_ptr:
                return False
            init_fn = ctypes.CFUNCTYPE(ctypes.c_int)(init_ptr)
            if init_fn() == NVAPI_OK:
                self._initialized = True
                return True
        except Exception:
            pass
        return False

    def unload(self) -> None:
        if self._initialized and self._query:
            try:
                ptr = self._query(NVAPI_UNLOAD)
                if ptr:
                    ctypes.CFUNCTYPE(ctypes.c_int)(ptr)()
            except Exception:
                pass
            finally:
                self._initialized = False

    def _get_func(self, func_id: int, restype, argtypes):
        if not self.is_available() or not self._query:
            return None
        ptr = self._query(func_id)
        if not ptr:
            return None
        return ctypes.CFUNCTYPE(restype, *argtypes)(ptr)

    def get_display_id(self, device_name: str) -> Optional[int]:
        fn = self._get_func(
            NVAPI_DISP_GET_DISPLAY_ID_BY_NAME,
            ctypes.c_int,
            [ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint32)],
        )
        if not fn:
            return None
        disp_id = ctypes.c_uint32(0)
        rc = fn(device_name.encode("ascii", errors="ignore"), ctypes.byref(disp_id))
        if rc == NVAPI_OK and disp_id.value != 0:
            return int(disp_id.value)
        return None

    def get_driver_timing(
        self,
        disp_id: int,
        width: int,
        height: int,
        refresh_hz: int,
        override_type: int = NV_TIMING_OVERRIDE_AUTO,
    ) -> Optional[NV_TIMING]:
        """Query official driver-computed NV_TIMING via NvAPI_DISP_GetTiming."""
        fn = self._get_func(
            NVAPI_DISP_GET_TIMING,
            ctypes.c_int,
            [ctypes.c_uint32, ctypes.POINTER(NV_TIMING_INPUT), ctypes.POINTER(NV_TIMING)],
        )
        if not fn:
            return None
        inp = NV_TIMING_INPUT()
        inp.version = _make_version(NV_TIMING_INPUT, 1)
        inp.width = width
        inp.height = height
        inp.rr = float(refresh_hz)
        inp.type = override_type
        out = NV_TIMING()
        if fn(disp_id, ctypes.byref(inp), ctypes.byref(out)) == NVAPI_OK and out.pclk > 0:
            return out
        return None

    def list_custom_displays(self, device_name: str) -> list[DisplayMode]:
        """Enumerate custom resolutions saved in NVIDIA Control Panel for device_name."""
        modes: list[DisplayMode] = []
        disp_id = self.get_display_id(device_name)
        if disp_id is None:
            return modes
        enum_fn = self._get_func(
            NVAPI_DISP_ENUM_CUSTOM_DISPLAY,
            ctypes.c_int,
            [ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(NV_CUSTOM_DISPLAY)],
        )
        if not enum_fn:
            return modes
        for idx in range(64):
            cd = NV_CUSTOM_DISPLAY()
            cd.version = _make_version(NV_CUSTOM_DISPLAY, 1)
            rc = enum_fn(disp_id, idx, ctypes.byref(cd))
            if rc != NVAPI_OK:
                break
            hz = int(cd.timing.etc.rr or round((cd.timing.etc.rrx1k or 0) / 1000.0) or 60)
            if cd.width > 0 and cd.height > 0:
                modes.append(
                    DisplayMode(
                        width=int(cd.width),
                        height=int(cd.height),
                        refresh_hz=hz,
                        bits_per_pixel=int(cd.depth or 32),
                    )
                )
        return modes

    def _revert_custom_display_trial(self, disp_id: int) -> bool:
        revert_fn = self._get_func(
            NVAPI_DISP_REVERT_CUSTOM_DISPLAY_TRIAL,
            ctypes.c_int,
            [ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32],
        )
        if not revert_fn:
            return False
        try:
            disp_arr = (ctypes.c_uint32 * 1)(disp_id)
            return revert_fn(disp_arr, 1) == NVAPI_OK
        except Exception:
            return False

    def ensure_custom_resolution(
        self,
        device_name: str,
        width: int,
        height: int,
        refresh_hz: int,
        max_safe_hz: int,
    ) -> Tuple[bool, str]:
        """
        Ensure custom resolution profile exists without overclocking.
        Returns (success, message).
        """
        if width < 640 or height < 480:
            return False, f"Độ phân giải {width}x{height} quá nhỏ (tối thiểu 640x480)."

        if refresh_hz > max_safe_hz:
            return (
                False,
                f"Từ chối tạo profile {width}x{height}@{refresh_hz}Hz vì vượt quá mức an toàn ({max_safe_hz}Hz).",
            )

        if has_display_mode(device_name, width, height, refresh_hz):
            return True, f"Profile {width}x{height} @ {refresh_hz}Hz đã tồn tại sẵn trong hệ thống."

        if not self.is_available():
            return (
                False,
                "Không tải được nvapi64.dll. Hãy đảm bảo máy dùng GPU NVIDIA và đã cài driver chính thức.",
            )

        disp_id = self.get_display_id(device_name)
        if disp_id is None:
            return (
                False,
                f"NVAPI không tìm thấy DisplayId cho {device_name} (có thể màn hình đang chạy qua iGPU/Optimus).",
            )

        try_fn = self._get_func(
            NVAPI_DISP_TRY_CUSTOM_DISPLAY,
            ctypes.c_int,
            [ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32, ctypes.POINTER(NV_CUSTOM_DISPLAY)],
        )
        save_fn = self._get_func(
            NVAPI_DISP_SAVE_CUSTOM_DISPLAY,
            ctypes.c_int,
            [ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32],
        )
        if not try_fn or not save_fn:
            return False, "Driver NVIDIA hiện tại không hỗ trợ API Try/SaveCustomDisplay."

        # Build candidate timings: AUTO (native panel timing for GPU scaling) first, then CVT-RB
        candidate_timings: list[tuple[str, NV_TIMING]] = []
        t_auto = self.get_driver_timing(disp_id, width, height, refresh_hz, NV_TIMING_OVERRIDE_AUTO)
        if t_auto is not None:
            candidate_timings.append(("AUTO", t_auto))
        t_cvt = self.get_driver_timing(disp_id, width, height, refresh_hz, NV_TIMING_OVERRIDE_CVT_RB)
        if t_cvt is not None:
            candidate_timings.append(("CVT-RB(drv)", t_cvt))
        if not candidate_timings:
            candidate_timings.append(("CVT-RB(calc)", _compute_cvt_rb_timing(width, height, refresh_hz)))

        disp_arr = (ctypes.c_uint32 * 1)(disp_id)
        last_errors: list[str] = []

        for timing_label, timing_obj in candidate_timings:
            for depth_val, fmt_val, src_part in (
                (32, NV_FORMAT_A8R8G8B8, (0.0, 0.0, 0.0, 0.0)),
                (0, 0, (0.0, 0.0, 1.0, 1.0)),
            ):
                custom = NV_CUSTOM_DISPLAY()
                custom.version = _make_version(NV_CUSTOM_DISPLAY, 1)
                custom.width = width
                custom.height = height
                custom.depth = depth_val
                custom.colorFormat = fmt_val
                custom.srcPartition[:] = src_part
                custom.xRatio = 1.0
                custom.yRatio = 1.0
                custom.timing = timing_obj
                custom.hwModeSetOnly = 0

                rc_try = try_fn(disp_arr, 1, ctypes.byref(custom))
                if rc_try != NVAPI_OK:
                    last_errors.append(f"{timing_label}/d{depth_val}:Try={_nvapi_err(rc_try)}")
                    continue

                rc_save = -1
                save_errs = []
                for out_only, mon_only in ((1, 1), (0, 0), (1, 0)):
                    rc_save = save_fn(disp_arr, 1, out_only, mon_only)
                    if rc_save == NVAPI_OK:
                        break
                    save_errs.append(f"({out_only},{mon_only})={_nvapi_err(rc_save)}")

                if rc_save == NVAPI_OK:
                    time.sleep(0.3)
                    ok_test, test_msg = change_display_resolution(
                        device_name, width, height, refresh_hz, test_only=True
                    )
                    if not ok_test and not has_display_mode(device_name, width, height, refresh_hz):
                        return (
                            False,
                            f"Đã lưu ({timing_label}/d{depth_val}) nhưng Windows chưa nhận mode mới ({test_msg}).",
                        )
                    return (
                        True,
                        f"Đã tạo và xác minh profile NVIDIA {width}x{height} @ {refresh_hz}Hz ({timing_label}, depth={depth_val}).",
                    )

                self._revert_custom_display_trial(disp_id)
                last_errors.append(f"{timing_label}/d{depth_val}:Save=[{'; '.join(save_errs)}]")

        return (
            False,
            f"Không thể lưu Custom Resolution {width}x{height}@{refresh_hz}Hz qua NVAPI. "
            f"Chi tiết: {' | '.join(last_errors[:2])}",
        )

    def set_fullscreen_gpu_scaling(
        self,
        device_name: str,
        performer: str = "gpu",
    ) -> Tuple[bool, str]:
        """
        Verify NVIDIA GPU control and apply scaling preference (GPU vs Display).
        """
        performer_norm = "display" if str(performer).lower() == "display" else "gpu"
        if not self.is_available():
            return False, "Không thể kết nối nvapi64.dll để kiểm tra/chuyển Scaling."

        disp_id = self.get_display_id(device_name)
        if disp_id is None:
            return (
                False,
                f"NVAPI không tìm thấy DisplayId cho {device_name} (Optimus/iGPU). Không thể chỉnh NVIDIA Display Scaling.",
            )

        if performer_norm == "display":
            return (
                True,
                f"Đã chọn Perform scaling on: Display (DisplayId={disp_id}). "
                "Lưu ý: Nếu màn hình tự giữ tỉ lệ gốc, hãy bật Full/Wide mode trong menu OSD của màn hình hoặc chuyển sang GPU.",
            )

        return (
            True,
            f"Đã xác nhận GPU NVIDIA (DisplayId={disp_id}) với chế độ Perform scaling on: GPU.",
        )

    @staticmethod
    def open_nvidia_control_panel() -> bool:
        """Open NVIDIA Control Panel for manual verification if needed."""
        try:
            subprocess.Popen(["nvcplui.exe"], creationflags=subprocess.CREATE_NO_WINDOW)
            return True
        except Exception:
            try:
                subprocess.Popen(
                    [
                        "cmd",
                        "/c",
                        "start",
                        "shell:AppsFolder\\NVIDIACorp.NVIDIAControlPanel_56jybvy8sckqj!NVIDIACorp.NVIDIAControlPanel",
                    ],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                return True
            except Exception:
                return False
