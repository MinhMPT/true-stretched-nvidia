from __future__ import annotations

import unittest
from unittest.mock import patch

from core.display_win32 import (
    PnpMonitorRecord,
    _determine_native_and_safe_hz,
    _extract_pnp_candidates,
    enumerate_monitors,
    generate_stretched_presets,
    get_supported_refresh_rates,
)
from core.models import DisplayMode, MonitorInfo
from core.nvidia_api import NvidiaController, _compute_cvt_rb_timing


class DisplayAndNvidiaTests(unittest.TestCase):
    def test_presets_1080p_and_custom(self) -> None:
        custom = [{"name": "My Stretch", "width": 1560, "height": 1080}]
        nv_modes = [DisplayMode(1440, 992, 240)]
        presets = generate_stretched_presets(1920, 1080, custom_presets=custom, nvidia_modes=nv_modes)
        self.assertTrue(presets[0].is_nvidia_saved)
        self.assertEqual((presets[0].width, presets[0].height), (1440, 992))
        self.assertIn("[NVIDIA]", presets[0].label)
        self.assertTrue(presets[1].is_custom)
        self.assertEqual((presets[1].width, presets[1].height), (1560, 1080))
        resolutions = {(p.width, p.height) for p in presets}
        self.assertIn((1440, 1080), resolutions)
        self.assertIn((1352, 1080), resolutions)
        self.assertIn((1280, 960), resolutions)
        for p in presets:
            if not p.is_custom and not p.is_nvidia_saved:
                self.assertEqual(p.width % 8, 0)
                self.assertLess(p.width, 1920)

    def test_presets_1440p_and_4k(self) -> None:
        p1440 = {(p.width, p.height) for p in generate_stretched_presets(2560, 1440)}
        self.assertIn((1920, 1440), p1440)
        p4k = {(p.width, p.height) for p in generate_stretched_presets(3840, 2160)}
        self.assertIn((2880, 2160), p4k)

    def test_extract_pnp_candidates(self) -> None:
        inst, hw = _extract_pnp_candidates(r"\\?\DISPLAY#AOC2402#5&1a2b3c&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}")
        self.assertEqual(inst, r"DISPLAY\AOC2402\5&1a2b3c&0&UID256")
        self.assertEqual(hw, "AOC2402")

        inst2, hw2 = _extract_pnp_candidates(r"DISPLAY\DEL4190\4&abcdef")
        self.assertEqual(inst2, r"DISPLAY\DEL4190\4&abcdef")
        self.assertEqual(hw2, "DEL4190")

        self.assertEqual(_extract_pnp_candidates(""), ("", ""))

    def test_determine_native_ignores_dsr_when_edid_present(self) -> None:
        modes = [
            DisplayMode(1920, 1080, 240),
            DisplayMode(1920, 1080, 144),
            DisplayMode(3840, 2160, 60),  # DSR virtual mode
        ]
        edid = PnpMonitorRecord("DISPLAY\\AOC\\1", "AOC", True, edid_w=1920, edid_h=1080, edid_max_hz=240)
        nw, nh, max_hz = _determine_native_and_safe_hz(modes, modes[0], edid)
        self.assertEqual((nw, nh, max_hz), (1920, 1080, 240))

    def test_determine_native_combines_edid_and_displayid_240hz(self) -> None:
        modes = [
            DisplayMode(1920, 1080, 144),
            DisplayMode(1920, 1080, 240),  # From DisplayID extension block
        ]
        # WMI base EDID only reported 144Hz, Windows reports 240Hz
        edid = PnpMonitorRecord("DISPLAY\\ZOWIE\\1", "ZOWIE XL2546K", True, edid_w=1920, edid_h=1080, edid_max_hz=144)
        nw, nh, max_hz = _determine_native_and_safe_hz(modes, modes[1], edid)
        self.assertEqual((nw, nh, max_hz), (1920, 1080, 240))

    def test_get_supported_refresh_rates(self) -> None:
        mon = MonitorInfo(
            device_name=r"\\.\DISPLAY1",
            friendly_name="Test",
            pnp_device_id="ID",
            adapter_name="NVIDIA",
            is_nvidia_gpu=True,
            is_primary=True,
            native_width=1920,
            native_height=1080,
            current_width=1920,
            current_height=1080,
            current_hz=144,
            max_safe_hz=240,
            available_modes=[
                DisplayMode(1920, 1080, 60),
                DisplayMode(1920, 1080, 120),
                DisplayMode(1920, 1080, 240),
                DisplayMode(1920, 1080, 280),  # OC mode above max_safe_hz should be excluded
            ],
        )
        self.assertEqual(get_supported_refresh_rates(mon), [60, 120, 240])

    def test_determine_native_fallback_prefers_highest_hz_over_dsr(self) -> None:
        modes = [
            DisplayMode(1920, 1080, 165),
            DisplayMode(3840, 2160, 60),
        ]
        nw, nh, max_hz = _determine_native_and_safe_hz(modes, modes[0], None)
        self.assertEqual((nw, nh, max_hz), (1920, 1080, 165))

    def test_compute_cvt_rb_timing(self) -> None:
        t = _compute_cvt_rb_timing(1440, 1080, 240)
        self.assertEqual(t.HVisible, 1440)
        self.assertEqual(t.VVisible, 1080)
        self.assertEqual(t.HTotal, 1600)
        self.assertGreater(t.VTotal, 1080)
        self.assertGreater(t.pclk, 0)
        self.assertEqual(t.etc.rr, 240)

        with self.assertRaises(ValueError):
            _compute_cvt_rb_timing(0, 1080, 60)

    def test_nvidia_rejects_overclock_and_small_res(self) -> None:
        ctrl = NvidiaController()
        ok, msg = ctrl.ensure_custom_resolution(r"\\.\DISPLAY1", 1440, 1080, 165, max_safe_hz=144)
        self.assertFalse(ok)
        self.assertIn("vượt quá mức an toàn", msg)

        ok2, _ = ctrl.ensure_custom_resolution(r"\\.\DISPLAY1", 320, 240, 60, max_safe_hz=144)
        self.assertFalse(ok2)

    @patch("core.nvidia_api.has_display_mode", return_value=True)
    def test_nvidia_skips_when_mode_already_exists(self, _mock_has) -> None:
        ctrl = NvidiaController()
        ok, msg = ctrl.ensure_custom_resolution(r"\\.\DISPLAY1", 1440, 1080, 144, max_safe_hz=144)
        self.assertTrue(ok)
        self.assertIn("đã tồn tại", msg)

    @patch("core.nvidia_api.change_display_resolution", return_value=(True, "OK"))
    @patch("core.nvidia_api.has_display_mode", return_value=False)
    def test_nvidia_save_fallback_to_global_and_revert_on_total_failure(self, _mock_has, _mock_res) -> None:
        from core.nvidia_api import (
            NVAPI_DISP_REVERT_CUSTOM_DISPLAY_TRIAL,
            NVAPI_DISP_SAVE_CUSTOM_DISPLAY,
            NVAPI_DISP_TRY_CUSTOM_DISPLAY,
        )

        ctrl = NvidiaController()
        ctrl._initialized = True
        try_fn = lambda *_a: 0
        save_calls = []

        def save_fallback(_arr, _cnt, out_only, mon_only):
            save_calls.append((out_only, mon_only))
            return 0 if (out_only, mon_only) == (0, 0) else -1

        with (
            patch.object(ctrl, "get_display_id", return_value=123),
            patch.object(
                ctrl,
                "_get_func",
                side_effect=lambda fid, *_a: (
                    try_fn
                    if fid == NVAPI_DISP_TRY_CUSTOM_DISPLAY
                    else (save_fallback if fid == NVAPI_DISP_SAVE_CUSTOM_DISPLAY else None)
                ),
            ),
        ):
            ok, _ = ctrl.ensure_custom_resolution(r"\\.\DISPLAY1", 1440, 1080, 144, max_safe_hz=144)
            self.assertTrue(ok)
            self.assertEqual(save_calls, [(1, 1), (0, 0)])

        revert_called = []

        def fake_get_func(fid, *_a):
            if fid == NVAPI_DISP_TRY_CUSTOM_DISPLAY:
                return try_fn
            if fid == NVAPI_DISP_SAVE_CUSTOM_DISPLAY:
                return lambda *_args: -1
            if fid == NVAPI_DISP_REVERT_CUSTOM_DISPLAY_TRIAL:
                return lambda *_args: (revert_called.append(True) or 0)
            return None

        with (
            patch.object(ctrl, "get_display_id", return_value=123),
            patch.object(ctrl, "_get_func", side_effect=fake_get_func),
        ):
            ok2, msg2 = ctrl.ensure_custom_resolution(r"\\.\DISPLAY1", 1440, 1080, 144, max_safe_hz=144)
            self.assertFalse(ok2)
            self.assertTrue(revert_called)
            self.assertIn("Không thể lưu Custom Resolution", msg2)

    def test_enumerate_monitors_live_safe(self) -> None:
        monitors = enumerate_monitors()
        self.assertIsInstance(monitors, list)


if __name__ == "__main__":
    unittest.main()
