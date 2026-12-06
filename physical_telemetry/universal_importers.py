"""
Universal Motorsport Telemetry Importer:
Converts Racelogic (.vbo), FuelTech (.ftlog / .csv), RaceChrono (.csv), AiM (.csv),
and generic CSV logs into normalized BESTLAPS STUDIO PRO LapData structures for
Sim-to-Real / Real-to-Sim comparison.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from typing import Any, Dict, List

from .vbox_collector import VBO_COLUMN_ALIASES, haversine_m


def _normalize_col(raw: str) -> str:
    k = raw.strip().lower().replace('"', "")
    if k in VBO_COLUMN_ALIASES:
        return VBO_COLUMN_ALIASES[k]
    if "rpm" in k:
        return "rpm"
    if "speed" in k or "vel" in k:
        return "speed_kmh"
    if "tps" in k or "throt" in k or "acel" in k:
        return "throttle_pct"
    if "brake" in k or "freio" in k:
        return "brake_pct"
    if "gear" in k or "marcha" in k:
        return "gear"
    if "lat" in k and "g" in k:
        return "lat_g"
    if "lon" in k and "g" in k:
        return "long_g"
    if "steer" in k or "volante" in k:
        return "steering_deg"
    if "dist" in k:
        return "lap_distance_m"
    return k


def parse_universal_log_to_lap(
    filename: str,
    content: str,
    source_format: str = "auto",
    track_name: str = "Pista Real Importada",
    car_name: str = "Veículo Físico",
) -> Dict[str, Any]:
    """Parses .vbo / .gpx / .nmea / .ftlog / .csv into a BESTLAPS LapData-compatible dictionary."""
    ext = filename.lower().split(".")[-1] if "." in filename else ""
    if source_format != "auto":
        fmt = source_format
    elif ext in ("vbo", "gpx", "nmea"):
        fmt = ext
    else:
        fmt = "csv"

    points: List[Dict[str, float]] = []
    cum_dist = 0.0
    lap_time_s = 0.0

    if fmt == "gpx":
        trkpts = re.findall(r'<trkpt[^>]*lat="([^"]+)"[^>]*lon="([^"]+)"', content)
        prev_ll = None
        for lat_s, lon_s in trkpts:
            try:
                lat, lon = float(lat_s), float(lon_s)
            except ValueError:
                continue
            step_m = haversine_m(prev_ll[0], prev_ll[1], lat, lon) if prev_ll else 0.0
            prev_ll = (lat, lon)
            cum_dist += step_m
            lap_time_s += 0.1
            spd_kmh = min(360.0, (step_m / 0.1) * 3.6) if step_m > 0 else 0.0
            points.append(
                {
                    "distanceMeters": round(cum_dist, 2),
                    "timeSec": round(lap_time_s, 3),
                    "speedKmh": round(spd_kmh, 1),
                    "rpm": 0.0,
                    "throttle": 0.0,
                    "brake": 0.0,
                    "gear": 1,
                    "latG": 0.0,
                    "longG": 0.0,
                    "steering": 0.0,
                }
            )
    elif fmt == "nmea":
        for line in content.splitlines():
            if not (line.startswith("$GPRMC") or line.startswith("$GNRMC")):
                continue
            parts = line.split(",")
            if len(parts) < 8 or parts[2] != "A":
                continue
            try:
                knots = float(parts[7]) if parts[7] else 0.0
            except ValueError:
                knots = 0.0
            spd_kmh = knots * 1.852
            cum_dist += (spd_kmh / 3.6) * 0.1
            lap_time_s += 0.1
            points.append(
                {
                    "distanceMeters": round(cum_dist, 2),
                    "timeSec": round(lap_time_s, 3),
                    "speedKmh": round(spd_kmh, 1),
                    "rpm": 0.0,
                    "throttle": 0.0,
                    "brake": 0.0,
                    "gear": 1,
                    "latG": 0.0,
                    "longG": 0.0,
                    "steering": 0.0,
                }
            )
    elif fmt == "vbo":
        section = ""
        cols: List[str] = []
        for line in content.splitlines():
            s = line.strip()
            if not s:
                continue
            low = s.lower()
            if low.startswith("[") and low.endswith("]"):
                section = low
                continue
            if section == "[column names]":
                cols = [_normalize_col(c) for c in s.split()]
            elif section == "[data]" and cols:
                parts = s.split()
                row: Dict[str, float] = {}
                for i, c in enumerate(cols):
                    if i < len(parts):
                        try:
                            row[c] = float(parts[i])
                        except ValueError:
                            pass
                if row:
                    spd = row.get("speed_kmh", 0.0)
                    cum_dist += (spd / 3.6) * 0.05
                    lap_time_s += 0.05
                    points.append(
                        {
                            "distanceMeters": round(row.get("lap_distance_m", cum_dist), 2),
                            "timeSec": round(lap_time_s, 3),
                            "speedKmh": round(spd, 1),
                            "rpm": round(row.get("rpm", 0.0), 0),
                            "throttle": round(min(100.0, max(0.0, row.get("throttle_pct", 0.0))), 1),
                            "brake": round(min(100.0, max(0.0, row.get("brake_pct", 0.0))), 1),
                            "gear": int(row.get("gear", 1)),
                            "latG": round(row.get("lat_g", 0.0), 3),
                            "longG": round(row.get("long_g", 0.0), 3),
                            "steering": round(row.get("steering_deg", 0.0), 2),
                        }
                    )
    else:
        reader = csv.DictReader(io.StringIO(content))
        for raw_row in reader:
            norm: Dict[str, float] = {}
            for k, v in raw_row.items():
                if not k or v is None:
                    continue
                try:
                    norm[_normalize_col(k)] = float(str(v).replace(",", ".").strip())
                except ValueError:
                    continue
            if not norm:
                continue
            spd = norm.get("speed_kmh", 0.0)
            cum_dist += (spd / 3.6) * 0.05
            lap_time_s += 0.05
            points.append(
                {
                    "distanceMeters": round(norm.get("lap_distance_m", cum_dist), 2),
                    "timeSec": round(lap_time_s, 3),
                    "speedKmh": round(spd, 1),
                    "rpm": round(norm.get("rpm", 0.0), 0),
                    "throttle": round(min(100.0, max(0.0, norm.get("throttle_pct", 0.0))), 1),
                    "brake": round(min(100.0, max(0.0, norm.get("brake_pct", 0.0))), 1),
                    "gear": int(norm.get("gear", 1)),
                    "latG": round(norm.get("lat_g", 0.0), 3),
                    "longG": round(norm.get("long_g", 0.0), 3),
                    "steering": round(norm.get("steering_deg", 0.0), 2),
                }
            )

    return {
        "id": f"phys-import-{uuid.uuid4().hex[:10]}",
        "game": f"REAL_{fmt.upper()}",
        "track": track_name,
        "car": car_name,
        "lapTimeMs": int(round(lap_time_s * 1000)),
        "isValidLap": len(points) >= 20,
        "sourceFilename": filename,
        "pointsCount": len(points),
        "points": points[:2400],
    }
