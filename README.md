# True Stretched NVIDIA

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20(64--bit)-0078D6?style=flat-square)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![GPU](https://img.shields.io/badge/GPU-NVIDIA%20(NVAPI)-76B900?style=flat-square&logo=nvidia&logoColor=white)](https://www.nvidia.com/)
[![Build](https://img.shields.io/badge/Build-PyInstaller%20EXE-4B5563?style=flat-square)](https://pyinstaller.org/)

**True Stretched NVIDIA** is a lightweight, zero-dependency Windows desktop utility built with Python that automates the entire configuration pipeline required to achieve a genuine **True Stretched** resolution in **Valorant** on **NVIDIA GPUs** — including automatic state backup, non-overclocked refresh-rate detection, multi-monitor PnP driver control, Valorant config patching, and one-click or hotkey restoration.

---

> [!IMPORTANT]
> **Read Before Using:**
> 1. **Known Issue — Custom Resolution Creation:** On some NVIDIA driver and panel combinations (especially laptop eDP or high-refresh displays), creating a new custom resolution directly via the app's NVAPI step (`NvAPI_DISP_SaveCustomDisplay`) may fail with `NVAPI_ERROR (-1)`. **Recommended workaround:** Create your custom resolution **manually once in NVIDIA Control Panel** (*Change resolution -> Customize... -> Create Custom Resolution*), then use **Sync from NVIDIA** inside the app (or uncheck Steps 1–2).
> 2. **Administrator Privileges Required:** Toggling the PnP Monitor driver requires elevation. Launching `run.py`, `Start-TrueStretched.bat`, or `builds/TrueStretchedNVIDIA.exe` automatically prompts for Windows UAC elevation.
> 3. **Laptops & MUX Switch:**
>    * Switch your laptop to **dGPU Only (`NVIDIA GPU only`)** in BIOS or NVIDIA Control Panel (*Manage Display Mode*) before activating. Standard Optimus (iGPU-routed) panels do not expose NVIDIA Custom Resolutions.
>    * Disabling the PnP Monitor driver temporarily hides the Windows brightness slider; it returns as soon as you restore your native display state.
>    * Some OEM laptop eDP panels lock custom timings in firmware/driver. If NVAPI cannot inject a custom resolution, create it manually in NVIDIA Control Panel or CRU and uncheck Steps 1–2 in the app.
> 4. **Close Valorant First:** Exit Valorant before activating so the game client does not overwrite `GameUserSettings.ini` upon closing.
> 5. **NVIDIA Scaling Setting:** Ensure *Adjust desktop size and position* in NVIDIA Control Panel is set to **Full-screen** with *Perform scaling on:* **GPU**.
> 6. **Riot Vanguard Compatibility:** This tool uses standard Windows APIs (`ChangeDisplaySettingsExW`, `pnputil` / `Disable-PnpDevice`), official `nvapi64.dll` calls, and local `.ini` user configuration edits. It never injects into or modifies game binaries or memory.

> [!WARNING]
> **Emergency Restore Hotkey:** Press **`Ctrl + Shift + F12`** (or `Ctrl + Alt + F12` if already bound by another application) at any time to immediately restore your original display resolution, refresh rate, PnP monitor driver, and Valorant configuration.

---

## Disclaimer

This software modifies Windows display settings, temporarily disables/enables PnP monitor drivers, and edits local Valorant user configuration files (`GameUserSettings.ini`). Although multiple safety mechanisms are built in (atomic JSON snapshots, `CDS_TEST` pre-validation, EDID refresh-rate clamping, and a configurable auto-rollback confirmation timer), **this software is provided "as is", without warranty of any kind**.

You assume full responsibility for any system changes made while using this application. This project is an independent open-source utility and is **not affiliated with, endorsed by, or associated with Riot Games or NVIDIA Corporation**.

---

## Key Features

* **Atomic Backup & Crash Recovery (Step 0):** Saves a persistent snapshot of your native resolution, refresh rate, PnP monitor state, and `GameUserSettings.ini` files to `%LOCALAPPDATA%\TrueStretchedNvidia\backup_state.json`. If power is lost or the app closes unexpectedly while active, the next launch prompts for one-click recovery.
* **Dynamic Aspect Presets & Safe Max Hz (Step 1):**
  * Automatically computes `4:3`, `5:4`, `~16:11`, `16:10`, and classic competitive presets aligned to multiples of 8 for clean GPU timing (supports `1080p`, `1440p`, `4K`, and `16:10` laptop displays).
  * Combines WMI EDID data with `EnumDisplaySettingsExW` to detect the highest **non-overclocked** refresh rate (including `144Hz`, `240Hz`, and `360Hz+` DisplayID panels) and blocks overclocking.
  * Supports syncing custom resolutions already created in NVIDIA Control Panel via `NvAPI_DISP_EnumCustomDisplay` (**Sync from NVIDIA**), and attempts programmatic creation via `nvapi64.dll` *(note: manual creation in NVIDIA Control Panel is recommended if your driver rejects NVAPI `SaveCustomDisplay`)*.
* **Full-Screen Scaling & Performer Switch (Step 2):** Forces Windows CCD `DISPLAYCONFIG_SCALING_STRETCHED` and `DMDFO_STRETCH` (eliminating side black bars) and lets you switch **Perform scaling on** between **GPU** and **Display** directly from the UI (with a one-click apply button).
* **Multi-Account Valorant Management (Step 3):** Scans `%LOCALAPPDATA%\VALORANT\Saved\Config\`, sorts profiles by most recently played, displays region and last modified timestamp, supports custom account aliases, and optionally locks `GameUserSettings.ini` as `Read-only`.
* **Refresh-Rate Stabilization (Step 4):** Applies Windows display resolution and re-verifies the active refresh rate right after disabling the monitor driver, automatically re-applying your target Hz if Windows falls back to `60Hz`.
* **Exact Multi-Monitor Targeting (Step 5):** Maps the selected display to its exact `PnPDeviceID` so secondary monitors remain untouched.
* **Mouse Precision Toggle (Step 6):** Enables or disables Windows **Enhance pointer precision** (`SystemParametersInfoW` `SPI_SETMOUSE`) directly or during activation, with automatic backup and restore.
* **Configurable Auto-Rollback Timer:** Prompts for visual confirmation (default `15s`, configurable `5–60s`) and automatically reverts all changes if unconfirmed.
* **Auto-Watch Mode:** Optionally monitors `VALORANT-Win64-Shipping.exe` to activate True Stretched when Valorant launches and restore automatically when the game exits.
* **Persistent Execution Log & Detailed Diagnostics:** Reloads historical logs from previous sessions on startup, logs exact Win32/NVAPI/pnputil error codes and stack traces on failure, and supports one-click disk log clearing.

---

## Tech Stack

| Layer | Technology / API | Purpose |
| :--- | :--- | :--- |
| **Language** | Python 3.10+ (Standard Library only) | Core application logic with zero external runtime dependencies |
| **Desktop UI** | `tkinter` / `ttk` + `Canvas` | Custom-styled tactical UI and live viewport aspect-ratio preview |
| **Display & Hotkeys** | Win32 API via `ctypes` (`user32`, `shell32`) | Display enumeration, `ChangeDisplaySettingsExW`, DPI awareness, UAC elevation, `RegisterHotKey` |
| **GPU Integration** | NVIDIA NVAPI (`nvapi64.dll` via `ctypes`) | `NvAPI_DISP_TryCustomDisplay` & `NvAPI_DISP_SaveCustomDisplay` with CVT-RB timings |
| **Driver & Hardware Info** | Windows `pnputil`, PowerShell PnP & WMI/CIM | Safe PnP monitor enable/disable and EDID/DisplayID (`WmiMonitorListedSupportedSourceModes`) inspection |
| **Persistence & Logging** | JSON (`os.replace` atomic writes), `RotatingFileHandler` | Crash-safe state backups, user preferences, and rotating session logs |
| **Packaging & Testing** | `PyInstaller`, `unittest` (`unittest.mock`) | Standalone UAC-elevated `.exe` builds and mocked unit/integration test suite |

---

## Installation & Usage

### Option 1: Pre-built Executable
1. Download or locate `builds/TrueStretchedNVIDIA.exe`.
2. Double-click `TrueStretchedNVIDIA.exe` and accept the Windows UAC prompt.

### Option 2: Run from Source
Requires **Python 3.10+** on **Windows 10/11 (64-bit)**. No third-party packages are required.

```powershell
git clone https://github.com/<your-username>/true-stretched-nvidia.git
cd true-stretched-nvidia
python run.py
```

Alternatively, double-click **`Start-TrueStretched.bat`** in the repository root.

To launch without requesting UAC elevation (read-only / inspection mode):

```powershell
python run.py --no-elevate
```

---

## Building from Source

To compile a standalone Windows executable into the `builds/` directory using [PyInstaller](https://pyinstaller.org/):

```powershell
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --uac-admin --name TrueStretchedNVIDIA --distpath builds --workpath build/pyinstaller --specpath build run.py
```

The compiled executable will be created at:

```text
builds/TrueStretchedNVIDIA.exe
```

---

## Project Structure

```text
true-stretched-nvidia/
├── run.py                      # Primary entry point (auto-requests UAC Admin)
├── main.py                     # Secondary entry point delegating to run.py
├── Start-TrueStretched.bat     # Double-click Windows launcher
├── core/
│   ├── admin.py                # UAC elevation (script & frozen exe) and DPI awareness
│   ├── backup.py               # Atomic JSON backup & crash recovery state
│   ├── display_win32.py        # Win32 display enum, EDID/DisplayID Hz scan, presets
│   ├── hotkey.py               # Global Win32 RegisterHotKey panic listener
│   ├── logger.py               # RotatingFileHandler, history loader & disk log clear
│   ├── models.py               # Dataclasses for monitors, presets, settings & backup
│   ├── monitor_driver.py       # PnP monitor enable/disable via pnputil & PowerShell
│   ├── nvidia_api.py           # nvapi64.dll wrapper (CVT-RB custom resolution)
│   ├── orchestrator.py         # Safe activation/rollback pipeline & ValorantWatcher
│   ├── settings_store.py       # Persistent user preferences & custom presets
│   └── valorant_config.py      # Valorant profile discovery, aliases & INI patching
├── ui/
│   └── app.py                  # Custom tkinter UI & live viewport geometry preview
└── tests/
    ├── test_display_and_nvidia.py
    ├── test_valorant_and_settings.py
    └── test_orchestrator_and_launcher.py
```

---

## Running Tests

All unit and integration tests use mocks and temporary directories without modifying your live display or Valorant files:

```powershell
python -m unittest discover -s tests -v
```
