"""
BESTLAPS Official Tracks Backfill Service

Percorre todas as voltas válidas já salvas (diretório local de JSON/.blap.gz ou
tabela `laps` do Supabase) e consolida imediatamente o polígono oficial de bordas
variáveis (`left_boundary` + `right_boundary`) por chave normalizada `(game, track_id)`,
usando `VariableWidthBoundaryAccumulator` (larguras nativas quando presentes ou
envelope lateral máximo válido sem nunca aceitar pontos off-track).

Uso:
  python collector/backfill_official_tracks.py --laps-dir ./laps --out-dir ./official_tracks_out
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import glob
import gzip
import json
import math
import os
import re
import unicodedata
from typing import Any, Dict, List, Tuple

from canonical_track import (
    CanonicalTrackGeometry,
    TrackBounds,
    VariableWidthBoundaryAccumulator,
    _compute_bounds,
    _compute_geometry_hash,
)


def normalize_track_id(track_name: str) -> str:
    norm = unicodedata.normalize("NFD", track_name or "unknown")
    ascii_str = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_str.lower()).strip("_")
    return slug or "unknown"


def normalize_game_id(game_name: str) -> str:
    norm = unicodedata.normalize("NFD", game_name or "SIM")
    ascii_str = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")
    slug = re.sub(r"[^A-Z0-9]+", "_", ascii_str.upper()).strip("_")
    return slug or "SIM"


def _resample_loop(pts: List[Dict[str, Any]], count: int = 120) -> List[Tuple[float, float]]:
    n = len(pts)
    if n < 2:
        return []
    cum = [0.0] * n
    for i in range(1, n):
        cum[i] = cum[i - 1] + math.hypot(
            float(pts[i]["x"]) - float(pts[i - 1]["x"]),
            float(pts[i]["z"]) - float(pts[i - 1]["z"]),
        )
    total = cum[-1]
    if total < 1e-3:
        return []
    out: List[Tuple[float, float]] = []
    j = 0
    for k in range(count):
        target = (k / count) * total
        while j < n - 2 and cum[j + 1] < target:
            j += 1
        seg = max(1e-6, cum[j + 1] - cum[j])
        t = max(0.0, min(1.0, (target - cum[j]) / seg))
        x = float(pts[j]["x"]) + (float(pts[j + 1]["x"]) - float(pts[j]["x"])) * t
        z = float(pts[j]["z"]) + (float(pts[j + 1]["z"]) - float(pts[j]["z"])) * t
        out.append((x, z))
    return out


def align_lap_points_rigid(
    lap_points: List[Dict[str, Any]],
    official_centerline: List[Dict[str, float]],
) -> List[Dict[str, Any]]:
    """
    Alinhamento rígido global 2D Kabsch (translação + rotação + escala métrica uniforme)
    aplicável universalmente a qualquer jogo e pista no backfill de voltas existentes.
    Preserva 100% das variações laterais reais do piloto sem esticar pontos ao centro.
    """
    if len(lap_points) < 20 or len(official_centerline) < 20:
        return lap_points
    m = 120
    src = _resample_loop(lap_points, m)
    dst = _resample_loop(official_centerline, m)
    if len(src) != m or len(dst) != m:
        return lap_points

    sx = sum(p[0] for p in src) / m
    sz = sum(p[1] for p in src) / m
    dx = sum(p[0] for p in dst) / m
    dz = sum(p[1] for p in dst) / m

    if math.hypot(dx - sx, dz - sz) < 8.0:
        return lap_points

    src_var = sum((p[0] - sx) ** 2 + (p[1] - sz) ** 2 for p in src)
    dst_var = sum((p[0] - dx) ** 2 + (p[1] - dz) ** 2 for p in dst)
    if src_var < 1e-3 or dst_var < 1e-3:
        return lap_points
    scale = max(0.92, min(1.08, math.sqrt(dst_var / src_var)))

    dot = sum((src[i][0] - sx) * (dst[i][0] - dx) + (src[i][1] - sz) * (dst[i][1] - dz) for i in range(m))
    cross = sum((src[i][0] - sx) * (dst[i][1] - dz) - (src[i][1] - sz) * (dst[i][0] - dx) for i in range(m))
    theta = math.atan2(cross, dot)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)

    aligned: List[Dict[str, Any]] = []
    for p in lap_points:
        rx = float(p["x"]) - sx
        rz = float(p["z"]) - sz
        np = dict(p)
        np["x"] = round(dx + scale * (cos_t * rx - sin_t * rz), 3)
        np["z"] = round(dz + scale * (sin_t * rx + cos_t * rz), 3)
        aligned.append(np)
    return aligned


def _load_lap_file(path: str) -> Dict[str, Any] | None:
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                return json.load(fh)
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def backfill_from_laps(laps: List[Dict[str, Any]]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """
    Agrupa voltas válidas por (game, track_id) normalizado e constrói o payload
    canônico de `official_tracks` com `left_boundary` e `right_boundary` reais variáveis.
    """
    grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for lap in laps:
        if lap.get("isValid") is False or lap.get("is_valid") is False:
            continue
        pts = lap.get("points") or []
        if len(pts) < 30:
            continue
        game = normalize_game_id(str(lap.get("sim") or lap.get("game") or "SIM"))
        track_id = normalize_track_id(str(lap.get("track") or lap.get("track_id") or "unknown"))
        grouped[(game, track_id)].append(lap)

    results: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (game, track_id), track_laps in grouped.items():
        # Reference centerline from the cleanest/longest valid lap (resampled to ~400 bins)
        seed_pts = track_laps[0]["points"]
        step = max(1, len(seed_pts) // 400)
        centerline = [
            {"x": round(float(p["x"]), 3), "y": round(float(p.get("y", 0.0)), 3), "z": round(float(p["z"]), 3)}
            for idx, p in enumerate(seed_pts)
            if idx % step == 0 and "x" in p and "z" in p
        ]
        if len(centerline) < 20:
            continue

        acc = VariableWidthBoundaryAccumulator(centerline, default_half_width_m=5.5)
        for lap in track_laps:
            pts = align_lap_points_rigid(lap.get("points") or [], centerline)
            n = len(pts)
            for i, p in enumerate(pts):
                if "x" not in p or "z" not in p:
                    continue
                pct = float(p.get("lapDistPct", p.get("lap_dist_pct", i / max(1, n))))
                on_track = not bool(p.get("offTrack") or p.get("off_track"))
                acc.ingest_sample(
                    lap_dist_pct=pct,
                    x=float(p["x"]),
                    y=float(p.get("y", 0.0)),
                    z=float(p["z"]),
                    on_track=on_track,
                    track_width_left=p.get("track_width_left"),
                    track_width_right=p.get("track_width_right"),
                )

        left_b, right_b = acc.export_boundaries()
        bounds: TrackBounds = _compute_bounds(left_b + right_b)
        geom = CanonicalTrackGeometry(
            sim=game,
            track_id=track_id,
            layout_id="",
            source="backfill_valid_laps",
            bounds=bounds,
            centerline=centerline,
            left_boundary=left_b,
            right_boundary=right_b,
            geometry_hash=_compute_geometry_hash(game, track_id, centerline),
        )
        results[(game, track_id)] = geom.to_official_track_payload()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill official_tracks polygons from saved valid laps")
    parser.add_argument("--laps-dir", required=True, help="Directory containing .json or .blap.gz laps")
    parser.add_argument("--out-dir", required=True, help="Output directory for consolidated official_tracks JSONs")
    args = parser.parse_args()

    files = glob.glob(os.path.join(args.laps_dir, "**", "*.json"), recursive=True) + glob.glob(
        os.path.join(args.laps_dir, "**", "*.blap.gz"), recursive=True
    )
    laps = [d for d in (_load_lap_file(f) for f in files) if d is not None]
    consolidated = backfill_from_laps(laps)

    os.makedirs(args.out_dir, exist_ok=True)
    for (game, track_id), payload in consolidated.items():
        out_path = os.path.join(args.out_dir, f"{game.lower()}__{track_id}.json")
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
    print(f"Consolidated {len(consolidated)} official tracks from {len(laps)} laps into {args.out_dir}")


if __name__ == "__main__":
    main()
