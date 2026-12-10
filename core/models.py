from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Dict, List


@dataclass
class DisplayMode:
    width: int
    height: int
    refresh_hz: int
    bits_per_pixel: int = 32

    @property
    def label(self) -> str:
        return f"{self.width}x{self.height} @ {self.refresh_hz}Hz"


@dataclass
class MonitorInfo:
    device_name: str          # e.g. \\.\DISPLAY1
    friendly_name: str        # e.g. AOC 24G2W1G4
    pnp_device_id: str        # e.g. DISPLAY\AOC2402\...
    adapter_name: str         # e.g. NVIDIA GeForce RTX 3060
    is_nvidia_gpu: bool
    is_primary: bool
    native_width: int
    native_height: int
    current_width: int
    current_height: int
    current_hz: int
    max_safe_hz: int
    available_modes: List[DisplayMode] = field(default_factory=list)
    driver_enabled: bool = True

    @property
    def display_label(self) -> str:
        primary_tag = " [Chính]" if self.is_primary else ""
        gpu_tag = "NVIDIA" if self.is_nvidia_gpu else "iGPU/Khác"
        drv_tag = "" if self.driver_enabled else " [Driver Đang Tắt]"
        return (
            f"{self.friendly_name}{primary_tag} — "
            f"{self.native_width}x{self.native_height} ({self.max_safe_hz}Hz max, {gpu_tag}){drv_tag}"
        )


@dataclass
class StretchPreset:
    name: str
    width: int
    height: int
    aspect_label: str
    note: str = ""
    is_custom: bool = False
    is_nvidia_saved: bool = False

    @property
    def label(self) -> str:
        if self.is_nvidia_saved:
            return f"{self.width}x{self.height} ({self.aspect_label}) [NVIDIA]"
        tag = " [Tùy chỉnh]" if self.is_custom else ""
        return f"{self.width}x{self.height} ({self.aspect_label}){tag}"


@dataclass
class StepSettings:
    create_nvidia_profile: bool = True
    enforce_safe_max_hz: bool = True
    set_nvidia_fullscreen_scaling: bool = True
    scaling_performer: str = "gpu"  # "gpu" or "display"
    disable_monitor_driver: bool = True
    configure_valorant_ini: bool = True
    valorant_fullscreen_mode: int = 1  # 1=Windowed Fullscreen, 0=Fullscreen, 2=Windowed
    set_windows_resolution: bool = True
    configure_mouse_precision: bool = True
    enhance_pointer_precision: bool = False  # False = OFF (recommended for FPS)
    set_ini_readonly: bool = True
    require_confirm_timeout: bool = True
    confirm_timeout_seconds: int = 15
    auto_watch_valorant: bool = False
    test_mode_before_apply: bool = True
    custom_valorant_config_dir: str = ""
    selected_valorant_profiles: List[str] = field(default_factory=list)


@dataclass
class ValorantProfileInfo:
    profile_id: str
    ini_path: str
    region: str = ""
    last_modified: str = ""
    alias: str = ""

    @property
    def display_label(self) -> str:
        short_id = f"{self.profile_id[:10]}..." if len(self.profile_id) > 10 else self.profile_id
        reg = f" [{self.region.upper()}]" if self.region else ""
        ts = f" | {self.last_modified}" if self.last_modified else ""
        if self.alias:
            return f"{self.alias} ({short_id}{reg}{ts})"
        return f"{short_id}{reg}{ts}"


@dataclass
class UserPreferences:
    selected_device_name: str = ""
    target_width: int = 1440
    target_height: int = 1080
    target_hz: int = 0  # 0 means use monitor max_safe_hz
    auto_max_safe_hz: bool = True
    custom_presets: List[Dict] = field(default_factory=list)
    valorant_profile_aliases: Dict[str, str] = field(default_factory=dict)
    steps: StepSettings = field(default_factory=StepSettings)

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> "UserPreferences":
        raw_steps = data.get("steps", {})
        steps = StepSettings(
            create_nvidia_profile=bool(raw_steps.get("create_nvidia_profile", True)),
            enforce_safe_max_hz=bool(raw_steps.get("enforce_safe_max_hz", True)),
            set_nvidia_fullscreen_scaling=bool(raw_steps.get("set_nvidia_fullscreen_scaling", True)),
            scaling_performer=str(raw_steps.get("scaling_performer", "gpu")).lower()
            if str(raw_steps.get("scaling_performer", "gpu")).lower() in ("gpu", "display")
            else "gpu",
            disable_monitor_driver=bool(raw_steps.get("disable_monitor_driver", True)),
            configure_valorant_ini=bool(raw_steps.get("configure_valorant_ini", True)),
            valorant_fullscreen_mode=int(raw_steps.get("valorant_fullscreen_mode", 1))
            if int(raw_steps.get("valorant_fullscreen_mode", 1)) in (0, 1, 2)
            else 1,
            set_windows_resolution=bool(raw_steps.get("set_windows_resolution", True)),
            configure_mouse_precision=bool(raw_steps.get("configure_mouse_precision", True)),
            enhance_pointer_precision=bool(raw_steps.get("enhance_pointer_precision", False)),
            set_ini_readonly=bool(raw_steps.get("set_ini_readonly", True)),
            require_confirm_timeout=bool(raw_steps.get("require_confirm_timeout", True)),
            confirm_timeout_seconds=max(5, min(60, int(raw_steps.get("confirm_timeout_seconds", 15)))),
            auto_watch_valorant=bool(raw_steps.get("auto_watch_valorant", False)),
            test_mode_before_apply=bool(raw_steps.get("test_mode_before_apply", True)),
            custom_valorant_config_dir=str(raw_steps.get("custom_valorant_config_dir", "")),
            selected_valorant_profiles=list(raw_steps.get("selected_valorant_profiles", [])),
        )
        raw_aliases = data.get("valorant_profile_aliases", {})
        aliases = {str(k): str(v) for k, v in raw_aliases.items()} if isinstance(raw_aliases, dict) else {}
        return cls(
            selected_device_name=str(data.get("selected_device_name", "")),
            target_width=max(640, int(data.get("target_width", 1440))),
            target_height=max(480, int(data.get("target_height", 1080))),
            target_hz=max(0, int(data.get("target_hz", 0))),
            auto_max_safe_hz=bool(data.get("auto_max_safe_hz", True)),
            custom_presets=list(data.get("custom_presets", [])),
            valorant_profile_aliases=aliases,
            steps=steps,
        )


@dataclass
class ValorantIniBackup:
    ini_path: str
    original_content: str
    was_readonly: bool


@dataclass
class BackupState:
    is_active: bool = False
    created_at: str = ""
    device_name: str = ""
    pnp_device_id: str = ""
    original_width: int = 0
    original_height: int = 0
    original_hz: int = 0
    original_scaling: int = 0
    original_mouse_params: List[int] = field(default_factory=list)
    driver_was_enabled: bool = True
    target_width: int = 0
    target_height: int = 0
    target_hz: int = 0
    valorant_backups: List[ValorantIniBackup] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> "BackupState":
        ini_backups = [
            ValorantIniBackup(**item) for item in data.get("valorant_backups", [])
        ]
        return cls(
            is_active=bool(data.get("is_active", False)),
            created_at=str(data.get("created_at", "")),
            device_name=str(data.get("device_name", "")),
            pnp_device_id=str(data.get("pnp_device_id", "")),
            original_width=int(data.get("original_width", 0)),
            original_height=int(data.get("original_height", 0)),
            original_hz=int(data.get("original_hz", 0)),
            original_scaling=int(data.get("original_scaling", 0)),
            original_mouse_params=[int(x) for x in data.get("original_mouse_params", [])],
            driver_was_enabled=bool(data.get("driver_was_enabled", True)),
            target_width=int(data.get("target_width", 0)),
            target_height=int(data.get("target_height", 0)),
            target_hz=int(data.get("target_hz", 0)),
            valorant_backups=ini_backups,
        )
