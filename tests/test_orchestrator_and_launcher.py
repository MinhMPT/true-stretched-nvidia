from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run
from core.admin import relaunch_as_admin
from core.logger import AppLogger
from core.models import DisplayMode, MonitorInfo, StepSettings
from core.orchestrator import TrueStretchedOrchestrator


def _sample_monitor() -> MonitorInfo:
    return MonitorInfo(
        device_name=r"\\.\DISPLAY1",
        friendly_name="AOC 24G2",
        pnp_device_id=r"DISPLAY\AOC2402\5&1234",
        adapter_name="NVIDIA GeForce RTX 3060",
        is_nvidia_gpu=True,
        is_primary=True,
        native_width=1920,
        native_height=1080,
        current_width=1920,
        current_height=1080,
        current_hz=144,
        max_safe_hz=144,
    )


class OrchestratorAndLauncherTests(unittest.TestCase):
    def test_activate_happy_path_and_hz_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                ini_dir = Path(tmp) / "VALORANT" / "Saved" / "Config" / "uid-1" / "WindowsClient"
                ini_dir.mkdir(parents=True)
                ini_file = ini_dir / "GameUserSettings.ini"
                ini_file.write_text("[/Script/ShooterGame.ShooterGameUserSettings]\nFullscreenMode=0\n")

                logger = AppLogger()
                try:
                    orch = TrueStretchedOrchestrator(logger)
                    mon = _sample_monitor()
                    steps_seen = []

                    with (
                        patch("core.orchestrator.is_admin", return_value=True),
                        patch("core.orchestrator.is_valorant_running", return_value=False),
                        patch("core.orchestrator.get_monitor_driver_status", return_value="OK"),
                        patch("core.orchestrator.get_display_scaling", side_effect=[4, 4]),
                        patch("core.orchestrator.set_display_scaling", return_value=(True, "Stretched")) as mock_scale,
                        patch("core.orchestrator.get_mouse_params", return_value=(6, 10, 1)),
                        patch("core.orchestrator.set_enhance_pointer_precision", return_value=(True, "Mouse OFF")) as mock_mouse_set,
                        patch.object(orch.nvidia, "ensure_custom_resolution", return_value=(True, "Created")),
                        patch.object(orch.nvidia, "set_fullscreen_gpu_scaling", return_value=(True, "GPU Scaling")),
                        patch("core.orchestrator.change_display_resolution", return_value=(True, "Applied")) as mock_res,
                        patch("core.orchestrator.disable_monitor_driver", return_value=(True, "Disabled")),
                        patch(
                            "core.orchestrator.get_current_mode",
                            side_effect=[
                                DisplayMode(1920, 1080, 144),
                                DisplayMode(1440, 1080, 60),
                            ],
                        ),
                    ):
                        ok = orch.activate(
                            mon,
                            1440,
                            1080,
                            144,
                            StepSettings(set_ini_readonly=False),
                            on_step=lambda k, s, _d: steps_seen.append((k, s)),
                        )
                        self.assertTrue(ok)
                        self.assertEqual(mock_res.call_count, 3)
                        self.assertGreaterEqual(mock_scale.call_count, 2)
                        mock_mouse_set.assert_called_once_with(False)
                        self.assertIn(("mon_driver", "done"), steps_seen)
                        self.assertIn(("mouse_accel", "done"), steps_seen)
                        self.assertIn("FullscreenMode=1", ini_file.read_text())

                        with (
                            patch("core.orchestrator.enable_monitor_driver", return_value=(True, "Enabled")),
                            patch("core.orchestrator.time.sleep"),
                            patch("core.orchestrator.set_display_scaling", return_value=(True, "Restored")) as mock_rest_scale,
                            patch("core.orchestrator.restore_mouse_params", return_value=(True, "Mouse Restored")) as mock_mouse_rest,
                            patch(
                                "core.orchestrator.change_display_resolution",
                                side_effect=[(False, "Wait"), (True, "Restored")],
                            ) as mock_restore_res,
                        ):
                            ok_rest = orch.restore()
                            self.assertTrue(ok_rest)
                            self.assertEqual(mock_restore_res.call_count, 2)
                            mock_rest_scale.assert_called_with(mon.device_name, 4)
                            mock_mouse_rest.assert_called_once_with([6, 10, 1])
                            self.assertIn("FullscreenMode=0", ini_file.read_text())
                finally:
                    logger.close()

    def test_activate_auto_rollback_on_driver_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                logger = AppLogger()
                try:
                    orch = TrueStretchedOrchestrator(logger)
                    mon = _sample_monitor()

                    with (
                        patch("core.orchestrator.is_admin", return_value=True),
                        patch("core.orchestrator.is_valorant_running", return_value=False),
                        patch("core.orchestrator.get_monitor_driver_status", return_value="OK"),
                        patch.object(orch.nvidia, "ensure_custom_resolution", return_value=(True, "OK")),
                        patch.object(orch.nvidia, "set_fullscreen_gpu_scaling", return_value=(True, "OK")),
                        patch("core.orchestrator.change_display_resolution", return_value=(True, "OK")),
                        patch("core.orchestrator.disable_monitor_driver", return_value=(False, "Fail")),
                        patch("core.orchestrator.enable_monitor_driver", return_value=(True, "Re-enabled")) as mock_en,
                        patch("core.orchestrator.get_current_mode", return_value=DisplayMode(1920, 1080, 144)),
                        patch("core.orchestrator.time.sleep"),
                    ):
                        ok = orch.activate(mon, 1440, 1080, 144, StepSettings())
                        self.assertFalse(ok)
                        mock_en.assert_called_once_with(mon.pnp_device_id)
                finally:
                    logger.close()

    def test_preflight_blocks_missing_admin_or_pnp_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                logger = AppLogger()
                try:
                    orch = TrueStretchedOrchestrator(logger)
                    mon = _sample_monitor()

                    with patch("core.orchestrator.is_admin", return_value=False):
                        self.assertFalse(orch.activate(mon, 1440, 1080, 144, StepSettings(disable_monitor_driver=True)))

                    mon.pnp_device_id = ""
                    with patch("core.orchestrator.is_admin", return_value=True):
                        self.assertFalse(orch.activate(mon, 1440, 1080, 144, StepSettings(disable_monitor_driver=True)))
                finally:
                    logger.close()

    def test_preflight_diagnostics_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                logger = AppLogger()
                try:
                    orch = TrueStretchedOrchestrator(logger)
                    mon = _sample_monitor()
                    with (
                        patch("core.orchestrator.is_admin", return_value=True),
                        patch.object(orch.nvidia, "is_available", return_value=True),
                        patch("core.orchestrator.get_monitor_driver_status", return_value="OK"),
                        patch("core.orchestrator.has_display_mode", return_value=False),
                        patch("core.orchestrator.find_valorant_ini_files", return_value=[]),
                        patch("core.orchestrator.is_valorant_running", return_value=False),
                    ):
                        res = orch.run_preflight_diagnostics(mon, 1440, 1080, 144, StepSettings())
                        self.assertTrue(any(lvl == "SUCCESS" for lvl, _ in res))
                finally:
                    logger.close()

    def test_auto_admin_launcher(self) -> None:
        with (
            patch("run.is_admin", return_value=False),
            patch("run.relaunch_as_admin", return_value=True) as mock_rel,
        ):
            rc = run.ensure_admin_and_launch([])
            self.assertEqual(rc, 0)
            mock_rel.assert_called_once()

    def test_relaunch_as_admin_filters_no_elevate(self) -> None:
        with patch("core.admin.ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_se:
            ok = relaunch_as_admin("run.py", ["--foo", "--no-elevate"])
            self.assertTrue(ok)
            args = mock_se.call_args[0]
            self.assertEqual(args[1], "runas")
            self.assertIn("--foo", args[3])

    def test_ui_smoke_and_invalid_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(os.environ, {"LOCALAPPDATA": tmp}),
                patch("ui.app.enumerate_monitors", return_value=[_sample_monitor()]),
                patch("ui.app.find_valorant_profiles", return_value=[]),
                patch("ui.app.has_pending_recovery", return_value=False),
                patch("ui.app.GlobalPanicHotkey"),
            ):
                from ui.app import TrueStretchedApp

                app = TrueStretchedApp()
                try:
                    app.update_idletasks()
                    app.var_custom_w.set("")
                    app.var_custom_h.set("abc")
                    app._hz_spin.delete(0, "end")
                    app._redraw_preview()

                    app.var_custom_w.set("1560")
                    app.var_custom_h.set("1080")
                    app.var_target_hz.set(144)
                    app._save_custom_preset()
                    self.assertTrue(any(p.width == 1560 for p in app.presets))
                    app._update_step_badge("win_res", "done", "OK")
                    self.assertTrue(hasattr(app, "_create_nv_btn"))
                    settings = app._collect_settings()
                    self.assertEqual(settings.confirm_timeout_seconds, 15)
                finally:
                    app._watcher.stop()
                    app.logger.close()
                    app.destroy()


if __name__ == "__main__":
    unittest.main()
