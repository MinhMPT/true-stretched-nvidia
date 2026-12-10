from __future__ import annotations

import subprocess
import time
from typing import Tuple


def _run_pnputil(args: list[str]) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(
            ["pnputil", *args],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode == 0, out
    except Exception as exc:
        return False, str(exc)


def _run_ps_pnp(action: str, instance_id: str) -> Tuple[bool, str]:
    safe_id = instance_id.replace("'", "''")
    cmd = f"{action}-PnpDevice -InstanceId '{safe_id}' -Confirm:$false -ErrorAction Stop"
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode == 0, out
    except Exception as exc:
        return False, str(exc)


def get_monitor_driver_status(pnp_device_id: str) -> str:
    """Return 'OK', 'Error' (disabled), or 'Unknown' for the specific PnPDeviceID."""
    if not pnp_device_id:
        return "Unknown"
    safe_id = pnp_device_id.replace("'", "''")
    cmd = (
        f"(Get-PnpDevice -InstanceId '{safe_id}' -ErrorAction SilentlyContinue).Status"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        status = proc.stdout.strip()
        return status if status else "Unknown"
    except Exception:
        return "Unknown"


def disable_monitor_driver(pnp_device_id: str) -> Tuple[bool, str]:
    """Disable only the exact target monitor's PnP driver."""
    if not pnp_device_id:
        return False, "Không xác định được PnPDeviceID của màn hình."

    ok, out = _run_pnputil(["/disable-device", pnp_device_id])
    if ok:
        time.sleep(0.6)
        return True, f"Đã tắt driver màn hình ({pnp_device_id})."

    # Fallback to PowerShell Disable-PnpDevice
    ok_ps, out_ps = _run_ps_pnp("Disable", pnp_device_id)
    if ok_ps:
        time.sleep(0.6)
        return True, f"Đã tắt driver màn hình qua PowerShell ({pnp_device_id})."

    return (
        False,
        f"Không thể tắt driver màn hình ({pnp_device_id}). "
        f"[pnputil]: {out or 'no output'} | [PowerShell]: {out_ps or 'no output'}",
    )


def enable_monitor_driver(pnp_device_id: str) -> Tuple[bool, str]:
    """Re-enable the exact target monitor's PnP driver."""
    if not pnp_device_id:
        return False, "Không có PnPDeviceID để khôi phục driver màn hình."

    ok, out = _run_pnputil(["/enable-device", pnp_device_id])
    if ok:
        time.sleep(0.6)
        return True, f"Đã bật lại driver màn hình ({pnp_device_id})."

    ok_ps, out_ps = _run_ps_pnp("Enable", pnp_device_id)
    if ok_ps:
        time.sleep(0.6)
        return True, f"Đã bật lại driver màn hình qua PowerShell ({pnp_device_id})."

    return (
        False,
        f"Không thể bật lại driver màn hình ({pnp_device_id}). "
        f"[pnputil]: {out or 'no output'} | [PowerShell]: {out_ps or 'no output'}",
    )
