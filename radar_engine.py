"""
Universal Proximity Radar Engine for BESTLAPS Collector (All 14+ Simulators).

Produces a standardized, NaN-free payload for every simulator (PC, Xbox, PS5):
  {
    "nearby_cars": [{"dx": float, "dz": float, "dist": float}, ...],
    "radar_alert": "FREE" | "LEFT" | "RIGHT" | "BOTH" | "3-WIDE"
  }

Coordinate convention (matches ProOverlays.tsx ProximityRadarOverlay):
  dx > 0 -> opponent is to the RIGHT of the player
  dx < 0 -> opponent is to the LEFT of the player
  dz > 0 -> opponent is AHEAD of the player
  dz < 0 -> opponent is BEHIND the player
"""

from __future__ import annotations

import math
from typing import Any, Iterable

# Games whose yaw increases clockwise around +Y (heading from North/Forward)
CLOCKWISE_YAW_GAMES = {
    "f1",
    "f1 24",
    "f1 25",
    "f1_24",
    "f1_25",
    "gt7",
    "gran turismo 7",
    "forza",
    "forza motorsport",
    "forza horizon 5",
    "forza horizon 6",
}


def _finite(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def rotate_world_delta_to_car_frame(
    world_dx: float,
    world_dz: float,
    player_yaw_rad: float,
    clockwise_yaw: bool = False,
) -> tuple[float, float]:
    """
    Rotate world-space vector (world_dx = opp_x - player_x, world_dz = opp_z - player_z)
    into the player's local car frame where:
      +dx = right of player, +dz = ahead of player.

    Standard convention (yaw = 0 faces +Z, right = +X):
      forward = (sin(yaw), cos(yaw))  [clockwise_yaw=True]
      or forward = (-sin(yaw), cos(yaw)) [clockwise_yaw=False, standard CCW]
    """
    yaw = _finite(player_yaw_rad, 0.0)
    if clockwise_yaw:
        fwd_x, fwd_z = math.sin(yaw), math.cos(yaw)
    else:
        fwd_x, fwd_z = -math.sin(yaw), math.cos(yaw)
    # Right vector is 90° clockwise from forward in (X-right, Z-forward) plane: (fwd_z, -fwd_x)
    right_x, right_z = fwd_z, -fwd_x

    local_dx = world_dx * right_x + world_dz * right_z
    local_dz = world_dx * fwd_x + world_dz * fwd_z
    return round(local_dx, 2), round(local_dz, 2)


def compute_relative_radar_blips(
    player_x: float,
    player_z: float,
    player_yaw_rad: float,
    opponents: Iterable[dict[str, Any]],
    player_in_pit: bool = False,
    max_range_m: float = 22.0,
    clockwise_yaw: bool = False,
) -> list[dict[str, float]]:
    """Convert 3D/2D opponent world coordinates into sorted local-car radar blips."""
    px = _finite(player_x, float("nan"))
    pz = _finite(player_z, float("nan"))
    if not (math.isfinite(px) and math.isfinite(pz)):
        return []

    blips: list[dict[str, float]] = []
    for opp in opponents or []:
        if not isinstance(opp, dict):
            continue
        if opp.get("is_player") or opp.get("disconnected"):
            continue
        if bool(opp.get("in_pit")) and not player_in_pit:
            continue
        ox = _finite(opp.get("x"), float("nan"))
        oz = _finite(opp.get("z"), float("nan"))
        if not (math.isfinite(ox) and math.isfinite(oz)):
            continue
        wdx = ox - px
        wdz = oz - pz
        dist = math.hypot(wdx, wdz)
        if dist < 0.35 or dist > max_range_m:
            continue
        ldx, ldz = rotate_world_delta_to_car_frame(wdx, wdz, player_yaw_rad, clockwise_yaw=clockwise_yaw)
        blips.append({"dx": ldx, "dz": ldz, "dist": round(dist, 2)})

    blips.sort(key=lambda b: b["dist"])
    return blips[:12]


def derive_radar_alert(nearby_cars: list[dict[str, float]], explicit_alert: str | None = None) -> str:
    """Derive standardized radar_alert from nearby_cars and/or simulator spotter alert."""
    valid_alerts = {"FREE", "LEFT", "RIGHT", "BOTH", "3-WIDE"}
    if explicit_alert and explicit_alert.upper() in valid_alerts and explicit_alert.upper() != "FREE":
        return explicit_alert.upper()

    left_warn = any(-4.8 < b["dx"] < -0.5 and abs(b["dz"]) < 6.5 for b in nearby_cars)
    right_warn = any(0.5 < b["dx"] < 4.8 and abs(b["dz"]) < 6.5 for b in nearby_cars)
    if left_warn and right_warn:
        return "3-WIDE"
    if left_warn:
        return "LEFT"
    if right_warn:
        return "RIGHT"
    return "FREE"


def compute_iracing_radar(
    car_left_right: int,
    player_pct: float,
    track_length_m: float,
    opponent_entries: Iterable[dict[str, Any]] | None = None,
    player_in_pit: bool = False,
) -> tuple[list[dict[str, float]], str]:
    """
    Map iRacing CarLeftRight spotter enum + CarIdxLapDistPct into universal
    nearby_cars blips and radar_alert.
      CarLeftRight: 0=Off, 1=Clear, 2=CarLeft, 3=CarRight, 4=CarLeftRight, 5=2CarsLeft, 6=2CarsRight
    """
    clr = int(_finite(car_left_right, 0))
    alert_map = {
        2: "LEFT",
        5: "LEFT",
        3: "RIGHT",
        6: "RIGHT",
        4: "3-WIDE",
    }
    explicit_alert = alert_map.get(clr, "FREE")
    blips: list[dict[str, float]] = []

    p_pct = _finite(player_pct, -1.0)
    t_len = max(500.0, _finite(track_length_m, 4000.0))

    if opponent_entries and 0.0 <= p_pct <= 1.0:
        for idx, opp in enumerate(opponent_entries):
            if not isinstance(opp, dict) or opp.get("is_player") or opp.get("disconnected"):
                continue
            if bool(opp.get("in_pit")) and not player_in_pit:
                continue
            opct = _finite(opp.get("lap_dist_pct"), -1.0)
            if opct < 0.0 or opct > 1.0:
                continue
            # Shortest signed wrap-around distance in meters (+ahead, -behind)
            diff = opct - p_pct
            if diff > 0.5:
                diff -= 1.0
            elif diff < -0.5:
                diff += 1.0
            dz = diff * t_len
            if abs(dz) > 22.0:
                continue
            # Assign lateral offset from spotter or alternating lane hint
            if clr in (2, 5):
                dx = -2.4
            elif clr in (3, 6):
                dx = 2.4
            elif clr == 4:
                dx = -2.4 if idx % 2 == 0 else 2.4
            else:
                dx = _finite(opp.get("lateral_m"), 0.0)
            blips.append({"dx": round(dx, 2), "dz": round(dz, 2), "dist": round(math.hypot(dx, dz), 2)})

    # If spotter reports a car alongside but no pct list was provided, synthesize side blip(s)
    if not blips and explicit_alert != "FREE":
        if explicit_alert in ("LEFT", "3-WIDE"):
            blips.append({"dx": -2.4, "dz": 0.0, "dist": 2.4})
        if explicit_alert in ("RIGHT", "3-WIDE"):
            blips.append({"dx": 2.4, "dz": 0.0, "dist": 2.4})

    blips.sort(key=lambda b: b["dist"])
    return blips[:12], derive_radar_alert(blips, explicit_alert)


def build_radar_payload(sample: dict[str, Any]) -> dict[str, Any]:
    """Universal radar payload builder for ALL 14+ simulators (PC, Xbox, PS5)."""
    if not isinstance(sample, dict):
        return {"nearby_cars": [], "radar_alert": "FREE"}

    game = str(sample.get("game") or "").strip().lower()
    player_in_pit = bool(sample.get("in_pit") or sample.get("inPit"))

    # 1. Pre-computed opponents with 3D/2D world coordinates (ACC, AC, AC EVO, LMU, AMS2, R3E, F1, Forza, GT7...)
    opponents = sample.get("opponents")
    if isinstance(opponents, list) and len(opponents) > 0:
        if any(isinstance(o, dict) and ("x" in o and "z" in o) for o in opponents):
            blips = compute_relative_radar_blips(
                player_x=_finite(sample.get("x"), float("nan")),
                player_z=_finite(sample.get("z"), float("nan")),
                player_yaw_rad=_finite(sample.get("yaw") or sample.get("heading"), 0.0),
                opponents=opponents,
                player_in_pit=player_in_pit,
                clockwise_yaw=(game in CLOCKWISE_YAW_GAMES),
            )
            return {"nearby_cars": blips, "radar_alert": derive_radar_alert(blips)}

    # 2. iRacing / spotter + LapDistPct mode
    if "car_left_right" in sample or "carLeftRight" in sample:
        clr = int(_finite(sample.get("car_left_right", sample.get("carLeftRight", 0)), 0))
        blips, alert = compute_iracing_radar(
            car_left_right=clr,
            player_pct=_finite(sample.get("lap_dist_pct", sample.get("lapDistPct", -1.0)), -1.0),
            track_length_m=_finite(sample.get("track_length_m", sample.get("trackLength", 4000.0)), 4000.0),
            opponent_entries=opponents if isinstance(opponents, list) else None,
            player_in_pit=player_in_pit,
        )
        return {"nearby_cars": blips, "radar_alert": alert}

    # 3. Safe fallback for limited UDP / console / solo rally stages
    return {"nearby_cars": [], "radar_alert": "FREE"}
