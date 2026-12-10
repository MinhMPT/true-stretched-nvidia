from __future__ import annotations

import os
import stat
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.models import ValorantIniBackup, ValorantProfileInfo


def get_valorant_config_root(custom_dir: str = "") -> Path:
    if custom_dir and custom_dir.strip():
        return Path(custom_dir.strip())
    local_app = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return local_app / "VALORANT" / "Saved" / "Config"


def is_valorant_running() -> bool:
    """Check if VALORANT-Win64-Shipping.exe is currently running."""
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq VALORANT-Win64-Shipping.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return "VALORANT-Win64-Shipping.exe" in proc.stdout
    except Exception:
        return False


def _extract_region_from_profile_id(profile_id: str) -> str:
    if "-" in profile_id:
        suffix = profile_id.rsplit("-", 1)[-1].lower()
        if suffix in {"ap", "na", "eu", "kr", "br", "latam"}:
            return suffix
    return ""


def find_valorant_profiles(
    custom_dir: str = "",
    aliases: Optional[Dict[str, str]] = None,
) -> List[ValorantProfileInfo]:
    """
    Find Valorant profiles with region, last-modified timestamp (sorted newest first),
    and user-assigned account aliases.
    """
    raw = find_valorant_ini_files(custom_dir)
    alias_map = aliases or {}
    profiles: List[tuple[float, ValorantProfileInfo]] = []

    for profile_id, ini_path in raw:
        try:
            mtime = ini_path.stat().st_mtime
            ts_str = datetime.fromtimestamp(mtime).strftime("%d/%m %H:%M")
        except Exception:
            mtime = 0.0
            ts_str = ""
        info = ValorantProfileInfo(
            profile_id=profile_id,
            ini_path=str(ini_path),
            region=_extract_region_from_profile_id(profile_id),
            last_modified=ts_str,
            alias=alias_map.get(profile_id, ""),
        )
        profiles.append((mtime, info))

    profiles.sort(key=lambda item: item[0], reverse=True)
    return [info for _, info in profiles]


def find_valorant_ini_files(custom_dir: str = "") -> List[Tuple[str, Path]]:
    """
    Find all Valorant account GameUserSettings.ini files.
    Supports both WindowsClient and Windows config folder layouts.
    """
    root = get_valorant_config_root(custom_dir)
    if not root.exists():
        return []

    results: List[Tuple[str, Path]] = []
    # Direct folder passed (e.g. pointing straight to WindowsClient)
    direct_ini = root / "GameUserSettings.ini"
    if direct_ini.exists():
        results.append((root.parent.name or root.name, direct_ini))
        return results

    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.lower() in ("crashreportclient", "windows"):
            continue
        for sub in ("WindowsClient", "Windows"):
            ini_path = entry / sub / "GameUserSettings.ini"
            if ini_path.exists():
                results.append((entry.name, ini_path))
                break
    return results


def _is_readonly(path: Path) -> bool:
    try:
        mode = path.stat().st_mode
        return not bool(mode & stat.S_IWRITE)
    except Exception:
        return False


def _set_readonly(path: Path, readonly: bool) -> None:
    try:
        mode = path.stat().st_mode
        if readonly:
            os.chmod(path, mode & ~stat.S_IWRITE)
        else:
            os.chmod(path, mode | stat.S_IWRITE)
    except Exception:
        pass


def backup_valorant_inis(ini_paths: List[Path]) -> List[ValorantIniBackup]:
    backups: List[ValorantIniBackup] = []
    for p in ini_paths:
        if not p.exists():
            continue
        was_ro = _is_readonly(p)
        content = p.read_text(encoding="utf-8-sig", errors="replace")
        backups.append(
            ValorantIniBackup(
                ini_path=str(p),
                original_content=content,
                was_readonly=was_ro,
            )
        )
    return backups


def apply_valorant_stretched_settings(
    ini_paths: List[Path],
    width: int,
    height: int,
    set_readonly: bool = True,
    fullscreen_mode: int = 1,
) -> Tuple[bool, str]:
    """
    Update Valorant GameUserSettings.ini for Windowed Fullscreen (1) + Fill (bShouldLetterbox=False).
    """
    if not ini_paths:
        return False, "Không tìm thấy file GameUserSettings.ini của Valorant."

    mode_str = str(fullscreen_mode if fullscreen_mode in (0, 1, 2) else 1)
    target_keys: Dict[str, str] = {
        "bShouldLetterbox": "False",
        "bLastConfirmedShouldLetterbox": "False",
        "FullscreenMode": mode_str,
        "LastConfirmedFullscreenMode": mode_str,
        "PreferredFullscreenMode": mode_str,
        "ResolutionSizeX": str(width),
        "ResolutionSizeY": str(height),
        "LastUserConfirmedResolutionSizeX": str(width),
        "LastUserConfirmedResolutionSizeY": str(height),
        "DesiredScreenWidth": str(width),
        "DesiredScreenHeight": str(height),
        "LastUserConfirmedDesiredScreenWidth": str(width),
        "LastUserConfirmedDesiredScreenHeight": str(height),
    }
    lower_to_canonical = {k.lower(): k for k in target_keys}

    updated_count = 0
    for ini_path in ini_paths:
        if not ini_path.exists():
            continue
        _set_readonly(ini_path, False)
        raw_text = ini_path.read_text(encoding="utf-8-sig", errors="replace")
        line_ending = "\r\n" if "\r\n" in raw_text else "\n"
        lines = raw_text.splitlines()
        seen_keys = set()
        new_lines: List[str] = []

        for line in lines:
            stripped = line.strip()
            if "=" in stripped and not stripped.startswith("[") and not stripped.startswith(";"):
                raw_key = stripped.split("=", 1)[0].strip()
                canon = lower_to_canonical.get(raw_key.lower())
                if canon:
                    new_lines.append(f"{canon}={target_keys[canon]}")
                    seen_keys.add(canon)
                    continue
            new_lines.append(line)

        missing = [f"{k}={v}" for k, v in target_keys.items() if k not in seen_keys]
        if missing:
            inserted = False
            final_lines: List[str] = []
            for line in new_lines:
                final_lines.append(line)
                if not inserted and line.strip().lower() == "[/script/shootergame.shootergameusersettings]":
                    final_lines.extend(missing)
                    inserted = True
            if not inserted:
                final_lines.extend(missing)
            new_lines = final_lines

        ini_path.write_text(line_ending.join(new_lines) + line_ending, encoding="utf-8")
        if set_readonly:
            _set_readonly(ini_path, True)
        updated_count += 1

    if updated_count == 0:
        return False, "Không có file GameUserSettings.ini hợp lệ để cập nhật."
    return True, f"Đã cập nhật {updated_count} profile Valorant (Windowed Fullscreen + Fill, {width}x{height})."


def restore_valorant_inis(backups: List[ValorantIniBackup]) -> Tuple[int, str]:
    restored = 0
    for b in backups:
        p = Path(b.ini_path)
        if not p.parent.exists():
            continue
        _set_readonly(p, False)
        p.write_text(b.original_content, encoding="utf-8")
        if b.was_readonly:
            _set_readonly(p, True)
        restored += 1
    return restored, f"Đã khôi phục {restored} file GameUserSettings.ini về trạng thái ban đầu."
