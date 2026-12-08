"""
BESTLAPS Auto-Steward / IncidentDetector (v2.13.0)
Universal 60Hz incident & cleanliness detector for all simulators.
Detects:
  - Native incident counter delta (iRacing PlayerCarMyIncidentCount)
  - Sudden car damage increase (ACC, AC, AMS2, LMU, F1) -> collision (4x)
  - High G-Force impact spikes (> 4.8G) -> impact (2x/4x)
  - Off-track / invalid lap transitions -> off_track (1x)
  - Cleanliness score (0-100%) per lap
"""

from __future__ import annotations
import math
import time
from typing import Any, Dict, List, Optional


class IncidentDetector:
    def __init__(self) -> None:
        self.reset_lap()
        self._last_native_incidents: Optional[int] = None
        self._last_damage_total: Optional[float] = None
        self._last_g_spike_ts: float = 0.0
        self._last_offtrack_ts: float = 0.0
        self._was_valid: bool = True

    def reset_lap(self) -> None:
        self.incidents_count: int = 0
        self.incidents_log: List[Dict[str, Any]] = []
        self._was_valid = True

    def _add_incident(
        self,
        inc_type: str,
        severity: int,
        spline_pos: float,
        speed_kmh: float,
        g_peak: float = 0.0,
    ) -> None:
        self.incidents_count += severity
        if len(self.incidents_log) < 40:
            self.incidents_log.append(
                {
                    "type": inc_type,
                    "severity": severity,
                    "splinePos": round(float(spline_pos), 4),
                    "speedKmh": round(float(speed_kmh), 1),
                    "gPeak": round(float(g_peak), 2),
                    "timestamp": int(time.time() * 1000),
                }
            )

    def update(self, frame: Dict[str, Any]) -> None:
        now = time.monotonic()
        spline = float(frame.get("splinePos", 0.0) or 0.0)
        speed = float(frame.get("speedKmh", 0.0) or 0.0)

        # 1. Native incident counter (iRacing PlayerCarMyIncidentCount)
        native_inc = frame.get("nativeIncidentCount")
        if native_inc is not None:
            try:
                cur_inc = int(native_inc)
                if self._last_native_incidents is not None and cur_inc > self._last_native_incidents:
                    delta = min(4, cur_inc - self._last_native_incidents)
                    kind = "collision" if delta >= 4 else ("loss_of_control" if delta >= 2 else "off_track")
                    self._add_incident(kind, delta, spline, speed)
                self._last_native_incidents = cur_inc
            except (TypeError, ValueError):
                pass

        # 2. Sudden car damage increase (ACC / AC / AMS2 / LMU / F1)
        dmg = frame.get("carDamageTotal")
        if dmg is not None:
            try:
                cur_dmg = float(dmg)
                if self._last_damage_total is not None and (cur_dmg - self._last_damage_total) > 0.03:
                    if now - self._last_g_spike_ts > 2.0:
                        self._add_incident("collision", 4, spline, speed)
                        self._last_g_spike_ts = now
                self._last_damage_total = cur_dmg
            except (TypeError, ValueError):
                pass

        # 3. High G-Force Impact Spike (> 4.8G instantaneous while moving)
        g_lat = float(frame.get("gLat", 0.0) or 0.0)
        g_lon = float(frame.get("gLon", 0.0) or 0.0)
        g_mag = math.hypot(g_lat, g_lon)
        if speed > 25.0 and g_mag > 4.8 and (now - self._last_g_spike_ts) > 2.5:
            sev = 4 if g_mag > 6.5 else 2
            self._add_incident("impact", sev, spline, speed, g_peak=g_mag)
            self._last_g_spike_ts = now

        # 4. Off-track / Invalid lap transition (when no native counter already counted it)
        is_valid = frame.get("isValidLap", True)
        if self._was_valid and is_valid is False and (now - self._last_offtrack_ts) > 3.0:
            if native_inc is None:
                self._add_incident("off_track", 1, spline, speed)
            self._last_offtrack_ts = now
        self._was_valid = bool(is_valid)

    def get_summary(self) -> Dict[str, Any]:
        # Cleanliness score: 100% for 0 incidents, minus 12% per incident point, floor 0
        cleanliness = max(0, min(100, 100 - self.incidents_count * 12))
        return {
            "incidentsCount": self.incidents_count,
            "incidentsLog": list(self.incidents_log),
            "cleanlinessScore": cleanliness,
        }
