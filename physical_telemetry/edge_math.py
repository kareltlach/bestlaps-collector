"""
Edge Filtering, Math Channels (Studio PRO compatible), Vehicle State Machine,
and Real-Time Rule & Anomaly Detection Engine.
"""

from __future__ import annotations

import math
import time
from typing import Dict, List, Optional, Tuple

from .schema import AlertEvent, AlertSeverity, VehicleProfile, VehicleState

# Physical sanity bounds per normalized channel
SANITY_BOUNDS: Dict[str, Tuple[float, float]] = {
    "rpm": (0.0, 22000.0),
    "speed_kmh": (0.0, 480.0),
    "throttle_pct": (0.0, 100.0),
    "brake_pct": (0.0, 100.0),
    "coolant_temp_c": (-40.0, 160.0),
    "oil_temp_c": (-40.0, 190.0),
    "iat_c": (-40.0, 150.0),
    "oil_pressure_bar": (0.0, 15.0),
    "fuel_pressure_bar": (0.0, 2500.0),
    "map_kpa": (0.0, 600.0),
    "boost_bar": (-1.1, 6.0),
    "lambda": (0.4, 2.5),
    "afr": (6.0, 35.0),
    "battery_v": (0.0, 36.0),
    "egt_1_c": (0.0, 1300.0),
    "lat_g": (-6.0, 6.0),
    "long_g": (-6.0, 6.0),
    "vert_g": (-6.0, 6.0),
    "lean_angle_deg": (-75.0, 75.0),
    "steering_deg": (-900.0, 900.0),
}


class EdgeFilterAndMath:
    """Applies physical sanity checks, optional EMA smoothing, and computes derived math channels."""

    def __init__(self, ema_alpha: float = 0.65) -> None:
        self.ema_alpha = max(0.05, min(1.0, ema_alpha))
        self._ema_state: Dict[str, float] = {}
        self.dropped_outliers: int = 0

    def filter_channels(self, channels: Dict[str, float], smooth_keys: Optional[set] = None) -> Dict[str, float]:
        cleaned: Dict[str, float] = {}
        smooth = smooth_keys or {"lat_g", "long_g", "vert_g", "lambda", "boost_bar"}
        for key, raw_val in channels.items():
            if not isinstance(raw_val, (int, float)) or not math.isfinite(raw_val):
                self.dropped_outliers += 1
                continue
            val = float(raw_val)
            bounds = SANITY_BOUNDS.get(key)
            if bounds and (val < bounds[0] or val > bounds[1]):
                self.dropped_outliers += 1
                continue
            if key in smooth:
                prev = self._ema_state.get(key, val)
                val = self.ema_alpha * val + (1.0 - self.ema_alpha) * prev
                self._ema_state[key] = val
            cleaned[key] = round(val, 4)
        return cleaned

    def compute_math_channels(
        self,
        ch: Dict[str, float],
        profile: VehicleProfile = VehicleProfile.CAR,
    ) -> Dict[str, float]:
        derived: Dict[str, float] = {}

        # 1. Combined G-Sum (Friction Circle utilization)
        lat_g = ch.get("lat_g")
        long_g = ch.get("long_g")
        if lat_g is not None and long_g is not None:
            derived["math_g_sum"] = round(math.hypot(lat_g, long_g), 3)

        # 2. Lambda <-> AFR cross-derivation (Gasoline stoich 14.7)
        if "lambda" in ch and "afr" not in ch:
            derived["afr"] = round(ch["lambda"] * 14.7, 2)
        elif "afr" in ch and "lambda" not in ch and ch["afr"] > 0:
            derived["lambda"] = round(ch["afr"] / 14.7, 3)

        # 3. Wheel Slip Ratio (Front vs Rear driven wheels)
        v_fl = ch.get("wheel_speed_fl_kmh")
        v_fr = ch.get("wheel_speed_fr_kmh")
        v_rl = ch.get("wheel_speed_rl_kmh")
        v_rr = ch.get("wheel_speed_rr_kmh")
        if None not in (v_fl, v_fr, v_rl, v_rr):
            front_avg = (v_fl + v_fr) * 0.5  # type: ignore[operator]
            rear_avg = (v_rl + v_rr) * 0.5  # type: ignore[operator]
            ref = max(front_avg, 5.0)
            derived["math_slip_ratio_pct"] = round(((rear_avg - front_avg) / ref) * 100.0, 2)

        # 4. Gear estimation from RPM / Speed ratio when ECU doesn't report gear
        rpm = ch.get("rpm", 0.0)
        spd = ch.get("speed_kmh", 0.0)
        if "gear" not in ch and rpm > 900 and spd > 5:
            ratio = rpm / spd
            thresholds = (
                [140, 95, 70, 54, 43, 35]
                if profile == VehicleProfile.MOTORCYCLE
                else [120, 78, 55, 42, 33, 26]
            )
            est_gear = 6
            for idx, th in enumerate(thresholds, start=1):
                if ratio >= th:
                    est_gear = idx
                    break
            derived["math_gear_est"] = float(est_gear)

        # 5. Oil - Coolant Delta-T
        if "oil_temp_c" in ch and "coolant_temp_c" in ch:
            derived["math_oil_water_delta_c"] = round(ch["oil_temp_c"] - ch["coolant_temp_c"], 2)

        # 6. Estimated Power (HP) from MAF or MAP+RPM volumetric approximation
        if "maf_gs" in ch and ch["maf_gs"] > 0:
            derived["math_power_hp_est"] = round(ch["maf_gs"] * 1.25, 1)
        elif "map_kpa" in ch and rpm > 1000:
            # Simple 2.0L VE=0.88 approximation when MAF is absent
            derived["math_power_hp_est"] = round((ch["map_kpa"] / 101.3) * (rpm / 6500.0) * 185.0, 1)

        return derived


class VehicleStateMachine:
    """Infers operational state (standby, idle, pit_lane, on_track, drag_pull, highway, braking_cornering)."""

    def evaluate(self, ch: Dict[str, float]) -> VehicleState:
        rpm = ch.get("rpm", 0.0)
        spd = ch.get("speed_kmh", 0.0)
        tps = ch.get("throttle_pct", 0.0)
        lat_g = abs(ch.get("lat_g", 0.0))
        long_g = ch.get("long_g", 0.0)
        two_step = ch.get("two_step_active", 0.0)

        if rpm < 300:
            return VehicleState.STANDBY
        if spd < 3.0 and two_step < 0.5:
            return VehicleState.IDLE
        if two_step >= 0.5 or (tps > 85.0 and long_g > 0.55 and lat_g < 0.25):
            return VehicleState.DRAG_PULL
        if 3.0 <= spd <= 62.0 and lat_g < 0.35 and tps < 45.0:
            return VehicleState.PIT_LANE
        if lat_g >= 0.55 or long_g <= -0.55:
            return VehicleState.BRAKING_CORNERING
        if spd > 62.0 and (lat_g >= 0.25 or tps > 70.0):
            return VehicleState.ON_TRACK
        return VehicleState.HIGHWAY


class RuleAnomalyEngine:
    """Evaluates configurable real-time mechanical, safety and GNSS anomaly rules."""

    def __init__(self) -> None:
        self._last_fired: Dict[str, float] = {}
        self.cooldown_s: float = 4.0

    def _can_fire(self, code: str) -> bool:
        now = time.monotonic()
        if now - self._last_fired.get(code, 0.0) >= self.cooldown_s:
            self._last_fired[code] = now
            return True
        return False

    def evaluate(self, ch: Dict[str, float], source: str) -> List[AlertEvent]:
        alerts: List[AlertEvent] = []
        ts_id = int(time.time() * 1000)

        def add(code: str, sev: AlertSeverity, title: str, msg: str, chan: str, val: float, th: float) -> None:
            if self._can_fire(code):
                alerts.append(
                    AlertEvent(
                        id=f"{code}-{ts_id}",
                        code=code,
                        severity=sev,
                        title=title,
                        message=msg,
                        source=source,
                        channel=chan,
                        value=round(val, 2),
                        threshold=th,
                    )
                )

        if ch.get("coolant_temp_c", 0.0) >= 108.0:
            add("OVERHEAT_WATER", AlertSeverity.CRITICAL, "Superaquecimento Água",
                f"Temperatura da água em {ch['coolant_temp_c']:.1f}°C (limite 108°C).",
                "coolant_temp_c", ch["coolant_temp_c"], 108.0)

        if ch.get("oil_temp_c", 0.0) >= 132.0:
            add("OVERHEAT_OIL", AlertSeverity.CRITICAL, "Superaquecimento Óleo",
                f"Temperatura do óleo em {ch['oil_temp_c']:.1f}°C (limite 132°C).",
                "oil_temp_c", ch["oil_temp_c"], 132.0)

        if ch.get("rpm", 0.0) > 2500 and 0.0 < ch.get("oil_pressure_bar", 99.0) < 1.6:
            add("LOW_OIL_PRESS", AlertSeverity.CRITICAL, "Queda de Pressão de Óleo",
                f"Pressão de óleo crítica ({ch['oil_pressure_bar']:.2f} bar) acima de 2500 RPM!",
                "oil_pressure_bar", ch["oil_pressure_bar"], 1.6)

        if ch.get("boost_bar", 0.0) > 0.8 and 0.0 < ch.get("fuel_pressure_bar", 99.0) < 2.8:
            add("LOW_FUEL_PRESS", AlertSeverity.CRITICAL, "Falta de Pressão de Combustível",
                f"Pressão de combustível baixa ({ch['fuel_pressure_bar']:.2f} bar) sob carga/boost!",
                "fuel_pressure_bar", ch["fuel_pressure_bar"], 2.8)

        if ch.get("egt_1_c", 0.0) >= 960.0:
            add("HIGH_EGT", AlertSeverity.WARNING, "EGT Elevado",
                f"Temperatura de escape (EGT) em {ch['egt_1_c']:.0f}°C.",
                "egt_1_c", ch["egt_1_c"], 960.0)

        if ch.get("rpm", 0.0) >= 8600.0:
            add("OVER_REV", AlertSeverity.WARNING, "Alerta de Over-Rev",
                f"Rotação atingiu {ch['rpm']:.0f} RPM.",
                "rpm", ch["rpm"], 8600.0)

        if ch.get("knock_retard_deg", 0.0) >= 4.0:
            add("KNOCK_DETECTED", AlertSeverity.CRITICAL, "Detonação (Knock) Detectada",
                f"Atraso de ponto por knock em {ch['knock_retard_deg']:.1f}°.",
                "knock_retard_deg", ch["knock_retard_deg"], 4.0)

        if ch.get("ft_safety_cut", 0.0) >= 0.5:
            add("FT_SAFETY_CUT", AlertSeverity.CRITICAL, "Corte de Segurança FuelTech",
                "ECU FuelTech acionou proteção/corte de segurança ativo.",
                "ft_safety_cut", 1.0, 0.5)

        if "gnss_sats" in ch and ch["gnss_sats"] < 5:
            add("GNSS_WEAK_FIX", AlertSeverity.WARNING, "Sinal GNSS Fraco",
                f"Apenas {int(ch['gnss_sats'])} satélites visíveis no VBOX.",
                "gnss_sats", ch["gnss_sats"], 5.0)

        return alerts
