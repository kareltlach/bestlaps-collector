# BESTLAPS Telemetry Collector

Open-source real-time telemetry collector for **BESTLAPS** (https://bestlaps.vercel.app).

Reads shared memory (Windows) or local UDP telemetry from 10 Sim Racing titles at 100 Hz (360 Hz for iRacing) with **0% GPU impact** and streams it locally to your browser via `ws://localhost:8765`.

## Supported Simulators
- Assetto Corsa Competizione (ACC)
- Assetto Corsa (AC)
- Le Mans Ultimate (LMU)
- iRacing (360 Hz)
- Automobilista 2 (AMS2)
- Gran Turismo 7 (GT7 — PS5/PS4 UDP)
- Forza Horizon 5 & 6 (UDP)
- Forza Motorsport (UDP)
- F1 24 / F1 25 (UDP)
- RaceRoom Racing Experience (R3E)

## Code Signing Policy
Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

## Privacy & Security
- Reads **only** simulator telemetry (speed, pedals, steering, tyres, lap times).
- Never accesses personal files, passwords, or unrelated processes.
- WebSocket server binds strictly to `localhost:8765` with an explicit Origin allowlist.
- See [PRIVACY.md](PRIVACY.md) for full details.
