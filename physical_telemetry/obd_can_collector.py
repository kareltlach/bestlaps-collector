"""
Universal OBD-II (SAE J1979), UDS (ISO 14229), J1939 (Heavy Vehicles/Trucks),
Motorcycle CAN/IMU, and Passive CAN/CAN-FD (.dbc) Collector.
Supports wired (USB/Serial, CAN-USB) and wireless (Bluetooth RFCOMM, BLE, Wi-Fi TCP/UDP).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass
class PidDefinition:
    pid: int
    channel: str
    priority: int  # 1 = high freq (RPM/TPS/VSS/MAP), 2 = medium, 3 = slow (temps/baro)
    decoder: Callable[[bytes], float]


# Comprehensive SAE J1979 Mode 01 PID table (cars, motorcycles, light trucks)
STANDARD_OBD_PIDS: Dict[int, PidDefinition] = {
    0x04: PidDefinition(0x04, "engine_load_pct", 2, lambda b: b[0] * 100.0 / 255.0),
    0x05: PidDefinition(0x05, "coolant_temp_c", 3, lambda b: b[0] - 40.0),
    0x06: PidDefinition(0x06, "stft_b1_pct", 2, lambda b: (b[0] - 128) * 100.0 / 128.0),
    0x07: PidDefinition(0x07, "ltft_b1_pct", 3, lambda b: (b[0] - 128) * 100.0 / 128.0),
    0x08: PidDefinition(0x08, "stft_b2_pct", 2, lambda b: (b[0] - 128) * 100.0 / 128.0),
    0x09: PidDefinition(0x09, "ltft_b2_pct", 3, lambda b: (b[0] - 128) * 100.0 / 128.0),
    0x0A: PidDefinition(0x0A, "fuel_pressure_bar", 2, lambda b: (b[0] * 3.0) / 100.0),
    0x0B: PidDefinition(0x0B, "map_kpa", 1, lambda b: float(b[0])),
    0x0C: PidDefinition(0x0C, "rpm", 1, lambda b: ((b[0] << 8) | b[1]) / 4.0),
    0x0D: PidDefinition(0x0D, "speed_kmh", 1, lambda b: float(b[0])),
    0x0E: PidDefinition(0x0E, "ignition_timing_deg", 1, lambda b: b[0] / 2.0 - 64.0),
    0x0F: PidDefinition(0x0F, "iat_c", 3, lambda b: b[0] - 40.0),
    0x10: PidDefinition(0x10, "maf_gs", 1, lambda b: ((b[0] << 8) | b[1]) / 100.0),
    0x11: PidDefinition(0x11, "throttle_pct", 1, lambda b: b[0] * 100.0 / 255.0),
    0x1F: PidDefinition(0x1F, "engine_runtime_s", 3, lambda b: float((b[0] << 8) | b[1])),
    0x21: PidDefinition(0x21, "dist_mil_on_km", 3, lambda b: float((b[0] << 8) | b[1])),
    0x22: PidDefinition(0x22, "fuel_rail_rel_bar", 2, lambda b: (((b[0] << 8) | b[1]) * 0.079) / 100.0),
    0x23: PidDefinition(0x23, "fuel_rail_gauge_bar", 2, lambda b: (((b[0] << 8) | b[1]) * 10.0) / 100.0),
    0x2C: PidDefinition(0x2C, "egr_cmd_pct", 3, lambda b: b[0] * 100.0 / 255.0),
    0x2F: PidDefinition(0x2F, "fuel_level_pct", 3, lambda b: b[0] * 100.0 / 255.0),
    0x33: PidDefinition(0x33, "baro_kpa", 3, lambda b: float(b[0])),
    0x3C: PidDefinition(0x3C, "cat_temp_b1s1_c", 3, lambda b: ((b[0] << 8) | b[1]) / 10.0 - 40.0),
    0x42: PidDefinition(0x42, "battery_v", 3, lambda b: ((b[0] << 8) | b[1]) / 1000.0),
    0x44: PidDefinition(0x44, "lambda", 1, lambda b: (((b[0] << 8) | b[1]) * 2.0) / 65536.0),
    0x46: PidDefinition(0x46, "ambient_temp_c", 3, lambda b: b[0] - 40.0),
    0x49: PidDefinition(0x49, "accel_pedal_d_pct", 1, lambda b: b[0] * 100.0 / 255.0),
    0x5C: PidDefinition(0x5C, "oil_temp_c", 3, lambda b: b[0] - 40.0),
    0x62: PidDefinition(0x62, "actual_torque_pct", 2, lambda b: float(b[0] - 125)),
}

# SAE J1939 PGN/SPN decoders for Heavy Vehicles / Trucks
J1939_PGN_DECODERS: Dict[int, Callable[[bytes], Dict[str, float]]] = {
    # EEC1 (61444): Engine Speed (SPN 190) & Actual Engine Torque % (SPN 513)
    61444: lambda d: {
        "rpm": ((d[4] << 8) | d[3]) * 0.125 if len(d) >= 5 else 0.0,
        "actual_torque_pct": float(d[2] - 125) if len(d) >= 3 else 0.0,
    },
    # CCVS (65265): Wheel-Based Vehicle Speed (SPN 84)
    65265: lambda d: {
        "speed_kmh": ((d[2] << 8) | d[1]) / 256.0 if len(d) >= 3 else 0.0,
    },
    # ET1 (65262): Coolant Temp (SPN 110), Fuel Temp (SPN 174), Oil Temp (SPN 175)
    65262: lambda d: {
        "coolant_temp_c": float(d[0] - 40) if len(d) >= 1 else 0.0,
        "fuel_temp_c": float(d[1] - 40) if len(d) >= 2 else 0.0,
        "oil_temp_c": (((d[3] << 8) | d[2]) * 0.03125 - 273.0) if len(d) >= 4 else 0.0,
    },
    # EFL/P1 (65263): Fuel Delivery Pressure (SPN 94) & Engine Oil Pressure (SPN 100)
    65263: lambda d: {
        "fuel_pressure_bar": (d[0] * 4.0) / 100.0 if len(d) >= 1 else 0.0,
        "oil_pressure_bar": (d[3] * 4.0) / 100.0 if len(d) >= 4 else 0.0,
    },
    # LFE (65266): Fuel Rate L/h (SPN 183)
    65266: lambda d: {
        "fuel_rate_lph": (((d[1] << 8) | d[0]) * 0.05) if len(d) >= 2 else 0.0,
    },
}

# Brand-specific UDS (ISO 14229) DID registries (extensible via OTA JSON)
BRAND_UDS_MAPS: Dict[str, Dict[int, str]] = {
    "vag": {0xF40C: "rpm", 0x1014: "oil_temp_c", 0x1022: "trans_temp_c"},
    "bmw": {0x5801: "oil_temp_c", 0x5802: "oil_pressure_bar", 0x5820: "steering_deg"},
    "toyota": {0x0101: "oil_temp_c", 0x0102: "trans_temp_c", 0x0110: "brake_pressure_bar"},
    "ford": {0x032B: "oil_temp_c", 0x1E1C: "boost_bar", 0x115A: "trans_temp_c"},
    "honda": {0x2010: "oil_temp_c", 0x2018: "knock_retard_deg"},
    "ducati_moto": {0x3001: "lean_angle_deg", 0x3002: "tc_intervention_pct", 0x3003: "gear"},
}


@dataclass
class DbcSignal:
    name: str
    start_bit: int
    length: int
    scale: float
    offset: float
    is_signed: bool = False


class LightweightDbcParser:
    """Zero-dependency passive CAN/CAN-FD .dbc parser for high-frequency frames."""

    _BO_RE = re.compile(r"^BO_\s+(\d+)\s+(\w+)\s*:\s*(\d+)")
    _SG_RE = re.compile(
        r"^\s+SG_\s+(\w+)\s*:\s*(\d+)\|(\d+)@([01])([+-])\s*\(([^,]+),([^)]+)\)"
    )

    def __init__(self) -> None:
        self.messages: Dict[int, List[DbcSignal]] = {}

    def load_text(self, dbc_text: str) -> int:
        current_id: Optional[int] = None
        count = 0
        for line in dbc_text.splitlines():
            m_bo = self._BO_RE.match(line.strip())
            if m_bo:
                current_id = int(m_bo.group(1))
                self.messages.setdefault(current_id, [])
                continue
            if current_id is not None:
                m_sg = self._SG_RE.match(line)
                if m_sg:
                    sig = DbcSignal(
                        name=m_sg.group(1).lower(),
                        start_bit=int(m_sg.group(2)),
                        length=int(m_sg.group(3)),
                        scale=float(m_sg.group(6)),
                        offset=float(m_sg.group(7)),
                        is_signed=m_sg.group(5) == "-",
                    )
                    self.messages[current_id].append(sig)
                    count += 1
        return count

    def decode_frame(self, arb_id: int, data: bytes) -> Dict[str, float]:
        sigs = self.messages.get(arb_id)
        if not sigs:
            return {}
        raw_int = int.from_bytes(data, byteorder="little", signed=False)
        out: Dict[str, float] = {}
        for s in sigs:
            mask = (1 << s.length) - 1
            val = (raw_int >> s.start_bit) & mask
            if s.is_signed and (val & (1 << (s.length - 1))):
                val -= 1 << s.length
            out[s.name] = round(val * s.scale + s.offset, 4)
        return out


def parse_supported_pid_bitmask(base_pid: int, payload: bytes) -> List[int]:
    """Decodes SAE J1979 Mode 01 supported PID bitmasks (0x00, 0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0)."""
    if len(payload) < 4:
        return []
    mask = int.from_bytes(payload[:4], "big")
    supported: List[int] = []
    for bit in range(32):
        if mask & (1 << (31 - bit)):
            supported.append(base_pid + bit + 1)
    return supported


def decode_obd_dtc(two_bytes: bytes) -> Optional[str]:
    """Decodes a 2-byte OBD-II DTC into standard P/C/B/UXXXX format."""
    if len(two_bytes) < 2 or (two_bytes[0] == 0 and two_bytes[1] == 0):
        return None
    prefixes = ["P", "C", "B", "U"]
    p = prefixes[(two_bytes[0] >> 6) & 0x03]
    d1 = (two_bytes[0] >> 4) & 0x03
    d2 = two_bytes[0] & 0x0F
    d3 = (two_bytes[1] >> 4) & 0x0F
    d4 = two_bytes[1] & 0x0F
    return f"{p}{d1}{d2:X}{d3:X}{d4:X}"


class ObdCanCollector:
    """Manages OBD-II/UDS/J1939/CAN-DBC connection state, baud negotiation, and DTC reading."""

    BAUD_CANDIDATES = [2000000, 1000000, 500000, 230400, 115200, 38400]

    def __init__(self) -> None:
        self.connected: bool = False
        self.transport: str = "usb_serial"
        self.address: str = ""
        self.negotiated_baud: int = 115200
        self.supported_pids: List[int] = []
        self.dtc_codes: List[Dict[str, Any]] = []
        self.dbc_parser = LightweightDbcParser()
        self.loaded_dbc_name: Optional[str] = None
        self.brand_map: str = "generic"

    def load_dbc(self, name: str, content: str) -> int:
        count = self.dbc_parser.load_text(content)
        self.loaded_dbc_name = name
        return count

    def get_status(self) -> Dict[str, Any]:
        return {
            "connected": self.connected,
            "transport": self.transport,
            "address": self.address,
            "negotiated_baud": self.negotiated_baud,
            "supported_pids_count": len(self.supported_pids),
            "loaded_dbc": self.loaded_dbc_name,
            "brand_map": self.brand_map,
            "dtc_count": len(self.dtc_codes),
            "dtcs": self.dtc_codes,
        }
