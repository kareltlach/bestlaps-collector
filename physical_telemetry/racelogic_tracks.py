"""
Racelogic 1,066-Circuit Offline GNSS Database & WGS-84 Coordinate Engine for BESTLAPS Collector.

Loads `assets/racelogic_tracks_index.json` (1,066 circuits with real bounding boxes,
lengths, and 988 official Start/Finish gates) both in dev mode and inside PyInstaller bundles.

Provides:
- Fast offline GPS circuit identification (multi-layout aware via bbox + lap length).
- Exact Racelogic VBOX `.vbo` arc-minutes + West-positive longitude -> WGS-84 conversion.
- Exact local metric (x, z) projection matching frontend Studio PRO / Telemetria / 3D Replay.
- Stateful Start/Finish gate crossing detector for live physical telemetry laps.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


_FALLBACK_TRACKS: List[Dict[str, Any]] = [
    {
        "id": "brazil-interlagos",
        "name": "Interlagos",
        "country": "Brazil",
        "lat": -23.70104,
        "lng": -46.69702,
        "bbox": [-23.707, -46.703, -23.695, -46.691],
        "lengthM": 4309,
        "closed": True,
        "sf": [-23.70104, -46.69702, 24],
    },
    {
        "id": "brazil-velocitta",
        "name": "Velocitta",
        "country": "Brazil",
        "lat": -22.29745,
        "lng": -46.88512,
        "bbox": [-22.304, -46.892, -22.291, -46.878],
        "lengthM": 3493,
        "closed": True,
        "sf": [-22.29745, -46.88512, 22],
    },
    {
        "id": "brazil-goiania",
        "name": "Goiania",
        "country": "Brazil",
        "lat": -16.71612,
        "lng": -49.19320,
        "bbox": [-16.723, -49.200, -16.709, -49.186],
        "lengthM": 3835,
        "closed": True,
        "sf": [-16.71612, -49.19320, 22],
    },
    {
        "id": "belgium-spa-francorchamps",
        "name": "Spa-Francorchamps",
        "country": "Belgium",
        "lat": 50.44430,
        "lng": 5.96520,
        "bbox": [50.428, 5.950, 50.452, 5.980],
        "lengthM": 7004,
        "closed": True,
        "sf": [50.44430, 5.96520, 24],
    },
    {
        "id": "italy-monza",
        "name": "Monza",
        "country": "Italy",
        "lat": 45.61900,
        "lng": 9.28120,
        "bbox": [45.610, 9.274, 45.632, 9.298],
        "lengthM": 5793,
        "closed": True,
        "sf": [45.61900, 9.28120, 24],
    },
]

_CACHED_TRACKS: Optional[List[Dict[str, Any]]] = None


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters between two WGS-84 coordinates."""
    r = 6371008.8
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp * 0.5) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl * 0.5) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _resolve_index_path() -> Optional[Path]:
    candidates: List[Path] = []
    # PyInstaller frozen bundle
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "racelogic_tracks_index.json")
    # Collector repo layout
    here = Path(__file__).resolve()
    candidates.append(here.parent.parent / "assets" / "racelogic_tracks_index.json")
    # Frontend public fallback (dev workspace)
    candidates.append(here.parent.parent.parent / "frontend" / "public" / "tracks" / "racelogic" / "index.json")
    for p in candidates:
        if p.is_file():
            return p
    return None


def get_racelogic_tracks() -> List[Dict[str, Any]]:
    """Loads and caches all 1,066 Racelogic circuits from bundled JSON."""
    global _CACHED_TRACKS
    if _CACHED_TRACKS is not None:
        return _CACHED_TRACKS
    idx_path = _resolve_index_path()
    if idx_path is not None:
        try:
            data = json.loads(idx_path.read_text(encoding="utf-8"))
            tracks = data.get("tracks") if isinstance(data, dict) else None
            if isinstance(tracks, list) and len(tracks) >= 10:
                _CACHED_TRACKS = tracks
                return _CACHED_TRACKS
        except Exception:
            pass
    _CACHED_TRACKS = list(_FALLBACK_TRACKS)
    return _CACHED_TRACKS


def detect_racelogic_track(
    lat: float,
    lon: float,
    lap_length_m: Optional[float] = None,
    max_radius_m: float = 3500.0,
) -> Optional[Dict[str, Any]]:
    """
    Identifies the exact Racelogic circuit containing (lat, lon) among all 1,066 tracks.
    When multiple layouts share the same venue (e.g. Donington National vs GP),
    uses `lap_length_m` (when available) to disambiguate the exact layout.
    """
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if abs(lat) < 0.01 and abs(lon) < 0.01:
        return None
    if abs(lat) > 90.0 or abs(lon) > 180.0:
        return None

    tracks = get_racelogic_tracks()
    pad_deg = 0.032  # ~3.5 km bounding-box pre-filter
    in_pad = 0.0035  # ~380 m generous inside-bbox margin

    candidates: List[Tuple[float, Dict[str, Any]]] = []
    for trk in tracks:
        bbox = trk.get("bbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            min_lat, min_lng, max_lat, max_lng = bbox
            if (
                lat < min_lat - pad_deg
                or lat > max_lat + pad_deg
                or lon < min_lng - pad_deg
                or lon > max_lng + pad_deg
            ):
                continue
            inside = (
                min_lat - in_pad <= lat <= max_lat + in_pad
                and min_lng - in_pad <= lon <= max_lng + in_pad
            )
        else:
            inside = False

        t_lat = float(trk.get("lat", 0.0))
        t_lng = float(trk.get("lng", 0.0))
        d_m = haversine_m(lat, lon, t_lat, t_lng)
        if not inside and d_m > max_radius_m:
            continue

        # Prefer tracks whose bbox strictly contains the car; break ties by lap_length_m then distance
        score = 0.0 if inside else 10000.0
        if lap_length_m and lap_length_m > 300.0 and trk.get("lengthM"):
            len_diff = abs(float(trk["lengthM"]) - float(lap_length_m))
            score += len_diff * 2.5 + d_m * 0.15
        else:
            # Without lap length yet, prefer closed main circuit & closer centroid/S-F gate
            sf = trk.get("sf")
            if isinstance(sf, list) and len(sf) >= 2:
                d_sf = haversine_m(lat, lon, float(sf[0]), float(sf[1]))
                score += min(d_m, d_sf)
            else:
                score += d_m
        candidates.append((score, trk))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def detect_track_from_gnss(
    lat: float,
    lon: float,
    lap_length_m: Optional[float] = None,
) -> Optional[str]:
    """Returns the human-readable Racelogic circuit name for (lat, lon), or None."""
    trk = detect_racelogic_track(lat, lon, lap_length_m=lap_length_m)
    if not trk:
        return None
    return str(trk.get("name") or "") or None


def convert_vbo_lat_lon(
    raw_lat: float,
    raw_lon: float,
    *,
    is_vbo_minutes: Optional[bool] = None,
    west_positive: bool = True,
) -> Tuple[float, float]:
    """
    Converts Racelogic VBOX `.vbo` latitude/longitude into standard WGS-84 degrees.

    Critical Racelogic `.vbo` rules:
    1. `.vbo` stores BOTH `lat` and `long` in arc-minutes (e.g. Donington: lat=3169.8, long=82.4).
       In UK/Europe `|long|` in minutes is <= 180, so checking `|lat| > 90 or |lon| > 180`
       guarantees BOTH axes are divided by 60 together.
    2. Racelogic `.vbo` longitude is West-positive (+ = West, - = East).
       Negating `lon` converts it to standard WGS-84 (- = West, + = East).
    """
    in_minutes = is_vbo_minutes
    if in_minutes is None:
        in_minutes = abs(raw_lat) > 90.0 or abs(raw_lon) > 180.0

    lat = raw_lat / 60.0 if in_minutes else raw_lat
    lon = raw_lon / 60.0 if in_minutes else raw_lon

    if west_positive and in_minutes:
        lon = -lon

    return (round(lat, 7), round(lon, 7))


def parse_nmea_coord(raw_val: str, hemisphere: str) -> Optional[float]:
    """Converts NMEA DDMM.MMMM / DDDMM.MMMM + N/S/E/W hemisphere to signed WGS-84 degrees."""
    s = (raw_val or "").strip()
    h = (hemisphere or "").strip().upper()
    if not s or not h:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    deg = int(v // 100)
    minutes = v - deg * 100.0
    dec = deg + minutes / 60.0
    if h in ("S", "W"):
        dec = -dec
    return round(dec, 7)


def project_gps_points_to_xz(points: List[Dict[str, Any]]) -> Optional[Tuple[float, float]]:
    """
    Computes local metric (x, z) coordinates in-place for all points with valid WGS-84 lat/lon.
    Convention matches frontend Studio PRO / TrackMap3D / StudioTrackReplay3D:
      x = (lon - avg_lon) * 111320 * cos(avg_lat)   [+East, meters]
      z = -(lat - avg_lat) * 110574                 [+South, meters]
    Returns (avg_lat, avg_lon) or None if no valid GNSS points exist.
    """
    valid: List[Tuple[float, float]] = []
    for pt in points:
        la = pt.get("lat")
        lo = pt.get("lon")
        if (
            isinstance(la, (int, float))
            and isinstance(lo, (int, float))
            and math.isfinite(la)
            and math.isfinite(lo)
            and (abs(la) > 0.01 or abs(lo) > 0.01)
            and abs(la) <= 90.0
            and abs(lo) <= 180.0
        ):
            valid.append((float(la), float(lo)))

    if not valid:
        return None

    avg_lat = sum(p[0] for p in valid) / len(valid)
    avg_lon = sum(p[1] for p in valid) / len(valid)
    m_per_deg_lon = 111320.0 * max(1e-6, math.cos(math.radians(avg_lat)))
    m_per_deg_lat = 110574.0

    for pt in points:
        la = pt.get("lat")
        lo = pt.get("lon")
        if (
            isinstance(la, (int, float))
            and isinstance(lo, (int, float))
            and math.isfinite(la)
            and math.isfinite(lo)
            and (abs(la) > 0.01 or abs(lo) > 0.01)
            and abs(la) <= 90.0
            and abs(lo) <= 180.0
        ):
            pt["x"] = round((float(lo) - avg_lon) * m_per_deg_lon, 3)
            pt["z"] = round(-(float(la) - avg_lat) * m_per_deg_lat, 3)

    return (avg_lat, avg_lon)


class StartFinishGateDetector:
    """
    Detects Start/Finish gate crossings on any of the 1,066 Racelogic circuits during live GNSS streaming.
    Prevents double-triggers using minimum lap distance hysteresis.
    """

    def __init__(self) -> None:
        self._track_id: Optional[str] = None
        self._sf_lat: Optional[float] = None
        self._sf_lon: Optional[float] = None
        self._gate_radius_m: float = 28.0
        self._min_lap_dist_m: float = 350.0
        self._prev_dist_to_sf: Optional[float] = None
        self._was_inside_gate: bool = False
        self._dist_since_cross_m: float = 0.0
        self._last_lat: Optional[float] = None
        self._last_lon: Optional[float] = None

    def configure_track(self, track: Optional[Dict[str, Any]]) -> None:
        if not track:
            return
        tid = str(track.get("id") or "")
        if tid and tid == self._track_id:
            return
        self._track_id = tid
        sf = track.get("sf")
        if isinstance(sf, list) and len(sf) >= 2:
            self._sf_lat = float(sf[0])
            self._sf_lon = float(sf[1])
            sf_w = float(sf[2]) if len(sf) >= 3 else 22.0
            self._gate_radius_m = max(24.0, min(65.0, sf_w * 1.35))
        else:
            self._sf_lat = float(track.get("lat", 0.0))
            self._sf_lon = float(track.get("lng", 0.0))
            self._gate_radius_m = 38.0
        length_m = float(track.get("lengthM") or 1200.0)
        self._min_lap_dist_m = max(300.0, length_m * 0.45)
        self._prev_dist_to_sf = None
        self._was_inside_gate = False
        self._dist_since_cross_m = 0.0

    def update(self, lat: float, lon: float) -> Tuple[bool, float]:
        """
        Updates with current GNSS (lat, lon).
        Returns (lap_crossed, step_distance_m).
        """
        step_m = 0.0
        if self._last_lat is not None and self._last_lon is not None:
            d = haversine_m(self._last_lat, self._last_lon, lat, lon)
            if d < 180.0:  # reject GNSS teleport spikes
                step_m = d
                self._dist_since_cross_m += d
        self._last_lat = lat
        self._last_lon = lon

        if self._sf_lat is None or self._sf_lon is None:
            return (False, step_m)

        dist_to_sf = haversine_m(lat, lon, self._sf_lat, self._sf_lon)
        inside = dist_to_sf <= self._gate_radius_m

        crossed = False
        if (
            self._was_inside_gate
            and not inside
            and self._dist_since_cross_m >= self._min_lap_dist_m
        ):
            crossed = True
            self._dist_since_cross_m = 0.0
        elif (
            inside
            and self._prev_dist_to_sf is not None
            and dist_to_sf > self._prev_dist_to_sf
            and self._dist_since_cross_m >= self._min_lap_dist_m
        ):
            # Closest point of approach inside gate while moving away
            crossed = True
            self._dist_since_cross_m = 0.0

        self._was_inside_gate = inside
        self._prev_dist_to_sf = dist_to_sf
        return (crossed, step_m)
