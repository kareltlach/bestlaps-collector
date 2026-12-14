# BESTLAPS Telemetry Collector

[![Platform](https://img.shields.io/badge/Platform-bestlaps.pro-EF4444?style=flat-square)](https://bestlaps.pro)
[![Version](https://img.shields.io/badge/Version-2.16.1-00E5FF?style=flat-square)](https://bestlaps.pro/downloads/collector-version.json)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![OS](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?style=flat-square)](https://bestlaps.pro)
[![License: MIT](https://img.shields.io/badge/License-MIT-22C55E?style=flat-square)](LICENSE)

Open-source real-time motorsport telemetry collector for **[BESTLAPS](https://bestlaps.pro)** — unifying **14 Sim Racing titles** (PC, PlayStation & Xbox) and **real-world motorsport hardware** (FuelTech, Racelogic VBOX, OBD-II, CAN Bus / `.DBC` / J1939) with **0% GPU impact** and `< 0.5%` CPU usage.

Streams live high-frequency telemetry (`100 Hz` standard, **`360 Hz`** native sub-tick on iRacing, up to **`400 Hz`** on real-world ECU/CAN hardware) locally to your browser over `ws://localhost:8765` for instant analysis in **BESTLAPS Studio PRO**, **3D Satellite Replay**, **BESTLAPS AI**, **Live Pit-Wall**, and **In-Game Overlays**.

- **Official Platform:** [https://bestlaps.pro](https://bestlaps.pro)
- **Direct Windows Download:** [BestLapCollector.exe (v2.16.1)](https://bestlaps.pro/downloads/BestLapCollector.exe)
- **Release Metadata (SHA-256):** [collector-version.json](https://bestlaps.pro/downloads/collector-version.json)

---

## Key Highlights

- **14 Simulators + Real-World Motorsport Hardware:** One lightweight collector for PC shared memory sims, PlayStation/Xbox UDP sims, and real-world track telemetry devices.
- **0% GPU Impact & Ultra-Low CPU:** Pure shared-memory / non-blocking UDP / asyncio capture — never hooks DirectX or records video frames.
- **Offline Racelogic Track Map Database (`1,066` Official GPS Circuits):** Built-in `racelogic_tracks_index.json` + canonical track resolver for automatic circuit identification, exact WGS-84 GPS projection, Start/Finish & Sector gates, and Sim-to-Real / Real-to-Sim alignment.
- **138+ Synchronized Telemetry Channels (`hd_recorder.py`):** Captures speed, throttle, brake, clutch, steering angle, gear, RPM, wheel speeds, slip ratio/angle, tyre temperatures (I/M/O + core) & pressures, brake temps, suspension travel & damper velocity, longitudinal/lateral/vertical G-forces, ABS/TC triggers, fuel/ERS, and world/GPS coordinates.
- **Native In-Game WebView2 Overlays & Proximity Radar (`overlay_window.py`, `radar_engine.py`):** Per-Monitor DPI-aware transparent overlays with live normalized telemetry and nearby-car radar.
- **Automatic Input Device & Lap Integrity Detection:** Detects Steering Wheel, Controller, or Keyboard automatically; enforces FIA-grade lap validity, LMU ghost-lap protection, and tournament incident/collision reporting.
- **Atomic 5-Stage Auto-Updater (`auto_updater.py`):** Downloads updates directly from `bestlaps.pro` with live progress bar and percentage, verifies SHA-256 checksums, performs cross-drive atomic replacement with `.bak` rollback safety, and automatically relaunches into the updated version.

---

## Supported Simulators (14 Titles)

| Simulator | Platform | Telemetry Interface | Frequency |
| :--- | :--- | :--- | :--- |
| **Assetto Corsa Competizione (ACC)** | PC (Windows) | Windows Shared Memory (`acpmf_*`) | `100 Hz` |
| **Assetto Corsa (AC)** | PC (Windows) | Windows Shared Memory (`acpmf_*`) | `100 Hz` |
| **Assetto Corsa EVO (AC EVO)** | PC (Windows) | Windows Shared Memory (`acevo_pmf_*`) | `100 Hz` |
| **Assetto Corsa Rally (AC Rally)** | PC (Windows) | Windows Shared Memory | `100 Hz` |
| **Le Mans Ultimate (LMU)** | PC (Windows) | rFactor 2 / LMU Shared Memory | `100 Hz` |
| **iRacing** | PC (Windows) | iRacing Shared Memory (`IRSDKMemMapFileName`) | `60 Hz` + **`360 Hz` `_ST` channels** |
| **Automobilista 2 (AMS2)** | PC (Windows) | Madness Engine Shared Memory (`$pcars2$`) | `100 Hz` |
| **RaceRoom Racing Experience (R3E)** | PC (Windows) | R3E Shared Memory (`$R3E`) | `100 Hz` |
| **Gran Turismo 7 (GT7)** | PS5 / PS4 | UDP (`33739` heartbeat / `33740` Salsa20 decrypt) | `60 Hz` |
| **Forza Motorsport** | PC / Xbox | UDP Dash Format (`5300`) | `60 Hz` |
| **Forza Horizon 5 & 6** | PC / Xbox | UDP Dash Format (`5300`) | `60 Hz` |
| **EA Sports F1 24 / F1 25** | PC / PS5 / Xbox | UDP Telemetry (`20777`, Format 2024 / 2025) | `60 Hz` |
| **DiRT Rally** | PC / Console | Codemasters Ego UDP (`20778`, `extradata="3"`) | `60 Hz` |
| **DiRT Rally 2.0** | PC / Console | Codemasters Ego UDP (`20778`, `extradata="3"`) | `60 Hz` |

> **Auto-Detection:** Simply start the collector and launch your simulator — active games and sessions are detected automatically with zero manual switching.

---

## Real-World Motorsport Hardware & Log Importers

The `physical_telemetry/` engine extends the collector to real-world track cars, motorcycles, karts, and heavy-duty vehicles without affecting simulator capture:

- **FuelTech ECUs (`fueltech_collector.py`):** FT450, FT550, FT600, FT700, FT700PLUS, and FuelTech peripherals (live capture + `.ftlog` / `.csv` import).
- **Racelogic VBOX (`vbox_collector.py`):** VBOX HD2, LapTimer, Video VBOX, and GNSS/IMU receivers (live + `.vbo` import).
- **OBD-II, UDS, CAN Bus & J1939 (`obd_can_collector.py`, `hardware_drivers.py`, `brand_plugins.py`):** Standard OBD-II PIDs, UDS diagnostics, SAE J1939 heavy-vehicle telemetry, and custom `.DBC` signal decoding.
- **Universal Log Importers (`universal_importers.py`):** Converts **Racelogic (`.vbo`)**, **GPX (`.gpx`)**, **NMEA (`.nmea`)**, **FuelTech (`.ftlog`, `.csv`)**, **RaceBox**, **RaceChrono**, **AiM**, and generic CSV files into full BESTLAPS Studio PRO laps with WGS-84 GPS, local metric `(x, z)` projection, and automatic matching against the **1,066 Racelogic circuits**.
- **Edge Math & Sandbox (`edge_math.py`, `mock_sandbox.py`):** Real-time derived channels and an isolated sandbox simulator for testing physical telemetry pipelines without connected hardware.

---

## Quick Start (End Users)

1. Download **`BestLapCollector.exe`** from **[https://bestlaps.pro](https://bestlaps.pro)** (or [direct link](https://bestlaps.pro/downloads/BestLapCollector.exe)).
2. Create your free account and sign in at **[https://bestlaps.pro](https://bestlaps.pro)**.
3. Launch **`BestLapCollector.exe`** — it starts the local WebSocket bridge on `ws://localhost:8765` and pairs automatically with your browser tab.
4. Start driving in any supported simulator (or connect your FuelTech / VBOX / OBD-II hardware). Completed laps sync automatically to your BESTLAPS Garage, Studio PRO, 3D Replay, and Rankings.

> **Auto-Updates:** Whenever a new release is published to `bestlaps.pro/downloads/collector-version.json`, the collector automatically downloads the signed binary with a live progress bar, verifies its SHA-256 hash, replaces itself atomically, and relaunches into the new version.

---

## Running from Source (Developers)

### Requirements
- **Windows 10 / 11** (required for simulator shared-memory readers and WebView2 overlays)
- **Python 3.11+** (recommended: Python 3.12)

### Setup & Run
```powershell
git clone https://github.com/kareltlach/bestlaps-collector.git
cd bestlaps-collector

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python main.py
```

### Running Tests
```powershell
pip install pytest
pytest
```

The test suite covers:
- `tests/test_auto_updater.py` — 5-stage atomic updater, semver comparison, SHA-256 validation, cross-drive swap & rollback
- `tests/test_canonical_track.py` & `test_canonical_track.py` — canonical track normalization across all simulators
- `tests/test_racelogic_gps_sync.py` — offline 1,066-circuit Racelogic GPS detection & WGS-84 projection
- `tests/test_racing_line_continuity.py` — racing line continuity & coordinate sanitization
- `tests/test_lap_validity_and_xp.py` — lap validity, off-track checks & XP integrity
- `tests/test_lmu_ghost_lap_guard.py` — Le Mans Ultimate ghost-lap filtering
- `tests/test_tournament_collision.py` — live tournament incident & collision detection
- `test_input_device_detector.py`, `test_overlay_normalizer.py`, `test_overlay_window.py`, `test_radar_engine.py`

### Building `BestLapCollector.exe`
```powershell
pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed `
  --name BestLapCollector `
  --add-data "assets;assets" `
  --icon "assets/favicon.ico" `
  --version-file "version_info.txt" `
  main.py
```

The compiled standalone binary is output to `dist/BestLapCollector.exe`.

---

## Project Architecture

```text
bestlaps-collector/
├── main.py                         # Entry point, asyncio WebSocket server (ws://localhost:8765) & Tkinter GUI
├── acc_reader.py                   # Unified multi-sim polling coordinator + ACC/AC Shared Memory reader
├── acc_structs.py                  # Shared telemetry data structures (Physics, Graphics, Static)
├── ac_evo_reader.py                # Assetto Corsa EVO Shared Memory reader
├── iracing_reader.py               # iRacing Shared Memory reader (60 Hz + 360 Hz _ST channels)
├── lmu_reader.py                   # Le Mans Ultimate Shared Memory reader
├── ams2_reader.py                  # Automobilista 2 Shared Memory reader
├── raceroom_reader.py              # RaceRoom Racing Experience Shared Memory reader
├── gt7_reader.py                   # Gran Turismo 7 UDP reader + Salsa20 decryption
├── forza_reader.py / forza_db.py   # Forza Motorsport & Horizon 5/6 UDP reader + car/track DB
├── f1_reader.py                    # EA Sports F1 24 / F1 25 UDP reader
├── dirt_rally_reader.py            # DiRT Rally & DiRT Rally 2.0 UDP reader
├── lap_recorder.py                 # Real-time lap segmentation, local JSON cache & sync
├── hd_recorder.py                  # High-definition multi-channel telemetry recorder (138+ channels)
├── canonical_track.py              # Canonical circuit resolver synced with BESTLAPS & Racelogic DB
├── lap_validity.py                 # FIA-style lap validity & cut/off-track detection
├── incident_detector.py            # On-track incident detection
├── input_device_detector.py        # Automatic Wheel / Gamepad / Keyboard classifier
├── overlay_window.py               # Native WebView2 transparent in-game overlay host
├── overlay_telemetry_normalizer.py # Cross-sim telemetry normalization for overlays & HUDs
├── radar_engine.py                 # Live proximity radar calculation engine
├── tournament_collision.py         # Tournament contact/collision verification
├── tournament_dispatcher.py        # Live championship & tournament lap submission
├── auto_updater.py                 # 5-stage atomic Windows auto-updater with SHA-256 verification
├── physical_telemetry/             # Real-world motorsport engine (FuelTech, VBOX, OBD-II, CAN/.DBC, J1939)
│   ├── manager.py                  # Asyncio coordinator for physical hardware & WebSocket commands
│   ├── fueltech_collector.py       # FuelTech ECU reader & parser
│   ├── vbox_collector.py           # Racelogic VBOX reader & .vbo parser
│   ├── obd_can_collector.py        # OBD-II / UDS / J1939 / CAN .DBC collector
│   ├── racelogic_tracks.py         # 1,066-circuit GPS matching, Haversine & local (x, z) projection
│   ├── universal_importers.py      # Multi-format importer (.vbo, .gpx, .nmea, .ftlog, .csv)
│   ├── edge_math.py                # Derived physical telemetry channels
│   ├── brand_plugins.py            # OEM & motorsport hardware profiles
│   ├── hardware_drivers.py         # Serial / USB / CAN interface drivers
│   ├── storage_security.py         # Local encryption & credential hygiene
│   ├── discovery_ota.py            # Device discovery & OTA helpers
│   └── mock_sandbox.py             # Isolated physical telemetry sandbox for QA/testing
├── assets/
│   ├── racelogic_tracks_index.json # Offline Racelogic 1,066 official GPS circuit database
│   └── ...                         # Simulator icons, brand assets & bundled fonts
└── tests/                          # Automated pytest verification suite
```

---

## Local WebSocket Protocol (`ws://localhost:8765`)

The collector runs a local WebSocket server protected by a **strict Origin allowlist** (blocking CSWSH / unauthorized external sites):
- Allowed origins: `https://bestlaps.pro`, `https://www.bestlaps.pro`, `http://localhost:*`, `http://127.0.0.1:*` (plus non-browser local native overlay clients).
- Core message types:
  - **Collector → Web App:** `status`, `telemetry` (live frames), `lap_completed`, `history`, `physical_*` streams, `update_progress`.
  - **Web App → Collector:** `auth_state`, `set_recording`, `delete_lap` / `delete_laps`, `overlay_*`, `physical_*` control commands.

---

## Code Signing Policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

---

## Privacy & Security

- Reads **only** motorsport telemetry from supported simulators or explicitly connected physical telemetry devices (speed, pedals, steering, tyres, suspension, GPS, lap/sector times).
- **Never** accesses personal files, browser cookies, passwords, or unrelated system processes.
- **Local-First Architecture:** Streams telemetry locally over `ws://localhost:8765` with strict `Origin` validation to the authenticated BESTLAPS web application.
- **Verifiable Updates:** Every release binary is verified against its published SHA-256 hash before installation.
- See [PRIVACY.md](PRIVACY.md) for the complete privacy and code signing statement.

---

## License & Support

- **License:** [MIT License](LICENSE) — Copyright (c) 2026 BESTLAPS
- **Website:** [https://bestlaps.pro](https://bestlaps.pro)
- **Support / Security Contact:** `bestlapsapp@gmail.com`
