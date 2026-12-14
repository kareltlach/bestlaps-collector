"""
Universal Motorsport Telemetry Importer:
Converts Racelogic (.vbo), GPX (.gpx), NMEA (.nmea), FuelTech (.ftlog / .csv),
RaceBox, RaceChrono (.csv), AiM (.csv), and generic CSV logs into full BESTLAPS
STUDIO PRO LapData structures with exact WGS-84 GPS, local metric (x, z), and
automatic Racelogic 1,066-circuit detection for Sim-to-Real / Real-to-Sim comparison.
"""

from __future__ import annotations

import csv
import io
import math
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .racelogic_tracks import (
    convert_vbo_lat_lon,
    detect_racelogic_track,
    haversine_m,
    parse_nmea_coord,
    project_gps_points_to_xz,
)
from .vbox_collector import VBO_COLUMN_ALIASES


def _normalize_col(raw: str) -> str:
    k = raw.strip().lower().replace('"', "")
    if k in VBO_COLUMN_ALIASES:
        return VBO_COLUMN_ALIASES[k]
    if k in ("lat", "latitude", "gps_lat", "gps lat", "gnss_lat"):
        return "gnss_lat"
    if k in ("lon", "lng", "long", "longitude", "gps_lon", "gps_lng", "gps lon", "gnss_lon"):
        return "gnss_lon"
    if k in ("alt", "altitude", "height", "elevation", "gps_alt", "gnss_alt_m"):
        return "gnss_alt_m"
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
    if "time" in k or "tempo" in k:
        return "time_s"
    return k


def _build_studio_point(
    *,
    dist_m: float,
    time_s: float,
    speed_kmh: float,
    rpm: float = 0.0,
    throttle: float = 0.0,
    brake: float = 0.0,
    gear: int = 1,
    lat_g: float = 0.0,
    long_g: float = 0.0,
    steer: float = 0.0,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    alt: Optional[float] = None,
) -> Dict[str, Any]:
    gas_clamped = round(min(100.0, max(0.0, throttle)), 2)
    brake_clamped = round(min(100.0, max(0.0, brake)), 2)
    spd_clamped = round(max(0.0, speed_kmh), 2)
    pt: Dict[str, Any] = {
        # Canonical BESTLAPS Studio PRO / Telemetria TelemetryPoint schema
        "dist": round(dist_m, 3),
        "normPos": 0.0,
        "timeMs": int(round(max(0.0, time_s) * 1000.0)),
        "speed": spd_clamped,
        "gas": gas_clamped,
        "brake": brake_clamped,
        "steer": round(steer, 2),
        "gear": int(gear),
        "rpm": int(round(max(0.0, rpm))),
        "latG": round(lat_g, 3),
        "longG": round(long_g, 3),
        "abs": 0,
        "tc": 0,
        "x": 0.0,
        "z": 0.0,
        # Backward-compatible physical telemetry aliases
        "distanceMeters": round(dist_m, 2),
        "timeSec": round(max(0.0, time_s), 3),
        "speedKmh": round(spd_clamped, 1),
        "throttle": round(gas_clamped, 1),
        "steering": round(steer, 2),
    }
    if (
        lat is not None
        and lon is not None
        and math.isfinite(lat)
        and math.isfinite(lon)
        and (abs(lat) > 0.01 or abs(lon) > 0.01)
        and abs(lat) <= 90.0
        and abs(lon) <= 180.0
    ):
        pt["lat"] = round(lat, 7)
        pt["lon"] = round(lon, 7)
        if alt is not None and math.isfinite(alt):
            pt["alt"] = round(alt, 2)
    return pt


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

    points: List[Dict[str, Any]] = []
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
                _build_studio_point(
                    dist_m=cum_dist,
                    time_s=lap_time_s,
                    speed_kmh=spd_kmh,
                    lat=lat,
                    lon=lon,
                )
            )
    elif fmt == "nmea":
        prev_ll = None
        for line in content.splitlines():
            if not (line.startswith("$GPRMC") or line.startswith("$GNRMC")):
                continue
            parts = line.split(",")
            if len(parts) < 8 or parts[2] != "A":
                continue
            lat = parse_nmea_coord(parts[3], parts[4])
            lon = parse_nmea_coord(parts[5], parts[6])
            try:
                knots = float(parts[7]) if parts[7] else 0.0
            except ValueError:
                knots = 0.0
            spd_kmh = knots * 1.852
            if lat is not None and lon is not None and prev_ll is not None:
                step_m = haversine_m(prev_ll[0], prev_ll[1], lat, lon)
                cum_dist += step_m if step_m < 180.0 else (spd_kmh / 3.6) * 0.1
            else:
                cum_dist += (spd_kmh / 3.6) * 0.1
            if lat is not None and lon is not None:
                prev_ll = (lat, lon)
            lap_time_s += 0.1
            points.append(
                _build_studio_point(
                    dist_m=cum_dist,
                    time_s=lap_time_s,
                    speed_kmh=spd_kmh,
                    lat=lat,
                    lon=lon,
                )
            )
    elif fmt == "vbo":
        section = ""
        cols: List[str] = []
        vel_is_mph = False
        prev_ll = None
        for line in content.splitlines():
            s = line.strip()
            if not s:
                continue
            low = s.lower()
            if low.startswith("[") and low.endswith("]"):
                section = low
                continue
            if section == "[header]":
                if "velocity" in low and "mph" in low:
                    vel_is_mph = True
            elif section == "[column names]":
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
                    lat_val: Optional[float] = None
                    lon_val: Optional[float] = None
                    if "gnss_lat" in row and "gnss_lon" in row:
                        lat_val, lon_val = convert_vbo_lat_lon(
                            row["gnss_lat"],
                            row["gnss_lon"],
                            west_positive=True,
                        )
                    spd = row.get("speed_kmh", 0.0)
                    if vel_is_mph:
                        spd *= 1.609344
                    if lat_val is not None and lon_val is not None and prev_ll is not None:
                        step_m = haversine_m(prev_ll[0], prev_ll[1], lat_val, lon_val)
                        cum_dist += step_m if step_m < 180.0 else (spd / 3.6) * 0.05
                    else:
                        cum_dist += (spd / 3.6) * 0.05
                    if lat_val is not None and lon_val is not None:
                        prev_ll = (lat_val, lon_val)
                    lap_time_s += 0.05
                    points.append(
                        _build_studio_point(
                            dist_m=row.get("lap_distance_m", cum_dist),
                            time_s=lap_time_s,
                            speed_kmh=spd,
                            rpm=row.get("rpm", 0.0),
                            throttle=row.get("throttle_pct", 0.0),
                            brake=row.get("brake_pct", 0.0),
                            gear=int(row.get("gear", 1)),
                            lat_g=row.get("lat_g", 0.0),
                            long_g=row.get("long_g", 0.0),
                            steer=row.get("steering_deg", 0.0),
                            lat=lat_val,
                            lon=lon_val,
                            alt=row.get("gnss_alt_m"),
                        )
                    )
    else:
        reader = csv.DictReader(io.StringIO(content))
        prev_ll = None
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
            lat_val = norm.get("gnss_lat")
            lon_val = norm.get("gnss_lon")
            if lat_val is not None and lon_val is not None and (abs(lat_val) > 90.0 or abs(lon_val) > 180.0):
                lat_val, lon_val = convert_vbo_lat_lon(lat_val, lon_val, west_positive=False)
            spd = norm.get("speed_kmh", 0.0)
            if lat_val is not None and lon_val is not None and prev_ll is not None:
                step_m = haversine_m(prev_ll[0], prev_ll[1], lat_val, lon_val)
                cum_dist += step_m if step_m < 180.0 else (spd / 3.6) * 0.05
            else:
                cum_dist += (spd / 3.6) * 0.05
            if lat_val is not None and lon_val is not None:
                prev_ll = (lat_val, lon_val)
            lap_time_s = norm.get("time_s", lap_time_s + 0.05)
            points.append(
                _build_studio_point(
                    dist_m=norm.get("lap_distance_m", cum_dist),
                    time_s=lap_time_s,
                    speed_kmh=spd,
                    rpm=norm.get("rpm", 0.0),
                    throttle=norm.get("throttle_pct", 0.0),
                    brake=norm.get("brake_pct", 0.0),
                    gear=int(norm.get("gear", 1)),
                    lat_g=norm.get("lat_g", 0.0),
                    long_g=norm.get("long_g", 0.0),
                    steer=norm.get("steering_deg", 0.0),
                    lat=lat_val,
                    lon=lon_val,
                    alt=norm.get("gnss_alt_m"),
                )
            )

    # Downsample cleanly if huge, preserving exact start/end and uniform spatial coverage
    if len(points) > 2400:
        stride = len(points) / 2400.0
        points = [points[int(i * stride)] for i in range(2399)] + [points[-1]]

    # Project real WGS-84 coordinates into exact metric (x, z) & normalize normPos [0..1]
    total_dist = max(1.0, points[-1]["dist"]) if points else 0.0
    for pt in points:
        pt["normPos"] = round(min(1.0, max(0.0, pt["dist"] / total_dist)), 6) if total_dist > 0 else 0.0

    gps_center = project_gps_points_to_xz(points)
    resolved_track = track_name
    racelogic_track_id: Optional[str] = None
    if gps_center is not None:
        detected = detect_racelogic_track(gps_center[0], gps_center[1], lap_length_m=total_dist)
        if detected:
            racelogic_track_id = str(detected.get("id") or "") or None
            if track_name in ("", "Pista Real", "Pista Real Importada"):
                resolved_track = str(detected.get("name") or track_name)

    return {
        "id": f"phys-import-{uuid.uuid4().hex[:10]}",
        "game": f"REAL_{fmt.upper()}",
        "track": resolved_track,
        "racelogicTrackId": racelogic_track_id,
        "car": car_name,
        "trackLength": round(total_dist, 2),
        "lapTimeMs": int(round(lap_time_s * 1000)),
        "sectorsMs": [0, 0, 0],
        "isValidLap": len(points) >= 20,
        "recordedAt": datetime.now(timezone.utc).isoformat(),
        "sourceFilename": filename,
        "pointsCount": len(points),
        "points": points,
    }
