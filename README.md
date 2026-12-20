<p align="center">
  <a href="https://bestlaps.pro/">
    <img src="https://bestlaps.pro/logo-bestlaps-navbar.svg" alt="BESTLAPS - Motorsport Telemetry" width="320" />
  </a>
</p>

<div align="center">

# BESTLAPS Telemetry Collector

**Open-source zero-FPS-loss motorsport telemetry engine for [BESTLAPS v2.22.0](https://bestlaps.pro)**  
Unifying **19 Sim Racing titles** (PC, PlayStation & Xbox) at maximum native Hz and **real-world motorsport hardware** (FuelTech, Racelogic VBOX, OBD-II, CAN Bus / `.DBC` / J1939 & 22 OEM/ECU brand plugins) with **~34 MB RAM**, **0% GPU impact**, `< 0.4%` CPU usage, **Browser-Free Direct Cloud Upload**, and **1-Click Simulator Auto-Configuration** — feeding BESTLAPS Studio PRO (120+ FPS 3D Replay & Satellite 3D), BESTLAPS 3D Simulator, and BESTLAPS AI Race Engineer.

[![Official Platform](https://img.shields.io/badge/Platform-bestlaps.pro-EF4444?style=for-the-badge)](https://bestlaps.pro)
[![Release](https://img.shields.io/badge/Version-v2.22.0-00E5FF?style=for-the-badge)](https://bestlaps.pro/downloads/collector-version.json)
[![Simulators](https://img.shields.io/badge/Simulators-19%20Titles-22C55E?style=for-the-badge)](#supported-simulators-19-titles)
[![Circuits](https://img.shields.io/badge/Racelogic%20GPS-1%2C080%2B%20Circuits%20%C2%B7%2075%20Countries-F59E0B?style=for-the-badge)](#global-racelogic-track-map-database-1080-circuits)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-64748B?style=for-the-badge)](LICENSE)

[**Download BestLapCollector.exe (v2.22.0)**](https://bestlaps.pro/downloads/BestLapCollector.exe) · [**Launch BESTLAPS**](https://bestlaps.pro) · [**SHA-256 Manifest**](https://bestlaps.pro/downloads/collector-version.json) · [**Privacy Policy**](PRIVACY.md)

</div>

---

## Table of Contents

1. [Overview & Key Capabilities (`v2.21.0`)](#overview--key-capabilities-v2210)
2. [Zero-FPS-Loss Performance Engineering](#zero-fps-loss-performance-engineering)
3. [Browser-Free Direct Cloud Sync & Persistent Queue (`cloud_sync.py`)](#browser-free-direct-cloud-sync--persistent-queue-cloud_syncpy)
4. [1-Click Simulator Auto-Configurator & Diagnostics (`sim_autoconfig.py`)](#1-click-simulator-auto-configurator--diagnostics-sim_autoconfigpy)
5. [End-to-End System Architecture](#end-to-end-system-architecture)
6. [Supported Simulators (19 Titles)](#supported-simulators-19-titles)
7. [Real-World Motorsport Hardware & 22 Brand Plugins](#real-world-motorsport-hardware--22-brand-plugins)
8. [Global Racelogic Track Map Database (1,080+ Circuits)](#global-racelogic-track-map-database-1080-circuits)
9. [HD Multi-Channel Telemetry Engine (138+ Channels)](#hd-multi-channel-telemetry-engine-138-channels)
10. [Native WebView2 Overlays & Proximity Radar](#native-webview2-overlays--proximity-radar)
11. [FIA Lap Validity, Auto iRacing SDK Link, Input Detection & Tournament Integrity](#fia-lap-validity-auto-iracing-sdk-link-input-detection--tournament-integrity)
12. [Race-Safe 5-Stage Atomic Auto-Updater (`v2.21.0`)](#race-safe-5-stage-atomic-auto-updater-v2210)
13. [Local WebSocket Protocol (`ws://localhost:8765`)](#local-websocket-protocol-wslocalhost8765)
14. [Repository Structure & Module Map](#repository-structure--module-map)
15. [Quick Start (End Users)](#quick-start-end-users)
16. [Developer Setup, Testing & Packaging](#developer-setup-testing--packaging)
17. [Code Signing Policy (SignPath.io)](#code-signing-policy)
18. [Privacy, Security & License](#privacy--security)

---

## Overview & Key Capabilities (`v2.21.0`)

**BESTLAPS Telemetry Collector** is the local desktop telemetry bridge powering **[bestlaps.pro](https://bestlaps.pro)**. It reads raw physics directly from simulator memory or local UDP sockets — as well as real-world race car ECUs, GNSS/IMU loggers, and CAN buses — and streams normalized, high-frequency telemetry locally over `ws://localhost:8765` or uploads completed laps **directly to the cloud even when your browser is completely closed**.

| Capability | Specification (`v2.21.0`) |
| :--- | :--- |
| **DirectInput FFB (`v2.22.0`)** | Native Win32 `dinput8.dll` **120 Hz Constant Force** torque (`directinput_ffb.py`) for **all DD/Belt/Gear wheels** (Simagic, Fanatec, Moza, Logitech, Thrustmaster, Simucube, Asetek, VRS, Cammus) with 420ms safety watchdog |
| **Footprint & Priority** | **`~34 MB` RAM** · **`0%` GPU** · `< 0.4%` CPU · Windows **`BELOW_NORMAL_PRIORITY_CLASS`** (`0x4000`) |
| **Sampling Frequency** | `90–100 Hz` active-pinned polling · **`360 Hz`** native `_ST` sub-tick channels (iRacing 3D RK2) · up to **`400 Hz`** real-world ECU/CAN |
| **Sim Racing Coverage** | **19 simulators** across Windows PC, PlayStation 5/4, and Xbox with pinned auto-detection & **1-Click Auto-Configurator** |
| **Browser-Free Cloud Sync** | Persistent disk upload queue (`%LOCALAPPDATA%\BESTLAPS\upload_queue\`) + automatic Supabase JWT refresh — **close Chrome/Edge while racing!** |
| **Silent Race Mode** | Auto-minimizes to Windows system tray on track (`ACC_IN_TRACK`), zero GUI redraws/process scans while racing, never steals fullscreen focus |
| **Physical Motorsport** | **FuelTech**, **Racelogic VBOX**, **OBD-II / UDS / SAE J1939 / CAN `.DBC`**, plus **22 brand plugins** & universal log importers |
| **Offline Circuit GPS DB** | **1,080+ official Racelogic circuits** across **75 countries** (`988+` with Start/Finish gates + 12 iRacing ovals + Red Bull Ring FIA GeoJSON) |
| **HD Lap Recording** | `138+` channels stored as fast **Gzip-3** `.blap.gz` packs with automatic `suspVel` (mm/s), async disk backup & 15-file auto-rotation |
| **Integrity & Identity** | Automatic **iRacing SDK Account Linking** (Garage 61-style), cached-DLL Wheel/Gamepad/Keyboard detector, FIA validity & Auto-Steward |
| **Race-Safe Auto-Updater** | 5-stage atomic Windows auto-updater with live progress bar (`%`), SHA-256 verification, `.bak` rollback — **automatically deferred while driving!** |

---

## Zero-FPS-Loss Performance Engineering

Every subsystem in `v2.21.0` was audited and engineered so your racing simulator never loses a single frame or suffers frametime micro-stutters:

- **Windows `BELOW_NORMAL_PRIORITY_CLASS` (`0x4000`):** Explicitly applied on 64-bit Windows startup so the simulator engine always wins CPU thread scheduling.
- **Active Simulator Pinning (`acc_reader.py`):** Once a simulator is detected (e.g. iRacing, AMS2, LMU, rFactor 2, F1, WRC, BeamNG), the collector pins that reader and **stops polling the other 14 simulators** — eliminating hundreds of wasted Win32 `OpenFileMappingW` syscalls per second.
- **Zero Kernel Process Locks During Racing:** `CreateToolhelp32Snapshot` is completely paused while connected to a simulator (and checked only once on connect for AC Rally / rFactor 2 ownership).
- **On-Demand High-Res Timer (`timeBeginPeriod(1)`):** Enabled only while a simulator is connected and released immediately when idle.
- **Zero Idle GUI Overhead:** Splash animations stop completely once authenticated or in tray; `sync_ui()` throttles to `1.5s` when hidden; live RAM & Direct Cloud Sync health strip is displayed in the footer via 64-bit Win32 `psapi.GetProcessMemoryInfo`.
- **Non-Blocking S/F Line Crossing:** Local `.json` lap backups run on a background daemon thread with automatic 15-file rotation, buffers are safely capped (`24,000` samples), `.blap.gz` uses fast Gzip-3 compression, and `gc.collect()` frees lap memory on disconnect.
- **Cached Peripheral DLLs (`input_device_detector.py`):** XInput DLL handle is loaded once at startup and joystick enumeration is cached for 30s.

---

## Browser-Free Direct Cloud Sync & Persistent Queue (`cloud_sync.py`)

Pilots no longer need to keep Chrome or Edge open in the background during long races (freeing 1–2 GB of RAM and GPU compositor overhead):

1. **Resilient Session Persistence:** When you sign in at `bestlaps.pro`, the collector persists your session locally (`72h` TTL) and **never logs you out** if your browser tab sleeps (`Memory Saver`) or refreshes tokens. Only an explicit logout (`explicitLogout: true`) clears your session.
2. **Disk-Backed Upload Queue (`%LOCALAPPDATA%\BESTLAPS\upload_queue\`):** If a lap finishes while no browser tab is connected, `DirectCloudSync` saves it to disk (up to 50 queued laps — survives PC restarts).
3. **Zero-CPU Event-Driven Uploader:** Wakes immediately on new laps, automatically refreshes expired Supabase JWTs, uploads the full `.blap.gz` HD telemetry package to Supabase Storage (`telemetry-hd`), and upserts the compact lap summary (`<= 1,200` points) directly into `public.laps` idempotently.

---

## 1-Click Simulator Auto-Configurator & Diagnostics (`sim_autoconfig.py`)

Click **⚡ Auto-Configurar Jogos** in the Collector to automatically configure and verify all simulators in a responsive, DPI-aware scrollable modal:

- **EA SPORTS WRC:** Writes UDP `127.0.0.1:20779` directly into `Documents\My Games\WRC\telemetry\config.json`.
- **DiRT Rally & DiRT Rally 2.0:** Updates `hardware_settings_config.xml` with `<udp enabled="true" extradata="3" ip="127.0.0.1" port="20778" delay="1" />`.
- **ACC:** Verifies/creates `Documents\Assetto Corsa Competizione\Config\broadcasting.json`.
- **rFactor 2 & Le Mans Ultimate:** Scans Steam libraries for `rFactor2SharedMemoryMapPlugin64.dll` and reports status.
- **1-Click Windows Firewall (All 10 UDP Ports):** Opens ports `4444, 4445, 5000, 5300, 6776, 20777, 20778, 20779, 33739, 33740` in a single UAC prompt.

---

## End-to-End System Architecture

```mermaid
flowchart TB
    subgraph SIMS["19 Sim Racing Sources (PC · PS5/PS4 · Xbox)"]
        SHM["Windows Shared Memory (9)\nACC · AC · AC EVO · AC Rally\nLMU · rFactor 2 · iRacing 360Hz\nAMS2 · RaceRoom (R3E)"]
        UDP["256KB Non-Blocking UDP Readers (10)\nGT7 Salsa20 (33739/33740) · Forza (5300)\nF1 24/25 (20777) · DiRT 1/2.0 (20778)\nEA WRC (20779) · BeamNG (4444/4445)\nKartKraft KKFB (5000) · RBR NGP (6776)"]
    end

    subgraph HW["Real-World Motorsport Hardware & Log Files"]
        FT["FuelTech ECUs\nFT450–FT700PLUS · FTCAN 2.0"]
        VB["Racelogic VBOX\nHD2 · LapTimer · GNSS/IMU · .vbo"]
        CAN["OBD-II · UDS · J1939 · CAN .DBC\n22 Brand Plugins + Sandbox Mock"]
        IMP["Universal Importers\n.vbo · .gpx · .nmea · .ftlog · .csv"]
    end

    subgraph CORE["BESTLAPS Collector Core v2.21.0 (~34 MB RAM · 0% GPU · BELOW_NORMAL)"]
        COORD["Pinned Multi-Sim Coordinator\nacc_reader.py · main.py · sim_autoconfig.py"]
        PHYS["Physical Telemetry Manager\nphysical_telemetry/manager.py"]
        GPS["Racelogic 1,080+ GPS Engine\ncanonical_track.py · racelogic_tracks.py"]
        REC["Lap & HD Recorder\nlap_recorder.py · hd_recorder.py (Gzip-3 .blap.gz)"]
        SYNC["Direct Cloud Sync\ncloud_sync.py (Offline Queue + Auto JWT)"]
        INT["Integrity & Verification\nlap_validity.py · incident_detector.py\ninput_device_detector.py · tournament_collision.py"]
        UPD["Race-Safe 5-Stage Auto-Updater\nauto_updater.py (Deferred While Racing)"]
    end

    subgraph LOCAL["Local Outputs & Visualization"]
        WS["Origin-Locked WebSocket Server\nws://localhost:8765"]
        OVL["Native WebView2 Overlays\noverlay_window.py · radar_engine.py"]
        DISK["Persistent Queue & Logs\n%LOCALAPPDATA%/BESTLAPS/"]
    end

    subgraph CLOUD["BESTLAPS Platform v2.22.0 & Supabase Cloud (https://bestlaps.pro)"]
        STUDIO["Studio PRO (138+ Channels)\n120+ FPS 3D Replay · Satellite 3D · Real Audio"]
        SIM["BESTLAPS 3D Simulator\n240 Hz Physics · AC EVO Render · Multiplayer 3D"]
        AI["BESTLAPS AI & Master Track Engineer\nCorner-by-Corner Coaching & Setups"]
        COMP["Global Rankings · Tournaments\nLive Pit-Wall 4G/5G · Teams"]
    end

    SHM --> COORD
    UDP --> COORD
    FT --> PHYS
    VB --> PHYS
    CAN --> PHYS
    IMP --> PHYS

    COORD --> GPS
    PHYS --> GPS
    GPS --> REC
    COORD --> INT
    REC --> DISK
    REC --> WS
    REC -->|"Browser Closed"| SYNC
    SYNC -->|"Direct HTTPS Upload"| STUDIO
    INT --> WS
    PHYS --> WS
    COORD --> OVL
    UPD -.->|"Verify & Swap (Off-Track Only)"| CORE

    WS <-->|"Strict Origin Allowlist"| STUDIO
    WS <-->|"Live Telemetry & Laps"| AI
    WS <-->|"Verified Laps & Collisions"| COMP
```

---

## Supported Simulators (19 Titles)

All **19 titles** are detected automatically and pinned when active — zero manual game switching required.

| # | Simulator | Platform | Protocol / Memory Map | Polling | Reader Module |
| :-: | :--- | :--- | :--- | :--- | :--- |
| 1 | **Assetto Corsa Competizione (ACC)** | PC (Windows) | Shared Memory (`acpmf_physics`, `acpmf_graphics`, `acpmf_static`) | `100 Hz` | `acc_reader.py` |
| 2 | **Assetto Corsa (AC)** | PC (Windows) | Shared Memory (`acpmf_physics`, `acpmf_graphics`, `acpmf_static`) | `100 Hz` | `acc_reader.py` |
| 3 | **Assetto Corsa EVO (AC EVO)** | PC (Windows) | Shared Memory (`Local\acevo_pmf_*`) | `100 Hz` | `ac_evo_reader.py` |
| 4 | **Assetto Corsa Rally (AC Rally)** | PC (Windows) | Shared Memory (`acpmf_*` / AC Rally layout) | `100 Hz` | `acc_reader.py` |
| 5 | **Le Mans Ultimate (LMU)** | PC (Windows) | LMU / rF2 Shared Memory + Ghost-Lap Guard | `100 Hz` | `lmu_reader.py` |
| 6 | **rFactor 2** | PC (Windows) | rF2 Shared Memory Map Plugin (separated cleanly from LMU) | `100 Hz` | `rfactor2_reader.py` |
| 7 | **iRacing** | PC (Windows) | iRacing Shared Memory (3D RK2 + SessionTime + SDK Profile Auto-Link) | `90 Hz` + **`360 Hz` `_ST`** | `iracing_reader.py` |
| 8 | **Automobilista 2 (AMS2)** | PC (Windows) | Madness Engine Shared Memory (`$pcars2$`) | `100 Hz` | `ams2_reader.py` |
| 9 | **RaceRoom Racing Experience (R3E)** | PC (Windows) | R3E Shared Memory (`$R3E`) | `100 Hz` | `raceroom_reader.py` |
| 10 | **Gran Turismo 7 (GT7)** | PS5 / PS4 | UDP (`33739` heartbeat `'A'` → `33740` 296-byte Salsa20 decrypt, 256KB) | `90 Hz` | `gt7_reader.py` |
| 11 | **Forza Motorsport** | PC / Xbox | UDP Dash Format (`5300`, 311/331-byte packet, 256KB) | `90 Hz` | `forza_reader.py` |
| 12 | **Forza Horizon 5 & 6** | PC / Xbox | UDP Dash Format (`5300`, 256KB) + built-in car/track DB | `90 Hz` | `forza_reader.py`, `forza_db.py` |
| 13 | **EA Sports F1 24 / F1 25** | PC / PS5 / Xbox | UDP Telemetry (`20777`, Format `2024` / `2025`, 256KB) | `90 Hz` | `f1_reader.py` |
| 14 | **DiRT Rally** | PC / Console | Codemasters Ego UDP (`20778`, `extradata="3"`, 256KB) | `90 Hz` | `dirt_rally_reader.py` |
| 15 | **DiRT Rally 2.0** | PC / Console | Codemasters Ego UDP (`20778`, `extradata="3"`, 256KB) | `90 Hz` | `dirt_rally_reader.py` |
| 16 | **EA SPORTS WRC** | PC | Native UDP (`20779`, 256KB · G-forces, 4-corner susp/brakes/slip) | `90 Hz` | `ea_wrc_reader.py` |
| 17 | **BeamNG.drive** | PC | Native OutGauge (`4444`) + OutSim (`4445`) + Auto S/F XYZ Lap Gate | `90 Hz` | `beamng_reader.py` |
| 18 | **KartKraft** | PC | Native FlatBuffers UDP (`5000`, `KKFB` binary parser: Motion + Dash) | `90 Hz` | `kartkraft_reader.py` |
| 19 | **Richard Burns Rally (RSF / NGP)** | PC | Native NGP 664-byte UDP (`6776`, 256KB · 4-wheel susp/brakes/tyres) | `90 Hz` | `rbr_reader.py` |

### Quick Console & UDP Setup Reference (All 10 UDP Ports)

| Simulator | In-Game Settings / Auto-Config | Required Configuration |
| :--- | :--- | :--- |
| **Gran Turismo 7** | Automatic over LAN | Same Wi-Fi/LAN as your PC — UDP `33739` / `33740` (Salsa20) |
| **Forza Motorsport / FH5 & 6** | `Settings → Gameplay & HUD → Data Out` | `Data Out = ON`, `IP = <Your PC IP>`, `Port = 5300`, `Format = Dash` |
| **F1 24 / F1 25** | `Settings → Telemetry Settings` | `UDP Telemetry = ON`, `Port = 20777`, `Format = 2024` or `2025` |
| **DiRT Rally 1 & 2.0** | **1-Click Auto-Configurator** (`⚡`) | `<udp enabled="true" extradata="3" ip="127.0.0.1" port="20778" delay="1" />` |
| **EA SPORTS WRC** | **1-Click Auto-Configurator** (`⚡`) | `Documents\My Games\WRC\telemetry\config.json` → UDP `127.0.0.1:20779` |
| **BeamNG.drive** | `Options → Other → OutGauge / OutSim` | `IP = 127.0.0.1`, OutGauge `4444`, OutSim `4445` |
| **KartKraft** | `Settings → Telemetry` | `Enable UDP Output = ON`, `127.0.0.1:5000` |
| **Richard Burns Rally (RSF)** | `RSF Launcher → Telemetry` | `UDP Telemetry = ON`, `127.0.0.1:6776` |

---

## Real-World Motorsport Hardware & 22 Brand Plugins

The modular `physical_telemetry/` asyncio engine brings real-world cars, karts, motorcycles, drag builds, and heavy fleets into the exact same **138+ channel BESTLAPS Studio PRO** schema — enabling true **Sim-to-Real** and **Real-to-Sim** lap comparison.

| Module | Hardware & Protocols | Capabilities |
| :--- | :--- | :--- |
| `fueltech_collector.py` | **FuelTech** FT450–FT700PLUS & Peripherals | FTCAN 2.0 / USB live telemetry, wideband lambda/AFR, boost, EGT, oil/fuel pressure, drag pulls + `.ftlog` / `.csv` import |
| `vbox_collector.py` | **Racelogic VBOX** HD2, LapTimer, Video VBOX, GNSS/IMU | 10–100 Hz GNSS/IMU streaming, column alias normalization, exact WGS-84 projection + `.vbo` file parser |
| `obd_can_collector.py` | **OBD-II, UDS, SAE J1939 & Custom CAN `.DBC`** | Standard OBD-II PIDs, UDS diagnostics, heavy-duty J1939 PGN decoding, user-supplied `.DBC` signal extraction |
| `universal_importers.py` | **`.vbo`, `.gpx`, `.nmea`, `.ftlog`, `.csv`** | Converts RaceBox, RaceChrono, AiM, MoTeC, FuelTech, VBOX & generic CSV into full Studio PRO laps with automatic 1,080+ circuit GPS matching |
| `brand_plugins.py` | **22 Built-In Brand Plugins** | AiM, RaceBox, Garmin Catalyst, Alfano, Dragy, FuelTech, Injepro, Pandoo, Octtane, MoTeC, Haltech, Link, MaxxECU, Emtron/Syvecs, 2D, Starlane, I2M, FMS/ISOBUS & more |

---

## Global Racelogic Track Map Database (1,080+ Circuits)

The collector embeds an offline index of **1,080+ official Racelogic Circuit Tools circuits** across **75 countries** (`assets/racelogic_tracks_index.json`), expanded with **Red Bull Ring (FIA GeoJSON)**, **Concord Motorsport Park**, and **12 official iRacing ovals** (Kansas, Chicagoland, Darlington, Dover, Phoenix, Iowa, Richmond, Bristol, Knoxville, Irwindale, Eldora, Langley) — projecting true two-edge asphalt boundaries and racing lines 1:1 onto Google Maps across all 19 simulators.

---

## HD Multi-Channel Telemetry Engine (138+ Channels)

`hd_recorder.py` (`HdLapRecorder`) records non-blocking high-frequency lap telemetry alongside the live stream, automatically derives damper velocities (`suspVel` in `mm/s`), compresses each lap into a fast **Gzip-3 `.blap.gz`** archive, writes a rolling offline backup (`15` latest files) to `%APPDATA%\BESTLAPS\hd_telemetry\`, and uploads either via WebSocket or **directly to Supabase Storage (`telemetry-hd`) via `cloud_sync.py`**.

---

## Native WebView2 Overlays & Proximity Radar

The collector includes a built-in native overlay host (`overlay_window.py`) powered by **PyWebView / Microsoft Edge WebView2** — rendering click-through transparent HUDs on top of borderless windowed simulators with Per-Monitor DPI Awareness (`2`), cross-sim normalization (`overlay_telemetry_normalizer.py`), and live 360° proximity radar (`radar_engine.py`).

---

## FIA Lap Validity, Auto iRacing SDK Link, Input Detection & Tournament Integrity

- **Automatic iRacing SDK Account Linking (`iracing_reader.py`):** Reads `DriverInfo` YAML from iRacing Shared Memory (3D RK2 pitch/roll velocity projection + lag-free `SessionTime` clock) and automatically links Customer ID, display name, iRating, and license to your BESTLAPS profile — Garage 61-style with zero OAuth required.
- **FIA-Grade Lap Validity (`lap_validity.py`):** Tracks native simulator off-tracks, pit-in/out laps, invalid starts, and incomplete laps.
- **LMU Ghost-Lap Guard (`lmu_reader.py`):** Filters zero-distance or teleported ghost laps during Le Mans Ultimate session transitions.
- **Cached-DLL Input Device Classifier (`input_device_detector.py`):** Classifies **Steering Wheel** (brand + model), **Gamepad/Controller**, or **Keyboard** with cached XInput DLL & 30s device enumeration cache.
- **Live Incidents & Tournament Dispatcher (`incident_detector.py`, `tournament_collision.py`, `tournament_dispatcher.py`).**

---

## Race-Safe 5-Stage Atomic Auto-Updater (`v2.21.0`)

`auto_updater.py` implements a resilient, zero-corruption self-update flow engineered for Windows PyInstaller `--onefile` executables:
- **Never interrupts a race:** If a new version is published while `ACC_CONNECTED` or `ACC_IN_TRACK` is true, the auto-update is **automatically deferred** until you exit the simulator.
- **5-Stage Atomic Swap:** Dedicated staging (`%LOCALAPPDATA%\BESTLAPS\updates\`) → mandatory SHA-256 & PE header verification → clean shutdown → detached PowerShell helper waits PID+PPID, creates `.bak` backup, performs atomic swap (with rollback on failure) → relaunches visibly with `--updated-from <old_version>` and writes audit logs to `%LOCALAPPDATA%\BESTLAPS\logs\updater.log`.

---

## Local WebSocket Protocol (`ws://localhost:8765`)

- **Strict Origin Allowlist (`_is_allowed_origin`):** Only accepts `https://bestlaps.pro`, `https://www.bestlaps.pro`, `http://localhost:*`, `http://127.0.0.1:*`, and local native overlays (blocks CSWSH with close code `1008`).
- **Backpressure-Guarded Streaming:** Live frames (~28 Hz) skip serialization when no client is connected and never pile up tasks (`_BROADCAST_BUSY`).
- **Session & Cloud Sync Handshake:** `auth_state` synchronizes authenticated pilot identity and Supabase tokens to enable `DirectCloudSync`; closing or sleeping a browser tab never logs out the collector.

---

## Repository Structure & Module Map

```text
collector/
├── main.py                         # Entry point, Tkinter GUI, Silent Race Mode, Health Strip, WS Server (ws:8765)
├── directinput_ffb.py              # Native Win32 dinput8.dll 120 Hz DirectInput Force Feedback engine (all DD/Belt wheels)
├── cloud_sync.py                   # Browser-free Direct Cloud Sync, persistent disk queue & auto Supabase JWT refresh
├── sim_autoconfig.py               # 1-Click Simulator Auto-Configurator (WRC, DiRT 1/2, ACC, rF2/LMU) & 10-Port Firewall
├── acc_reader.py                   # Active-pinned multi-sim coordinator + ACC / AC / AC Rally Shared Memory reader
├── acc_structs.py                  # Shared telemetry C-structs (SPageFilePhysics, SPageFileGraphic, SPageFileStatic)
├── ac_evo_reader.py                # Assetto Corsa EVO Shared Memory reader (Local\acevo_pmf_*)
├── iracing_reader.py               # iRacing Shared Memory (3D RK2, SessionTime, 360Hz _ST & SDK auto-link)
├── lmu_reader.py                   # Le Mans Ultimate Shared Memory reader + ghost-lap guard
├── rfactor2_reader.py              # rFactor 2 Shared Memory reader (cleanly separated from LMU, 1-shot ownership check)
├── ams2_reader.py                  # Automobilista 2 Shared Memory reader ($pcars2$)
├── raceroom_reader.py              # RaceRoom Racing Experience Shared Memory reader ($R3E)
├── gt7_reader.py                   # Gran Turismo 7 PS5/PS4 UDP reader + pure-Python Salsa20 decryptor (256KB)
├── forza_reader.py                 # Forza Motorsport & Horizon 5/6 UDP Dash reader (port 5300, 256KB)
├── forza_db.py                     # Forza car & circuit lookup database
├── f1_reader.py                    # EA Sports F1 24 / F1 25 UDP reader (port 20777, 256KB)
├── dirt_rally_reader.py            # DiRT Rally & DiRT Rally 2.0 Ego UDP reader (port 20778, 256KB)
├── ea_wrc_reader.py                # EA SPORTS WRC UDP reader (port 20779, 256KB, 4-corner susp/brakes/G-forces)
├── beamng_reader.py                # BeamNG.drive OutGauge (4444) + OutSim (4445) + Auto S/F XYZ Lap Gate
├── kartkraft_reader.py             # KartKraft native FlatBuffers UDP parser (port 5000, KKFB Motion + Dash)
├── rbr_reader.py                   # Richard Burns Rally RSF/NGP 664-byte UDP reader (port 6776, 256KB)
├── lap_recorder.py                 # Real-time lap segmentation, async rolling backup & cloud sync payload
├── hd_recorder.py                  # MoTeC-grade HD recorder (.blap.gz Gzip-3, auto suspVel, 24k cap, rolling backup)
├── canonical_track.py              # Canonical circuit normalizer synced with BESTLAPS & Racelogic 1,080+ DB
├── lap_validity.py                 # FIA-style lap validity, off-track & pit-lap verification
├── incident_detector.py            # On-track incident & excursion detector
├── input_device_detector.py        # Cached-DLL Wheel / Gamepad / Keyboard classifier
├── overlay_window.py               # Native WebView2 transparent in-game overlay subprocess host
├── overlay_telemetry_normalizer.py # Cross-sim telemetry normalization for 18 overlays & HUDs
├── radar_engine.py                 # Real-time 360° proximity radar engine
├── tournament_collision.py         # Tournament contact/collision detection & verification
├── tournament_dispatcher.py        # Live championship & tournament lap submission dispatcher
├── auto_updater.py                 # Race-safe 5-stage atomic Windows auto-updater (progress UI, SHA-256, rollback)
├── physical_telemetry/             # Real-world motorsport engine (FuelTech, VBOX, OBD/CAN/.DBC, 22 brand plugins)
├── assets/                         # Offline Racelogic GPS index, icons, Inter.ttf & 21 simulator banners
├── BestLapCollector.spec           # PyInstaller specification
├── version_info.txt                # Windows PE version metadata (2.21.0.0)
├── PRIVACY.md                      # Privacy & SignPath.io code signing policy
└── LICENSE                         # MIT License
```

---

## Quick Start (End Users)

1. **Download:** Grab `BestLapCollector.exe` (**v2.21.0**) from **[https://bestlaps.pro](https://bestlaps.pro)** or directly at **[BestLapCollector.exe](https://bestlaps.pro/downloads/BestLapCollector.exe)**.
2. **Sign In Once:** Log in at **[https://bestlaps.pro](https://bestlaps.pro)** while the Collector is open — your session and Direct Cloud Sync credentials are paired automatically.
3. **1-Click Setup (Optional):** Click **⚡ Auto-Configurar Jogos** to configure WRC/DiRT/ACC and open all 10 UDP ports in Windows Firewall in one click.
4. **Drive (Even with Browser Closed!):** Launch any of the **19 supported simulators**. The Collector auto-minimizes silently to the tray (`~34 MB RAM · 0% GPU`), records every lap with zero FPS impact, and uploads directly to your BESTLAPS account.

---

## Developer Setup, Testing & Packaging

```powershell
# Run from source (Windows 10/11, Python 3.11+)
cd collector
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py

# Run unit tests
python -m unittest discover -s . -p "test_*.py" -v

# Build standalone BestLapCollector.exe (outputs directly to frontend/public/downloads)
pip install pyinstaller
python -m PyInstaller --noconfirm --clean --distpath "..\frontend\public\downloads" BestLapCollector.spec
```

---

## Code Signing Policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

---

## Privacy & Security

- **Telemetry Only:** Reads **only** real-time motorsport telemetry from supported simulators or explicitly connected physical hardware.
- **Zero Intrusion:** Never accesses personal files, browser cookies, passwords, or unrelated processes, and never injects DLLs into games.
- **Diagnostic Logs:** Rotating logs (`<= 2 MB`) stored locally at `%LOCALAPPDATA%\BESTLAPS\logs\collector.log` and `updater.log`.
- **Verifiable Releases:** Every release binary is verified against its published SHA-256 hash in [`collector-version.json`](https://bestlaps.pro/downloads/collector-version.json) before self-updating.
- See [PRIVACY.md](PRIVACY.md) for the full privacy and code signing statement.

---

## License & Official Links

- **License:** [MIT License](LICENSE) - Copyright (c) 2026 BESTLAPS
- **Official Platform:** [https://bestlaps.pro](https://bestlaps.pro)
- **GitHub Repository:** [https://github.com/kareltlach/bestlaps-collector](https://github.com/kareltlach/bestlaps-collector)
- **Support & Security Contact:** `bestlapsapp@gmail.com`
