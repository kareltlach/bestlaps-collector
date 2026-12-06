"""
Unified Telemetry Schema for BESTLAPS Physical & Simulated Sources.
Maps real-world channels (OBD-II, UDS, J1939, CAN/DBC, FuelTech, VBOX) into the
138+ channel BESTLAPS STUDIO PRO namespace while preserving raw values and provenance.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class EnvironmentMode(str, Enum):
    PRODUCTION = "production"
    SANDBOX_TEST = "sandbox_test"


class VehicleProfile(str, Enum):
    CAR = "car"
    MOTORCYCLE = "motorcycle"
    TRUCK = "truck"


class SourceType(str, Enum):
    OBD = "obd"
    UDS = "uds"
    J1939 = "j1939"
    CAN_DBC = "can_dbc"
    FUELTECH = "fueltech"
    VBOX = "vbox"
    PS5 = "ps5"
    PC = "pc"
    XBOX = "xbox"
    SIM = "sim"
    REPLAY = "replay"


class VehicleState(str, Enum):
    STANDBY = "standby"
    IDLE = "idle"
    PIT_LANE = "pit_lane"
    ON_TRACK = "on_track"
    DRAG_PULL = "drag_pull"
    HIGHWAY = "highway"
    BRAKING_CORNERING = "braking_cornering"


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass
class AlertEvent:
    id: str
    code: str
    severity: AlertSeverity
    title: str
    message: str
    source: str
    channel: Optional[str] = None
    value: Optional[float] = None
    threshold: Optional[float] = None
    timestamp_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass
class TelemetryFrame:
    """Normalized high-precision telemetry frame compatible with BESTLAPS STUDIO PRO."""

    timestamp_utc: str
    monotonic_s: float
    lap_distance_m: float
    environment: EnvironmentMode
    is_simulated: bool
    source_type: SourceType
    vehicle_profile: VehicleProfile
    session_id: str
    channels: Dict[str, float] = field(default_factory=dict)
    raw_channels: Dict[str, Any] = field(default_factory=dict)
    channel_sources: Dict[str, str] = field(default_factory=dict)
    vehicle_state: VehicleState = VehicleState.STANDBY
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp_utc": self.timestamp_utc,
            "monotonic_s": round(self.monotonic_s, 6),
            "lap_distance_m": round(self.lap_distance_m, 3),
            "environment": self.environment.value,
            "is_simulated": self.is_simulated,
            "source_type": self.source_type.value,
            "vehicle_profile": self.vehicle_profile.value,
            "session_id": self.session_id,
            "vehicle_state": self.vehicle_state.value,
            "channels": self.channels,
            "raw_channels": self.raw_channels,
            "channel_sources": self.channel_sources,
            "metadata": self.metadata,
        }


@dataclass
class DiscoveredDevice:
    id: str
    name: str
    category: str  # "fueltech" | "vbox" | "obd_can" | "console_pc"
    transport: str  # "usb_serial" | "can_usb" | "bluetooth" | "ble" | "wifi" | "sd_drive" | "lan_udp"
    address: str
    baud_rate: Optional[int] = None
    connected: bool = False
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class HealthMetrics:
    actual_hz: float = 0.0
    error_count: int = 0
    timeout_count: int = 0
    crc_errors: int = 0
    buffer_queued_frames: int = 0
    buffer_bytes: int = 0
    send_latency_ms: float = 0.0
    watchdog_restarts: int = 0
    active_sources: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
