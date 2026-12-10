from __future__ import annotations

import logging
import os
import queue
import tempfile
import traceback
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Tuple


def get_app_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    app_dir = base / "TrueStretchedNvidia"
    try:
        app_dir.mkdir(parents=True, exist_ok=True)
        return app_dir
    except Exception:
        fallback = Path(tempfile.gettempdir()) / "TrueStretchedNvidia"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def get_logs_dir() -> Path:
    logs_dir = get_app_data_dir() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir


class AppLogger:
    """Thread-safe application logger writing to rotating file and UI queue."""

    def __init__(self) -> None:
        self.log_file = get_logs_dir() / "app.log"
        self.ui_queue: queue.Queue[Tuple[str, str, str]] = queue.Queue()

        self._logger = logging.getLogger("TrueStretchedNvidia")
        self._logger.setLevel(logging.DEBUG)
        self.close()
        self._attach_handler()

    def _attach_handler(self) -> None:
        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                self.log_file,
                maxBytes=1_500_000,
                backupCount=4,
                encoding="utf-8",
            )
            formatter = logging.Formatter(
                "%(asctime)s [%(levelname)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            handler.setFormatter(formatter)
            self._logger.addHandler(handler)
        except Exception:
            pass

    def close(self) -> None:
        """Close and detach all file handlers cleanly."""
        for h in list(self._logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
            self._logger.removeHandler(h)

    def read_all_logs(self, max_chars: int = 400_000) -> List[str]:
        """
        Read all existing log lines (oldest rotated backups first, then current app.log).
        """
        log_dir = self.log_file.parent
        if not log_dir.exists():
            return []

        files: List[Path] = []
        # Rotated backups: app.log.4 -> app.log.1
        for i in range(4, 0, -1):
            p = log_dir / f"{self.log_file.name}.{i}"
            if p.exists():
                files.append(p)
        if self.log_file.exists():
            files.append(self.log_file)

        chunks: List[str] = []
        for f in files:
            try:
                chunks.append(f.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue

        combined = "".join(chunks)
        if len(combined) > max_chars:
            combined = "... (đã rút gọn phần log quá cũ) ...\n" + combined[-max_chars:]
        return combined.splitlines()

    def clear_all_logs(self) -> Tuple[bool, str]:
        """Close active file handler, delete all log files on disk, and re-attach."""
        self.close()
        removed = 0
        errors: List[str] = []
        log_dir = self.log_file.parent
        targets = [self.log_file] + [
            log_dir / f"{self.log_file.name}.{i}" for i in range(1, 10)
        ]
        for p in targets:
            if p.exists():
                try:
                    p.unlink()
                    removed += 1
                except Exception as exc:
                    errors.append(str(exc))

        while not self.ui_queue.empty():
            try:
                self.ui_queue.get_nowait()
            except queue.Empty:
                break

        self._attach_handler()
        if errors:
            return False, f"Không thể xóa một số file log: {'; '.join(errors)}"
        return True, f"Đã xóa toàn bộ nhật ký ({removed} file log)."

    def _emit(self, level: str, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.ui_queue.put((timestamp, level, message))

    def info(self, message: str) -> None:
        self._logger.info(message)
        self._emit("INFO", message)

    def success(self, message: str) -> None:
        self._logger.info("[SUCCESS] %s", message)
        self._emit("SUCCESS", message)

    def warning(self, message: str) -> None:
        self._logger.warning(message)
        self._emit("WARNING", message)

    def error(self, message: str) -> None:
        self._logger.error(message)
        self._emit("ERROR", message)

    def exception(self, message: str, exc: BaseException | None = None) -> None:
        tb = traceback.format_exc() if exc is None else "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )
        self._logger.error("%s\n%s", message, tb.strip())
        short_exc = f"{type(exc).__name__}: {exc}" if exc is not None else "Xem chi tiết trong app.log"
        self._emit("ERROR", f"{message} | Chi tiết: {short_exc}")

    def debug(self, message: str) -> None:
        self._logger.debug(message)
