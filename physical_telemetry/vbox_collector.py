"""
Racelogic VBOX & External GNSS/IMU Collector.
Features full dynamic .vbo parser ([header], [channel units], [column names], [data]),
incremental file tailing (offset tracking), SD/folder monitoring, and GNSS track/lap detection.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Normalized mapping for common Racelogic VBOX column names (all unknown columns are preserved dynamically!)
VBO_COLUMN_ALIASES: Dict[str, str] = {
    "sats": "gnss_sats",
    "satellites": "gnss_sats",
    "time": "gnss_time_s",
    "lat": "gnss_lat",
    "latitude": "gnss_lat",
    "long": "gnss_lon",
    "longitude": "gnss_lon",
    "velocity": "speed_kmh",
    "velocity kmh": "speed_kmh",
    "heading": "gnss_heading_deg",
    "height": "gnss_alt_m",
    "altitude": "gnss_alt_m",
    "vert-vel": "vert_vel_ms",
    "longacc": "long_g",
    "long_acc": "long_g",
    "latacc": "lat_g",
    "lat_acc": "lat_g",
    "vertacc": "vert_g",
    "yawrate": "yaw_rate_dps",
    "pitchrate": "pitch_rate_dps",
    "rollrate": "roll_rate_dps",
    "rollangle": "roll_deg",
    "pitchangle": "pitch_deg",
    "slipangle": "slip_angle_deg",
    "leanangle": "lean_angle_deg",
    "hdop": "gnss_hdop",
    "vdop": "gnss_vdop",
    "brake": "brake_pct",
    "throttle": "throttle_pct",
    "steering": "steering_deg",
    "rpm": "rpm",
}

# Known GNSS Start/Finish Lines for automatic track detection
KNOWN_GNSS_TRACKS: List[Dict[str, Any]] = [
    {"id": "interlagos", "name": "Autódromo de Interlagos (SP)", "lat": -23.70104, "lon": -46.69702, "radius_m": 65.0},
    {"id": "velocitta", "name": "Autódromo Velocitta (SP)", "lat": -22.29745, "lon": -46.88512, "radius_m": 65.0},
    {"id": "goiania", "name": "Autódromo de Goiânia (GO)", "lat": -16.71612, "lon": -49.19320, "radius_m": 65.0},
    {"id": "spa", "name": "Circuit de Spa-Francorchamps", "lat": 50.44430, "lon": 5.96520, "radius_m": 70.0},
    {"id": "monza", "name": "Autodromo Nazionale Monza", "lat": 45.61900, "lon": 9.28120, "radius_m": 70.0},
]


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def detect_track_from_gnss(lat: float, lon: float) -> Optional[str]:
    for trk in KNOWN_GNSS_TRACKS:
        if haversine_m(lat, lon, trk["lat"], trk["lon"]) <= 3500.0:
            return str(trk["name"])
    return None


class VboxIncrementalParser:
    """Parses Racelogic .vbo files completely and incrementally by byte offset."""

    def __init__(self) -> None:
        self._offsets: Dict[str, int] = {}
        self._columns: Dict[str, List[str]] = {}
        self._units: Dict[str, Dict[str, str]] = {}

    def read_new_samples(self, file_path: Path) -> List[Dict[str, float]]:
        key = str(file_path.resolve())
        if not file_path.exists():
            return []
        offset = self._offsets.get(key, 0)
        samples: List[Dict[str, float]] = []

        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            if offset == 0:
                section = ""
                cols: List[str] = []
                units: Dict[str, str] = {}
                while True:
                    pos = f.tell()
                    line = f.readline()
                    if not line:
                        break
                    s = line.strip()
                    if not s:
                        continue
                    low = s.lower()
                    if low.startswith("[") and low.endswith("]"):
                        section = low
                        if section == "[data]":
                            offset = f.tell()
                            break
                        continue
                    if section == "[column names]":
                        cols = [c.strip() for c in s.split() if c.strip()]
                    elif section == "[channel units]" and cols:
                        u_list = [u.strip() for u in s.split() if u.strip()]
                        for i, c in enumerate(cols):
                            if i < len(u_list):
                                units[c] = u_list[i]
                self._columns[key] = cols
                self._units[key] = units
            else:
                f.seek(offset)

            cols = self._columns.get(key, [])
            for line in f:
                parts = line.strip().split()
                if not parts or not cols:
                    continue
                row: Dict[str, float] = {}
                for i, raw_col in enumerate(cols):
                    if i >= len(parts):
                        break
                    try:
                        val = float(parts[i])
                    except ValueError:
                        continue
                    norm = VBO_COLUMN_ALIASES.get(raw_col.lower(), f"vbox_{raw_col.lower()}")
                    # VBOX stores lat/lon in minutes (DDMM.MMMM) when abs > 180
                    if norm in ("gnss_lat", "gnss_lon") and abs(val) > 180.0:
                        val = val / 60.0
                    row[norm] = round(val, 6)
                if row:
                    samples.append(row)
            self._offsets[key] = f.tell()
        return samples


class VboxCollector:
    """Tracks VBOX watched folders/SD drives, detected track, lap count, and incremental .vbo state."""

    def __init__(self) -> None:
        self.connected: bool = False
        self.watch_folders: List[str] = []
        self.detected_track: Optional[str] = None
        self.current_lap: int = 1
        self.lap_distance_m: float = 0.0
        self.parser = VboxIncrementalParser()

    def add_watch_folder(self, folder: str) -> None:
        if folder and folder not in self.watch_folders:
            self.watch_folders.append(folder)

    def get_status(self) -> Dict[str, Any]:
        return {
            "connected": self.connected,
            "watch_folders": self.watch_folders,
            "detected_track": self.detected_track,
            "current_lap": self.current_lap,
            "lap_distance_m": round(self.lap_distance_m, 1),
        }
