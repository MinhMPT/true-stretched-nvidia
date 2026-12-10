from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from core.logger import get_app_data_dir
from core.models import BackupState


def get_backup_path() -> Path:
    return get_app_data_dir() / "backup_state.json"


def save_backup(state: BackupState) -> Path:
    """Atomically write backup state to disk."""
    path = get_backup_path()
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(state.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(tmp_path, path)
    return path


def load_backup() -> Optional[BackupState]:
    path = get_backup_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return BackupState.from_dict(data)
    except Exception:
        return None


def clear_active_flag() -> None:
    state = load_backup()
    if state is not None:
        state.is_active = False
        save_backup(state)


def has_pending_recovery() -> bool:
    state = load_backup()
    return bool(state and state.is_active)
