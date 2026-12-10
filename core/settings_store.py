from __future__ import annotations

import json
import os
from pathlib import Path

from core.logger import get_app_data_dir
from core.models import UserPreferences


def get_settings_path() -> Path:
    return get_app_data_dir() / "settings.json"


def save_preferences(prefs: UserPreferences) -> Path:
    """Atomically persist user preferences and custom presets to disk."""
    path = get_settings_path()
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(prefs.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(tmp_path, path)
    return path


def load_preferences() -> UserPreferences:
    path = get_settings_path()
    if not path.exists():
        return UserPreferences()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return UserPreferences.from_dict(data)
    except Exception:
        return UserPreferences()
