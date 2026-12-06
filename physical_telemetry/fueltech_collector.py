"""
FuelTech PowerFT (FT450 / FT500 / FT550 / FT600 / FT700) & Peripherals Collector
(WB-O2 Nano/NanoPRO, EGT-4/8, GearController, BoostController, SwitchPanel, External Sensors).
Supports wired (USB/CAN-USB) and wireless (Bluetooth/BLE/Wi-Fi CAN Gateways) + Calibration Curves.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class CalibrationCurve:
    """Linear, polynomial or lookup-table calibration curve for external analog/CAN sensors."""

    channel: str
    kind: str = "linear"  # "linear" | "poly" | "lookup"
    scale: float = 1.0
    offset: float = 0.0
    coeffs: List[float] = field(default_factory=list)
    points: List[Tuple[float, float]] = field(default_factory=list)

    def apply(self, raw: float) -> float:
        if self.kind == "linear":
            return raw * self.scale + self.offset
        if self.kind == "poly" and self.coeffs:
            total = 0.0
            for power, c in enumerate(self.coeffs):
                total += c * (raw ** power)
            return total
        if self.kind == "lookup" and len(self.points) >= 2:
            pts = sorted(self.points, key=lambda p: p[0])
            if raw <= pts[0][0]:
                return pts[0][1]
            if raw >= pts[-1][0]:
                return pts[-1][1]
            for i in range(len(pts) - 1):
                x0, y0 = pts[i]
                x1, y1 = pts[i + 1]
                if x0 <= raw <= x1 and x1 != x0:
                    t = (raw - x0) / (x1 - x0)
                    return y0 + t * (y1 - y0)
        return raw


# FuelTech FTCAN 2.0 Standard Measure IDs -> Normalized BESTLAPS Studio PRO Channels
FTCAN_MEASURE_MAP: Dict[int, Tuple[str, float]] = {
    0x0002: ("throttle_pct", 0.1),
    0x0004: ("map_kpa", 0.1),  # converted to boost_bar when needed
    0x0006: ("iat_c", 0.1),
    0x0008: ("coolant_temp_c", 0.1),
    0x000A: ("oil_pressure_bar", 0.001),
    0x000C: ("fuel_pressure_bar", 0.001),
    0x000E: ("oil_temp_c", 0.1),
    0x0010: ("fuel_temp_c", 0.1),
    0x0012: ("gear", 1.0),
    0x0014: ("battery_v", 0.01),
    0x0016: ("wheel_speed_fl_kmh", 0.1),
    0x0018: ("wheel_speed_fr_kmh", 0.1),
    0x001A: ("wheel_speed_rl_kmh", 0.1),
    0x001C: ("wheel_speed_rr_kmh", 0.1),
    0x0020: ("rpm", 1.0),
    0x0022: ("ignition_timing_deg", 0.1),
    0x0024: ("inj_duty_a_pct", 0.1),
    0x0026: ("inj_duty_b_pct", 0.1),
    0x0028: ("lambda", 0.001),
    0x002A: ("lambda_b2", 0.001),
    0x002C: ("egt_1_c", 0.1),
    0x002E: ("egt_2_c", 0.1),
    0x0030: ("egt_3_c", 0.1),
    0x0032: ("egt_4_c", 0.1),
    0x0034: ("boost_target_bar", 0.001),
    0x0036: ("wastegate_pressure_bar", 0.001),
    0x0038: ("backpressure_bar", 0.001),
    0x003A: ("brake_pressure_bar", 0.1),
    0x003C: ("steering_deg", 0.1),
    0x0040: ("two_step_active", 1.0),
    0x0042: ("transbrake_active", 1.0),
    0x0044: ("nitro_stage_1", 1.0),
    0x0046: ("tc_slip_pct", 0.1),
    0x0048: ("ft_safety_cut", 1.0),
}

SUPPORTED_FT_MODELS = ["FT450", "FT500", "FT550", "FT600", "FT700"]
SUPPORTED_FT_PERIPHERALS = [
    "WB-O2 Nano",
    "WB-O2 NanoPRO",
    "EGT-4",
    "EGT-8",
    "GearController",
    "BoostController",
    "SwitchPanel",
    "External Analog Sensors",
]


class FuelTechCollector:
    """Decodes FTCAN 2.0 streams and manages FuelTech ECU + peripheral state & calibrations."""

    def __init__(self) -> None:
        self.connected: bool = False
        self.model: str = "FT600"
        self.transport: str = "can_usb"
        self.address: str = ""
        self.detected_peripherals: List[str] = []
        self.calibrations: Dict[str, CalibrationCurve] = {}
        self.active_alarms: List[str] = []

    def set_calibration(self, curve: CalibrationCurve) -> None:
        self.calibrations[curve.channel] = curve

    def decode_ftcan_packet(self, measure_id: int, raw_int16: int) -> Optional[Tuple[str, float]]:
        entry = FTCAN_MEASURE_MAP.get(measure_id)
        if not entry:
            return None
        ch_name, scale = entry
        val = raw_int16 * scale
        if ch_name in self.calibrations:
            val = self.calibrations[ch_name].apply(val)
        return (ch_name, round(val, 4))

    def get_status(self) -> Dict[str, Any]:
        return {
            "connected": self.connected,
            "model": self.model,
            "transport": self.transport,
            "address": self.address,
            "supported_models": SUPPORTED_FT_MODELS,
            "detected_peripherals": self.detected_peripherals,
            "calibrations_count": len(self.calibrations),
            "active_alarms": self.active_alarms,
        }
