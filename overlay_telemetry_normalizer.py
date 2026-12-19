"""
Universal 18-Overlay Telemetry Normalizer for BESTLAPS Collector (All 14+ Simulators).

Ensures every one of the 18 overlays receives complete, finite (NaN-free) fields
across PC, Xbox, and PS5 simulators - computing derived values (G-Force, brake temps,
fuel/lap, pit window, speed trap, max RPM, stint history, trail braking) whenever a
simulator or console UDP stream omits a raw sensor.
"""

from __future__ import annotations

import math
import time
from typing import Any


def _finite(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _norm_pedal_pct(raw: Any) -> float:
    """Normalize pedal input to 0..100 percentage (handles both 0..1 and 0..100 inputs)."""
    v = _finite(raw, 0.0)
    if v < 0.0:
        return 0.0
    if 0.0 < v <= 1.0:
        v = v * 100.0
    return max(0.0, min(100.0, v))
def _norm_quad(raw: Any, default: float) -> list[float]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 4:
        return [round(_finite(raw[i], default), 2) for i in range(4)]
    return [default, default, default, default]


class OverlayTelemetryNormalizer:
    """Stateful per-session normalizer for all 18 BESTLAPS overlays."""

    def __init__(self) -> None:
        self._session_key: str = ""
        self._last_ts: float = 0.0
        self._last_speed_ms: float = 0.0
        self._peak_rpm: float = 7500.0
        self._speed_trap_kmh: float = 0.0
        self._last_lap: int = 0
        self._lap_start_fuel: float | None = None
        self._fuel_per_lap: float = 2.4
        self._est_brake_temp: float = 220.0
        self._stint_history: list[dict[str, Any]] = []

    def reset(self) -> None:
        self._last_ts = 0.0
        self._last_speed_ms = 0.0
        self._peak_rpm = 7500.0
        self._speed_trap_kmh = 0.0
        self._last_lap = 0
        self._lap_start_fuel = None
        self._fuel_per_lap = 2.4
        self._est_brake_temp = 220.0
        self._stint_history = []

    def normalize(self, live: dict[str, Any], now_ts: float | None = None) -> dict[str, Any]:
        """Enrich and sanitize a live telemetry dict in-place for all 18 overlays."""
        if not isinstance(live, dict):
            return {}

        game = str(live.get("game") or "SIM").strip()
        track = str(live.get("track") or "").strip()
        car = str(live.get("car") or "").strip()
        key = f"{game}|{track}|{car}"
        if key != self._session_key:
            self._session_key = key
            self.reset()

        ts = now_ts if now_ts is not None else time.perf_counter()
        dt = max(0.005, min(0.5, ts - self._last_ts)) if self._last_ts > 0 else 0.05
        self._last_ts = ts

        raw_pt = live.get("point")
        pt: Dict[str, Any] = dict(raw_pt) if isinstance(raw_pt, dict) else {}

        # 1. Core inputs & Cockpit (Painel do Carro, Input Trace, Pedais & Volante)
        speed_kmh = max(0.0, _finite(pt.get("speed", live.get("speed", 0.0)), 0.0))
        speed_ms = speed_kmh / 3.6
        rpm = max(0.0, _finite(pt.get("rpm", live.get("rpm", 0.0)), 0.0))
        raw_max_rpm = _finite(live.get("maxRpm", pt.get("maxRpm", 0.0)), 0.0)
        if raw_max_rpm > 2000.0:
            self._peak_rpm = max(self._peak_rpm, raw_max_rpm)
        elif rpm > self._peak_rpm:
            self._peak_rpm = rpm
        max_rpm = max(3000.0, self._peak_rpm)
        rpm_pct = max(0.0, min(1.0, rpm / max_rpm))

        gas_pct = _norm_pedal_pct(pt.get("gas", pt.get("throttle", live.get("gas", live.get("throttle", 0.0)))))
        brake_pct = _norm_pedal_pct(pt.get("brake", live.get("brake", 0.0)))
        clutch_pct = _norm_pedal_pct(pt.get("clutch", live.get("clutch", 0.0)))
        brake_norm = brake_pct / 100.0
        raw_steer = _finite(pt.get("steer", live.get("steer", 0.0)), 0.0)
        # Convert recorded degrees (e.g. -270..+270) proportionally to [-1..1] instead of clipping at ±1°!
        steer = max(-1.0, min(1.0, raw_steer / 270.0 if abs(raw_steer) > 1.25 else raw_steer))
        gear = int(_finite(pt.get("gear", live.get("gear", 0)), 0))

        # 2. G-Force (derived from Δv/Δt and speed*steer if simulator omits native G sensors)
        raw_g_long = pt.get("gLong", live.get("gLong"))
        raw_g_lat = pt.get("gLat", live.get("gLat"))
        if raw_g_long is not None and math.isfinite(_finite(raw_g_long, float("nan"))):
            g_long = _finite(raw_g_long, 0.0)
        else:
            g_long = max(-5.5, min(3.5, (speed_ms - self._last_speed_ms) / dt / 9.81))
        if raw_g_lat is not None and math.isfinite(_finite(raw_g_lat, float("nan"))):
            g_lat = _finite(raw_g_lat, 0.0)
        else:
            g_lat = max(-5.0, min(5.0, (speed_kmh / 110.0) * steer * 1.8))
        self._last_speed_ms = speed_ms

        # 3. Trail Braking (overlap of brake + steering input)
        trail_braking = round(min(1.0, brake_norm * abs(steer) * 2.2), 3)

        # 4. Speed Trap (session peak speed)
        if speed_kmh > self._speed_trap_kmh:
            self._speed_trap_kmh = speed_kmh

        # 5. Tyres PSI & Brake Temps (thermal model fallback when sim omits brake temp)
        tyre_psi = _norm_quad(pt.get("tyrePressure", live.get("tyrePressure")), 27.5)
        tyre_temp = _norm_quad(pt.get("tyreTemp", live.get("tyreTemp")), 82.0)
        raw_brake_temp = pt.get("brakeTemp", live.get("brakeTemp"))
        if isinstance(raw_brake_temp, (list, tuple)) and len(raw_brake_temp) >= 4:
            brake_temp = _norm_quad(raw_brake_temp, 260.0)
        else:
            heat = brake_norm * speed_kmh * 0.45 * dt
            cool = max(0.0, (self._est_brake_temp - 180.0) * 0.12 * dt)
            self._est_brake_temp = max(180.0, min(880.0, self._est_brake_temp + heat - cool))
            b_val = round(self._est_brake_temp, 1)
            brake_temp = [b_val, b_val, round(b_val * 0.9, 1), round(b_val * 0.9, 1)]

        # 6. Fuel, Pit Window & Stint History
        lap = max(1, int(_finite(live.get("lap", 1), 1)))
        fuel = max(0.0, _finite(pt.get("fuel", live.get("fuel", 24.0)), 24.0))
        if self._lap_start_fuel is None:
            self._lap_start_fuel = fuel
        if lap > self._last_lap and self._last_lap > 0:
            used = (self._lap_start_fuel or fuel) - fuel
            if 0.2 <= used <= 15.0:
                self._fuel_per_lap = round(self._fuel_per_lap * 0.6 + used * 0.4, 2)
            self._lap_start_fuel = fuel
            last_ms = int(_finite(live.get("lastLapMs", live.get("currentTimeMs", 0)), 0))
            if last_ms > 1000:
                self._stint_history.append({
                    "lap": self._last_lap,
                    "timeMs": last_ms,
                    "valid": bool(live.get("isValidLap", True)),
                })
                self._stint_history = self._stint_history[-10:]
        self._last_lap = lap

        fuel_laps_left = round(fuel / max(0.3, self._fuel_per_lap), 1)
        pit_window_open = fuel_laps_left <= 3.0

        # 7. Weather & Track + Session Status
        air_temp = round(_finite(live.get("airTemp", 24.0), 24.0), 1)
        road_temp = round(_finite(live.get("roadTemp", 31.0), 31.0), 1)
        if air_temp <= 0.0:
            air_temp = 24.0
        if road_temp <= 0.0:
            road_temp = 31.0

        # Populate normalized fields on both top-level `live` and `live["point"]`
        live["maxRpm"] = round(max_rpm, 0)
        live["rpmPct"] = round(rpm_pct, 3)
        live["speedTrapKmh"] = round(self._speed_trap_kmh, 1)
        live["fuelPerLap"] = round(self._fuel_per_lap, 2)
        live["fuelLapsRemaining"] = fuel_laps_left
        live["pitWindowOpen"] = pit_window_open
        live["airTemp"] = air_temp
        live["roadTemp"] = road_temp
        live["stintHistory"] = list(self._stint_history)
        live["sessionType"] = str(live.get("sessionType") or "PRACTICE")
        live.setdefault("nearby_cars", [])
        live.setdefault("radar_alert", "FREE")

        if isinstance(raw_pt, dict):
            pt["speed"] = round(speed_kmh, 1)
            pt["rpm"] = round(rpm, 0)
            pt["gear"] = gear
            pt["gas"] = round(gas_pct, 1)
            pt["throttle"] = round(gas_pct, 1)
            pt["brake"] = round(brake_pct, 1)
            pt["clutch"] = round(clutch_pct, 1)
            pt["steer"] = round(steer, 3)
            pt["steerDeg"] = round(raw_steer if abs(raw_steer) > 1.25 else steer * 270.0, 2)
            pt["gLat"] = round(g_lat, 2)
            pt["gLong"] = round(g_long, 2)
            pt["trailBraking"] = trail_braking
            pt["fuel"] = round(fuel, 2)
            pt["tyrePressure"] = tyre_psi
            pt["tyreTemp"] = tyre_temp
            pt["brakeTemp"] = brake_temp
            live["point"] = pt

        return live
