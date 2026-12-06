"""
Isolated Sandbox Mock Services Suite (`environment = sandbox_test`, `is_simulated = True`).
Allows running FuelTech, Racelogic VBOX, OBD-II/UDS/J1939/CAN, and PS5/PC/Xbox mocks
simultaneously in parallel with anomaly injection and speed control — zero risk to production.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Dict, List, Set

from .schema import VehicleProfile


@dataclass
class SandboxConfig:
    active_mocks: Set[str] = field(default_factory=set)  # "fueltech" | "vbox" | "obd_can" | "sim_console"
    vehicle_profile: VehicleProfile = VehicleProfile.CAR
    hz: float = 20.0
    speed_multiplier: float = 1.0
    scenario: str = "interlagos_hotlap"  # "interlagos_hotlap" | "drag_pull" | "highway_truck" | "moto_track"
    inject_anomalies: Set[str] = field(default_factory=set)  # "overheat" | "low_oil" | "knock" | "gnss_loss" | "ft_cut"


class SandboxMockEngine:
    """Generates realistic synchronized multi-source telemetry frames in strict sandbox_test mode."""

    def __init__(self) -> None:
        self.cfg = SandboxConfig()
        self.running: bool = False
        self.paused: bool = False
        self.phase_s: float = 0.0
        self.lap_distance_m: float = 0.0
        self.lap_number: int = 1
        self.track_length_m: float = 4309.0  # Autódromo de Interlagos

    def step(self, dt_s: float) -> Dict[str, Dict[str, float]]:
        """Advances the synthetic physics clock and returns per-source channel dictionaries."""
        if not self.running or self.paused or not self.cfg.active_mocks:
            return {}

        eff_dt = dt_s * max(0.25, min(4.0, self.cfg.speed_multiplier))
        self.phase_s += eff_dt
        t = self.phase_s

        # Smooth track-like speed & throttle wave (65 km/h hairpins to 265 km/h main straight)
        wave = 0.5 + 0.5 * math.sin(t * 0.42)
        corner = math.sin(t * 0.85)
        speed_kmh = (
            180.0 + 95.0 * wave
            if self.cfg.scenario == "drag_pull"
            else 75.0 + 25.0 * wave
            if self.cfg.vehicle_profile == VehicleProfile.TRUCK
            else 82.0 + 178.0 * wave
        )
        self.lap_distance_m += (speed_kmh / 3.6) * eff_dt
        if self.lap_distance_m >= self.track_length_m:
            self.lap_distance_m -= self.track_length_m
            self.lap_number += 1

        gear = max(1, min(6, int(speed_kmh / 44.0) + 1))
        rpm_base = 1100.0 + (speed_kmh / (gear * 42.0)) * (
            2100.0 if self.cfg.vehicle_profile == VehicleProfile.TRUCK else 7200.0
        )
        rpm = min(9200.0, max(950.0, rpm_base + random.uniform(-45.0, 45.0)))
        throttle = max(0.0, min(100.0, 100.0 * (0.2 + 0.8 * max(0.0, math.cos(t * 0.42)))))
        brake = max(0.0, min(100.0, 100.0 * max(0.0, -math.cos(t * 0.42))))

        out: Dict[str, Dict[str, float]] = {}

        if "fueltech" in self.cfg.active_mocks:
            boost = max(-0.6, (throttle / 100.0) * 1.85 - 0.35)
            oil_p = 1.2 if "low_oil" in self.cfg.inject_anomalies else 4.2 + (rpm / 8000.0) * 1.4
            fuel_p = 2.1 if "low_fuel" in self.cfg.inject_anomalies else 3.8 + max(0.0, boost)
            water_t = 112.5 if "overheat" in self.cfg.inject_anomalies else 88.0 + 4.0 * wave
            oil_t = 136.0 if "overheat" in self.cfg.inject_anomalies else 104.0 + 6.0 * wave
            egt = 985.0 if "overheat" in self.cfg.inject_anomalies else 720.0 + 165.0 * (throttle / 100.0)
            out["fueltech"] = {
                "rpm": round(rpm, 1),
                "throttle_pct": round(throttle, 1),
                "map_kpa": round((1.0 + boost) * 101.3, 1),
                "boost_bar": round(boost, 3),
                "lambda": round(0.82 if boost > 0.5 else 0.98, 3),
                "oil_pressure_bar": round(oil_p, 2),
                "fuel_pressure_bar": round(fuel_p, 2),
                "coolant_temp_c": round(water_t, 1),
                "oil_temp_c": round(oil_t, 1),
                "iat_c": round(36.0 + 12.0 * wave, 1),
                "egt_1_c": round(egt, 1),
                "inj_duty_a_pct": round(min(96.0, 14.0 + (rpm / 8500.0) * 72.0), 1),
                "ignition_timing_deg": round(28.0 - max(0.0, boost) * 6.0, 1),
                "battery_v": 14.1,
                "gear": float(gear),
                "wheel_speed_fl_kmh": round(speed_kmh, 1),
                "wheel_speed_fr_kmh": round(speed_kmh, 1),
                "wheel_speed_rl_kmh": round(speed_kmh * (1.03 if throttle > 85 else 1.0), 1),
                "wheel_speed_rr_kmh": round(speed_kmh * (1.03 if throttle > 85 else 1.0), 1),
                "knock_retard_deg": 5.5 if "knock" in self.cfg.inject_anomalies else 0.0,
                "ft_safety_cut": 1.0 if "ft_cut" in self.cfg.inject_anomalies else 0.0,
                "two_step_active": 1.0 if (self.cfg.scenario == "drag_pull" and speed_kmh < 10) else 0.0,
            }

        if "vbox" in self.cfg.active_mocks:
            angle = (self.lap_distance_m / self.track_length_m) * 2.0 * math.pi
            lat = -23.70104 + 0.0042 * math.sin(angle)
            lon = -46.69702 + 0.0055 * math.cos(angle)
            sats = 3.0 if "gnss_loss" in self.cfg.inject_anomalies else 14.0
            out["vbox"] = {
                "gnss_lat": round(lat, 6),
                "gnss_lon": round(lon, 6),
                "gnss_alt_m": round(775.0 + 18.0 * math.sin(angle), 1),
                "gnss_sats": sats,
                "gnss_hdop": 2.9 if sats < 5 else 0.72,
                "gnss_heading_deg": round((math.degrees(angle) + 90.0) % 360.0, 1),
                "speed_kmh": round(speed_kmh, 1),
                "lat_g": round(1.45 * corner, 3),
                "long_g": round(0.65 * (throttle / 100.0) - 1.35 * (brake / 100.0), 3),
                "vert_g": round(1.0 + 0.06 * math.sin(t * 4.0), 3),
                "yaw_rate_dps": round(28.0 * corner, 2),
                "slip_angle_deg": round(3.8 * corner, 2),
                "lean_angle_deg": round(46.0 * corner, 1) if self.cfg.vehicle_profile == VehicleProfile.MOTORCYCLE else 0.0,
                "brake_pct": round(brake, 1),
            }

        if "obd_can" in self.cfg.active_mocks:
            out["obd_can"] = {
                "rpm": round(rpm, 1),
                "speed_kmh": round(speed_kmh, 1),
                "throttle_pct": round(throttle, 1),
                "engine_load_pct": round(min(100.0, 22.0 + throttle * 0.75), 1),
                "coolant_temp_c": 111.0 if "overheat" in self.cfg.inject_anomalies else 90.0,
                "iat_c": 38.0,
                "maf_gs": round(12.0 + (rpm / 7500.0) * 195.0, 1),
                "stft_b1_pct": round(random.uniform(-2.5, 2.5), 2),
                "ltft_b1_pct": 1.2,
                "battery_v": 13.9,
                "steering_deg": round(95.0 * corner, 1),
                "fuel_rate_lph": round(28.0 + 14.0 * wave, 1) if self.cfg.vehicle_profile == VehicleProfile.TRUCK else round(14.0 + 18.0 * wave, 1),
            }

        if "sim_console" in self.cfg.active_mocks:
            out["sim_console"] = {
                "sim_ref_speed_kmh": round(speed_kmh + 3.2, 1),
                "sim_delta_s": round(-0.24 * math.sin(t * 0.3), 3),
            }

        return out

    def get_status(self) -> Dict[str, object]:
        return {
            "running": self.running,
            "paused": self.paused,
            "active_mocks": sorted(list(self.cfg.active_mocks)),
            "vehicle_profile": self.cfg.vehicle_profile.value,
            "hz": self.cfg.hz,
            "speed_multiplier": self.cfg.speed_multiplier,
            "scenario": self.cfg.scenario,
            "inject_anomalies": sorted(list(self.cfg.inject_anomalies)),
            "lap_number": self.lap_number,
            "lap_distance_m": round(self.lap_distance_m, 1),
        }
