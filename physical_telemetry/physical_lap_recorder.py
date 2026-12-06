"""
Physical Lap Recorder: converts live fused physical telemetry frames (FuelTech + VBOX + OBD)
into BESTLAPS STUDIO PRO LapData objects for direct Sim-to-Real comparison.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List

from .schema import TelemetryFrame


class PhysicalLapRecorder:
    """Accumulates live fused physical frames and exports a Studio PRO LapData snapshot."""

    def __init__(self, max_points: int = 2400) -> None:
        self.max_points = max_points
        self._points: List[Dict[str, float]] = []
        self._start_s: float = 0.0
        self._track: str = "Pista Real"

    def append(self, frame: TelemetryFrame) -> None:
        if not self._points:
            self._start_s = frame.monotonic_s
        if frame.metadata.get("detected_track"):
            self._track = str(frame.metadata["detected_track"])
        ch = frame.channels
        pt = {
            "distanceMeters": round(frame.lap_distance_m, 2),
            "timeSec": round(max(0.0, frame.monotonic_s - self._start_s), 3),
            "speedKmh": round(ch.get("speed_kmh", 0.0), 1),
            "rpm": round(ch.get("rpm", 0.0), 0),
            "throttle": round(ch.get("throttle_pct", 0.0), 1),
            "brake": round(ch.get("brake_pct", 0.0), 1),
            "gear": int(ch.get("gear", ch.get("math_gear_est", 1))),
            "latG": round(ch.get("lat_g", 0.0), 3),
            "longG": round(ch.get("long_g", 0.0), 3),
            "steering": round(ch.get("steering_deg", 0.0), 2),
        }
        self._points.append(pt)
        if len(self._points) > self.max_points:
            self._points = self._points[-self.max_points :]

    def export_lap(self, car_name: str = "Veículo Físico") -> Dict[str, Any]:
        dur_s = self._points[-1]["timeSec"] if self._points else 0.0
        return {
            "id": f"phys-lap-{uuid.uuid4().hex[:10]}",
            "game": "REAL_TELEMETRY",
            "track": self._track,
            "car": car_name,
            "lapTimeMs": int(round(dur_s * 1000)),
            "isValidLap": len(self._points) >= 15,
            "pointsCount": len(self._points),
            "points": list(self._points),
        }

    def reset(self) -> None:
        self._points.clear()
        self._start_s = 0.0
