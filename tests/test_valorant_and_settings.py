from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.backup import clear_active_flag, has_pending_recovery, load_backup, save_backup
from core.models import BackupState, StepSettings, UserPreferences, ValorantIniBackup
from core.settings_store import load_preferences, save_preferences
from core.valorant_config import (
    apply_valorant_stretched_settings,
    backup_valorant_inis,
    find_valorant_ini_files,
    find_valorant_profiles,
    restore_valorant_inis,
)


class ValorantAndSettingsTests(unittest.TestCase):
    def test_find_valorant_ini_files_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Utility folder should be skipped
            (root / "CrashReportClient" / "WindowsClient").mkdir(parents=True)
            (root / "CrashReportClient" / "WindowsClient" / "GameUserSettings.ini").write_text("x=1")

            # WindowsClient layout
            p1 = root / "acc-111-ap" / "WindowsClient"
            p1.mkdir(parents=True)
            (p1 / "GameUserSettings.ini").write_text("FullscreenMode=0")

            # Windows layout
            p2 = root / "acc-222-na" / "Windows"
            p2.mkdir(parents=True)
            (p2 / "GameUserSettings.ini").write_text("FullscreenMode=0")

            found = find_valorant_ini_files(str(root))
            self.assertEqual([name for name, _ in found], ["acc-111-ap", "acc-222-na"])

            # Direct folder override
            direct = find_valorant_ini_files(str(p1))
            self.assertEqual(len(direct), 1)
            self.assertEqual(direct[0][1], p1 / "GameUserSettings.ini")

            # Profile metadata with region & aliases
            profs = find_valorant_profiles(str(root), aliases={"acc-111-ap": "Main#VN"})
            self.assertEqual(len(profs), 2)
            by_id = {p.profile_id: p for p in profs}
            self.assertEqual(by_id["acc-111-ap"].region, "ap")
            self.assertEqual(by_id["acc-111-ap"].alias, "Main#VN")
            self.assertIn("Main#VN", by_id["acc-111-ap"].display_label)
            self.assertIn("[AP]", by_id["acc-111-ap"].display_label)

    def test_apply_and_restore_valorant_ini_with_bom_crlf_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ini = Path(tmp) / "GameUserSettings.ini"
            original = (
                "[/Script/ShooterGame.ShooterGameUserSettings]\r\n"
                "bshouldletterbox=True\r\n"
                "FullscreenMode=0\r\n"
                "OtherSetting=42\r\n"
            )
            ini.write_bytes(b"\xef\xbb\xbf" + original.encode("utf-8"))

            backups = backup_valorant_inis([ini])
            self.assertEqual(len(backups), 1)

            ok, _ = apply_valorant_stretched_settings([ini], 1440, 1080, set_readonly=True)
            self.assertTrue(ok)
            self.assertFalse(bool(ini.stat().st_mode & stat.S_IWRITE))

            os.chmod(ini, ini.stat().st_mode | stat.S_IWRITE)
            updated = ini.read_text(encoding="utf-8")
            self.assertIn("bShouldLetterbox=False", updated)
            self.assertIn("FullscreenMode=1", updated)
            self.assertIn("LastConfirmedFullscreenMode=1", updated)
            self.assertIn("DesiredScreenWidth=1440", updated)
            self.assertIn("OtherSetting=42", updated)

            count, _ = restore_valorant_inis(backups)
            self.assertEqual(count, 1)
            self.assertTrue(bool(ini.stat().st_mode & stat.S_IWRITE))
            self.assertIn("FullscreenMode=0", ini.read_text(encoding="utf-8"))

    def test_preferences_roundtrip_and_clamping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                prefs = UserPreferences(
                    selected_device_name=r"\\.\DISPLAY1",
                    target_width=1280,
                    target_height=960,
                    target_hz=240,
                    custom_presets=[{"name": "Custom", "width": 1560, "height": 1080}],
                    steps=StepSettings(
                        confirm_timeout_seconds=999,
                        test_mode_before_apply=False,
                        scaling_performer="display",
                    ),
                )
                path = save_preferences(prefs)
                self.assertTrue(path.exists())

                loaded = load_preferences()
                self.assertEqual(loaded.selected_device_name, r"\\.\DISPLAY1")
                self.assertEqual(loaded.target_width, 1280)
                self.assertEqual(loaded.target_hz, 240)
                self.assertEqual(loaded.steps.confirm_timeout_seconds, 60)  # Clamped
                self.assertFalse(loaded.steps.test_mode_before_apply)
                self.assertEqual(loaded.steps.scaling_performer, "display")

                # Corrupt JSON resilience
                path.write_text("{bad json", encoding="utf-8")
                fallback = load_preferences()
                self.assertEqual(fallback.target_width, 1440)

    def test_backup_save_load_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                self.assertFalse(has_pending_recovery())
                state = BackupState(
                    is_active=True,
                    created_at="2026-12-10T23:50:00",
                    device_name=r"\\.\DISPLAY1",
                    pnp_device_id=r"DISPLAY\AOC2402\5&1234",
                    original_width=1920,
                    original_height=1080,
                    original_hz=144,
                    valorant_backups=[
                        ValorantIniBackup("C:/fake/GameUserSettings.ini", "abc", False)
                    ],
                )
                save_backup(state)
                self.assertTrue(has_pending_recovery())
                loaded = load_backup()
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded.original_hz, 144)

                clear_active_flag()
                self.assertFalse(has_pending_recovery())

    def test_logger_read_all_and_clear_all(self) -> None:
        from core.logger import AppLogger

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                logger = AppLogger()
                try:
                    # Simulate a rotated older log file + current log
                    rotated = logger.log_file.parent / "app.log.1"
                    rotated.write_text("2026-12-10 10:00:00 [INFO] Old rotated line\n", encoding="utf-8")
                    logger.success("Current session line")
                    for h in logger._logger.handlers:
                        h.flush()

                    lines = logger.read_all_logs()
                    self.assertTrue(any("Old rotated line" in ln for ln in lines))
                    self.assertTrue(any("Current session line" in ln for ln in lines))
                    # Old rotated log should appear before current session log
                    idx_old = next(i for i, ln in enumerate(lines) if "Old rotated line" in ln)
                    idx_new = next(i for i, ln in enumerate(lines) if "Current session line" in ln)
                    self.assertLess(idx_old, idx_new)

                    ok, _ = logger.clear_all_logs()
                    self.assertTrue(ok)
                    self.assertFalse(rotated.exists())
                    self.assertEqual(logger.read_all_logs(), [])

                    # Verify logging still works after clear_all_logs()
                    logger.info("After clear")
                    try:
                        raise RuntimeError("Simulated detail")
                    except RuntimeError as exc:
                        logger.exception("Captured failure", exc)
                    for h in logger._logger.handlers:
                        h.flush()
                    after_lines = logger.read_all_logs()
                    self.assertTrue(any("After clear" in ln for ln in after_lines))
                    self.assertTrue(any("RuntimeError: Simulated detail" in ln for ln in after_lines))
                finally:
                    logger.close()

    def test_mouse_enhance_pointer_precision_mocked(self) -> None:
        from core.mouse_settings import (
            SPI_GETMOUSE,
            SPI_SETMOUSE,
            get_mouse_params,
            restore_mouse_params,
            set_enhance_pointer_precision,
        )

        captured = []

        def fake_spi(action, _ui, ptr, _flags):
            if action == SPI_GETMOUSE:
                ptr[0], ptr[1], ptr[2] = 6, 10, 1
                return 1
            if action == SPI_SETMOUSE:
                captured.append((ptr[0], ptr[1], ptr[2]))
                return 1
            return 0

        with patch("core.mouse_settings.user32.SystemParametersInfoW", side_effect=fake_spi):
            self.assertEqual(get_mouse_params(), (6, 10, 1))
            ok_off, _ = set_enhance_pointer_precision(False)
            self.assertTrue(ok_off)
            ok_on, _ = set_enhance_pointer_precision(True)
            self.assertTrue(ok_on)
            ok_rest, _ = restore_mouse_params([6, 10, 1])
            self.assertTrue(ok_rest)
            self.assertEqual(captured, [(0, 0, 0), (6, 10, 1), (6, 10, 1)])


if __name__ == "__main__":
    unittest.main()
