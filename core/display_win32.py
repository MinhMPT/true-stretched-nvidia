from __future__ import annotations

import ctypes
import json
import subprocess
from ctypes import wintypes
from typing import Dict, List, Optional, Tuple

from core.models import DisplayMode, MonitorInfo, StretchPreset

user32 = ctypes.windll.user32

# Win32 Constants
DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x00000001
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x00000004
EDD_GET_DEVICE_INTERFACE_NAME = 0x00000001
ENUM_CURRENT_SETTINGS = -1
ENUM_REGISTRY_SETTINGS = -2
CDS_UPDATEREGISTRY = 0x00000001
CDS_TEST = 0x00000002
CDS_GLOBAL = 0x00000008
DISP_CHANGE_SUCCESSFUL = 0
DISP_CHANGE_RESTART = 1

DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
DM_DISPLAYFIXEDOUTPUT = 0x20000000
DMDFO_DEFAULT = 0
DMDFO_STRETCH = 1

# Windows CCD (SetDisplayConfig) Constants
QDC_ONLY_ACTIVE_PATHS = 0x00000002
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x00000020
SDC_APPLY = 0x00000080
SDC_SAVE_TO_DATABASE = 0x00000200
SDC_ALLOW_CHANGES = 0x00000400
DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_SCALING_STRETCHED = 3
DISPLAYCONFIG_SCALING_ASPECTRATIOPRESERVED = 4


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", wintypes.LONG),
        ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT),
        ("dmDuplex", wintypes.SHORT),
        ("dmYResolution", wintypes.SHORT),
        ("dmTTOption", wintypes.SHORT),
        ("dmCollate", wintypes.SHORT),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


class PnpMonitorRecord:
    def __init__(
        self,
        instance_id: str,
        friendly_name: str,
        enabled: bool,
        edid_w: int = 0,
        edid_h: int = 0,
        edid_max_hz: int = 0,
    ) -> None:
        self.instance_id = instance_id
        self.friendly_name = friendly_name
        self.enabled = enabled
        self.edid_w = edid_w
        self.edid_h = edid_h
        self.edid_max_hz = edid_max_hz


def _query_pnp_monitors() -> Tuple[Dict[str, PnpMonitorRecord], List[PnpMonitorRecord]]:
    """
    Query WMI/CIM for monitor friendly names, PnPDeviceIDs, driver status,
    and EDID preferred native mode (immune to DSR/overclock virtual modes).
    """
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$ids = Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorID;"
        "$src = Get-CimInstance -Namespace root\\wmi -ClassName WmiMonitorListedSupportedSourceModes;"
        "$pnp = Get-CimInstance -ClassName Win32_PnPEntity -Filter \"PNPClass='Monitor'\";"
        "$res = @();"
        "foreach ($p in $pnp) {"
        "  $inst = $p.PNPDeviceID;"
        "  $match = $ids | Where-Object { $_.InstanceName -like \"$inst*\" } | Select-Object -First 1;"
        "  $fname = $p.Name;"
        "  if ($match -and $match.UserFriendlyName) {"
        "    $decoded = ([System.Text.Encoding]::ASCII.GetString(($match.UserFriendlyName | Where-Object { $_ -ne 0 }))).Trim();"
        "    if ($decoded) { $fname = $decoded }"
        "  }"
        "  $ew = 0; $eh = 0; $ehz = 0;"
        "  $sm = $src | Where-Object { $_.InstanceName -like \"$inst*\" } | Select-Object -First 1;"
        "  if ($sm -and $sm.MonitorSourceModes) {"
        "    $prefIdx = [int]$sm.PreferredMonitorSourceModeIndex;"
        "    $modes = $sm.MonitorSourceModes;"
        "    if ($prefIdx -ge 0 -and $prefIdx -lt $modes.Count) {"
        "      $ew = [int]$modes[$prefIdx].HorizontalActivePixels;"
        "      $eh = [int]$modes[$prefIdx].VerticalActivePixels;"
        "    }"
        "    foreach ($m in $modes) {"
        "      if ([int]$m.HorizontalActivePixels -eq $ew -and [int]$m.VerticalActivePixels -eq $eh) {"
        "        $v = [double]$m.VerticalRefreshRateNumerator;"
        "        $d = [double]$m.VerticalRefreshRateDenominator;"
        "        if ($d -gt 0) { $hz = [int][Math]::Round($v / $d); if ($hz -gt $ehz) { $ehz = $hz } }"
        "      }"
        "    }"
        "  }"
        "  $res += [PSCustomObject]@{ InstanceId=$inst; FriendlyName=$fname; Status=$p.Status; EdidW=$ew; EdidH=$eh; EdidHz=$ehz }"
        "}"
        "$res | ConvertTo-Json -Compress"
    )
    by_key: Dict[str, PnpMonitorRecord] = {}
    records: List[PnpMonitorRecord] = []
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=7,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        raw = proc.stdout.strip()
        if not raw:
            return by_key, records
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        for item in data:
            inst = str(item.get("InstanceId", "")).strip()
            if not inst:
                continue
            fname = str(item.get("FriendlyName", "")).strip() or "Generic PnP Monitor"
            status = str(item.get("Status", "OK")).strip().upper()
            rec = PnpMonitorRecord(
                instance_id=inst,
                friendly_name=fname,
                enabled=(status == "OK"),
                edid_w=int(item.get("EdidW") or 0),
                edid_h=int(item.get("EdidH") or 0),
                edid_max_hz=int(item.get("EdidHz") or 0),
            )
            records.append(rec)
            by_key[inst.upper()] = rec
            parts = inst.split("\\")
            if len(parts) >= 2:
                # Only use hw_key as fallback if not already colliding
                hw_key = parts[1].upper()
                if hw_key not in by_key:
                    by_key[hw_key] = rec
    except Exception:
        pass
    return by_key, records


def _extract_pnp_candidates(raw_device_id: str) -> Tuple[str, str]:
    """Extract (full_instance_id, hardware_code) from Win32 DeviceID."""
    if not raw_device_id:
        return "", ""
    if "#" in raw_device_id:
        segs = raw_device_id.split("#")
        if len(segs) >= 3:
            prefix = segs[0].replace("\\\\?\\", "").replace("\\??\\", "")
            return f"{prefix}\\{segs[1]}\\{segs[2]}", segs[1].upper()
    if "\\" in raw_device_id:
        segs = raw_device_id.split("\\")
        if len(segs) >= 3:
            return f"{segs[0]}\\{segs[1]}\\{segs[2]}", segs[1].upper()
        if len(segs) >= 2:
            return raw_device_id, segs[1].upper()
    return raw_device_id, ""


def _enum_modes(device_name: str) -> List[DisplayMode]:
    modes: List[DisplayMode] = []
    seen = set()
    idx = 0
    while True:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        if not user32.EnumDisplaySettingsExW(device_name, idx, ctypes.byref(dm), 0):
            break
        idx += 1
        if dm.dmBitsPerPel >= 32 and dm.dmPelsWidth > 0 and dm.dmPelsHeight > 0:
            key = (dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency)
            if key not in seen:
                seen.add(key)
                modes.append(
                    DisplayMode(
                        width=dm.dmPelsWidth,
                        height=dm.dmPelsHeight,
                        refresh_hz=dm.dmDisplayFrequency,
                        bits_per_pixel=dm.dmBitsPerPel,
                    )
                )
    return modes


def get_current_mode(device_name: str) -> Optional[DisplayMode]:
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    if user32.EnumDisplaySettingsExW(device_name, ENUM_CURRENT_SETTINGS, ctypes.byref(dm), 0):
        return DisplayMode(
            width=dm.dmPelsWidth,
            height=dm.dmPelsHeight,
            refresh_hz=dm.dmDisplayFrequency,
            bits_per_pixel=dm.dmBitsPerPel,
        )
    return None


def _determine_native_and_safe_hz(
    modes: List[DisplayMode],
    current: Optional[DisplayMode],
    pnp_rec: Optional[PnpMonitorRecord],
) -> Tuple[int, int, int]:
    """
    Determine true physical native width/height and maximum safe (non-OC) Hz.
    Combines EDID base info with Windows-validated display modes so high-refresh
    DisplayID/CEA-861 modes (240Hz/360Hz/480Hz) are never under-reported.
    """
    if pnp_rec and pnp_rec.edid_w > 0 and pnp_rec.edid_h > 0:
        native_w, native_h = pnp_rec.edid_w, pnp_rec.edid_h
        hz_at_native = [
            m.refresh_hz for m in modes if m.width == native_w and m.height == native_h
        ]
        win_max_hz = max(hz_at_native) if hz_at_native else 0
        best_hz = max(pnp_rec.edid_max_hz, win_max_hz)
        if best_hz > 0:
            return native_w, native_h, best_hz

    if modes:
        max_hz_overall = max(m.refresh_hz for m in modes)
        high_hz_modes = [m for m in modes if m.refresh_hz == max_hz_overall]
        native_mode = max(high_hz_modes, key=lambda m: (m.width * m.height, m.refresh_hz))
        native_w, native_h = native_mode.width, native_mode.height
        native_hz_list = [
            m.refresh_hz for m in modes if m.width == native_w and m.height == native_h
        ]
        max_safe_hz = max(native_hz_list) if native_hz_list else (current.refresh_hz if current else 60)
        return native_w, native_h, max_safe_hz

    native_w = current.width if current else 1920
    native_h = current.height if current else 1080
    max_safe_hz = current.refresh_hz if current else 60
    return native_w, native_h, max_safe_hz


def get_supported_refresh_rates(monitor: MonitorInfo) -> List[int]:
    """Return sorted unique safe refresh rates (<= max_safe_hz) reported by Windows."""
    rates = {
        m.refresh_hz
        for m in monitor.available_modes
        if m.refresh_hz > 0 and m.refresh_hz <= monitor.max_safe_hz
    }
    if monitor.max_safe_hz > 0:
        rates.add(monitor.max_safe_hz)
    return sorted(rates)


def enumerate_monitors() -> List[MonitorInfo]:
    """Enumerate all active Windows monitors with EDID-safe max Hz and PnP IDs."""
    pnp_map, pnp_records = _query_pnp_monitors()
    monitors: List[MonitorInfo] = []

    adapter_idx = 0
    while True:
        adapter = DISPLAY_DEVICEW()
        adapter.cb = ctypes.sizeof(DISPLAY_DEVICEW)
        if not user32.EnumDisplayDevicesW(None, adapter_idx, ctypes.byref(adapter), 0):
            break
        adapter_idx += 1

        if not (adapter.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP):
            continue

        device_name = adapter.DeviceName
        adapter_name = adapter.DeviceString
        is_primary = bool(adapter.StateFlags & DISPLAY_DEVICE_PRIMARY_DEVICE)
        is_nvidia = "NVIDIA" in adapter_name.upper()

        friendly_name = "Generic PnP Monitor"
        pnp_id = ""
        matched_rec: Optional[PnpMonitorRecord] = None

        # Try flag=1 (interface name) first, then flag=0 (PnP path)
        for flag in (EDD_GET_DEVICE_INTERFACE_NAME, 0):
            mon_dev = DISPLAY_DEVICEW()
            mon_dev.cb = ctypes.sizeof(DISPLAY_DEVICEW)
            if user32.EnumDisplayDevicesW(device_name, 0, ctypes.byref(mon_dev), flag):
                cand_inst, hw_key = _extract_pnp_candidates(mon_dev.DeviceID or "")
                if cand_inst and cand_inst.upper() in pnp_map:
                    matched_rec = pnp_map[cand_inst.upper()]
                elif hw_key and hw_key in pnp_map:
                    matched_rec = pnp_map[hw_key]
                elif cand_inst and not pnp_id:
                    pnp_id = cand_inst

                if matched_rec:
                    friendly_name = matched_rec.friendly_name
                    pnp_id = matched_rec.instance_id
                    break
                if mon_dev.DeviceString and friendly_name == "Generic PnP Monitor":
                    friendly_name = mon_dev.DeviceString

        # Fallback: if monitor driver is already disabled, EnumDisplayDevicesW may return nothing;
        # match single disabled monitor record from WMI if unambiguous.
        if not pnp_id and len(pnp_records) == 1:
            matched_rec = pnp_records[0]
            pnp_id = matched_rec.instance_id
            friendly_name = matched_rec.friendly_name

        modes = _enum_modes(device_name)
        current = get_current_mode(device_name)
        if not current and not modes:
            continue

        native_w, native_h, max_safe_hz = _determine_native_and_safe_hz(modes, current, matched_rec)
        driver_enabled = matched_rec.enabled if matched_rec else True

        monitors.append(
            MonitorInfo(
                device_name=device_name,
                friendly_name=friendly_name,
                pnp_device_id=pnp_id,
                adapter_name=adapter_name,
                is_nvidia_gpu=is_nvidia,
                is_primary=is_primary,
                native_width=native_w,
                native_height=native_h,
                current_width=current.width if current else native_w,
                current_height=current.height if current else native_h,
                current_hz=current.refresh_hz if current else max_safe_hz,
                max_safe_hz=max_safe_hz,
                available_modes=modes,
                driver_enabled=driver_enabled,
            )
        )

    monitors.sort(key=lambda m: (not m.is_primary, m.device_name))
    return monitors


def generate_stretched_presets(
    native_w: int,
    native_h: int,
    custom_presets: Optional[List[Dict]] = None,
    nvidia_modes: Optional[List[DisplayMode]] = None,
) -> List[StretchPreset]:
    """
    Calculate mathematically sound True Stretched presets based on native height,
    plus NVIDIA-saved custom resolutions and user-saved custom presets.
    Rounding width to a multiple of 8 ensures clean GPU timing compatibility.
    """
    presets: List[StretchPreset] = []
    seen = set()

    def _round8(val: float) -> int:
        return max(640, int(round(val / 8.0) * 8))

    # NVIDIA-saved custom resolutions first
    for nm in nvidia_modes or []:
        if nm.width >= 640 and nm.height >= 480 and (nm.width, nm.height) not in seen:
            if nm.width < native_w or nm.height < native_h:
                presets.append(
                    StretchPreset(
                        name=f"NVIDIA {nm.width}x{nm.height}",
                        width=nm.width,
                        height=nm.height,
                        aspect_label=f"{nm.width}:{nm.height}",
                        note=f"Profile từ NVIDIA ({nm.refresh_hz}Hz)",
                        is_nvidia_saved=True,
                    )
                )
                seen.add((nm.width, nm.height))

    # User custom presets next
    for item in custom_presets or []:
        try:
            cw = int(item["width"])
            ch = int(item["height"])
            if cw >= 640 and ch >= 480 and (cw, ch) not in seen:
                presets.append(
                    StretchPreset(
                        name=str(item.get("name", "Custom")),
                        width=cw,
                        height=ch,
                        aspect_label=f"{cw}:{ch}",
                        note="Preset do người dùng lưu",
                        is_custom=True,
                    )
                )
                seen.add((cw, ch))
        except Exception:
            continue

    # 1. Native-height 4:3 (sharpest vertical clarity, most popular True Stretched)
    w_43 = _round8(native_h * 4 / 3)
    if w_43 < native_w and (w_43, native_h) not in seen:
        presets.append(StretchPreset("4:3 Native Height", w_43, native_h, "4:3", "Sắc nét nhất theo chiều dọc"))
        seen.add((w_43, native_h))

    # 2. Native-height 5:4 (wider player models)
    w_54 = _round8(native_h * 5 / 4)
    if w_54 < native_w and (w_54, native_h) not in seen:
        presets.append(StretchPreset("5:4 Native Height", w_54, native_h, "5:4", "Giãn rộng hơn 4:3"))
        seen.add((w_54, native_h))

    # 3. 16:11 / 1568x1080-equivalent (subtle competitive stretch)
    w_1611 = _round8(native_h * 1.45185)
    if w_1611 < native_w and (w_1611, native_h) not in seen:
        presets.append(StretchPreset("16:11 Competitive", w_1611, native_h, "~16:11", "Giãn nhẹ, giữ FOV rộng"))
        seen.add((w_1611, native_h))

    # 4. Native-height 16:10 (only if monitor is 16:9 or wider)
    w_1610 = _round8(native_h * 16 / 10)
    if w_1610 < native_w and (w_1610, native_h) not in seen:
        presets.append(StretchPreset("16:10 Native Height", w_1610, native_h, "16:10", "Cân bằng giữa FOV và độ giãn"))
        seen.add((w_1610, native_h))

    # 5. Classic competitive presets (only if strictly smaller than native)
    classics = [
        ("Classic 4:3", 1280, 960, "4:3", "Phổ biến, tăng FPS"),
        ("Classic 5:4", 1280, 1024, "5:4", "Giãn mạnh"),
        ("Low 4:3", 1024, 768, "4:3", "Tối đa FPS"),
    ]
    for name, cw, ch, asp, note in classics:
        if cw < native_w and ch <= native_h and (cw, ch) not in seen:
            presets.append(StretchPreset(name, cw, ch, asp, note))
            seen.add((cw, ch))

    return presets


def has_display_mode(device_name: str, width: int, height: int, refresh_hz: int) -> bool:
    for mode in _enum_modes(device_name):
        if mode.width == width and mode.height == height and mode.refresh_hz == refresh_hz:
            return True
    return False


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", wintypes.UINT), ("Denominator", wintypes.UINT)]


class _PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", _LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("statusFlags", wintypes.UINT),
    ]


class _PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", _LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("rotation", wintypes.UINT),
        ("scaling", wintypes.UINT),
        ("refreshRate", _RATIONAL),
        ("scanLineOrdering", wintypes.UINT),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", wintypes.UINT),
    ]


class _PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", _PATH_SOURCE_INFO),
        ("targetInfo", _PATH_TARGET_INFO),
        ("flags", wintypes.UINT),
    ]


class _MODE_INFO(ctypes.Structure):
    _fields_ = [
        ("infoType", wintypes.UINT),
        ("id", wintypes.UINT),
        ("adapterId", _LUID),
        ("data", ctypes.c_ubyte * 48),
    ]


class _DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("size", wintypes.UINT),
        ("adapterId", _LUID),
        ("id", wintypes.UINT),
    ]


class _SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", _DEVICE_INFO_HEADER),
        ("viewGdiDeviceName", wintypes.WCHAR * 32),
    ]


def _get_source_gdi_name(adapter_id: _LUID, source_id: int) -> str:
    info = _SOURCE_DEVICE_NAME()
    info.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
    info.header.size = ctypes.sizeof(_SOURCE_DEVICE_NAME)
    info.header.adapterId = adapter_id
    info.header.id = source_id
    if user32.DisplayConfigGetDeviceInfo(ctypes.byref(info)) == 0:
        return info.viewGdiDeviceName
    return ""


def get_display_scaling(device_name: str) -> int:
    """Query current Windows CCD scaling mode for device_name (3=Stretched, 4=Aspect)."""
    try:
        num_paths = wintypes.UINT()
        num_modes = wintypes.UINT()
        if user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(num_paths), ctypes.byref(num_modes)) != 0:
            return 0
        paths = (_PATH_INFO * num_paths.value)()
        modes = (_MODE_INFO * num_modes.value)()
        if user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(num_paths), paths, ctypes.byref(num_modes), modes, None) != 0:
            return 0
        for i in range(num_paths.value):
            gdi_name = _get_source_gdi_name(paths[i].sourceInfo.adapterId, paths[i].sourceInfo.id)
            if not device_name or gdi_name.upper() == device_name.upper() or num_paths.value == 1:
                return int(paths[i].targetInfo.scaling)
    except Exception:
        pass
    return 0


def set_display_scaling(device_name: str, scaling_mode: int = DISPLAYCONFIG_SCALING_STRETCHED) -> Tuple[bool, str]:
    """
    Set Windows CCD scaling mode for target display (3=Full-screen Stretched, 4=Aspect Ratio).
    """
    if scaling_mode <= 0:
        return True, "Giữ nguyên chế độ scaling."
    try:
        num_paths = wintypes.UINT()
        num_modes = wintypes.UINT()
        if user32.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(num_paths), ctypes.byref(num_modes)) != 0:
            return False, "Không đọc được kích thước DisplayConfig."
        paths = (_PATH_INFO * num_paths.value)()
        modes = (_MODE_INFO * num_modes.value)()
        if user32.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(num_paths), paths, ctypes.byref(num_modes), modes, None) != 0:
            return False, "QueryDisplayConfig thất bại."

        updated = False
        for i in range(num_paths.value):
            gdi_name = _get_source_gdi_name(paths[i].sourceInfo.adapterId, paths[i].sourceInfo.id)
            if not device_name or gdi_name.upper() == device_name.upper() or num_paths.value == 1:
                paths[i].targetInfo.scaling = int(scaling_mode)
                updated = True

        if not updated:
            return False, f"Không tìm thấy đường dẫn DisplayConfig cho {device_name}."

        flags = SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | SDC_SAVE_TO_DATABASE
        rc = user32.SetDisplayConfig(num_paths.value, paths, num_modes.value, modes, flags)
        if rc == 0:
            label = "Full-screen Stretched (không viền đen)" if scaling_mode == DISPLAYCONFIG_SCALING_STRETCHED else f"mode {scaling_mode}"
            return True, f"Đã ép Windows/GPU Scaling sang {label}."
        return False, f"SetDisplayConfig trả về mã lỗi {rc}."
    except Exception as exc:
        return False, f"Lỗi SetDisplayConfig ({type(exc).__name__}): {exc}"


_DISP_CHANGE_REASONS = {
    1: "DISP_CHANGE_RESTART (Windows yêu cầu khởi động lại)",
    -1: "DISP_CHANGE_FAILED (Driver từ chối thay đổi chế độ hiển thị)",
    -2: "DISP_CHANGE_BADMODE (Chế độ WxH@Hz chưa được tạo hoặc không được hỗ trợ)",
    -3: "DISP_CHANGE_NOTUPDATED (Không thể ghi cấu hình vào Registry)",
    -4: "DISP_CHANGE_BADFLAGS (Cờ Win32 không hợp lệ)",
    -5: "DISP_CHANGE_BADPARAM (Tham số DEVMODEW không hợp lệ)",
    -6: "DISP_CHANGE_BADDUALVIEW (Xung đột cấu hình đa màn hình DualView)",
}


def change_display_resolution(
    device_name: str,
    width: int,
    height: int,
    refresh_hz: int,
    test_only: bool = False,
    stretch_fullscreen: bool = False,
) -> Tuple[bool, str]:
    """Apply (or test) a display resolution and refresh rate on the target display."""
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    if not user32.EnumDisplaySettingsExW(device_name, ENUM_CURRENT_SETTINGS, ctypes.byref(dm), 0):
        return False, f"EnumDisplaySettingsExW thất bại: không đọc được cấu hình hiện tại của {device_name}."

    dm.dmPelsWidth = int(width)
    dm.dmPelsHeight = int(height)
    dm.dmDisplayFrequency = int(refresh_hz)
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    if stretch_fullscreen:
        dm.dmDisplayFixedOutput = DMDFO_STRETCH
        dm.dmFields |= DM_DISPLAYFIXEDOUTPUT

    flags = CDS_TEST if test_only else (CDS_UPDATEREGISTRY | CDS_GLOBAL)
    rc = user32.ChangeDisplaySettingsExW(device_name, ctypes.byref(dm), None, flags, None)

    if rc == DISP_CHANGE_SUCCESSFUL:
        return True, f"Đã {'kiểm tra' if test_only else 'áp dụng'} {width}x{height} @ {refresh_hz}Hz."
    reason = _DISP_CHANGE_REASONS.get(rc, f"Mã lỗi Win32 không xác định ({rc})")
    return (
        False,
        f"ChangeDisplaySettingsExW thất bại trên {device_name} ({width}x{height}@{refresh_hz}Hz, "
        f"stretch={stretch_fullscreen}): {reason}.",
    )
