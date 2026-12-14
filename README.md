<p align="center">
  <a href="https://bestlaps.pro/">
    <img src="https://bestlaps.pro/logo-bestlaps-navbar.svg" alt="BESTLAPS — Motorsport Telemetry" width="320" />
  </a>
</p>

<div align="center">

# BESTLAPS Telemetry Collector

**Open-source real-time motorsport telemetry engine for [BESTLAPS](https://bestlaps.pro)**  
Unifying **14 Sim Racing titles** (PC, PlayStation & Xbox) and **real-world motorsport hardware** (FuelTech, Racelogic VBOX, OBD-II, CAN Bus / `.DBC` / J1939 & 22 OEM/ECU brand plugins) with **0% GPU impact** and `< 0.5%` CPU usage.

[![Official Platform](https://img.shields.io/badge/Platform-bestlaps.pro-EF4444?style=for-the-badge)](https://bestlaps.pro)
[![Release](https://img.shields.io/badge/Version-v2.16.1-00E5FF?style=for-the-badge)](https://bestlaps.pro/downloads/collector-version.json)
[![Simulators](https://img.shields.io/badge/Simulators-14%20Titles-22C55E?style=for-the-badge)](#supported-simulators-14-titles)
[![Circuits](https://img.shields.io/badge/Racelogic%20GPS-1%2C066%20Circuits%20%C2%B7%2075%20Countries-F59E0B?style=for-the-badge)](#global-racelogic-track-map-database-1066-circuits)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-64748B?style=for-the-badge)](LICENSE)

[**Download BestLapCollector.exe (v2.16.1)**](https://bestlaps.pro/downloads/BestLapCollector.exe) · [**Launch BESTLAPS**](https://bestlaps.pro) · [**SHA-256 Manifest**](https://bestlaps.pro/downloads/collector-version.json) · [**Privacy Policy**](PRIVACY.md)

</div>

---

## Table of Contents

1. [Overview & Key Capabilities](#overview--key-capabilities)
2. [End-to-End System Architecture](#end-to-end-system-architecture)
3. [Supported Simulators (14 Titles)](#supported-simulators-14-titles)
4. [Real-World Motorsport Hardware & 22 Brand Plugins](#real-world-motorsport-hardware--22-brand-plugins)
5. [Global Racelogic Track Map Database (1,066 Circuits)](#global-racelogic-track-map-database-1066-circuits)
6. [HD Multi-Channel Telemetry Engine (138+ Channels)](#hd-multi-channel-telemetry-engine-138-channels)
7. [Native WebView2 Overlays & Proximity Radar](#native-webview2-overlays--proximity-radar)
8. [FIA Lap Validity, Input Detection & Tournament Integrity](#fia-lap-validity-input-detection--tournament-integrity)
9. [Atomic 5-Stage Auto-Updater (`v2.16.1`)](#atomic-5-stage-auto-updater-v2161)
10. [Local WebSocket Protocol (`ws://localhost:8765`)](#local-websocket-protocol-wslocalhost8765)
11. [Repository Structure & Module Map](#repository-structure--module-map)
12. [Quick Start (End Users)](#quick-start-end-users)
13. [Developer Setup, Testing & Packaging](#developer-setup-testing--packaging)
14. [Code Signing Policy (SignPath.io)](#code-signing-policy)
15. [Privacy, Security & License](#privacy--security)

---

## Overview & Key Capabilities

**BESTLAPS Telemetry Collector** is the local desktop telemetry bridge powering **[bestlaps.pro](https://bestlaps.pro)**. It reads raw physics directly from simulator memory or local UDP sockets — as well as real-world race car ECUs, GNSS/IMU loggers, and CAN buses — and streams normalized, high-frequency telemetry locally over `ws://localhost:8765`.

| Capability | Specification |
| :--- | :--- |
| **Sampling Frequency** | `100 Hz` standard (`< 0.5%` CPU, **`0%` GPU**) · **`360 Hz`** native `_ST` sub-tick channels (iRacing) · up to **`400 Hz`** real-world ECU/CAN |
| **Sim Racing Coverage** | **14 simulators** across Windows PC, PlayStation 5/4, and Xbox with zero-config auto-detection |
| **Physical Motorsport** | **FuelTech**, **Racelogic VBOX**, **OBD-II / UDS / SAE J1939 / CAN `.DBC`**, plus **22 brand plugins** & universal log importers |
| **Offline Circuit GPS DB** | **1,066 official Racelogic circuits** across **75 countries** (`988` with Start/Finish gates) embedded offline |
| **HD Lap Recording** | `138+` channels stored as Gzip-6 `.blap.gz` packs with automatic `suspVel` (mm/s) derivation & local offline resilience |
| **In-Game HUD & Radar** | Hardware-independent transparent **WebView2** overlays (`pywebview`) with Per-Monitor DPI awareness & live proximity radar |
| **Integrity & Anti-Cheat** | Automatic Steering Wheel / Gamepad / Keyboard detection, FIA lap validity, LMU ghost-lap guard & tournament collision verification |
| **Self-Updating Binary** | 5-stage atomic Windows auto-updater with live progress bar (`%`), mandatory SHA-256 verification, `.bak` rollback & auto-relaunch |

---

## End-to-End System Architecture

```mermaid
flowchart TB
    subgraph SIMS["14 Sim Racing Sources (PC · PS5/PS4 · Xbox)"]
        SHM["Windows Shared Memory\nACC · AC · AC EVO · AC Rally\nLMU · iRacing 360Hz · AMS2 · R3E"]
        UDP["Non-Blocking UDP Readers\nGT7 Salsa20 (33739/33740)\nForza (5300) · F1 24/25 (20777)\nDiRT Rally 1 & 2.0 (20778)"]
    end

    subgraph HW["Real-World Motorsport Hardware & Log Files"]
        FT["FuelTech ECUs\nFT450–FT700PLUS · FTCAN 2.0"]
        VB["Racelogic VBOX\nHD2 · LapTimer · GNSS/IMU · .vbo"]
        CAN["OBD-II · UDS · J1939 · CAN .DBC\n22 Brand Plugins + Sandbox Mock"]
        IMP["Universal Importers\n.vbo · .gpx · .nmea · .ftlog · .csv"]
    end

    subgraph CORE["BESTLAPS Collector Core (Python 3.11+ asyncio · 0% GPU)"]
        COORD["Multi-Sim Coordinator\nacc_reader.py · main.py"]
        PHYS["Physical Telemetry Manager\nphysical_telemetry/manager.py"]
        GPS["Racelogic 1,066 GPS Engine\ncanonical_track.py · racelogic_tracks.py"]
        REC["Lap & HD Recorder\nlap_recorder.py · hd_recorder.py (.blap.gz)"]
        INT["Integrity & Verification\nlap_validity.py · incident_detector.py\ninput_device_detector.py · tournament_collision.py"]
        UPD["5-Stage Atomic Auto-Updater\nauto_updater.py (SHA-256 + Progress UI)"]
    end

    subgraph LOCAL["Local Outputs & Visualization"]
        WS["Origin-Locked WebSocket Server\nws://localhost:8765"]
        OVL["Native WebView2 Overlays\noverlay_window.py · radar_engine.py"]
        DISK["Offline Cache & HD Archive\n%APPDATA%/BESTLAPS/"]
    end

    subgraph CLOUD["BESTLAPS Web Platform (https://bestlaps.pro)"]
        STUDIO["Studio PRO (138+ Channels)\n3D Replay · Satellite 3D · Ferrari F1 Audio"]
        AI["BESTLAPS AI Race Engineer\nCorner-by-Corner Coaching & Setups"]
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
    INT --> WS
    PHYS --> WS
    COORD --> OVL
    UPD -.->|"Verify & Swap"| CORE

    WS <-->|"Strict Origin Allowlist"| STUDIO
    WS <-->|"Live Telemetry & Laps"| AI
    WS <-->|"Verified Laps & Collisions"| COMP
```

---

## Supported Simulators (14 Titles)

All 14 titles are detected automatically when launched — no manual game switching required.

| # | Simulator | Platform | Protocol / Memory Map | Polling Rate | Reader Module |
| :-: | :--- | :--- | :--- | :--- | :--- |
| 1 | **Assetto Corsa Competizione (ACC)** | PC (Windows) | Shared Memory (`acpmf_physics`, `acpmf_graphics`, `acpmf_static`) | `100 Hz` | `acc_reader.py` |
| 2 | **Assetto Corsa (AC)** | PC (Windows) | Shared Memory (`acpmf_physics`, `acpmf_graphics`, `acpmf_static`) | `100 Hz` | `acc_reader.py` |
| 3 | **Assetto Corsa EVO (AC EVO)** | PC (Windows) | Shared Memory (`Local\acevo_pmf_*`) | `100 Hz` | `ac_evo_reader.py` |
| 4 | **Assetto Corsa Rally (AC Rally)** | PC (Windows) | Shared Memory (`acpmf_*` / AC Rally layout) | `100 Hz` | `acc_reader.py` |
| 5 | **Le Mans Ultimate (LMU)** | PC (Windows) | rFactor 2 / LMU Shared Memory + Ghost-Lap Guard | `100 Hz` | `lmu_reader.py` |
| 6 | **iRacing** | PC (Windows) | iRacing Shared Memory (`IRSDKMemMapFileName`) | `60 Hz` + **`360 Hz` `_ST`** | `iracing_reader.py` |
| 7 | **Automobilista 2 (AMS2)** | PC (Windows) | Madness Engine Shared Memory (`$pcars2$`) | `100 Hz` | `ams2_reader.py` |
| 8 | **RaceRoom Racing Experience (R3E)** | PC (Windows) | R3E Shared Memory (`$R3E`) | `100 Hz` | `raceroom_reader.py` |
| 9 | **Gran Turismo 7 (GT7)** | PS5 / PS4 | UDP (`33739` heartbeat `'A'` → `33740` 296-byte Salsa20 decrypt) | `60 Hz` | `gt7_reader.py` |
| 10 | **Forza Motorsport** | PC / Xbox | UDP Dash Format (`5300`, 311/331-byte packet) | `60 Hz` | `forza_reader.py` |
| 11 | **Forza Horizon 5 & 6** | PC / Xbox | UDP Dash Format (`5300`) + built-in car/track DB | `60 Hz` | `forza_reader.py`, `forza_db.py` |
| 12 | **EA Sports F1 24 / F1 25** | PC / PS5 / Xbox | UDP Telemetry (`20777`, Format `2024` / `2025`) | `60 Hz` | `f1_reader.py` |
| 13 | **DiRT Rally** | PC / Console | Codemasters Ego UDP (`20778`, `extradata="3"`, 264 bytes) | `60 Hz` | `dirt_rally_reader.py` |
| 14 | **DiRT Rally 2.0** | PC / Console | Codemasters Ego UDP (`20778`, `extradata="3"`, 264 bytes) | `60 Hz` | `dirt_rally_reader.py` |

### Quick Console & UDP Setup Reference

| Simulator | In-Game Settings Path | Required Configuration |
| :--- | :--- | :--- |
| **Gran Turismo 7** | Automatic over LAN | Same Wi-Fi/LAN as your PC — collector broadcasts heartbeat on UDP `33739` and decrypts Salsa20 packets on UDP `33740` |
| **Forza Motorsport / FH5 & 6** | `Settings → Gameplay & HUD → Data Out` | `Data Out = ON`, `IP = <Your PC IP>`, `Port = 5300`, `Format = Dash` |
| **F1 24 / F1 25** | `Settings → Telemetry Settings` | `UDP Telemetry = ON`, `Port = 20777`, `Format = 2024` or `2025` |
| **DiRT Rally / DiRT Rally 2.0** | `hardware_settings_config.xml` | `<udp enabled="true" extradata="3" ip="127.0.0.1" port="20778" delay="1" />` (zero conflict with F1 on `20777`) |

---

## Real-World Motorsport Hardware & 22 Brand Plugins

The modular `physical_telemetry/` asyncio engine brings real-world cars, karts, motorcycles, drag builds, and heavy fleets into the exact same **138+ channel BESTLAPS Studio PRO** schema — enabling true **Sim-to-Real** and **Real-to-Sim** lap comparison.

### Core Physical Collectors

| Module | Hardware & Protocols | Capabilities |
| :--- | :--- | :--- |
| `fueltech_collector.py` | **FuelTech** FT450, FT550, FT600, FT700, FT700PLUS & Peripherals | FTCAN 2.0 / USB live telemetry, wideband lambda/AFR, boost, EGT, oil/fuel pressure, drag pulls + `.ftlog` / `.csv` import |
| `vbox_collector.py` | **Racelogic VBOX** HD2, LapTimer, Video VBOX, GNSS/IMU | 10–100 Hz GNSS/IMU streaming, column alias normalization, exact WGS-84 projection + `.vbo` file parser |
| `obd_can_collector.py` | **OBD-II, UDS, SAE J1939 & Custom CAN `.DBC`** | Standard OBD-II PIDs, UDS diagnostics, heavy-duty J1939 PGN decoding, user-supplied `.DBC` signal extraction |
| `universal_importers.py` | **`.vbo`, `.gpx`, `.nmea`, `.ftlog`, `.csv`** | Converts RaceBox, RaceChrono, AiM, MoTeC, FuelTech, VBOX & generic CSV into full Studio PRO laps with automatic 1,066-circuit GPS matching |
| `edge_math.py` | Derived Physical Channels | Real-time computed slip, power/torque estimates, lateral/longitudinal G smoothing, brake pressure & thermal indicators |
| `mock_sandbox.py` | Isolated Sandbox Mode (`SANDBOX_TEST`) | Deterministic mock FuelTech, VBOX & OBD-II streams for QA, demos & integration testing with zero physical hardware |

### 22 Built-In Brand Plugins (`physical_telemetry/brand_plugins.py`)

| Category | Supported Brands & Models | Protocols / Formats |
| :--- | :--- | :--- |
| **GPS / Track / Kart / Drag Loggers** | **AiM Sports** (MyChron, Solo 2/DL, MXL, MXS, MXP) · **RaceBox** (Mini, Mini S, Pro 25 Hz) · **Garmin Catalyst** · **Alfano** (6, 7, ADM) · **Dragy** (DRG70, Pro) · **RaceChrono / Harry's LapTimer / TrackAddict** | BLE 25 Hz, Wi-Fi, USB, SD, CAN · `.vbo`, `.csv`, `.xrk`, `.gpx`, `.nmea` |
| **Programmable ECUs (Brazil / LATAM)** | **FuelTech** (FT450–FT700PLUS) · **Injepro** (S3000, S4000, S4500, S8000, EFI-PRO) · **Pandoo** (PowerGrip, FuelInject, ProInject) · **Octtane** (T1, T2, T3) | FTCAN 2.0, CAN, USB/Serial · `.ftlog`, `.dbc`, `.csv` |
| **Programmable ECUs (Global / Open-Source)** | **MoTeC** (M130/M150/M190/M800/M84/C125/C127/C185) · **Haltech** (Nexus R3/R5, Elite 1500/2500) · **Link ECU** (G4X, G5) · **MaxxECU** (Street/Race/Pro) · **Emtron / Syvecs / Life Racing** · **Cosworth / Magneti Marelli** · **MegaSquirt / Speeduino / RusEFI** | CAN, CAN-FD, Ethernet, USB/Serial · `.dbc`, `.csv`, `.ld` |
| **Motorcycles (Track Day & Superbike)** | **2D Data Recording** (BigDash, Kit) · **Starlane** (Stealth GPS, Corsaro) · **HM Quickshifter / Translogic** (QSXi) · **I2M Chrome** (Pro, Plus, Lite) | CAN, GPS, IMU, Wi-Fi, Analog · `.dbc`, `.csv`, `.gpx` |
| **Heavy Vehicles & Fleet Telematics** | **FMS (`ISO 11992`) & ISOBUS (`ISO 11783`)** (Scania, Volvo, Mercedes-Benz, DAF, MAN, Iveco) · **Teltonika, Queclink, Suntech, CalAmp** | J1939 FMS, ISOBUS, TCP/UDP, CAN · `.dbc`, `.csv`, `.json` |

---

## Global Racelogic Track Map Database (1,066 Circuits)

The collector embeds an offline index of **1,066 official Racelogic Circuit Tools circuits** across **75 countries** (`assets/racelogic_tracks_index.json`), powered by `canonical_track.py` and `physical_telemetry/racelogic_tracks.py`.

### GPS Synchronization & Sim-to-Real Alignment Pipeline

```mermaid
flowchart LR
    A["Telemetry Source\n(14 Simulators or VBOX / FuelTech / GPX)"] --> B["Track Identifier\ncanonical_track.py"]
    B --> C{"Has Real WGS-84\nGNSS Coordinates?"}
    C -->|"Yes (VBOX / FuelTech / GPX)"| D["Spatial Haversine Matcher\n1,066 Circuits · 75 Countries"]
    C -->|"No (Simulator Local X/Z)"| E["Canonical Name + Alias Matcher\nACC / iRacing / LMU / GT7 / F1 / AMS2"]
    D --> F["Official Racelogic Track Match\nStart/Finish Gate + Sectors + Length"]
    E --> F
    F --> G["Local Metric Projection (x, z)\n& WGS-84 Coordinate Sync"]
    G --> H["BESTLAPS Studio PRO\n2D/3D Maps · Google Satellite 3D\nFIA Off-Track · Sim-to-Real Overlay"]
```

### Offline Database Coverage Breakdown (`assets/racelogic_tracks_index.json`)

- **Total Official Circuits:** **`1,066`**
- **Countries Covered:** **`75`**
- **Circuits with Official Start/Finish GPS Gates:** **`988`** (`92.7%`)

| Country | Circuits | Notable Examples Included |
| :--- | :-: | :--- |
| **United States** | `286` | COTA, Daytona, Sebring, Laguna Seca, Road America, Road Atlanta, Watkins Glen, VIR, Indianapolis, Willow Springs |
| **United Kingdom** | `122` | Silverstone, Brands Hatch, Donington Park, Oulton Park, Snetterton, Cadwell Park, Thruxton, Knockhill |
| **France** | `70` | Circuit de la Sarthe (Le Mans), Paul Ricard, Magny-Cours, Lédenon, Dijon-Prenois |
| **Argentina** | `60` | Buenos Aires (Gálvez), Termas de Río Hondo, San Nicolás, Rafaela, Paraná, Centenario |
| **Australia** | `51` | Mount Panorama (Bathurst), Albert Park (Melbourne), Phillip Island, The Bend, Winton |
| **Germany** | `48` | Nürburgring GP & Nordschleife, Hockenheimring, Sachsenring, Oschersleben, Lausitzring, Norisring |
| **Spain** | `35` | Barcelona-Catalunya, MotorLand Aragón, Jerez, Ricardo Tormo (Valencia), Jarama, Navarra |
| **Canada** | `30` | Circuit Gilles Villeneuve (Montreal), Canadian Tire Motorsport Park (Mosport), Mont-Tremblant |
| **Italy** | `29` | Monza, Imola, Mugello, Misano, Vallelunga, Adria, Cremona |
| **Japan** | `27` | Suzuka, Fuji Speedway, Tsukuba, Okayama, Motegi, Autopolis, Sugo |
| **China** | `24` | Shanghai International Circuit, Zhuhai, Ningbo, Goldenport |
| **Brazil** | `22` | Interlagos (`4,312m`), Velocitta, Goiânia, Tarumã, Curitiba, Cascavel, Londrina, Cristais, Granja Viana |
| **Sweden / NZ / Russia + 60 more** | `262` | Spa-Francorchamps, Zandvoort, Red Bull Ring, Portimão, Kyalami, Monaco, Bahrain, Jeddah, Yas Marina, Lusail, Hungaroring, Baku, Brno |

---

## HD Multi-Channel Telemetry Engine (138+ Channels)

`hd_recorder.py` (`HdLapRecorder`) records non-blocking high-frequency lap telemetry alongside the live stream, automatically derives damper velocities (`suspVel` in `mm/s`), compresses each lap into a **`.blap.gz`** (Gzip level 6) archive, writes an offline backup to `%APPDATA%\BESTLAPS\hd_telemetry\`, and delivers the base64 payload for cloud storage (`telemetry-hd`).

| Channel Group | Captured & Derived Telemetry Channels |
| :--- | :--- |
| **Driver Inputs** | Throttle (`%`), Brake (`%`), Clutch (`%`), Steering Angle (`rad` / `deg`), Gear, Upshift/Downshift events, DRS, Pit Limiter |
| **Powertrain & ECU** | Speed (`km/h`), RPM, Engine Torque/Power, Boost / MAP (`bar`/`kPa`), Lambda / AFR, Oil Temp & Pressure, Water Temp, Fuel Level & Consumption, ERS / Battery Deploy & Harvest, EGT |
| **Chassis & Aero** | Longitudinal G (`longG`), Lateral G (`latG`), Vertical G, Yaw / Pitch / Roll angles, Front & Rear Ride Height (`rideHeight`), Rake |
| **Suspension & Dampers** | 4-Corner Suspension Travel (`suspTravel` FL/FR/RL/RR in `mm`) + **Auto-Derived Damper Velocity (`suspVel` bump/rebound in `mm/s`)** |
| **Tyres & Brakes** | 4-Corner Tyre Surface & Core Temp, Inner/Mid/Outer (`tyreTempIMO`), Tyre Pressure (`PSI`), Wheel Speed, Wheel Slip Ratio (`wheelSlip`) & Slip Angle, Brake Disc Temps, ABS & TC active flags |
| **Position & Timing** | Lap Time (`ms`), Sector 1/2/3 splits, Normalized Spline (`0..1`), Lap Distance (`m`), World `(x, y, z)`, Exact WGS-84 GPS `(lat, lon, alt)`, Off-Track / Cut flags |

---

## Native WebView2 Overlays & Proximity Radar

The collector includes a built-in native overlay host (`overlay_window.py`) powered by **PyWebView / Microsoft Edge WebView2** — rendering crisp, click-through transparent HUDs directly on top of borderless windowed simulators with **zero DirectX hooking** and **0% GPU capture cost**.

- **Per-Monitor DPI Awareness:** The collector GUI uses System DPI Aware (`1`) while `--overlay` subprocesses automatically switch to Per-Monitor DPI Aware (`2`) for sharp multi-monitor alignment.
- **Cross-Sim Normalization (`overlay_telemetry_normalizer.py`):** Maps every simulator's unique telemetry units into a unified schema so every HUD widget (Delta Bar, Input Graph, Tyre Temps, Fuel Calculator, Custom Dash Studio layouts) behaves identically across all 14 games.
- **Live Proximity Radar (`radar_engine.py`):** Tracks nearby cars in real time with relative longitudinal/lateral distances and blind-spot alerts.

---

## FIA Lap Validity, Input Detection & Tournament Integrity

- **FIA-Grade Lap Validity (`lap_validity.py`):** Tracks cut/off-track events, pit-in/out laps, invalid starts, and incomplete laps so rankings and personal bests remain clean.
- **LMU Ghost-Lap Guard (`lmu_reader.py` + `tests/test_lmu_ghost_lap_guard.py`):** Filters out spurious zero-distance or teleported ghost laps during Le Mans Ultimate session transitions.
- **Automatic Input Device Classifier (`input_device_detector.py`):** Classifies **Steering Wheel**, **Gamepad/Controller**, or **Keyboard** automatically from steering micro-dynamics and hardware signatures so leaderboards display transparent input badges.
- **Live Incidents & Tournament Dispatcher (`incident_detector.py`, `tournament_collision.py`, `tournament_dispatcher.py`):** Detects on-track contacts, off-track excursions, and dispatches verified competitive laps straight to BESTLAPS Tournaments & Championships.

---

## Atomic 5-Stage Auto-Updater (`v2.16.1`)

`auto_updater.py` implements a resilient, zero-corruption self-update flow specifically engineered for Windows PyInstaller `--onefile` executables:

```mermaid
sequenceDiagram
    autonumber
    participant App as BestLapCollector.exe
    participant Web as bestlaps.pro/downloads
    participant Stage as %LOCALAPPDATA%\BESTLAPS\updates
    participant PS as Detached PowerShell Helper

    App->>Web: GET collector-version.json (check semver)
    Web-->>App: { version: "2.16.1", downloadUrl, sha256 }
    App->>Web: Stream BestLapCollector.exe (live progress bar & %)
    Web-->>Stage: Write staged binary
    App->>Stage: Verify mandatory SHA-256 checksum
    Note over App: Stage B: Clean shutdown (WebSocket, readers, overlays, tray)
    App->>PS: Spawn detached helper (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)
    App-->>App: Exit current process + PyInstaller bootloader
    PS->>PS: Wait PID & PPID (fallback taskkill /F /T)
    PS->>PS: Backup current .exe -> .bak & atomic cross-drive swap (rollback on error)
    PS->>App: Relaunch visibly with --updated-from <old_version>
    Note over PS: Persist full audit log to %LOCALAPPDATA%\BESTLAPS\logs\updater.log
```

---

## Local WebSocket Protocol (`ws://localhost:8765`)

```mermaid
sequenceDiagram
    participant Browser as BESTLAPS Web App (https://bestlaps.pro)
    participant WS as Local WebSocket Server (ws://localhost:8765)
    participant Engine as Sim & Physical Readers

    Browser->>WS: WebSocket Upgrade (Origin: https://bestlaps.pro)
    WS->>WS: Validate strict Origin allowlist (block CSWSH)
    WS-->>Browser: { type: "status", connected, inTrack, recording }
    WS-->>Browser: { type: "history", laps: [...] }
    Browser->>WS: { type: "auth_state", authenticated: true, userName }
    loop 60–100 Hz (360 Hz iRacing _ST)
        Engine->>WS: Normalized Telemetry Frame + GPS/Racelogic metadata
        WS-->>Browser: { type: "telemetry", ... }
    end
    Engine->>WS: Completed Lap + HD .blap.gz Pack + Validity Metadata
    WS-->>Browser: { type: "lap_completed", lap, hdTelemetry }
    Browser->>WS: Commands: set_recording | delete_lap(s) | overlay_* | physical_*
```

### Security Controls on `ws://localhost:8765`
- **Strict Origin Allowlist (`_is_allowed_origin`):** Only accepts browser connections from `https://bestlaps.pro`, `https://www.bestlaps.pro`, `http://localhost:*`, and `http://127.0.0.1:*` (plus non-browser local native overlay clients). Any external website attempting Cross-Site WebSocket Hijacking (CSWSH) is rejected immediately with WebSocket close code `1008` (`Unauthorized origin`).
- **Authentication Gate:** Lap recording (`RECORDING_ENABLED`) activates only when the local BESTLAPS web session authenticates and the collector is up to date.

---

## Repository Structure & Module Map

```text
bestlaps-collector/
├── main.py                         # Entry point, Tkinter Collector GUI, asyncio WebSocket server (ws://localhost:8765)
├── acc_reader.py                   # Unified multi-sim polling coordinator + ACC / AC / AC Rally Shared Memory reader
├── acc_structs.py                  # Shared telemetry C-structs (SPageFilePhysics, SPageFileGraphic, SPageFileStatic)
├── ac_evo_reader.py                # Assetto Corsa EVO Shared Memory reader (Local\acevo_pmf_*)
├── iracing_reader.py               # iRacing Shared Memory reader (60 Hz + 360 Hz _ST sub-tick channels)
├── lmu_reader.py                   # Le Mans Ultimate Shared Memory reader + ghost-lap guard
├── ams2_reader.py                  # Automobilista 2 Shared Memory reader ($pcars2$)
├── raceroom_reader.py              # RaceRoom Racing Experience Shared Memory reader ($R3E)
├── gt7_reader.py                   # Gran Turismo 7 PS5/PS4 UDP reader + pure-Python Salsa20 decryptor
├── forza_reader.py                 # Forza Motorsport & Horizon 5/6 UDP Dash reader (port 5300)
├── forza_db.py                     # Forza car & circuit lookup database
├── f1_reader.py                    # EA Sports F1 24 / F1 25 UDP reader (port 20777)
├── dirt_rally_reader.py            # DiRT Rally & DiRT Rally 2.0 Ego UDP reader (port 20778)
├── lap_recorder.py                 # Real-time lap segmentation, local JSON history & cloud sync
├── hd_recorder.py                  # MoTeC-grade HD recorder (.blap.gz Gzip-6, auto suspVel, offline resilience)
├── canonical_track.py              # Canonical circuit normalizer synced with BESTLAPS & Racelogic DB
├── lap_validity.py                 # FIA-style lap validity, off-track & pit-lap verification
├── incident_detector.py            # On-track incident & excursion detector
├── input_device_detector.py        # Automatic Wheel / Gamepad / Keyboard classifier
├── overlay_window.py               # Native WebView2 transparent in-game overlay subprocess host
├── overlay_telemetry_normalizer.py # Cross-sim telemetry normalization for overlays & HUDs
├── radar_engine.py                 # Real-time proximity radar engine
├── tournament_collision.py         # Tournament contact/collision detection & verification
├── tournament_dispatcher.py        # Live championship & tournament lap submission dispatcher
├── auto_updater.py                 # 5-stage atomic Windows auto-updater (progress UI, SHA-256, rollback, relaunch)
├── physical_telemetry/             # Real-world motorsport engine (Python 3.11+ asyncio)
│   ├── manager.py                  # Physical hardware & WebSocket command coordinator
│   ├── schema.py                   # Unified TelemetryFrame, VehicleProfile, SourceType & AlertEvent models
│   ├── fueltech_collector.py       # FuelTech FT450–FT700PLUS & FTCAN 2.0 collector/parser
│   ├── vbox_collector.py           # Racelogic VBOX HD2 / LapTimer / Video VBOX collector & .vbo parser
│   ├── obd_can_collector.py        # OBD-II / UDS / SAE J1939 / custom CAN .DBC collector
│   ├── racelogic_tracks.py         # 1,066-circuit Haversine matcher, WGS-84 & local metric (x, z) projection
│   ├── universal_importers.py      # Multi-format importer (.vbo, .gpx, .nmea, .ftlog, .csv)
│   ├── brand_plugins.py            # 22 OEM/ECU/Logger/Moto/Fleet brand plugins + FMS/ISOBUS PGN decoders
│   ├── hardware_drivers.py         # Serial, USB, CAN & BLE driver abstractions
│   ├── edge_math.py                # Real-time derived physical telemetry channels
│   ├── storage_security.py         # Local encryption & credential hygiene
│   ├── discovery_ota.py            # Hardware discovery & OTA helpers
│   └── mock_sandbox.py             # Isolated SANDBOX_TEST simulator for QA without hardware
├── assets/
│   ├── racelogic_tracks_index.json # Offline 1,066-circuit Racelogic GPS database (75 countries)
│   ├── favicon.ico                 # Official BESTLAPS Windows application icon
│   ├── logo-bestlaps-navbar.png    # Official BESTLAPS wordmark asset
│   └── *.jpg / *.png / Inter.ttf   # Simulator badges & bundled UI typography
├── tests/                          # Automated pytest verification suite
├── .github/workflows/release.yml   # GitHub Actions CI/CD Windows build & release pipeline
├── BestLapCollector.spec           # PyInstaller specification
├── version_info.txt                # Windows PE version metadata
├── sign_collector.ps1              # Authenticode signing helper script
├── PRIVACY.md                      # Privacy & SignPath.io code signing policy
└── LICENSE                         # MIT License
```

---

## Quick Start (End Users)

1. **Download:** Grab the latest signed Windows binary from **[https://bestlaps.pro](https://bestlaps.pro)** or directly at **[BestLapCollector.exe](https://bestlaps.pro/downloads/BestLapCollector.exe)**.
2. **Sign In:** Create your free account and log in at **[https://bestlaps.pro](https://bestlaps.pro)**.
3. **Launch Collector:** Run `BestLapCollector.exe` — it starts the local WebSocket bridge (`ws://localhost:8765`) and connects automatically to your BESTLAPS browser tab.
4. **Drive:** Open any of the 14 supported simulators (or connect FuelTech / VBOX / OBD-II hardware). Telemetry streams live at up to `360–400 Hz` and completed laps automatically appear in your **Garage**, **Studio PRO**, **3D Satellite Replay**, **BESTLAPS AI**, and **Rankings**.

---

## Developer Setup, Testing & Packaging

### Requirements
- **OS:** Windows 10 / 11 (required for simulator shared-memory readers & WebView2 overlays)
- **Python:** `3.11+` (recommended: `3.12`)

### 1. Run from Source
```powershell
git clone https://github.com/kareltlach/bestlaps-collector.git
cd bestlaps-collector

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python main.py
```

### 2. Run the Full Automated Test Suite (`pytest`)
```powershell
pip install pytest
pytest -v
```

| Test Module | Coverage |
| :--- | :--- |
| `tests/test_auto_updater.py` | Semver comparison, SHA-256 verification, 5-stage staging, cross-drive swap & `.bak` rollback |
| `tests/test_racelogic_gps_sync.py` | Offline 1,066-circuit Racelogic GPS matching, Haversine distance & WGS-84 to `(x, z)` projection |
| `tests/test_canonical_track.py` & `test_canonical_track.py` | Cross-simulator canonical circuit resolution & alias mapping |
| `tests/test_racing_line_continuity.py` | Racing line continuity & coordinate jump sanitization |
| `tests/test_lap_validity_and_xp.py` | FIA-grade lap validity, off-track checks & competitive XP integrity |
| `tests/test_lmu_ghost_lap_guard.py` | Le Mans Ultimate ghost-lap & session-transition guard |
| `tests/test_tournament_collision.py` | Live tournament contact/collision verification |
| `test_input_device_detector.py` | Steering Wheel vs Gamepad vs Keyboard classification |
| `test_overlay_normalizer.py` & `test_overlay_window.py` | Cross-sim HUD normalization & WebView2 overlay lifecycle |
| `test_radar_engine.py` | Nearby-car proximity radar & blind-spot geometry |

### 3. Build Standalone `BestLapCollector.exe` (PyInstaller)
```powershell
pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed `
  --name BestLapCollector `
  --add-data "assets;assets" `
  --icon "assets/favicon.ico" `
  --version-file "version_info.txt" `
  main.py
```

Output binary: `dist/BestLapCollector.exe` (also automated on every `v*` Git tag via [`.github/workflows/release.yml`](.github/workflows/release.yml)).

---

## Code Signing Policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.

---

## Privacy & Security

- **Telemetry Only:** Reads **only** real-time motorsport telemetry from supported simulators or explicitly connected physical hardware (speed, pedals, steering, tyres, suspension, GPS, lap/sector times).
- **Zero Intrusion:** Never accesses personal files, browser cookies, passwords, or unrelated processes, and never injects DLLs into games.
- **Local-First Bridge:** Streams locally over `ws://localhost:8765` with an explicit `Origin` allowlist restricted to `bestlaps.pro` and `localhost`.
- **Verifiable Releases:** Every release binary is verified against its published SHA-256 hash in [`collector-version.json`](https://bestlaps.pro/downloads/collector-version.json) before self-updating.
- See [PRIVACY.md](PRIVACY.md) for the full privacy and code signing statement.

---

## License & Official Links

- **License:** [MIT License](LICENSE) — Copyright (c) 2026 BESTLAPS
- **Official Platform:** [https://bestlaps.pro](https://bestlaps.pro)
- **GitHub Repository:** [https://github.com/kareltlach/bestlaps-collector](https://github.com/kareltlach/bestlaps-collector)
- **Support & Security Contact:** `bestlapsapp@gmail.com`
