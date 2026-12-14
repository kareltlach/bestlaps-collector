"""
Physical Lap Recorder: converts live fused physical telemetry frames (FuelTech + VBOX + OBD)
into BESTLAPS STUDIO PRO LapData objects with exact WGS-84 GPS, metric (x, z), and
automatic Racelogic 1,066-circuit detection for direct Sim-to-Real comparison.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .racelogic_tracks import detect_racelogic_track, project_gps_points_to_xz
from .schema import TelemetryFrame


class PhysicalLapRecorder:
    """Accumulates live fused physical frames and exports a full Studio PRO LapData snapshot."""

    def __init__(self, max_points: int = 2400) -> None:
        self.max_points = max_points
        self._points: List[Dict[str, Any]] = []
        self._start_s: float = 0.0
        self._track: str = "Pista Real"
        self._track_id: Optional[str] = None

    def append(self, frame: TelemetryFrame) -> None:
        if not self._points:
            self._start_s = frame.monotonic_s
        if frame.metadata.get("detected_track"):
            self._track = str(frame.metadata["detected_track"])
        if frame.metadata.get("detected_track_id"):
            self._track_id = str(frame.metadata["detected_track_id"])

        ch = frame.channels
        time_s = max(0.0, frame.monotonic_s - self._start_s)
        speed = round(max(0.0, float(ch.get("speed_kmh", 0.0))), 2)
        gas = round(min(100.0, max(0.0, float(ch.get("throttle_pct", 0.0)))), 2)
        brake = round(min(100.0, max(0.0, float(ch.get("brake_pct", 0.0)))), 2)
        steer = round(float(ch.get("steering_deg", 0.0)), 2)
        gear = int(ch.get("gear", ch.get("math_gear_est", 1)))
        rpm = int(round(max(0.0, float(ch.get("rpm", 0.0)))))
        dist = round(float(frame.lap_distance_m), 3)

        pt: Dict[str, Any] = {
            # Canonical BESTLAPS Studio PRO / Telemetria TelemetryPoint schema
            "dist": dist,
            "normPos": 0.0,
            "timeMs": int(round(time_s * 1000.0)),
            "speed": speed,
            "gas": gas,
            "brake": brake,
            "steer": steer,
            "gear": gear,
            "rpm": rpm,
            "latG": round(float(ch.get("lat_g", 0.0)), 3),
            "longG": round(float(ch.get("long_g", 0.0)), 3),
            "abs": 1 if float(ch.get("abs_active", 0.0)) > 0.0 else 0,
            "tc": 1 if float(ch.get("tc_slip_pct", ch.get("tc_intervention_pct", 0.0))) > 0.0 else 0,
            "x": 0.0,
            "z": 0.0,
            # Backward-compatible physical aliases
            "distanceMeters": round(dist, 2),
            "timeSec": round(time_s, 3),
            "speedKmh": round(speed, 1),
            "throttle": round(gas, 1),
            "steering": steer,
        }

        lat = ch.get("gnss_lat")
        lon = ch.get("gnss_lon")
        if (
            lat is not None
            and lon is not None
            and math.isfinite(lat)
            and math.isfinite(lon)
            and (abs(lat) > 0.01 or abs(lon) > 0.01)
            and abs(lat) <= 90.0
            and abs(lon) <= 180.0
        ):
            pt["lat"] = round(float(lat), 7)
            pt["lon"] = round(float(lon), 7)
            alt = ch.get("gnss_alt_m")
            if alt is not None and math.isfinite(alt):
                pt["alt"] = round(float(alt), 2)

        # Optional engine / ECU channels for Studio PRO custom math & gauges
        if "boost_bar" in ch:
            pt["turboBoost"] = round(float(ch["boost_bar"]), 3)
        if "coolant_temp_c" in ch:
            pt["waterTemp"] = round(float(ch["coolant_temp_c"]), 1)

        self._points.append(pt)
        if len(self._points) > self.max_points:
            self._points = self._points[-self.max_points :]

    def export_lap(self, car_name: str = "Veículo Físico") -> Dict[str, Any]:
        pts = [dict(p) for p in self._points]
        dur_s = pts[-1]["timeSec"] if pts else 0.0
        total_dist = max(1.0, pts[-1]["dist"]) if pts else 0.0
        for pt in pts:
            pt["normPos"] = round(min(1.0, max(0.0, pt["dist"] / total_dist)), 6) if total_dist > 0 else 0.0

        gps_center = project_gps_points_to_xz(pts)
        track_name = self._track
        track_id = self._track_id
        if gps_center is not None:
            detected = detect_racelogic_track(gps_center[0], gps_center[1], lap_length_m=total_dist)
            if detected:
                track_id = str(detected.get("id") or "") or track_id
                if not track_name or track_name == "Pista Real":
                    track_name = str(detected.get("name") or track_name)

        return {
            "id": f"phys-lap-{uuid.uuid4().hex[:10]}",
            "game": "REAL_TELEMETRY",
            "track": track_name,
            "racelogicTrackId": track_id,
            "car": car_name,
            "trackLength": round(total_dist, 2),
            "lapTimeMs": int(round(dur_s * 1000)),
            "sectorsMs": [0, 0, 0],
            "isValidLap": len(pts) >= 15,
            "recordedAt": datetime.now(timezone.utc).isoformat(),
            "pointsCount": len(pts),
            "points": pts,
        }

    def reset(self) -> None:
        self._points.clear()
        self._start_s = 0.0
